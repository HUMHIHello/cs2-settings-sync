"""通用小工具：时间、显示宽度、文件名清洗、大小格式化。"""

from __future__ import annotations

import os
import re
import stat
import unicodedata
from datetime import datetime
from pathlib import Path

# 文件名里不允许出现的字符（Windows）
_ILLEGAL_FILE_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t]')
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now() -> datetime:
    """当前本地时间。"""
    return datetime.now()


def today_str() -> str:
    """当前日期，格式 YYYY-MM-DD。"""
    return now().strftime("%Y-%m-%d")


def now_str() -> str:
    """当前时间，格式 YYYY-MM-DD HH:MM:SS。"""
    return now().strftime("%Y-%m-%d %H:%M:%S")


def iso_now() -> str:
    """带时区的 ISO 时间，用于写进 JSON。"""
    return now().astimezone().isoformat(timespec="seconds")


def parse_date(text: str | None) -> str | None:
    """校验并返回 YYYY-MM-DD 形式的日期字符串；不合法返回 None。"""
    if not text:
        return None
    text = text.strip()
    if not _DATE_RE.match(text):
        return None
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        return None
    return text


def date_label(date: str | None, empty: str = "（无）") -> str:
    """展示用的日期：加上方括号，例如 ``[2026-11-27]``。"""
    return f"[{date}]" if date else empty


def note_label(note: str | None, empty: str = "（无）") -> str:
    """展示用的说明：加上括号，例如 ``(灵敏度为1.52 0.62)``。"""
    return f"({note})" if note else empty


def display_width(text: str) -> int:
    """终端显示宽度：中日韩全角字符记 2 列。"""
    width = 0
    for ch in text:
        if unicodedata.combining(ch):
            continue
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def pad(text: str, width: int, align: str = "left") -> str:
    """按显示宽度补齐空格（文本超宽时原样返回，不截断）。"""
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


def format_size(num: int | float) -> str:
    """把字节数格式化成人类可读形式。"""
    value = float(num)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def sanitize_filename(name: str, fallback: str = "未命名") -> str:
    """去掉文件名里不允许的字符，并限制长度。"""
    cleaned = _ILLEGAL_FILE_CHARS.sub("_", name).strip().strip(".")
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        cleaned = fallback
    return cleaned[:120]


def resolve_relative(base: Path, value: str | Path) -> Path:
    """相对路径按 base 解析，绝对路径原样返回。"""
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    return (base / path).resolve()


def make_writable(path: Path) -> None:
    """去掉只读属性；文件不存在或没有权限时安静跳过。"""
    try:
        if path.exists():
            mode = path.stat().st_mode
            if not mode & stat.S_IWRITE:
                os.chmod(path, mode | stat.S_IWRITE)
    except OSError:
        pass


def prettify_path(path: Path) -> str:
    """显示用路径（尽量用反斜杠，保持 Windows 习惯）。"""
    return str(path).replace("/", "\\")


