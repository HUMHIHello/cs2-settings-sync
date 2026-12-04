"""归档：把被覆盖前的旧设置存进 旧版设置/，并负责「强制替换」的准备与清空。

归档目录的结构：
    旧版设置/<日期>_<账号ID>/730/...        ← 730 里带着当时的标记 txt
    旧版设置/<日期>_<账号ID>/.archive.json  ← 指纹、来源账号、归档时间
另兼容旧版把标记 txt 放在归档目录根下的结构。
"""

from __future__ import annotations

import json
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

from . import fingerprint as fp_mod
from . import fsutil, markers, util

META_NAME = ".archive.json"
_LEADING_DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")


@dataclass
class ArchiveEntry:
    """一个归档目录。"""

    name: str
    path: Path
    date: str = ""
    note: str = ""
    fingerprint: str = ""
    source_account: str = ""
    created_at: str = ""
    file_count: int = 0
    origin: str = "sync"  # sync / force / legacy
    folder730: Path = field(default_factory=Path)

    @property
    def short(self) -> str:
        return self.fingerprint[:12] if self.fingerprint else "-"

    @property
    def label(self) -> str:
        text = util.date_label(self.date, "无日期")
        if self.source_account:
            text += f" · {self.source_account}"
        return text


def _read_meta(path: Path) -> dict[str, object]:
    meta_path = path / META_NAME
    if not meta_path.exists():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def list_entries(
    archive_dir: Path,
    include: list[str],
    exclude: list[str],
    *,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> list[ArchiveEntry]:
    """列出所有归档，按日期从新到旧。"""
    entries: list[ArchiveEntry] = []
    if not archive_dir.is_dir():
        return entries
    for child in archive_dir.iterdir():
        if not child.is_dir() or child.name.startswith("."):
            continue
        folder730 = child / "730"
        if not folder730.is_dir():
            continue
        meta = _read_meta(child)
        current = fp_mod.compute(
            folder730, include, exclude, schema=schema, volatile_keys=volatile_keys
        )
        date = str(meta.get("date") or "")
        if util.parse_date(date) is None:
            match = _LEADING_DATE_RE.match(child.name)
            date = match.group(1) if match else ""
        marker = markers.best_with_legacy(folder730, child)
        if util.parse_date(date) is None:
            date = (marker.date if marker else "") or ""
        note = str(meta.get("note") or "")
        if not note:
            note = marker.note if marker else ""
        entries.append(
            ArchiveEntry(
                name=child.name,
                path=child,
                date=date,
                note=note,
                fingerprint=str(meta.get("fingerprint") or current.digest),
                source_account=str(meta.get("source_account") or ""),
                created_at=str(meta.get("created_at") or ""),
                file_count=int(meta.get("file_count") or current.file_count),
                origin=str(meta.get("origin") or "legacy"),
                folder730=folder730,
            )
        )
    entries.sort(key=lambda e: (e.date or "0000-00-00", e.name), reverse=True)
    return entries


def find_same_content(
    archive_dir: Path,
    digest: str,
    include: list[str],
    exclude: list[str],
    *,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> ArchiveEntry | None:
    """归档里已经有同一份内容时直接返回它，避免重复归档。"""
    for entry in list_entries(
        archive_dir, include, exclude, schema=schema, volatile_keys=volatile_keys
    ):
        if entry.fingerprint == digest:
            return entry
    return None


def create(
    archive_dir: Path,
    src730: Path,
    *,
    date: str,
    note: str,
    digest: str,
    source_account: str = "",
    origin: str = "sync",
    marker_template: str,
    include: list[str],
    exclude: list[str],
    synced_at: str = "",
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> tuple[ArchiveEntry, bool]:
    """把 src730 归档到 旧版设置/。

    返回 (归档条目, 是否新建)。同一份内容已存在时直接复用，不重复占空间。
    """
    if not src730.is_dir():
        raise FileNotFoundError(f"要归档的目录不存在：{src730}")
    existing = find_same_content(
        archive_dir, digest, include, exclude, schema=schema, volatile_keys=volatile_keys
    )
    if existing is not None:
        return existing, False

    date = util.parse_date(date) or util.today_str()
    archive_dir.mkdir(parents=True, exist_ok=True)
    # 优先用纯日期做目录名（沿用旧脚本的习惯），重名时再加账号 ID
    base_name = date
    if (archive_dir / base_name).exists() and source_account:
        base_name = f"{date}_{util.sanitize_filename(source_account, '账号')}"
    target = fsutil.unique_path(archive_dir, base_name)
    token = f"{os.getpid()}-{secrets.token_hex(3)}"
    temp = archive_dir / f".tmp-{target.name}-{token}"

    fsutil.safe_rmtree(temp)
    try:
        fsutil.copy_tree(src730, temp / "730")
        copied = fp_mod.compute(
            temp / "730", include, exclude, schema=schema, volatile_keys=volatile_keys
        )
        if copied.digest != digest:
            raise OSError("归档复制后指纹不一致（可能有文件被占用或复制不完整），已放弃本次归档")
        created_at = synced_at or util.now_str()
        markers.write(
            temp / "730",
            date=date,
            note=note,
            fingerprint=digest,
            template=marker_template,
            synced_at=created_at,
            source=source_account,
            delete_stale=False,
        )
        meta = {
            "version": 1,
            "date": date,
            "note": note,
            "fingerprint": digest,
            "source_account": source_account,
            "created_at": created_at,
            "file_count": copied.file_count,
            "origin": origin,
        }
        (temp / META_NAME).write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temp.rename(target)
    except Exception:
        fsutil.safe_rmtree(temp)
        raise

    entry = ArchiveEntry(
        name=target.name,
        path=target,
        date=date,
        note=note,
        fingerprint=digest,
        source_account=source_account,
        created_at=synced_at or util.now_str(),
        file_count=copied.file_count,
        origin=origin,
        folder730=target / "730",
    )
    return entry, True


def delete_entry(entry: ArchiveEntry) -> bool:
    """删除一个归档目录。调用方必须做二次确认。"""
    return fsutil.safe_rmtree(entry.path)


def force_is_ready(force_dir: Path) -> bool:
    """强制替换目录里是否有可用的 730（只有标记 txt 不算）。"""
    folder = force_dir / "730"
    if not folder.is_dir():
        return False
    for child in folder.rglob("*"):
        if child.is_file() and not markers.is_marker_name(child.name):
            return True
    return False


def clear_force(force_dir: Path) -> list[str]:
    """清空强制替换目录里的 730 和 txt，返回被删除的项目说明。"""
    removed: list[str] = []
    folder = force_dir / "730"
    if folder.exists():
        if not fsutil.safe_rmtree(folder):
            raise OSError(f"无法删除 {folder}，请检查文件是否被占用")
        removed.append("730")
    if force_dir.is_dir():
        for entry in force_dir.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".txt":
                try:
                    entry.unlink()
                    removed.append(entry.name)
                except OSError:
                    raise OSError(f"无法删除 {entry}，请检查文件是否被占用") from None
    return removed


def prepare_force(
    force_dir: Path,
    entry: ArchiveEntry,
    *,
    include: list[str],
    exclude: list[str],
    marker_template: str,
    skip: list[str] | None = None,
    drop: list[str] | None = None,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> None:
    """把某个归档复制成「强制替换」，供下一次回退使用。"""
    if not entry.folder730.is_dir():
        raise FileNotFoundError(f"归档里没有 730：{entry.folder730}")
    force_dir.mkdir(parents=True, exist_ok=True)
    folder = force_dir / "730"
    fsutil.replace_tree(
        entry.folder730,
        folder,
        include=include,
        exclude=exclude,
        skip=skip,
        drop=drop,
        expected_digest=entry.fingerprint,
        schema=schema,
        volatile_keys=volatile_keys,
    )
    markers.write(
        folder,
        date=entry.date or util.today_str(),
        note=entry.note,
        fingerprint=entry.fingerprint,
        template=marker_template,
        source=entry.source_account,
        delete_stale=True,
    )
    # 旧版把标记放在「强制替换」根目录下，这里顺手清掉
    markers.purge(force_dir)

