"""标记文件（人类可读的旁注）。

格式沿用旧脚本的习惯：``2026-10-07最后一次变更730(灵敏度应为1.52 0.62).txt``。
文件名以日期开头，括号里是用户可自定义的说明文字。脚本会在文件里写清日期、
说明、指纹和最后同步时间；日期只用于命名和展示，不参与任何“新旧”判断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import util

#: 以日期开头的 txt 才认作标记文件
_MARKER_NAME_RE = re.compile(r"^(?P<date>\d{4}-\d{2}-\d{2})(?P<rest>.*)\.txt$", re.IGNORECASE)
#: 括号（中英文）里的说明
_NOTE_RE = re.compile(r"[（(]([^）)]*)[）)]")
_DATE_IN_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

CONTENT_HEADER = "# CS2 730 设置标记（脚本自动维护；「说明」一行可以随手改，会作为下次同步的说明）"


@dataclass
class Marker:
    """一个账号或一个设置目录里的标记文件。"""

    path: Path | None = None
    date: str | None = None
    note: str = ""
    text: str = ""
    mtime: float = 0.0
    fingerprint: str = ""
    synced_at: str = ""
    source: str = ""
    fields: dict[str, str] = field(default_factory=dict)

    @property
    def exists(self) -> bool:
        return self.path is not None

    @property
    def name(self) -> str:
        return self.path.name if self.path else ""

    @property
    def label(self) -> str:
        pieces = [self.date or "未知日期"]
        if self.note:
            pieces.append(self.note)
        return " · ".join(pieces)


def _parse_content(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition(":")
        if not sep:
            continue
        result[key.strip()] = value.strip()
    return result


def parse_file(path: Path) -> Marker:
    """解析单个标记文件。"""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        try:
            raw = path.read_text(encoding="gbk")
        except (OSError, UnicodeDecodeError):
            raw = ""
    except OSError:
        raw = ""
    fields = _parse_content(raw)
    name = path.name
    date = fields.get("日期") or ""
    if util.parse_date(date) is None:
        match = _DATE_IN_NAME_RE.match(name)
        date = match.group(1) if match else ""
    note = fields.get("说明", "")
    if not note:
        note_match = _NOTE_RE.search(name)
        if note_match:
            note = note_match.group(1).strip()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return Marker(
        path=path,
        date=util.parse_date(date) or None,
        note=note,
        text=raw,
        mtime=mtime,
        fingerprint=fields.get("指纹", ""),
        synced_at=fields.get("最后同步", ""),
        source=fields.get("来源", "") or fields.get("来源账号", ""),
        fields=fields,
    )


def is_marker_name(name: str) -> bool:
    """文件名是否像标记文件。"""
    return bool(_MARKER_NAME_RE.match(name))


def find_all(folder: Path) -> list[Marker]:
    """列出目录顶层的标记文件，按日期/修改时间从新到旧。"""
    if not folder.is_dir():
        return []
    markers: list[Marker] = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() != ".txt":
            continue
        marker = parse_file(entry)
        if is_marker_name(entry.name):
            markers.append(marker)
        else:
            # 非标准命名的 txt 只作为兜底候选
            marker.note = marker.note or ""
            markers.append(marker)
    markers.sort(key=lambda m: ((m.date or "0000-00-00"), m.mtime), reverse=True)
    return markers


def best(folder: Path) -> Marker | None:
    """取该目录最可信的标记：优先日期前缀命名的文件。"""
    markers = find_all(folder)
    named = [m for m in markers if m.path and is_marker_name(m.path.name)]
    if named:
        return named[0]
    return markers[0] if markers else None


def derive_date(folder: Path, include: list[str], exclude: list[str]) -> str | None:
    """没有标记文件时，用关键文件的最新修改时间推断日期（仅用于命名）。"""
    from . import fingerprint  # 延迟导入，避免循环

    files, _ = fingerprint.select_key_files(folder, include, exclude)
    if not files:
        return None
    newest = 0.0
    for path in files:
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            continue
    if not newest:
        return None
    return datetime.fromtimestamp(newest).strftime("%Y-%m-%d")


def build_filename(template: str, date: str, note: str) -> str:
    """按模板生成标记文件名。"""
    note = util.sanitize_filename(note, fallback="") if note else ""
    name = template.format(date=date, note=note)
    if not note:
        name = name.replace("()", "").replace("（）", "")
    name = name.strip()
    if not name.lower().endswith(".txt"):
        name += ".txt"
    return util.sanitize_filename(name, fallback=f"{date}最后一次变更730.txt")


def render(
    *,
    date: str,
    note: str,
    fingerprint: str = "",
    synced_at: str = "",
    source: str = "",
) -> str:
    """生成标记文件内容。"""
    lines = [
        CONTENT_HEADER,
        f"日期: {date}",
        f"说明: {note}",
        f"指纹: {fingerprint}",
        f"最后同步: {synced_at or util.now_str()}",
    ]
    if source:
        lines.append(f"来源: {source}")
    return "\n".join(lines) + "\n"


def write(
    folder: Path,
    *,
    date: str,
    note: str,
    fingerprint: str,
    template: str,
    synced_at: str = "",
    source: str = "",
    delete_stale: bool = True,
) -> Path:
    """在目录里写入标记文件，并清掉同一目录下旧的标记文件。"""
    folder.mkdir(parents=True, exist_ok=True)
    filename = build_filename(template, date, note)
    target = folder / filename
    util.make_writable(target)
    content = render(
        date=date,
        note=note,
        fingerprint=fingerprint,
        synced_at=synced_at,
        source=source,
    )
    target.write_text(content, encoding="utf-8")
    if delete_stale:
        for marker in find_all(folder):
            if marker.path is None or marker.path == target:
                continue
            if not is_marker_name(marker.path.name):
                continue
            try:
                marker.path.unlink()
            except OSError:
                pass
    return target

