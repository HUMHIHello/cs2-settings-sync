"""同步、提取、维护、回退四条主流程。

同步时的关键顺序：
1. 先确认基准（manifest 与磁盘内容一致）；
2. 扫描所有账号，按指纹分组投票；
3. 先把「被覆盖前的旧设置」按多数票归档；
4. 再逐个账号覆盖，并写入标记文件；
5. 只有归档成功，强制替换目录才会被清空。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import accounts as accounts_mod
from . import archive, fingerprint, fsutil, markers, opener, steamuser, ui, util
from .accounts import Account, VoteGroup
from .errors import ToolError, UserAbort
from .fingerprint import Fingerprint


@dataclass
class Source:
    """本次同步用的源。"""

    kind: str  # latest / force
    folder: Path
    fp: Fingerprint
    date: str
    note: str

    @property
    def label(self) -> str:
        return "「强制替换」" if self.kind == "force" else "「最新设置」"

    @property
    def marker_source(self) -> str:
        return "强制替换" if self.kind == "force" else "最新设置"


@dataclass
class Action:
    """单个账号要做的动作。"""

    account: Account
    kind: str  # overwrite / unchanged / skip
    reason: str = ""

    @property
    def label(self) -> str:
        return {"overwrite": "覆盖", "unchanged": "已一致", "skip": "跳过"}.get(self.kind, self.kind)


@dataclass
class ArchiveTask:
    """一次归档任务。"""

    group: VoteGroup
    reason: str = ""


def _sort_accounts(accounts: list[Account]) -> list[Account]:
    return sorted(accounts, key=lambda a: (0, int(a.account_id)) if a.account_id.isdigit() else (1, a.account_id.lower()))


# --------------------------------------------------------------------------
# 源
# --------------------------------------------------------------------------
def resolve_source(app, *, force: bool, auto: bool = False, dry_run: bool = False) -> Source:
    """确定同步源，并确保基准记录是新的（演练模式不写任何文件）。"""
    if force:
        if not archive.force_is_ready(app.force_dir):
            raise OSError(
                f"「强制替换」里没有可用的 730：{app.force730}\n"
                f"请把 730 文件夹复制到「{util.prettify_path(app.force_dir)}」里，"
                "或在「归档」菜单里选择一份归档生成强制替换。"
            )
        marker = markers.best_with_legacy(app.force730, app.force_dir)
        fp = app.compute(app.force730, schema=app.base_schema())
        if fp.is_empty:
            raise OSError(f"「强制替换/730」里没有可识别的设置文件：{app.force730}")
        date = (marker.date if marker else "") or util.today_str()
        note = (marker.note if marker else "") or app.config.marker_note
        return Source("force", app.force730, fp, date, note)

    folder = app.latest730
    if not folder.is_dir():
        raise OSError(f"没有找到「最新设置/730」：{folder}")
    fp = app.compute(folder)
    if fp.is_empty:
        raise OSError(f"「最新设置/730」里没有可识别的设置文件：{folder}")
    marker = app.base_marker()

    if dry_run:
        manifest = app.load_manifest()
        if manifest is None:
            ui.warn("缺少 manifest.json：真正同步时会询问是否建立基准（演练不写入）")
        elif manifest.fingerprint != fp.digest:
            ui.warn("「最新设置」与基准记录不一致：真正同步时会询问是否更新（演练不写入）")
        date = (marker.date if marker else "") or (manifest.date if manifest else "") or util.today_str()
        note = (marker.note if marker else "") or (manifest.note if manifest else "") or app.config.marker_note
        return Source("latest", folder, fp, date, note)

    manifest = app.ensure_base(interactive=True, auto=auto)
    marker = app.base_marker()
    date = (marker.date if marker else "") or manifest.date or util.today_str()
    note = (marker.note if marker else "") or manifest.note or app.config.marker_note
    if manifest.fingerprint != fp.digest:
        raise OSError("基准指纹在确认之后又发生变化（可能文件正在被修改），已中止")
    return Source("latest", folder, fp, date, note)


# --------------------------------------------------------------------------
# 归档计划
# --------------------------------------------------------------------------
def plan_archives(
    app,
    vote_result: accounts_mod.VoteResult,
    diff_accounts: list[Account],
    *,
    auto: bool = False,
    dry_run: bool = False,
) -> list[ArchiveTask]:
    """决定本次要归档哪些旧内容。

    多数派优先；票数并列时列出候选让用户选择（默认全部归档，宁多勿失）。
    """
    if not app.config.archive_before_overwrite or not diff_accounts:
        return []
    label = steamuser.labeler(app.config, userdata=app.config.userdata)
    diff_ids = {account.account_id for account in diff_accounts}
    groups = [
        group for group in vote_result.groups if any(a.account_id in diff_ids for a in group.accounts)
    ]
    if not groups:
        return []

    if len(groups) == 1 or (groups[0].count > groups[1].count):
        winner = groups[0]
        reason = "账号现有的旧设置" if len(groups) == 1 else "多数账号的旧设置"
        tasks = [ArchiveTask(winner, reason)]
        outliers = groups[1:]
        if outliers:
            ui.blank()
            ui.warn("有账号的旧设置与多数派不同，疑似被云同步覆盖过：")
            for group in outliers:
                ids = "、".join(label(a.account_id) for a in group.accounts)
                ui.detail(f"{util.date_label(group.date, '无日期')}", f"指纹 {group.short} · {group.count} 个账号（{ids}）")
            if auto:
                ui.info("演练/非交互模式：只归档多数派版本，少数派不归档（仍会被覆盖）")
            elif ui.confirm("是否把这些少数派版本也一并归档？（默认否，它们可能已被污染）", default=False):
                tasks.extend(ArchiveTask(group, "少数派版本（用户选择归档）") for group in outliers)
        return tasks

    # 票数并列：没有可信的多数派
    ui.blank()
    ui.warn("多个旧版本的账号数量相同，无法自动判断哪一份是“干净”的。")
    for index, group in enumerate(groups, start=1):
        ids = "、".join(label(a.account_id) for a in group.accounts)
        ui.detail(f"{index}. {util.date_label(group.date, '无日期')}", f"指纹 {group.short} · {group.count} 个账号（{ids}）")

    if auto:
        if dry_run:
            ui.info("演练模式：真正同步时会在这里询问归档方式")
        else:
            ui.info("非交互模式：并列时全部归档，避免丢数据")
        return [ArchiveTask(group, "并列版本（全部归档）") for group in groups]

    options = ["全部归档（推荐，占用空间很小）"]
    options += [f"只归档 {util.date_label(group.date, '无日期')} · 指纹 {group.short}" for group in groups]
    options.append("都不归档，直接覆盖")
    choice = ui.choose("请选择归档方式", options, default=1)
    if choice == len(options) - 1:
        ui.warn("已选择不归档：被覆盖的旧设置将不可恢复")
        return []
    if choice == 0:
        return [ArchiveTask(group, "并列版本（全部归档）") for group in groups]
    selected = groups[choice - 1]
    return [ArchiveTask(selected, "并列版本（用户选择）")]


# --------------------------------------------------------------------------
# 展示
# --------------------------------------------------------------------------
def print_source(source: Source) -> None:
    ui.detail("同步源", f"{source.label} {source.folder}")
    ui.detail(
        "源指纹",
        f"{source.fp.short} · {source.fp.file_count} 个文件 / {source.fp.key_count} 个设置项 · {util.format_size(source.fp.total_bytes)}",
    )
    ui.detail("源日期", util.date_label(source.date))
    ui.detail("源说明", util.note_label(source.note))


def print_plan(
    actions: list[Action],
    tasks: list[ArchiveTask],
    *,
    dry_run: bool,
    same_count: int = 0,
    archive_enabled: bool = True,
    label=None,
    columns=None,
    steam64=None,
) -> None:
    label = label or (lambda account_id: str(account_id))
    columns = columns or (lambda account_id: ("", ""))
    archived_ids = {member.account_id for task in tasks for member in task.group.accounts}
    overwrite = sum(1 for action in actions if action.kind == "overwrite")
    unchanged = sum(1 for action in actions if action.kind == "unchanged")
    skipped = sum(1 for action in actions if action.kind == "skip")
    ui.blank()
    ui.section("执行计划")
    ui.detail("将覆盖", f"{overwrite} 个账号")
    if same_count:
        ui.detail("其中已一致", f"{same_count} 个账号（按配置仍强制覆盖）")
    if unchanged:
        ui.detail("跳过一致", f"{unchanged} 个账号")
    ui.detail("跳过", f"{skipped} 个账号（没有 730）")
    if tasks:
        for task in tasks:
            group = task.group
            ui.detail(
                f"归档 {util.date_label(group.date, '无日期')}",
                f"指纹 {group.short} · {group.count} 个账号 · 来源 {label(group.representative.account_id)}（{task.reason}）",
            )
    elif not archive_enabled:
        ui.detail("归档", "已关闭（可在设置里开启）")
    else:
        ui.detail("归档", "无（旧设置与基准一致，或已在归档中）")

    ui.blank()
    rows = []
    for action in actions:
        account = action.account
        game_name, account_name = columns(account.account_id)
        action_text = action.label
        if action.kind == "overwrite" and account.account_id in archived_ids:
            action_text = "归档覆盖"
        rows.append(
            [
                account.account_id,
                game_name,
                account_name,
                util.date_label(account.date, "-"),
                account.short,
                action_text,
                action.reason,
            ]
        )
    ui.table(["账号ID", "游戏名称", "账号名称", "旧日期", "旧指纹", "动作", "说明"], rows)
    if archived_ids:
        ui.detail("动作说明", "「归档覆盖」= 覆盖前先把这份旧设置归档（归档成功后才覆盖）")
    if steam64:
        steam64([action.account.account_id for action in actions])
    if dry_run:
        ui.info("这是演练模式（--dry-run），没有修改任何文件。")


# --------------------------------------------------------------------------
# 主同步
# --------------------------------------------------------------------------
def run_sync(app, *, force: bool = False, dry_run: bool = False, auto: bool = False) -> int:
    """把源同步到所有账号。返回进程退出码。"""
    ui.section("回退：用「强制替换」覆盖所有账号" if force else "同步：用「最新设置」覆盖所有账号")
    if not dry_run and not app.check_cs2():
        return 1

    if not force and app.base_fingerprint().is_empty:
        from . import report

        return report.print_missing_base(app)

    try:
        source = resolve_source(app, force=force, auto=auto, dry_run=dry_run)
    except UserAbort as exc:
        ui.warn(f"{exc}")
        return 2
    except (ToolError, OSError) as exc:
        ui.error(str(exc))
        return 1

    ui.blank()
    print_source(source)

    accounts = app.scan(verbose=False)
    if not accounts:
        ui.error("userdata 下没有任何账号目录，请检查 Steam 路径。")
        return 1
    usable = [account for account in accounts if account.has_settings]
    if not usable:
        ui.error("没有任何账号含可识别的 730 设置，请先运行一次游戏或用「提取」建立基准。")
        return 1

    vote_result = accounts_mod.vote(accounts)
    diff_accounts = [account for account in usable if account.fp and account.fp.digest != source.fp.digest]
    same_count = len(usable) - len(diff_accounts)

    tasks = plan_archives(app, vote_result, diff_accounts, auto=auto or dry_run, dry_run=dry_run)

    actions: list[Action] = []
    for account in _sort_accounts(accounts):
        if not account.folder730.is_dir():
            actions.append(Action(account, "skip", "没有 730"))
        elif not account.has_settings:
            actions.append(Action(account, "overwrite", "730 为空"))
        elif account.fp and account.fp.digest == source.fp.digest:
            if app.config.always_overwrite:
                actions.append(Action(account, "overwrite", "已一致，按配置强制覆盖"))
            else:
                actions.append(Action(account, "unchanged", "已一致，跳过"))
        else:
            actions.append(Action(account, "overwrite", "内容不同"))

    users = steamuser.load_login_users(app.config.userdata)
    label = steamuser.labeler(app.config, users=users)
    print_plan(
        actions,
        tasks,
        dry_run=dry_run,
        same_count=same_count,
        archive_enabled=app.config.archive_before_overwrite,
        label=label,
        columns=lambda account_id: steamuser.columns(account_id, app.config, users=users),
        steam64=lambda account_ids: steamuser.print_steam64(app.config, account_ids, users=users),
    )
    if dry_run:
        return 0
    if not auto and not ui.confirm("确认开始同步？", default=app.config.confirm_sync):
        ui.warn("已取消。")
        return 2

    planned_archives: list[tuple[ArchiveTask, archive.ArchiveEntry, bool]] = []
    for task in tasks:
        group = task.group
        representative = group.representative
        try:
            entry, created = archive.create(
                app.archive_dir,
                representative.folder730,
                date=group.date or util.today_str(),
                note=group.note or app.config.marker_note,
                digest=group.digest,
                source_account=representative.account_id,
                origin="force" if force else "sync",
                marker_template=app.config.marker_template,
                include=app.config.include_patterns,
                exclude=app.config.exclude_patterns,
                schema=app.base_schema(),
                volatile_keys=app.config.volatile_keys,
            )
        except OSError as exc:
            ui.error(f"归档失败，已中止同步（没有覆盖任何账号）：{exc}")
            ui.info("可以修好占用/权限问题后重试；也可以在「设置」里关闭“覆盖前归档”。")
            return 1
        planned_archives.append((task, entry, created))
        if created:
            ui.ok(f"已归档 {util.date_label(entry.date or group.date, '无日期')}（来源账号 {label(representative.account_id)}）→ {entry.path}")
            app.audit(f"archive {entry.name} digest={entry.fingerprint} source={representative.account_id}")
        else:
            ui.info(f"归档里已有相同内容，跳过：{entry.path}")

    written = 0
    failures: list[tuple[Account, str]] = []
    for action in actions:
        if action.kind != "overwrite":
            if action.kind == "unchanged":
                ui.detail(f"账号 {label(action.account.account_id)}", "内容一致，跳过")
            continue
        account = action.account
        try:
            fsutil.replace_tree(
                source.folder,
                account.folder730,
                include=app.config.include_patterns,
                exclude=app.config.exclude_patterns,
                skip=app.config.skip_files,
                drop=app.config.delete_files,
                expected_digest=source.fp.digest,
                schema=app.base_schema(),
                volatile_keys=app.config.volatile_keys,
            )
            markers.write(
                account.folder730,
                date=source.date,
                note=source.note,
                fingerprint=source.fp.digest,
                template=app.config.marker_template,
                synced_at=util.now_str(),
                source=source.marker_source,
                delete_stale=app.config.delete_stale_markers,
            )
            # 旧版把标记放在账号目录根下，这里顺手搬走，避免 userdata/<ID> 里堆文件
            markers.purge(account.root)
            written += 1
            ui.step(f"账号 {label(account.account_id)}：已覆盖")
            app.audit(f"sync {account.account_id} digest={source.fp.digest}")
        except OSError as exc:
            failures.append((account, str(exc)))
            ui.error(f"账号 {label(account.account_id)}：{exc}")

    ui.blank()
    ui.section("同步结果")
    ui.detail("已覆盖", f"{written} 个账号")
    archived_now = sum(1 for _, _, created in planned_archives if created)
    ui.detail("本次新归档", f"{archived_now} 份" + (f"（复用归档 {len(planned_archives) - archived_now} 份）" if planned_archives and archived_now != len(planned_archives) else ""))
    ui.detail("失败", f"{len(failures)} 个账号" if failures else "0 个账号")
    for account, reason in failures:
        ui.error(f"账号 {label(account.account_id)}：{reason}")

    if not force and not failures:
        # 同步成功后刷新基准标记：文件名/内容与这次使用的日期、说明保持一致
        try:
            app.write_base_marker(
                source.fp,
                date=source.date,
                note=source.note,
                synced_at=util.now_str(),
            )
        except OSError as exc:
            ui.warn(f"更新「最新设置」的标记文件失败：{exc}")

    exit_code = 0 if not failures else 1

    if force and not failures:
        exit_code = max(exit_code, _finish_force(app, source, auto=auto))

    if force:
        ui.blank()
        ui.warn("提示：这是回退模式，没有更新「最新设置」。下一次正常同步会再次用「最新设置」覆盖这些账号。")
    else:
        ui.blank()
        ui.warn("Steam 云同步会在启动游戏时用云端设置覆盖本地设置，而且通常会自动重新开启。")

    print_after_sync_tip(force=force)
    _offer_open_userdata(app, auto=auto)

    return exit_code


def print_after_sync_tip(*, force: bool) -> None:
    """同步结束后提醒：去游戏里确认设置是否生效。"""
    ui.blank()
    ui.section("同步后请确认")
    ui.info("现在可以启动 CS2，进游戏确认设置是否真的生效（灵敏度、准星、键位、分辨率等）。")
    ui.warn("如果设置没有生效，说明这次写入被 Steam 云同步覆盖了：退出游戏后再同步一次即可。")
    if force:
        ui.warn("注意：这次是回退模式，没有更新「最新设置」；下次正常同步会再次用「最新设置」覆盖这些账号。")
    else:
        ui.info("本工具不依赖关闭云同步：被云覆盖的账号会成为内容少数派，下次同步会再以「最新设置」为准覆盖回来。")


def _offer_open_userdata(app, *, auto: bool) -> None:
    """交互模式下询问是否打开 userdata 查看写入结果（菜单 O 也能随时打开）。"""
    if auto:
        return
    userdata = app.config.userdata
    if userdata is None or not userdata.is_dir():
        return
    if not ui.confirm("是否现在打开 userdata 文件夹，查看写入结果？", default=app.config.open_userdata_after_sync):
        return
    opener.open_userdata(app)


def _finish_force(app, source: Source, *, auto: bool) -> int:
    """回退完成后：归档强制替换源 → 可选设为新基准 → 清空目录。"""
    ui.blank()
    ui.section("收尾：归档并清空「强制替换」")

    promote = False
    if not auto:
        promote = ui.confirm(
            "是否把这次回退的设置同时设为新的「最新设置」基准？（默认否，保持一次性回退）",
            default=False,
        )

    # 1) 先把强制替换源归档，失败就不清空
    try:
        entry, created = archive.create(
            app.archive_dir,
            app.force730,
            date=source.date,
            note=source.note,
            digest=source.fp.digest,
            source_account="强制替换",
            origin="force",
            marker_template=app.config.marker_template,
            include=app.config.include_patterns,
            exclude=app.config.exclude_patterns,
            schema=app.base_schema(),
            volatile_keys=app.config.volatile_keys,
        )
        if created:
            ui.ok(f"已归档强制替换设置 → {entry.path}")
        else:
            ui.info(f"归档里已有相同内容：{entry.path}")
    except OSError as exc:
        ui.error(f"归档强制替换设置失败，已保留该目录，未清空：{exc}")
        return 1

    # 2) 可选：提升为新的基准（先归档旧基准，再替换）
    if promote:
        try:
            current = app.compute(app.latest730)
            if not current.is_empty:
                old_marker = app.base_marker()
                archive.create(
                    app.archive_dir,
                    app.latest730,
                    date=(old_marker.date if old_marker else "") or util.today_str(),
                    note=(old_marker.note if old_marker else "") or app.config.marker_note,
                    digest=current.digest,
                    source_account="最新设置",
                    origin="promote",
                    marker_template=app.config.marker_template,
                    include=app.config.include_patterns,
                    exclude=app.config.exclude_patterns,
                    schema=app.base_schema(),
                    volatile_keys=app.config.volatile_keys,
                )
            fsutil.replace_tree(
                app.force730,
                app.latest730,
                include=app.config.include_patterns,
                exclude=app.config.exclude_patterns,
                skip=app.config.skip_files,
                drop=app.config.delete_files,
                expected_digest=source.fp.digest,
                schema=app.base_schema(),
                volatile_keys=app.config.volatile_keys,
            )
            app.invalidate_base()
            new_base = app.base_fingerprint()
            app.write_base_marker(
                new_base,
                date=source.date,
                note=source.note,
                source="强制替换",
                synced_at=util.now_str(),
            )
            app.save_manifest(new_base, date=source.date, note=source.note, source_type="force")
            ui.ok("已把这次回退的设置设为新的「最新设置」基准")
        except OSError as exc:
            ui.error(f"提升为最新设置失败：{exc}")
            return 1

    # 3) 清空（只要归档成功就必须清空，避免下次误触发）
    try:
        removed = archive.clear_force(app.force_dir)
    except OSError as exc:
        ui.error(f"清空「强制替换」失败：{exc}")
        return 1
    ui.ok(f"「强制替换」已清空（删除 {len(removed)} 项）")
    app.audit("force cleared: " + ", ".join(removed))
    return 0


# --------------------------------------------------------------------------
# 提取
# --------------------------------------------------------------------------
def run_extract(app, account_id: str | None = None, *, auto: bool = False) -> int:
    """把某个账号的设置提取为新的「最新设置」。"""
    ui.section("提取：从账号生成新的「最新设置」")
    if not app.check_cs2():
        return 1

    accounts = app.scan(verbose=False)
    usable = [account for account in accounts if account.has_settings]
    if not usable:
        ui.error("没有任何账号含可识别的 730 设置。")
        ui.info(f"可以把 730 文件夹复制到「{util.prettify_path(app.latest_dir)}」直接当基准；")
        ui.info("或启动一次 CS2，让账号生成 730 后再回来提取。")
        return 1
    base_fp = app.compute(app.latest730)
    base_manifest = app.load_manifest()

    ui.blank()
    users = steamuser.load_login_users(app.config.userdata)
    label = steamuser.labeler(app.config, users=users)
    rows = []
    for index, account in enumerate(usable, start=1):
        same = "基准" if (account.fp and account.fp.digest == base_fp.digest) else "不同"
        game_name, account_name = steamuser.columns(account.account_id, app.config, users=users)
        rows.append(
            [
                str(index),
                account.account_id,
                game_name,
                account_name,
                util.date_label(account.date, "-"),
                account.short,
                same,
            ]
        )
    ui.table(["#", "账号ID", "游戏名称", "账号名称", "标记日期", "指纹", "与当前基准"], rows)
    steamuser.print_steam64(app.config, [account.account_id for account in usable], users=users)

    selected: Account | None = None
    if account_id:
        for account in usable:
            if account.account_id == account_id:
                selected = account
                break
        if selected is None:
            ui.error(f"没有找到账号 {label(account_id)}，或该账号没有 730 设置。")
            return 1
    else:
        while True:
            raw = ui.ask("请输入要提取的账号编号（回车取消）", "")
            if not raw:
                ui.warn("已取消。")
                return 2
            if raw.isdigit() and 1 <= int(raw) <= len(usable):
                selected = usable[int(raw) - 1]
                break
            ui.warn("编号无效，请重新输入。")

    assert selected is not None and selected.fp is not None
    ui.blank()
    ui.detail("来源账号", f"{label(selected.account_id)} {util.date_label(selected.date, '无日期')}")
    ui.detail(
        "来源指纹",
        f"{selected.fp.short} · {selected.fp.file_count} 个文件 / {selected.fp.key_count} 个设置项",
    )
    if not base_fp.is_empty:
        ui.detail("与当前基准", fingerprint.diff(base_fp, selected.fp).summary())

    if selected.fp.digest == base_fp.digest:
        ui.info("该账号的内容已经和当前基准一致，不需要提取。")
        ui.info("如果只是想改日期/说明：直接改「最新设置/730」里标记 txt 的对应两行即可，下次同步会自动生效。")
        if not auto and not ui.confirm("仍然刷新「最新设置」的日期/说明与指纹记录？", default=False):
            return 0

    default_date = selected.date or util.today_str()
    default_note = selected.note or app.config.marker_note
    if auto:
        date, note = default_date, default_note
    else:
        date, note = app._ask_date_note(default_date=default_date, default_note=default_note)
        if not ui.confirm("将用该账号的设置替换「最新设置/730」（当前基准会先归档），继续？", default=True):
            ui.warn("已取消。")
            return 2

    # 先归档当前基准，避免更新后丢失
    if not base_fp.is_empty:
        old_marker = app.base_marker()
        try:
            entry, created = archive.create(
                app.archive_dir,
                app.latest730,
                date=(old_marker.date if old_marker else "") or (base_manifest.date if base_manifest else "") or util.today_str(),
                note=(old_marker.note if old_marker else "") or (base_manifest.note if base_manifest else "") or app.config.marker_note,
                digest=base_fp.digest,
                source_account="最新设置",
                origin="extract",
                marker_template=app.config.marker_template,
                include=app.config.include_patterns,
                exclude=app.config.exclude_patterns,
                schema=app.base_schema(),
                volatile_keys=app.config.volatile_keys,
            )
            if created:
                ui.ok(f"已把原基准归档 → {entry.path}")
            else:
                ui.info(f"原基准已在归档中：{entry.path}")
        except OSError as exc:
            ui.error(f"归档原基准失败，已中止：{exc}")
            return 1

    try:
        fsutil.replace_tree(
            selected.folder730,
            app.latest730,
            include=app.config.include_patterns,
            exclude=app.config.exclude_patterns,
            skip=app.config.skip_files,
            drop=app.config.delete_files,
            expected_digest=selected.fp.digest,
            schema=app.base_schema(),
            volatile_keys=app.config.volatile_keys,
        )
    except OSError as exc:
        ui.error(f"更新「最新设置」失败：{exc}")
        return 1

    app.invalidate_base()
    new_base = app.base_fingerprint()
    app.write_base_marker(
        new_base,
        date=date,
        note=note,
        source=selected.account_id,
        synced_at=util.now_str(),
    )
    app.save_manifest(
        new_base,
        date=date,
        note=note,
        source_type="account",
        account_id=selected.account_id,
    )
    app.audit(f"extract account={selected.account_id} digest={selected.fp.digest} date={date}")
    ui.ok(f"「最新设置」已更新为账号 {label(selected.account_id)} 的内容")
    ui.blank()
    ui.warn("下一次同步会用它覆盖所有账号；Steam 云同步仍可能反过来覆盖本地设置。")

    if auto:
        ui.info("非交互模式：只更新基准，不自动同步；需要时再运行一次 sync。")
        return 0
    if ui.confirm("是否立即同步到所有账号？", default=app.config.confirm_extract_sync):
        return run_sync(app)
    return 0


# --------------------------------------------------------------------------
# 维护基准
# --------------------------------------------------------------------------
def run_maintain(app, *, auto: bool = False) -> int:
    """重新计算「最新设置」的指纹并更新 manifest 与标记文件。"""
    ui.section("维护基准：重新计算指纹、更新标记")
    folder = app.latest730
    if not folder.is_dir():
        ui.error(f"没有找到「最新设置/730」：{folder}")
        ui.info(f"把 730 文件夹复制到「{util.prettify_path(app.latest_dir)}」里再试。")
        return 1
    fp = app.compute(folder)
    if fp.is_empty:
        ui.error(f"「最新设置/730」里没有可识别的设置文件：{folder}")
        ui.info(f"把 730 文件夹复制到「{util.prettify_path(app.latest_dir)}」里再试。")
        return 1

    manifest = app.load_manifest()
    marker = app.base_marker()
    default_date = (marker.date if marker else "") or (manifest.date if manifest else "") or util.today_str()
    default_note = (marker.note if marker else "") or (manifest.note if manifest else "") or app.config.marker_note

    ui.blank()
    ui.detail("目录", str(folder))
    ui.detail(
        "指纹",
        f"{fp.short} · {fp.file_count} 个文件 / {fp.key_count} 个设置项 · {util.format_size(fp.total_bytes)}",
    )
    if manifest:
        ui.detail("与 manifest", fingerprint.diff(Fingerprint(manifest.fingerprint, dict(manifest.files), {}, 0), fp).summary())
    else:
        ui.detail("与 manifest", "尚未建立记录")

    if auto:
        date, note = default_date, default_note
    else:
        date, note = app._ask_date_note(default_date=default_date, default_note=default_note)
        if not ui.confirm("写入基准记录并更新标记文件？", default=True):
            ui.warn("已取消。")
            return 2

    try:
        app.write_base_marker(
            fp,
            date=date,
            note=note,
            source="最新设置",
            synced_at=util.now_str(),
        )
    except OSError as exc:
        ui.error(f"写入标记文件失败：{exc}")
        return 1
    app.save_manifest(fp, date=date, note=note, source_type="manual")
    app.audit(f"maintain digest={fp.digest} date={date}")
    ui.ok(f"基准已更新：{fp.short}（{util.date_label(date)}）")
    if note:
        ui.detail("说明", util.note_label(note))
    return 0


# --------------------------------------------------------------------------
# 从归档回退
# --------------------------------------------------------------------------
def run_rollback(app, entry: archive.ArchiveEntry | None = None, *, auto: bool = False) -> int:
    """把一份归档变成「强制替换」并立即执行回退。"""
    ui.section("回退：从归档恢复旧设置")
    entries = app.archives()
    if not entries:
        ui.error(f"还没有任何归档：{app.archive_dir}")
        return 1

    if entry is None:
        ui.blank()
        users = steamuser.load_login_users(app.config.userdata)
        rows = []
        for index, item in enumerate(entries, start=1):
            game_name, account_name = steamuser.columns(item.source_account, app.config, users=users)
            rows.append(
                [
                    str(index),
                    item.name,
                    util.date_label(item.date, "-"),
                    item.short,
                    item.source_account or "-",
                    game_name,
                    account_name,
                    util.note_label(item.note, "-"),
                ]
            )
        ui.table(["#", "归档目录", "日期", "指纹", "来源账号ID", "来源游戏名称", "来源账号名称", "说明"], rows)
        steamuser.print_steam64(app.config, [item.source_account for item in entries], users=users)
        while True:
            raw = ui.ask("请输入要回退的归档编号（回车取消）", "")
            if not raw:
                ui.warn("已取消。")
                return 2
            if raw.isdigit() and 1 <= int(raw) <= len(entries):
                entry = entries[int(raw) - 1]
                break
            ui.warn("编号无效，请重新输入。")

    assert entry is not None
    ui.blank()
    ui.detail("归档", f"{entry.path}")
    ui.detail("日期", util.date_label(entry.date))
    ui.detail("指纹", f"{entry.short} · {entry.file_count} 个设置文件")
    if not auto and not ui.confirm("用它覆盖所有账号？（原「强制替换」内容会被替换）", default=True):
        ui.warn("已取消。")
        return 2

    try:
        archive.prepare_force(
            app.force_dir,
            entry,
            include=app.config.include_patterns,
            exclude=app.config.exclude_patterns,
            marker_template=app.config.marker_template,
            skip=app.config.skip_files,
            drop=app.config.delete_files,
            schema=app.base_schema(),
            volatile_keys=app.config.volatile_keys,
        )
    except OSError as exc:
        ui.error(f"生成强制替换失败：{exc}")
        return 1
    app.audit(f"rollback prepare {entry.name} digest={entry.fingerprint}")
    ui.ok(f"已把归档 {entry.name} 复制到「强制替换」")
    return run_sync(app, force=True, auto=auto)












