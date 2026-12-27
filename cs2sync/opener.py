"""用系统文件管理器打开 Steam userdata / 账号 730，方便确认同步是否真的写入。

只做“打开文件夹”这一件事：不复制、不修改任何文件。
菜单里进入时先列出账号，输入编号直接打开对应账号的 730，输入 0 打开 userdata 根目录；
命令行 `open` 不带参数时直接打开 userdata。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import markers, paths, steamuser, ui, util


def open_folder(path: Path) -> bool:
    """用资源管理器 / 访达打开目录；成功返回 True，失败返回 False。"""
    if not path.is_dir():
        return False
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
            return True
        command = ["open", str(path)] if sys.platform == "darwin" else ["xdg-open", str(path)]
        subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def account_folder(userdata: Path, account_id: str) -> Path | None:
    """账号的 730 文件夹；账号存在但没有 730 时退回账号目录；账号不存在返回 None。"""
    root = userdata / account_id
    if not root.is_dir():
        return None
    folder730 = root / "730"
    return folder730 if folder730.is_dir() else root


def _print_accounts(app, userdata: Path, accounts: list[str]) -> None:
    """列出账号及其标记（表格）：编号 / 账号ID / 游戏名称 / 账号名称 / 指纹 / 与基准 / 日期 / 说明。"""
    users = steamuser.load_login_users(userdata)
    base_fp = app.base_fingerprint() if hasattr(app, "base_fingerprint") else None
    schema = app.base_schema() if hasattr(app, "base_schema") else None
    rows = []
    for index, account_id in enumerate(accounts, start=1):
        root = userdata / account_id
        folder730 = root / "730"
        marker = markers.best_with_legacy(folder730, root)
        game_name, account_name = steamuser.columns(account_id, app.config, users=users)
        fp = app.compute(folder730, schema=schema) if folder730.is_dir() and hasattr(app, "compute") else None
        if fp is None or fp.is_empty:
            fp_short, relation = "-", "-"
        else:
            fp_short = fp.short
            if base_fp is None or base_fp.is_empty:
                relation = "-"
            else:
                relation = "一致" if fp.digest == base_fp.digest else "不同"
        if marker is None:
            date_text, note_text = "-", "（没有标记）"
        else:
            date_text = util.date_label(marker.date, "-")
            note_text = util.note_label(marker.note, "-")
        rows.append([str(index), account_id, game_name, account_name, fp_short, relation, date_text, note_text])
    ui.table(["编号", "账号ID", "游戏名称", "账号名称", "指纹", "与基准", "日期", "说明"], rows)
    ui.detail("0", "打开 userdata 根目录")
    steamuser.print_steam64(app.config, accounts, users=users)


def _resolve_account(raw: str, accounts: list[str]) -> str | None:
    """把用户输入解析成账号 ID（编号或账号 ID）。"""
    if raw.isdigit() and 1 <= int(raw) <= len(accounts):
        return accounts[int(raw) - 1]
    if raw in accounts:
        return raw
    return None


def _open_target(target: Path) -> int:
    if open_folder(target):
        ui.ok(f"已打开：{target}")
        return 0
    ui.error(f"没能打开文件夹：{target}")
    return 1


def _menu_open(app, userdata: Path) -> int:
    """菜单里的“打开目录”：先列账号，再按输入打开，不直接打开 userdata。"""
    accounts = paths.userdata_accounts_with_730(userdata)
    if not accounts:
        ui.warn("userdata 下还没有含 730 的账号目录，直接打开 userdata。")
        return _open_target(userdata)
    ui.blank()
    _print_accounts(app, userdata, accounts)
    raw = ui.ask("输入编号 / 账号 ID / 0（回车取消）", "").strip()
    if not raw:
        ui.info("已取消。")
        return 0
    if raw == "0":
        return _open_target(userdata)
    account_id = _resolve_account(raw, accounts)
    if account_id is None:
        ui.warn(f"没有这个编号或账号：{raw}")
        return 1
    target = account_folder(userdata, account_id)
    if target is None:
        ui.error(f"userdata 里没有账号 {account_id}")
        return 1
    return _open_target(target)


def open_userdata(app, account_id: str | None = None, *, ask: bool = False) -> int:
    """打开 userdata；指定账号时打开该账号的 730，ask=True 时先让用户选。"""
    userdata = app.config.userdata
    if userdata is None:
        ui.error("还没有配置 Steam userdata，请先在「设置」里指定路径。")
        return 1
    if not userdata.is_dir():
        ui.error(f"Steam userdata 目录不存在：{userdata}")
        return 1

    if account_id:
        target = account_folder(userdata, account_id)
        if target is None:
            ui.error(f"userdata 里没有账号 {account_id}：{userdata}")
            return 1
        return _open_target(target)

    if ask and not ui.input_exhausted():
        return _menu_open(app, userdata)

    return _open_target(userdata)
