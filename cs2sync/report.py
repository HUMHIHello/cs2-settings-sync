"""状态总览、归档列表、体检报告。

这些命令只读，不修改任何文件，适合在同步前后确认现状。
"""

from __future__ import annotations

import os

from . import fingerprint as fp_mod
from . import paths, ui, util
from .fingerprint import Fingerprint


def _check_base(app) -> tuple[Fingerprint | None, object]:
    """返回 (基准指纹, manifest)。"""
    folder = app.latest730
    if not folder.is_dir():
        return None, app.load_manifest()
    return app.compute(folder), app.load_manifest()


def print_status(app) -> int:
    """打印路径、基准、账号、强制替换、归档的概况。"""
    ui.section("当前状态")

    ui.detail("工具目录", str(app.root))
    ui.detail("Steam userdata", str(app.config.userdata or "（未设置）"))
    ui.detail("最新设置", str(app.latest_dir))
    ui.detail("旧版设置", str(app.archive_dir))
    ui.detail("强制替换", str(app.force_dir))
    ui.detail("配置文件", str(app.config.path))
    ui.detail("基准记录", str(app.manifest_path))
    ui.detail("CS2 进程", "运行中（同步前请退出游戏）" if paths.is_cs2_running() else "未运行")

    ui.blank()
    ui.section("基准「最新设置」")
    base_fp, manifest = _check_base(app)
    marker = app.base_marker()
    if base_fp is None or base_fp.is_empty:
        ui.warn("「最新设置」里还没有 730 文件夹。")
        ui.info(f"把 730 文件夹复制到：{util.prettify_path(app.latest_dir)}")
        ui.info("或运行菜单 2「从账号提取」，把某个账号现在的设置变成基准。")
        return 1
    ui.detail(
        "指纹",
        f"{base_fp.short} · {base_fp.file_count} 个文件 / {base_fp.key_count} 个设置项 · {util.format_size(base_fp.total_bytes)}",
    )
    ui.detail("标记日期", util.date_label((marker.date if marker else "") or (manifest.date if manifest else "")))
    ui.detail("说明", util.note_label((marker.note if marker else "") or (manifest.note if manifest else "")))
    if manifest is None:
        ui.warn("缺少 manifest.json：下次同步会要求确认基准")
    elif manifest.fingerprint == base_fp.digest:
        ui.ok(f"内容与基准记录一致（记录于 {manifest.extracted_at or '未知时间'}）")
    else:
        diff = fp_mod.diff(Fingerprint(manifest.fingerprint, dict(manifest.files), {}, 0), base_fp)
        ui.warn(f"内容与基准记录不一致：{diff.summary()}")

    ui.blank()
    ui.section("账号")
    accounts = app.scan(verbose=False)
    if not accounts:
        ui.warn("userdata 下没有任何账号目录")
        return 1
    from . import accounts as accounts_mod
    from . import steamuser

    vote_result = accounts_mod.vote(accounts)
    users = steamuser.load_login_users(app.config.userdata)
    rows = []
    for account in accounts:
        game_name, account_name = steamuser.columns(account.account_id, app.config, users=users)
        if not account.folder730.is_dir():
            rows.append([account.account_id, game_name, account_name, "-", "-", "无 730", "-"])
            continue
        if not account.has_settings:
            rows.append([account.account_id, game_name, account_name, "-", "-", "730 为空", "-"])
            continue
        assert account.fp is not None
        same = account.fp.digest == base_fp.digest
        relation = "一致" if same else "不同"
        rows.append(
            [
                account.account_id,
                game_name,
                account_name,
                util.date_label(account.date, "-") + ("*" if account.date_from_mtime else ""),
                account.fp.short,
                relation,
                str(account.fp.key_count),
            ]
        )
    ui.table(["账号ID", "游戏名称", "账号名称", "标记日期", "指纹", "与基准", "设置项"], rows)
    steamuser.print_steam64(app.config, [account.account_id for account in accounts], users=users)
    usable = [a for a in accounts if a.has_settings]
    same_count = sum(1 for a in usable if a.fp and a.fp.digest == base_fp.digest)
    if usable:
        ui.detail(
            "汇总",
            f"{len(usable)} 个含设置的账号，{same_count} 个与基准一致，{len(usable) - same_count} 个不同"
            + ("（* 表示日期由文件修改时间推断）" if any(a.date_from_mtime for a in usable) else ""),
        )
    if vote_result.groups:
        winner = vote_result.winner
        assert winner is not None
        if vote_result.tie:
            counts = "、".join(f"{group.count} 份" for group in vote_result.groups)
            ui.detail("旧设置多数派", f"没有多数派：{len(vote_result.groups)} 个版本并列（{counts}）")
        else:
            ui.detail(
                "旧设置多数派",
                f"{util.date_label(winner.date, '无日期')} · 指纹 {winner.short} · {winner.count} 个账号",
            )

    ui.blank()
    ui.section("强制替换")
    if app.force730.is_dir() or any(app.force_dir.glob("*.txt")):
        from . import archive, markers

        if archive.force_is_ready(app.force_dir):
            marker = markers.best_with_legacy(app.force730, app.force_dir)
            force_fp = app.compute(app.force730)
            ui.warn("「强制替换」里有内容：下次同步会询问是否用它回退")
            ui.detail("日期", util.date_label(marker.date if marker else ""))
            ui.detail("指纹", f"{force_fp.short} · {force_fp.file_count} 个文件 / {force_fp.key_count} 个设置项")
        else:
            ui.warn("「强制替换」目录里有残留文件，但没有可用的 730")
    else:
        ui.info("空的（正常状态）")

    ui.blank()
    ui.section("归档")
    entries = app.archives()
    if not entries:
        ui.info(f"还没有归档（{app.archive_dir}）")
        return 0
    ui.detail("数量", f"{len(entries)} 份")
    rows = []
    for entry in entries[:8]:
        game_name, account_name = steamuser.columns(entry.source_account, app.config, users=users)
        rows.append(
            [
                entry.name,
                util.date_label(entry.date, "-"),
                entry.short,
                entry.source_account or "-",
                game_name,
                account_name,
                util.note_label(entry.note, "-"),
            ]
        )
    ui.table(["归档目录", "日期", "指纹", "来源账号ID", "来源游戏名称", "来源账号名称", "说明"], rows)
    steamuser.print_steam64(app.config, [entry.source_account for entry in entries[:8]], users=users)
    if len(entries) > 8:
        ui.detail("", f"……还有 {len(entries) - 8} 份，可在「归档」菜单里查看全部")
    return 0


def print_archives(app) -> int:
    """列出全部归档。"""
    ui.section("归档列表")
    entries = app.archives()
    if not entries:
        ui.info(f"还没有归档（{app.archive_dir}）")
        return 0
    from . import steamuser

    users = steamuser.load_login_users(app.config.userdata)
    rows = []
    for index, entry in enumerate(entries, start=1):
        game_name, account_name = steamuser.columns(entry.source_account, app.config, users=users)
        rows.append(
            [
                str(index),
                entry.name,
                util.date_label(entry.date, "-"),
                entry.short,
                entry.source_account or "-",
                game_name,
                account_name,
                str(entry.file_count),
                util.note_label(entry.note, "-"),
            ]
        )
    ui.table(["#", "归档目录", "日期", "指纹", "来源账号ID", "来源游戏名称", "来源账号名称", "文件", "说明"], rows)
    steamuser.print_steam64(app.config, [entry.source_account for entry in entries], users=users)
    ui.detail("目录", str(app.archive_dir))
    return 0


def print_missing_base(app) -> int:
    """没有任何基准设置时的引导：告诉用户放 730 或从账号提取。"""
    ui.section("还没有基准设置")
    ui.warn("「最新设置」里还没有 730 文件夹，同步需要先有一份基准。")
    ui.blank()
    ui.say("  任选一种方式：")
    ui.say("")
    ui.say("  1) 把一份干净的 730 文件夹复制到「最新设置」目录：")
    ui.say(f"     {util.prettify_path(app.latest_dir)}")
    ui.say("     也就是复制完得到 最新设置\\730\\local、最新设置\\730\\remote 这样的结构")
    ui.say("     （文件夹名必须叫 730，不要多套一层）")
    ui.say("")
    ui.say("  2) 从某个已有账号提取（菜单 2）：")
    ui.say("     python main.py extract")
    ui.say("     会列出所有账号，选一个把它现在的设置变成基准")
    ui.blank()
    ui.info("如果所有账号都还没有 730，先启动一次 CS2 让它生成，再回来提取。")
    return 1


def print_doctor(app) -> int:
    """列出 730 目录树，标出哪些文件参与指纹，方便确认规则。"""
    folder = app.latest730
    if not folder.is_dir():
        ui.error(f"「最新设置」里还没有 730 文件夹：{util.prettify_path(app.latest_dir)}")
        ui.info("把 730 文件夹复制到这个目录，或用菜单 2 从已有账号提取。")
        return 1
    ui.section("体检：「最新设置/730」文件清单")

    include = app.config.include_patterns
    exclude = app.config.exclude_patterns
    all_files = fp_mod.iter_files(folder)
    if not all_files:
        ui.warn("目录里没有任何文件")
        return 1

    base_fp = app.compute(folder)
    ui.detail("参与指纹的文件", f"{base_fp.file_count} 个，共 {base_fp.key_count} 个设置项")
    ui.detail("指纹", base_fp.short)
    readonly = [path for path in all_files if not os.access(path, os.W_OK)]
    if readonly:
        ui.warn(f"有 {len(readonly)} 个只读文件，CS2 可能无法保存设置，建议右键去掉「只读」。")
        for path in readonly[:5]:
            ui.detail("只读", path.relative_to(folder).as_posix())
    ui.blank()

    rows = []
    from . import markers

    for path in all_files:
        relative = path.relative_to(folder).as_posix()
        try:
            size = util.format_size(path.stat().st_size)
        except OSError:
            size = "-"
        if path.parent == folder and markers.is_marker_name(path.name):
            rows.append(["标记", relative, size, "-", "-"])
            continue
        is_excluded = any(fp_mod.matches(relative, pattern) for pattern in exclude)
        is_key = not include or any(fp_mod.matches(relative, pattern) for pattern in include)
        if is_key and not is_excluded:
            mark = "设置"
            digest = base_fp.files.get(relative, "-")[:8]
            key_count = str(len(base_fp.pairs.get(relative, {})))
        elif is_excluded:
            mark = "排除"
            digest = "-"
            key_count = "-"
        else:
            mark = "忽略"
            digest = "-"
            key_count = "-"
        rows.append([mark, relative, size, key_count, digest])
    ui.table(["用途", "相对路径", "大小", "设置项", "哈希"], rows)

    ui.blank()
    ui.info("标记为「设置」的文件才参与比较；比较的是文件里的设置项，不是文件字节。")
    ui.info("「标记」是本工具的标记 txt（放在 730 内），不参与指纹比较。")
    ui.detail("易变项", "  ".join(app.config.volatile_keys) or "（无）")
    ui.info("易变项（玩家名、上次阵营、配置版本号等）不参与比较；游戏更新新增的设置项也会被忽略。")
    ui.detail("包含规则", "  ".join(include) or "（不设置：扫描全部文件，靠下面的排除规则）")
    ui.detail("排除规则", "  ".join(exclude) or "（无）")
    if not base_fp.files:
        ui.warn("警告：没有任何文件匹配包含规则，指纹回退为整个目录，可能不稳定。")
    return 0


def print_help() -> int:
    """使用说明（菜单里也能看到）。"""
    ui.section("使用说明")
    lines = [
        "工作方式",
        "  1. 把干净的 730 文件夹复制到「设置数据/最新设置」里（得到 最新设置/730），",
        "     标记 txt 会自动放在 730 内。",
        "  2. 运行本工具选「同步」：先按多数票归档各账号的旧设置，再覆盖所有账号。",
        "  3. 想回退时，在「归档」里挑一份生成「强制替换」，同步一次即可。",
        "",
        "为什么用指纹而不是文件名日期",
        "  日期是手写的；而且游戏更新会往 730 里补新设置，直接比文件字节会永远“不一样”。",
        "  本工具解析文件里的设置项，只比较设置项的值：玩家名、上次阵营、配置版本号等易变项，",
        "  以及游戏更新新增的项都会忽略；只有真正的设置值不同才算不同。",
        "  所有账号里出现次数最多的那份内容会被当作“干净旧设置”归档，被污染的账号自动成为少数派。",
        "  因此归档目录名里的日期取的是「旧设置自己的标记日期」，不是运行当天。",
        "",
        "标记文件",
        "  形如 [2026-10-07]最后一次变更730(灵敏度应为1.52 0.62).txt：日期用 [] 显示，说明用 ()。",
        "  标记放在各自的 730 文件夹里（账号的在 userdata/<账号ID>/730），跟着 730 一起复制，",
        "  不会再散落在 userdata/<账号ID> 里。",
        "  文件里的「日期」「说明」两行，以及文件名里的 [日期](说明)，都可以随手改；",
        "  保存后下次同步/维护会自动读取并同步到所有账号，不需要专门用脚本改。",
        "  脚本设置里的「默认说明」只在提取/维护时作为输入框的默认值。",
        "",
        "730 里都有什么文件（按用途分四类）",
        "  【设置】会同步、也参与“内容是否一致”的判断：",
        "    cs2_user_convars_0_slot0.vcfg    灵敏度/准星/视角/购买轮盘/手柄",
        "    cs2_user_keys_0_slot0.vcfg       键位绑定",
        "    cs2_video.txt                    分辨率/画质/全屏",
        "    cs2_machine_convars.vcfg         音量/雷达/HUD/fps_max/观战/地图池",
        "    remote/cs2_user_convars.vcfg、remote/cs2_user_keys.vcfg  上面两项的云端镜像",
        "    cs2_user_keys_0_slot1/2/3.vcfg   另外几套键位配置槽（没用时是空的）",
        "  【保留】不同步：workshop_saves/**  创意工坊练习图存档（各账号保留自己的）",
        "  【重置】同步删除：voice_ban.dt     语音屏蔽名单",
        "  【账号私有】会被复制，但游戏启动后自己重写：",
        "    trustedlaunch.cfg 本机信任记录；socache.dt 会话缓存；remotecache.vdf 云缓存；",
        "    cs2_loadout_favorites.txt 配装收藏；cs2_preferred_items.txt 购买菜单偏好；",
        "    cs2_shuffle_slots.txt、csgo_saved_item_shuffles.txt 随机皮肤槽位；",
        "    gamestate_integration_*.cfg 5E 等第三方接口；cnlauncher.txt 国服标记。",
        "  【缓存/备份】可删：*.vcfg_lastclouded 云副本；*.bak 视频设置备份。",
        "  【工具标记】[日期]最后一次变更730(说明).txt",
        "  完整逐文件说明见根目录的 730文件说明.md；保留/重置清单在「7 设置 → 同步设置 → 同步文件处理」里改。",
        "",
        "账号信息（账号ID / 游戏名称 / 账号名称 / Steam64ID）",
        "  账号ID 是 userdata 下的数字文件夹（Steam 的 AccountID）；Steam64ID = 76561197960265728 + 账号ID。",
        "  游戏名称（可变）和账号名称（唯一登录名）来自 Steam 自己的 config/loginusers.vdf，离线读取；改名后要重新登录才更新。",
        "  同步计划、状态页、提取、归档/回退、打开目录的表格都拆成 账号ID / 游戏名称 / 账号名称；",
        "  Steam64ID 默认关闭（「7 设置 → 显示与说明 → 账号显示设置」里打开），打开后在表格下方显示对照表。",
        "  列宽按内容自动扩展、表头居中；窗口不够宽时会提示把 CMD / PowerShell 窗口拉大。",
        "  其他单行提示（同步过程、来源账号等）用紧凑写法：账号ID 游戏名称（账号名称）。",
        "  想要实时游戏名称才需要联网（Steam 社区/API），本地拿不到实时值。",
        "",
        "窗口大小",
        "  启动时会把传统 CMD 窗口调到固定大小（默认 120 列 x 30 行、黑体 24 号），每次重新打包 exe 也生效；",
        "  可在「7 设置 → 显示与说明 → 窗口大小」里改行列（输入 列x行，或 off 关闭）；",
        "  字体/字号在 config.json 的 window.font / window.font_size 里改；Windows Terminal 不受影响。",
        "",
        "同步之后",
        "  启动 CS2 进游戏确认设置是否生效；如果没生效，说明被云同步覆盖了，退出游戏后再同步一次即可。",
        "  同步结束会问「是否现在打开 userdata」，默认 Y（可在「7 设置 → 同步设置 → 同步确认设置」里改成 N）。",
        "  菜单 O 会先列出账号表格（编号 / 账号ID / 游戏名称 / 账号名称 / 指纹 / 与基准 / 日期 / 说明）：",
        "  输入编号打开那个账号的 730，输入 0 打开 userdata 根目录，回车取消。",
        "",
        "Steam 云同步提醒",
        "  云同步会在启动游戏时用云端设置覆盖本地设置，而且通常会自己重新开启。",
        "  工具不依赖关闭云同步：被覆盖的账号会成为少数派，下次同步会再以「最新设置」为准纠正。",
        "",
        "注意事项",
        "  · 730 里的文件不能是只读，否则游戏无法保存设置（本工具覆盖账号 730 后会自动去掉只读）。",
        "  · 改 730 时尽量在国服进行，不要在国际服的创意工坊里改，否则设置可能乱套或不生效。",
        "",
        "重置",
        "  菜单 R：可以只清归档、只清配置与记录，或完全重置（连「最新设置」一起清空）。",
        "  只删除工具目录内的数据，程序文件不会被碰。",
        "",
        "危险操作都有二次确认；同步前请退出 CS2。",
    ]
    for line in lines:
        ui.say(line)
    return 0








