"""用系统文件管理器打开 Steam userdata / 账号 730，方便确认同步是否真的写入。

只做“打开文件夹”这一件事：不复制、不修改任何文件。
默认打开 userdata 根目录；也可以列出账号，让用户选择再打开某个账号的 730。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from . import markers, paths, ui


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


def _print_accounts(userdata: Path, accounts: list[str]) -> None:
    """列出账号及其标记，让用户知道每个账号当前是哪一版。"""
    for index, account_id in enumerate(accounts, start=1):
        root = userdata / account_id
        marker = markers.best_with_legacy(root / "730", root)
        ui.detail(f"{index}. {account_id}", marker.label if marker else "（没有标记）")


def _pick_account(userdata: Path, accounts: list[str]) -> str | None:
    """让用户选一个账号；返回账号 ID，跳过或无效时返回 None。"""
    _print_accounts(userdata, accounts)
    raw = ui.ask("输入编号或账号 ID，再打开它的 730（回车跳过）", "").strip()
    if not raw:
        return None
    if raw.isdigit() and 1 <= int(raw) <= len(accounts):
        return accounts[int(raw) - 1]
    if raw in accounts:
        return raw
    ui.warn(f"没有这个账号：{raw}")
    return None


def open_userdata(app, account_id: str | None = None, *, ask: bool = False) -> int:
    """打开 userdata；指定账号时打开该账号的 730，ask=True 时让用户选账号。"""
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
        if not open_folder(target):
            ui.error(f"没能打开文件夹：{target}")
            return 1
        ui.ok(f"已打开：{target}")
        return 0

    if not open_folder(userdata):
        ui.error(f"没能打开文件夹：{userdata}")
        return 1
    ui.ok(f"已打开 Steam userdata：{userdata}")
    ui.info("账号的设置和标记 txt 在各账号的 730 里（形如 <账号ID>/730/[日期]...txt）。")

    if not ask or ui.input_exhausted():
        return 0
    accounts = paths.userdata_accounts_with_730(userdata)
    if not accounts:
        ui.warn("userdata 下还没有含 730 的账号目录。")
        return 0
    ui.blank()
    chosen = _pick_account(userdata, accounts)
    if chosen is None:
        return 0
    target = account_folder(userdata, chosen)
    if target is None:
        return 0
    if open_folder(target):
        ui.ok(f"已打开：{target}")
    else:
        ui.error(f"没能打开文件夹：{target}")
    return 0
