"""交互菜单：程序的主界面。

菜单只负责把用户的选择转发给 sync / report / archive 里的具体流程，
自身不做文件操作，方便单独测试那些流程。
"""

from __future__ import annotations

from pathlib import Path

from . import __version__, AI_AUTHOR, APP_NAME, APP_NAME_EN, archive, opener, paths, report, reset, ui, util
from .errors import ToolError, UserAbort
from . import sync


MENU_ITEMS = [
    ("1", "同步", "用「最新设置」覆盖所有账号"),
    ("2", "提取", "从账号生成新的「最新设置」"),
    ("3", "回退", "使用「强制替换」覆盖一次"),
    ("4", "归档", "查看 / 回退 / 删除历史归档"),
    ("5", "维护", "重新计算基准指纹与标记"),
    ("6", "状态", "查看基准、账号、归档概况"),
    ("7", "设置", "路径 / 覆盖策略 / 指纹规则 / 说明文字"),
    ("8", "体检", "列出 730 文件与指纹规则"),
    ("9", "说明", "使用说明与云同步风险"),
    ("O", "目录", "打开 userdata，查看账号 730 里是否写入了标记"),
    ("R", "重置", "清空设置数据 / 配置 / 日志（可只清一部分）"),
    ("0", "退出", ""),
]


def run(app) -> int:
    """主菜单循环。"""
    while True:
        if ui.input_exhausted():
            ui.blank()
            ui.warn("输入已结束，自动退出。")
            return 0
        _print_banner(app)
        for key, name, description in MENU_ITEMS:
            if description:
                ui.say(f"  {ui.paint(key, 'cyan')}) {util.pad(name, 6)}{ui.paint(description, 'dim')}")
            else:
                ui.say(f"  {ui.paint(key, 'cyan')}) {name}")
        ui.blank()
        try:
            choice = ui.ask("请选择", "1")
        except KeyboardInterrupt:
            ui.blank()
            ui.info("已退出。")
            return 0
        if ui.input_exhausted():
            ui.blank()
            ui.warn("输入已结束，自动退出。")
            return 0

        try:
            if choice == "1":
                sync.run_sync(app)
            elif choice == "2":
                sync.run_extract(app)
            elif choice == "3":
                _menu_force(app)
            elif choice == "4":
                archive_menu(app)
            elif choice == "5":
                sync.run_maintain(app)
            elif choice == "6":
                report.print_status(app)
            elif choice == "7":
                settings_menu(app)
            elif choice == "8":
                report.print_doctor(app)
            elif choice == "9":
                report.print_help()
            elif choice.lower() == "o":
                opener.open_userdata(app, ask=True)
            elif choice.lower() in ("r", "reset"):
                if reset.menu(app):
                    ui.info("重置完成，请重新打开工具。")
                    return 0
            elif choice in ("0", "q", "quit", "exit"):
                ui.info("再见。")
                return 0
            else:
                ui.warn("没有这个选项。")
                continue
        except UserAbort as exc:
            ui.warn(str(exc) or "已取消。")
        except ToolError as exc:
            ui.error(str(exc))
        except KeyboardInterrupt:
            ui.blank()
            ui.warn("已中断当前操作。")
        except OSError as exc:
            ui.error(f"文件操作失败：{exc}")
            app.audit(f"error: {exc}")
        except Exception as exc:  # noqa: BLE001 - 兜底：别让菜单因为意外异常直接退出
            ui.error(f"出现未预期的错误：{exc.__class__.__name__}: {exc}")
            ui.info("可以查看 logs/run.log，或把这段信息反馈给作者。")
            app.audit(f"unexpected: {exc.__class__.__name__}: {exc}")
        ui.pause()


def _print_banner(app) -> None:
    """顶部信息：版本、基准、账号数量、是否有待回退的强制替换。"""
    width = 62
    ui.blank()
    print(ui.paint("═" * width, "cyan"))
    print(ui.paint(f"  {APP_NAME}  v{__version__}", "cyan", bold=True))
    print(ui.paint(f"  {APP_NAME_EN} · AI 生成：{AI_AUTHOR}", "dim"))
    print(ui.paint("═" * width, "cyan"))

    base_fp = app.base_fingerprint()
    manifest = app.load_manifest()
    marker = app.base_marker()
    if base_fp.is_empty:
        base = f"还没有基准（把 730 文件夹复制到 {util.prettify_path(app.latest_dir)}，或用菜单 2 提取）"
    elif manifest:
        date = (marker.date if marker else "") or manifest.date
        note = (marker.note if marker else "") or manifest.note
        base = f"{util.date_label(date, '无日期')} · 指纹 {manifest.short}"
        if note:
            base += f" · {util.note_label(note)}"
    else:
        base = f"{base_fp.short} · 还没有 manifest（下次同步会确认）"
    ui.detail("基准", base)

    userdata = app.config.userdata
    if userdata and userdata.is_dir():
        count = len(paths.userdata_accounts_with_730(userdata))
        ui.detail("账号目录", f"{userdata}（{count} 个含 730）")
    elif userdata:
        ui.detail("账号目录", f"{userdata}（不存在）")
    else:
        ui.detail("账号目录", "（未设置）")

    status_bits = []
    if archive.force_is_ready(app.force_dir):
        status_bits.append(ui.paint("「强制替换」有待回退内容", "yellow"))
    if paths.is_cs2_running():
        status_bits.append(ui.paint("CS2 正在运行", "yellow"))
    if status_bits:
        ui.detail("状态", " · ".join(status_bits))
    print(ui.paint("─" * width, "dim"))


def _menu_force(app) -> None:
    """菜单 3：有强制替换就直接用，没有就从归档里挑一份。"""
    if archive.force_is_ready(app.force_dir):
        sync.run_sync(app, force=True)
        return
    ui.info("「强制替换」里没有内容，下面从归档里选一份来生成。")
    entries = app.archives()
    if not entries:
        ui.warn(f"还没有任何归档：{app.archive_dir}")
        ui.info("回退需要先有一次同步（同步前的旧设置会被自动归档）。")
        return
    report.print_archives(app)
    ui.blank()
    while True:
        raw = ui.ask("请输入要回退的归档编号（回车取消）", "")
        if not raw:
            ui.warn("已取消。")
            return
        if raw.isdigit() and 1 <= int(raw) <= len(entries):
            sync.run_rollback(app, entries[int(raw) - 1])
            return
        ui.warn("编号无效，请重新输入。")


def archive_menu(app) -> None:
    """归档子菜单。"""
    while True:
        ui.blank()
        ui.section("归档")
        options = [
            "查看全部归档",
            "用某份归档回退（生成「强制替换」并立即同步）",
            "只生成「强制替换」，暂不同步",
            "删除某份归档",
            "返回主菜单",
        ]
        index = ui.choose("请选择", options, default=5)
        if index == 0:
            report.print_archives(app)
        elif index == 1:
            entries = app.archives()
            if not entries:
                ui.warn("还没有任何归档。")
                continue
            report.print_archives(app)
            ui.blank()
            raw = ui.ask("请输入要回退的归档编号（回车取消）", "")
            if raw.isdigit() and 1 <= int(raw) <= len(entries):
                sync.run_rollback(app, entries[int(raw) - 1])
            else:
                ui.warn("已取消。")
        elif index == 2:
            entries = app.archives()
            if not entries:
                ui.warn("还没有任何归档。")
                continue
            report.print_archives(app)
            ui.blank()
            raw = ui.ask("请输入归档编号（回车取消）", "")
            if not (raw.isdigit() and 1 <= int(raw) <= len(entries)):
                ui.warn("已取消。")
                continue
            entry = entries[int(raw) - 1]
            if not ui.confirm(f"把归档 {entry.name} 复制到「强制替换」？", default=True):
                continue
            try:
                archive.prepare_force(
                    app.force_dir,
                    entry,
                    include=app.config.include_patterns,
                    exclude=app.config.exclude_patterns,
                    marker_template=app.config.marker_template,
                    schema=app.base_schema(),
                    volatile_keys=app.config.volatile_keys,
                )
            except OSError as exc:
                ui.error(f"生成强制替换失败：{exc}")
                continue
            ui.ok(f"已生成「强制替换」：{entry.name}")
            ui.info("之后运行「同步」（菜单 1）或用菜单 3 即可回退。")
        elif index == 3:
            entries = app.archives()
            if not entries:
                ui.warn("还没有任何归档。")
                continue
            report.print_archives(app)
            ui.blank()
            raw = ui.ask("请输入要删除的归档编号（回车取消）", "")
            if not (raw.isdigit() and 1 <= int(raw) <= len(entries)):
                ui.warn("已取消。")
                continue
            entry = entries[int(raw) - 1]
            ui.warn(f"将永久删除：{entry.path}")
            if not ui.confirm("确认删除这份归档？", default=False):
                continue
            if not ui.confirm("再次确认：删除后无法恢复，真的要删？", default=False):
                continue
            if archive.delete_entry(entry):
                app.audit(f"delete archive {entry.name}")
                ui.ok(f"已删除 {entry.name}")
            else:
                ui.error(f"删除失败（文件可能被占用）：{entry.path}")
            ui.pause()
            continue
        elif index == 4:
            return
        ui.pause()


def settings_menu(app) -> None:
    """设置子菜单：改完立即保存 config.json。"""
    while True:
        ui.blank()
        ui.section("设置")
        options = [
            f"Steam userdata 路径：{app.config.userdata or '（未设置）'}",
            f"最新设置目录：{app.config.latest_dir}",
            f"旧版设置目录：{app.config.archive_dir}",
            f"强制替换目录：{app.config.force_dir}",
            f"覆盖前归档：{'开' if app.config.archive_before_overwrite else '关'}",
            f"总是强制覆盖：{'开' if app.config.always_overwrite else '关'}（关=内容一致就跳过）",
            f"默认说明（提取/维护时用）：{app.config.marker_note or '（空）'}",
            f"指纹规则：{len(app.config.include_patterns)} 条包含 / {len(app.config.exclude_patterns)} 条排除",
            "重新自动检测 Steam 路径",
            "查看 config.json",
            "返回主菜单",
        ]
        index = ui.choose("请选择要修改的项目", options, default=11)
        if index == 0:
            _change_userdata(app)
        elif index in (1, 2, 3):
            field = ("latest", "archive", "force")[index - 1]
            _change_dir(app, field)
        elif index == 4:
            app.config.data["sync"]["archive_before_overwrite"] = not app.config.archive_before_overwrite
            app.save_config()
            ui.ok(f"覆盖前归档：{'开' if app.config.archive_before_overwrite else '关'}")
        elif index == 5:
            app.config.data["sync"]["always_overwrite"] = not app.config.always_overwrite
            app.save_config()
            ui.ok(f"总是强制覆盖：{'开' if app.config.always_overwrite else '关'}")
            if not app.config.always_overwrite:
                ui.info("关闭后：内容与基准完全一致的账号会被跳过（更快，也更少动文件）。")
        elif index == 6:
            note = ui.ask("默认说明（提取/维护时输入框的默认值，括号里的内容）", app.config.marker_note)
            app.config.marker_note = note
            app.save_config()
            ui.ok("已保存")
        elif index == 7:
            _change_patterns(app)
        elif index == 8:
            _redetect_userdata(app)
        elif index == 9:
            if app.config.path.exists():
                ui.blank()
                ui.say(app.config.path.read_text(encoding="utf-8"))
            else:
                ui.warn("config.json 还不存在（下次保存时创建）。")
        elif index == 10:
            return


def _change_userdata(app) -> None:
    """手动输入新的 Steam userdata。"""
    current = app.config.userdata
    ui.blank()
    ui.detail("当前", str(current) if current else "（未设置）")
    raw = ui.ask("新的 Steam userdata 路径（回车取消）", "")
    if not raw:
        return
    path = Path(raw.strip().strip('"'))
    ok, reason = paths.validate_userdata(path)
    if not ok:
        ui.error(f"{path} 不像可用的 userdata：{reason}")
        return
    app.config.steam_userdata_raw = app._store_path(path)
    app.save_config()
    ui.ok(f"已更新：{path}")


def _redetect_userdata(app) -> None:
    """重新扫描注册表和固定磁盘。"""
    ui.blank()
    ui.info("正在重新检测 Steam userdata……")
    candidates = paths.candidate_userdata_paths()
    valid = [path for path in candidates if paths.validate_userdata(path)[0]]
    if not valid:
        ui.warn("没有自动找到可用的 userdata，请手动输入。")
        _change_userdata(app)
        return
    options = [str(path) for path in valid] + ["手动输入路径"]
    index = ui.choose("请选择", options, default=1)
    if index == len(valid):
        _change_userdata(app)
        return
    chosen = valid[index]
    app.config.steam_userdata_raw = app._store_path(chosen)
    app.save_config()
    ui.ok(f"已更新：{chosen}")


def _change_dir(app, field: str) -> None:
    """修改三个设置目录的位置（相对工具目录或绝对路径）。"""
    current = getattr(app.config, f"{field}_dir")
    ui.blank()
    ui.detail("当前", str(current))
    raw = ui.ask("新路径（相对工具目录，或绝对路径；回车取消）", "")
    if not raw:
        return
    value = raw.strip().strip('"')
    path = util.resolve_relative(app.root, value)
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        ui.error(f"无法创建目录：{exc}")
        return
    app.config.set_dir(field, app._store_path(path))
    app.save_config()
    ui.ok(f"已更新：{path}")


def _change_patterns(app) -> None:
    """编辑指纹的包含/排除规则（逗号分隔）。"""
    ui.blank()
    ui.detail("包含规则", "  ".join(app.config.include_patterns))
    ui.detail("排除规则", "  ".join(app.config.exclude_patterns))
    ui.say("")
    raw = ui.ask("新的包含规则（逗号分隔，回车保持不变）", "")
    if raw:
        patterns = [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]
        if not patterns:
            ui.warn("至少保留一条规则；已忽略。")
        else:
            app.config.data["fingerprint"]["include"] = patterns
            ui.ok(f"包含规则已更新（{len(patterns)} 条），可用「体检」查看效果")
    raw = ui.ask("新的排除规则（逗号分隔，回车保持不变）", "")
    if raw:
        patterns = [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]
        app.config.data["fingerprint"]["exclude"] = patterns
        ui.ok(f"排除规则已更新（{len(patterns)} 条）")
    app.save_config()
    ui.info("提示：规则改动后，所有账号的指纹都会变化，下次同步会要求确认基准。")




