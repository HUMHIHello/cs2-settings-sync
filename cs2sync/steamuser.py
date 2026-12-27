"""把 userdata 的账号 ID 对应到 Steam64ID / 游戏名称 / 账号名称（本地读取，不需要联网）。

userdata 下的数字文件夹是 Steam 的 AccountID（32 位），Steam64ID 有固定偏移：

    Steam64ID = 76561197960265728 + AccountID

游戏名称（PersonaName）和账号名称（AccountName）来自 Steam 自己的 ``config/loginusers.vdf``（记录了登录过的账号），
是“上次登录时”的快照；改名后要重新登录才会更新。想拿实时游戏名称才需要联网。
"""

from __future__ import annotations

from pathlib import Path

from . import fingerprint, paths, ui

#: Steam 个人账户 Steam64ID 的固定基数
STEAM_ID_BASE = 76561197960265728


def to_steam_id64(account_id: str) -> int | None:
    """userdata 文件夹名（AccountID）→ Steam64ID。"""
    text = str(account_id).strip()
    if not text.isdigit():
        return None
    return STEAM_ID_BASE + int(text)


def from_steam_id64(steam_id: int | str) -> int | None:
    """Steam64ID → AccountID（不是个人账号或格式不对时返回 None）。"""
    try:
        value = int(str(steam_id).strip())
    except (TypeError, ValueError):
        return None
    if value < STEAM_ID_BASE:
        return None
    return value - STEAM_ID_BASE


def steam_roots(userdata: Path | None = None) -> list[Path]:
    """可能包含 ``config/loginusers.vdf`` 的 Steam 安装目录（去重）。"""
    roots: list[Path] = []
    for path in paths._registry_steam_paths():
        roots.append(path)
    if userdata is not None:
        roots.append(userdata.parent)
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        unique.append(root)
    return unique


def load_login_users(userdata: Path | None = None) -> dict[str, dict[str, str]]:
    """读取 loginusers.vdf：Steam64ID → {personaname, accountname, ...}。"""
    result: dict[str, dict[str, str]] = {}
    for root in steam_roots(userdata):
        vdf = root / "config" / "loginusers.vdf"
        if not vdf.is_file():
            continue
        try:
            text = vdf.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = vdf.read_text(encoding="gbk")
            except (OSError, UnicodeDecodeError):
                continue
        except OSError:
            continue
        for key, value in fingerprint.parse_pairs(text, set()).items():
            parts = key.split("/")
            if len(parts) != 3 or parts[0].lower() != "users" or not parts[1].isdigit():
                continue
            result.setdefault(parts[1], {})[parts[2].lower()] = value
    return result


def describe(
    account_id: str,
    *,
    persona: bool = True,
    account_name: bool = True,
    steam_id: bool = False,
    users: dict[str, dict[str, str]] | None = None,
    userdata: Path | None = None,
) -> str:
    """生成展示文本，例如 ``1037580669 hum?（0zhangshuaibi0）``。"""
    sid = to_steam_id64(account_id)
    info: dict[str, str] = {}
    if sid is not None:
        source = users if users is not None else load_login_users(userdata)
        info = source.get(str(sid), {})
    parts = [str(account_id)]
    if persona and info.get("personaname"):
        parts.append(info["personaname"])
    if account_name and info.get("accountname"):
        suffix = f"（{info['accountname']}）"
        if len(parts) > 1:
            parts[-1] += suffix
        else:
            parts[0] += suffix
    if steam_id and sid is not None:
        parts.append(f"[Steam64ID {sid}]")
    return " ".join(parts)


def label(account_id: str, config, *, users: dict[str, dict[str, str]] | None = None, userdata: Path | None = None) -> str:
    """按显示设置把账号 ID 变成展示文本（非数字账号原样返回）。

    例如 ``1037580669 hum?（0zhangshuaibi0）``；识别不到的账号只显示 ID。
    """
    text = str(account_id).strip()
    if not text.isdigit():
        return text
    return describe(
        text,
        persona=bool(getattr(config, "show_persona", True)),
        account_name=bool(getattr(config, "show_account_name", True)),
        steam_id=bool(getattr(config, "show_steam_id", False)),
        users=users,
        userdata=userdata,
    )


def labeler(config, *, users: dict[str, dict[str, str]] | None = None, userdata: Path | None = None):
    """返回一个 ``account_id -> 展示文本`` 的函数，方便在表格里统一调用。"""
    if users is None:
        users = load_login_users(userdata)

    def make(account_id: str) -> str:
        return label(account_id, config, users=users)

    return make


def columns(
    account_id: str,
    config,
    *,
    users: dict[str, dict[str, str]] | None = None,
    userdata: Path | None = None,
) -> tuple[str, str]:
    """返回 (游戏名称, 账号名称) 两列；按显示开关填充，识别不到/非数字返回空串。"""
    text = str(account_id).strip()
    if not text.isdigit():
        return "", ""
    sid = to_steam_id64(text)
    source = users if users is not None else load_login_users(userdata)
    info = source.get(str(sid), {}) if sid is not None else {}
    persona = info.get("personaname", "") if bool(getattr(config, "show_persona", True)) else ""
    account_name = info.get("accountname", "") if bool(getattr(config, "show_account_name", True)) else ""
    return persona, account_name


def print_steam64(
    config,
    account_ids,
    *,
    users: dict[str, dict[str, str]] | None = None,
    userdata: Path | None = None,
) -> None:
    """Steam64ID 开关打开时，在表格下方打印对照表（只列能识别到账号信息的账号）。"""
    if not bool(getattr(config, "show_steam_id", False)):
        return
    if users is None:
        users = load_login_users(userdata)
    show_persona = bool(getattr(config, "show_persona", True))
    show_account_name = bool(getattr(config, "show_account_name", True))
    rows: list[list[str]] = []
    seen: set[str] = set()
    for account_id in account_ids:
        text = str(account_id).strip()
        if not text.isdigit() or int(text) == 0 or text in seen:
            continue
        seen.add(text)
        sid = to_steam_id64(text)
        info = users.get(str(sid), {}) if sid is not None else {}
        if not info:
            continue
        row = [text]
        if show_persona:
            row.append(info.get("personaname", ""))
        if show_account_name:
            row.append(info.get("accountname", ""))
        row.append(str(sid))
        rows.append(row)
    if not rows:
        return
    headers = ["账号ID"]
    if show_persona:
        headers.append("游戏名称")
    if show_account_name:
        headers.append("账号名称")
    headers.append("Steam64ID")
    ui.blank()
    ui.say("  Steam64ID")
    ui.table(headers, rows)

