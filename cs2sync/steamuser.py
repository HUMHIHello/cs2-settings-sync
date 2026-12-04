"""把 userdata 的账号 ID 对应到 SteamID64 / 昵称 / 登录名（本地读取，不需要联网）。

userdata 下的数字文件夹是 Steam 的 AccountID（32 位），SteamID64 有固定偏移：

    SteamID64 = 76561197960265728 + AccountID

昵称和登录名来自 Steam 自己的 ``config/loginusers.vdf``（记录了登录过的账号），
是“上次登录时”的快照；改名后要重新登录才会更新。想拿实时昵称才需要联网。
"""

from __future__ import annotations

from pathlib import Path

from . import fingerprint, paths

#: Steam 个人账户 SteamID64 的固定基数
STEAM_ID_BASE = 76561197960265728


def to_steam_id64(account_id: str) -> int | None:
    """userdata 文件夹名（AccountID）→ SteamID64。"""
    text = str(account_id).strip()
    if not text.isdigit():
        return None
    return STEAM_ID_BASE + int(text)


def from_steam_id64(steam_id: int | str) -> int | None:
    """SteamID64 → AccountID（不是个人账号或格式不对时返回 None）。"""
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
    """读取 loginusers.vdf：SteamID64 → {personaname, accountname, ...}。"""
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
        parts.append(f"[SteamID {sid}]")
    return " ".join(parts)
