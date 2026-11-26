"""标记文件（人类可读的旁注）。

格式：``[2026-10-07]最后一次变更730(灵敏度应为1.52 0.62).txt``。
文件名里的 ``[日期]`` 与 ``(说明)`` 和文件内容里的「日期」「说明」两行，用户都可以
随手改；同步/维护时会读取它们并同步到所有账号，不需要专门用脚本修改。
脚本设置里的「默认说明」只是提取/维护时输入框的默认值。

标记文件放在各自 730 文件夹的顶层：730 被复制到哪里，标记就跟到哪里。
旧版放在账号目录（``userdata/<ID>/``）里的标记仍然会被读取，并在下次写入时搬到 730 内。
日期只用于命名和展示，不参与任何“新旧”判断。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import util

#: 以日期（可带方括号）开头的 txt 才认作标记文件
_MARKER_NAME_RE = re.compile(
    r"^\[?(?P<date>\d{4}-\d{2}-\d{2})\]?(?P<rest>.*)\.txt$", re.IGNORECASE
)
#: 括号（中英文）里的说明
_NOTE_RE = re.compile(r"[（(]([^）)]*)[）)]")
_DATE_IN_NAME_RE = re.compile(r"^\[?(\d{4}-\d{2}-\d{2})\]?")

#: 判断「文件内容是否被改过」时允许的时间误差（写入时间与 mtime 的秒级差）
_SYNC_TOLERANCE = 5.0

CONTENT_HEADER = (
    "# CS2 730 设置标记（文件名和下面的内容都由同步过程维护，一般不用手动改）\n"
    "# 但下面的「日期」和「说明」可以随手改：保存后，下次同步/维护会照这里的值\n"
    "# 同步到所有账号，不需要专门用脚本改；文件名里的 [日期](说明) 也会自动跟着更新。\n"
    "# 脚本设置里的「默认说明」只在提取或维护时作为输入框的默认值（菜单 7 设置里修改）。\n"
    "# 直接重命名文件、改文件名里的日期或括号说明，同样会生效。"
)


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
        date = util.date_label(self.date, "未知日期")
        if self.note:
            return f"{date} {util.note_label(self.note)}"
        return date


def _name_parts(name: str) -> tuple[str, str | None]:
    """从文件名取 (日期, 说明)；说明为 None 表示文件名里没有括号。"""
    date_match = _DATE_IN_NAME_RE.match(name)
    date = date_match.group(1) if date_match else ""
    note_match = _NOTE_RE.search(name)
    return date, (note_match.group(1).strip() if note_match else None)


def _resolve_meta(fields: dict[str, str], name: str, mtime: float) -> tuple[str, str]:
    """决定用文件名还是内容里的日期/说明。

    改了内容（mtime 晚于「最后同步」）就以内容为准；只是重命名了文件
    （mtime 没变）就以文件名为准。这样两种改法都会生效。
    """
    name_date, name_note = _name_parts(name)
    content_date = util.parse_date(fields.get("日期")) or ""
    has_note = "说明" in fields
    content_note = fields.get("说明", "").strip() if has_note else ""
    synced_at = fields.get("最后同步", "").strip()

    written: float | None = None
    if synced_at:
        try:
            written = datetime.strptime(synced_at, "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            written = None

    content_edited = written is not None and mtime > written + _SYNC_TOLERANCE
    if written is None or content_edited:
        # 内容被改过（或没有同步时间可参考）：内容行优先
        date = content_date or name_date
        note = content_note if has_note else (name_note or "")
    else:
        # 内容自上次写入后没动过，说明用户可能只是重命名了文件
        date = name_date or content_date
        note = name_note if name_note is not None else content_note
    return date, note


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
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    date, note = _resolve_meta(fields, name, mtime)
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


def best_with_legacy(folder: Path, legacy: Path | None = None) -> Marker | None:
    """优先取 730 里的标记；没有时回退到旧位置（账号目录 / 归档目录根）。"""
    marker = best(folder)
    if marker is None and legacy is not None and legacy != folder:
        marker = best(legacy)
    return marker


def purge(folder: Path, *, keep: Path | None = None) -> list[Path]:
    """删除目录顶层的标记文件（只删符合标记命名的 txt），返回删除的路径。

    用于把旧位置（账号目录、最新设置根目录）的标记搬到 730 内之后做清理；
    用户自己的其它 txt 不会被碰。
    """
    removed: list[Path] = []
    if not folder.is_dir():
        return removed
    try:
        entries = list(folder.iterdir())
    except OSError:
        return removed
    for entry in entries:
        if entry == keep or not entry.is_file():
            continue
        if entry.suffix.lower() != ".txt" or not is_marker_name(entry.name):
            continue
        try:
            entry.unlink()
            removed.append(entry)
        except OSError:
            continue
    return removed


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
    return util.sanitize_filename(name, fallback=f"[{date}]最后一次变更730.txt")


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

