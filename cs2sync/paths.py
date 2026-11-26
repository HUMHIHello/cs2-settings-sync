"""路径相关：定位 Steam userdata、识别账号目录、检测 CS2 是否在运行。

只用标准库。Windows 下通过注册表和固定磁盘枚举找 Steam，找不到再由调用方询问用户。
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

_USERDATA_HINTS = (
    ("Steam", "userdata"),
    ("SteamLibrary", "userdata"),
    ("Program Files (x86)", "Steam", "userdata"),
    ("Program Files", "Steam", "userdata"),
    ("Games", "Steam", "userdata"),
    ("SteamGames", "userdata"),
)


def project_root() -> Path:
    """工具所在目录（配置文件、三个设置目录都相对它）。"""
    if getattr(sys, "frozen", False):  # PyInstaller 打包
        return Path(sys.executable).resolve().parent
    argv0 = Path(sys.argv[0]).resolve()
    if argv0.exists():
        return argv0.parent if argv0.is_file() else argv0
    return Path(__file__).resolve().parents[1]


# --------------------------------------------------------------------------
# Steam 安装位置
# --------------------------------------------------------------------------
def _registry_steam_paths() -> list[Path]:
    """从注册表读取 Steam 安装目录。"""
    found: list[Path] = []
    if os.name != "nt":
        return found
    try:
        import winreg
    except ImportError:
        return found

    queries = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]
    for hive, key_path, value_name in queries:
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _ = winreg.QueryValueEx(key, value_name)
        except OSError:
            continue
        if isinstance(value, str) and value.strip():
            path = Path(value.strip().strip('"'))
            if path not in found:
                found.append(path)
    return found


def _drive_type(root: Path) -> int:
    """磁盘类型；0 表示未知。"""
    if os.name != "nt":
        return 3
    try:
        drive = str(root.drive) + "\\"
        return int(ctypes.windll.kernel32.GetDriveTypeW(drive))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        return 0


def fixed_drives() -> list[Path]:
    """本机固定磁盘根目录（跳过光驱、网络盘、U 盘）。"""
    if os.name != "nt":
        return [Path("/")]
    roots: list[Path] = []
    for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        root = Path(f"{letter}:\\")
        if not root.exists():
            continue
        if _drive_type(root) != 3:  # DRIVE_FIXED
            continue
        roots.append(root)
    return roots


def candidate_userdata_paths() -> list[Path]:
    """按可信度排列的 userdata 候选路径（只返回真实存在的）。"""
    candidates: list[Path] = []
    for steam in _registry_steam_paths():
        candidates.append(steam / "userdata")
    for drive in fixed_drives():
        for parts in _USERDATA_HINTS:
            candidates.append(drive.joinpath(*parts))

    existing: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        try:
            resolved = path.resolve()
        except OSError:
            continue
        key = str(resolved).lower()
        if key in seen:
            continue
        seen.add(key)
        if resolved.is_dir():
            existing.append(resolved)
    return existing


def account_dirs(userdata: Path) -> list[Path]:
    """userdata 下的账号目录（按数字顺序）。"""
    try:
        entries = [p for p in userdata.iterdir() if p.is_dir()]
    except OSError:
        return []
    return sorted(entries, key=lambda p: (0, int(p.name)) if p.name.isdigit() else (1, p.name.lower()))


def userdata_accounts_with_730(userdata: Path) -> list[str]:
    """该 userdata 下真正含有 730 目录的账号 ID 列表。"""
    return [p.name for p in account_dirs(userdata) if (p / "730").is_dir()]


def validate_userdata(path: Path) -> tuple[bool, str]:
    """检查路径是否像一个可用的 Steam userdata 目录。"""
    if not path.exists():
        return False, "目录不存在"
    if not path.is_dir():
        return False, "不是文件夹"
    accounts = account_dirs(path)
    if not accounts:
        return False, "没有账号目录（userdata 下应有数字命名的账号文件夹）"
    if not userdata_accounts_with_730(path):
        return False, f"找到 {len(accounts)} 个账号文件夹，但没有任何一个含 730"
    return True, f"{len(accounts)} 个账号，其中 {len(userdata_accounts_with_730(path))} 个含 730"


# --------------------------------------------------------------------------
# 进程检测
# --------------------------------------------------------------------------
def list_process_names() -> set[str]:
    """当前运行进程名（小写）。用 Toolhelp 快照，避免依赖 tasklist 管道。"""
    if os.name != "nt":
        return set()
    names: set[str] = set()
    TH32CS_SNAPPROCESS = 0x00000002

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", ctypes.c_ulong),
            ("cntUsage", ctypes.c_ulong),
            ("th32ProcessID", ctypes.c_ulong),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", ctypes.c_ulong),
            ("cntThreads", ctypes.c_ulong),
            ("th32ParentProcessID", ctypes.c_ulong),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", ctypes.c_ulong),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
        snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == ctypes.c_void_p(-1).value:
            return names
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            names.add(entry.szExeFile.lower())
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        kernel32.CloseHandle(ctypes.c_void_p(snapshot))
    except Exception:  # noqa: BLE001 - 检测失败不应影响主流程
        return names
    return names


CS2_PROCESS_NAMES = ("cs2.exe", "cs2_64.exe")


def is_cs2_running() -> bool:
    """CS2 是否正在运行。"""
    return any(name in list_process_names() for name in CS2_PROCESS_NAMES)
