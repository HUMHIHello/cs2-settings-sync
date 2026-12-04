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

from . import markers, paths, steamuser, ui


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
    """列出账号及其标记，让用户知道每个账号当前是哪一版。"""
    users = steamuser.load_login_users(userdata)
    for index, account_id in enumerate(accounts, start=1):
        root = userdata / account_id
        marker = markers.best_with_legacy(root / "730", root)
        label = steamuser.describe(
            account_id,
            persona=app.config.show_persona,
            account_name=app.config.show_account_name,
            steam_id=app.config.show_steam_id,
            users=users,
        )
        ui.detail(f"{index}. {label}", marker.label if marker else "（没有标记）")
    ui.detail("0", "打开 userdata 根目录")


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
