"""命令行入口：带子命令，也可以不带参数直接进菜单。

    python main.py                 进入菜单（默认）
    python main.py sync            直接同步
    python main.py sync --force    使用「强制替换」回退
    python main.py status          查看状态
    python main.py extract --account 1037580669
    python main.py doctor          体检：列出 730 文件与指纹规则
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, AI_AUTHOR, APP_NAME, APP_NAME_EN, archive, menu, opener, report, reset, sync, ui
from .app import App
from .errors import ToolError, UserAbort


def _setup_console() -> None:
    """Windows 控制台切到 UTF-8，保证中文和框线字符正常显示。"""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)  # type: ignore[attr-defined]
            ctypes.windll.kernel32.SetConsoleCP(65001)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _common_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--no-color", action="store_true", default=argparse.SUPPRESS, help="关闭彩色输出")
    common.add_argument("--no-pause", action="store_true", default=argparse.SUPPRESS, help="结束后不等待回车")
    common.add_argument("-y", "--yes", action="store_true", default=argparse.SUPPRESS, help="非交互模式，全部使用默认答案")
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_parser()
    parser = argparse.ArgumentParser(
        prog="cs2sync",
        description=(
            f"{APP_NAME}（{APP_NAME_EN}）：把一份 CS2 730 设置同步到所有 Steam 账号，"
            "并按设置指纹归档旧设置。"
        ),
        parents=[common],
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__} · AI 生成：{AI_AUTHOR}",
    )
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("menu", parents=[common], help="进入交互菜单")

    p_sync = subparsers.add_parser("sync", parents=[common], help="用「最新设置」覆盖所有账号")
    p_sync.add_argument("--force", action="store_true", help="使用「强制替换」作为同步源（回退模式）")
    p_sync.add_argument("--dry-run", action="store_true", help="只显示计划，不修改文件")

    p_extract = subparsers.add_parser("extract", parents=[common], help="从账号提取为新的「最新设置」")
    p_extract.add_argument("--account", metavar="ID", help="账号 ID（不填则交互选择）")

    subparsers.add_parser("maintain", parents=[common], help="重新计算基准指纹并更新标记")

    subparsers.add_parser("status", parents=[common], help="查看基准、账号、归档概况")

    subparsers.add_parser("doctor", parents=[common], help="列出 730 文件与指纹规则")

    p_archive = subparsers.add_parser("archive", parents=[common], help="查看 / 回退 / 删除归档")
    p_archive.add_argument("--list", action="store_true", help="列出全部归档")
    p_archive.add_argument("--rollback", metavar="NAME", help="用指定归档回退（目录名或其前缀）")
    p_archive.add_argument("--delete", metavar="NAME", help="删除指定归档（需二次确认）")

    p_open = subparsers.add_parser(
        "open", parents=[common], help="用文件管理器打开 Steam userdata，查看是否写入成功"
    )
    p_open.add_argument("--account", metavar="ID", help="直接打开该账号的 730 文件夹")

    subparsers.add_parser("help", parents=[common], help="使用说明")

    p_reset = subparsers.add_parser("reset", parents=[common], help="重置：清空设置数据 / 配置 / 日志")
    p_reset.add_argument(
        "--scope",
        choices=("archives", "state", "full"),
        help="重置范围：archives=只清归档，state=只清配置与记录，full=全部；不填则交互选择",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_console()
    parser = build_parser()
    args = parser.parse_args(argv)

    no_color = bool(getattr(args, "no_color", False))
    no_pause = bool(getattr(args, "no_pause", False))
    auto = bool(getattr(args, "yes", False))
    command = args.command or "menu"

    try:
        app = App.bootstrap(color=not no_color, pause=not no_pause, interactive=not auto)
    except (ToolError, UserAbort) as exc:
        ui.error(str(exc))
        return 1
    except OSError as exc:
        ui.error(f"初始化失败：{exc}")
        return 1

    try:
        if command == "menu":
            return menu.run(app)
        if command == "sync":
            return sync.run_sync(app, force=bool(args.force), dry_run=bool(args.dry_run), auto=auto)
        if command == "extract":
            return sync.run_extract(app, getattr(args, "account", None), auto=auto)
        if command == "maintain":
            return sync.run_maintain(app, auto=auto)
        if command == "status":
            return report.print_status(app)
        if command == "doctor":
            return report.print_doctor(app)
        if command == "open":
            return opener.open_userdata(app, getattr(args, "account", None))
        if command == "help":
            return report.print_help()
        if command == "archive":
            return _run_archive(app, args, auto=auto)
        if command == "reset":
            return _run_reset(app, args, auto=auto)
        ui.error(f"未知命令：{command}")
        return 2
    except UserAbort as exc:
        ui.warn(str(exc) or "已取消。")
        return 2
    except ToolError as exc:
        ui.error(str(exc))
        return 1
    except KeyboardInterrupt:
        ui.blank()
        ui.warn("已中断。")
        return 130
    except OSError as exc:
        ui.error(f"文件操作失败：{exc}")
        return 1
    finally:
        if command != "menu":
            ui.pause()


def _run_archive(app, args, *, auto: bool) -> int:
    entries = app.archives()
    if args.delete:
        target = _find_entry(entries, args.delete)
        if target is None:
            ui.error(f"没有找到归档：{args.delete}")
            return 1
        ui.warn(f"将永久删除：{target.path}")
        if not auto and not ui.confirm("确认删除这份归档？", default=False):
            ui.warn("已取消。")
            return 2
        if archive.delete_entry(target):
            app.audit(f"delete archive {target.name}")
            ui.ok(f"已删除 {target.name}")
            return 0
        ui.error(f"删除失败（文件可能被占用）：{target.path}")
        return 1
    if args.rollback:
        target = _find_entry(entries, args.rollback)
        if target is None:
            ui.error(f"没有找到归档：{args.rollback}")
            return 1
        return sync.run_rollback(app, target, auto=auto)
    return report.print_archives(app)


def _run_reset(app, args, *, auto: bool) -> int:
    scope = getattr(args, "scope", None)
    if scope:
        reset.run(app, scope, auto=auto)
        return 0
    if auto:
        ui.error("非交互模式请用 --scope 指定范围：archives / state / full")
        return 2
    reset.menu(app)
    return 0


def _find_entry(entries: list[archive.ArchiveEntry], name: str) -> archive.ArchiveEntry | None:
    """按完整目录名或唯一前缀查找归档。"""
    exact = [entry for entry in entries if entry.name == name]
    if exact:
        return exact[0]
    partial = [entry for entry in entries if entry.name.startswith(name)]
    return partial[0] if len(partial) == 1 else None


def run() -> None:
    """main.py 调用的入口。"""
    raise SystemExit(main())




