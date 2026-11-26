"""manifest.json：记录「最新设置/730」到底是哪一份内容。

只要文件内容变了，指纹就会变，下次同步会明确询问是否更新基准，
而不是像旧脚本那样靠文件名日期猜。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import util
from .fingerprint import Fingerprint

VERSION = 1
ALGORITHM = "sha256"


@dataclass
class Manifest:
    """基准设置的来源与指纹。"""

    fingerprint: str
    date: str = ""
    note: str = ""
    source_type: str = "manual"  # manual / account / force / legacy
    account_id: str = ""
    file_count: int = 0
    extracted_at: str = ""
    algorithm: str = ALGORITHM
    version: int = VERSION
    files: dict[str, str] = field(default_factory=dict)

    @property
    def short(self) -> str:
        return self.fingerprint[:12]

    def to_dict(self) -> dict[str, object]:
        return {
            "version": self.version,
            "algorithm": self.algorithm,
            "fingerprint": self.fingerprint,
            "file_count": self.file_count,
            "source": {
                "type": self.source_type,
                "account_id": self.account_id,
            },
            "date": self.date,
            "note": self.note,
            "extracted_at": self.extracted_at,
            "files": self.files,
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "Manifest | None":
        fingerprint = str(data.get("fingerprint") or "").strip().lower()
        if len(fingerprint) != 64 or any(ch not in "0123456789abcdef" for ch in fingerprint):
            return None
        source = data.get("source") if isinstance(data.get("source"), dict) else {}
        files = data.get("files") if isinstance(data.get("files"), dict) else {}
        return cls(
            fingerprint=fingerprint,
            date=str(data.get("date") or ""),
            note=str(data.get("note") or ""),
            source_type=str(source.get("type") or "manual"),  # type: ignore[union-attr]
            account_id=str(source.get("account_id") or ""),  # type: ignore[union-attr]
            file_count=int(data.get("file_count") or 0),
            extracted_at=str(data.get("extracted_at") or ""),
            algorithm=str(data.get("algorithm") or ALGORITHM),
            version=int(data.get("version") or VERSION),
            files={str(k): str(v) for k, v in files.items()},  # type: ignore[union-attr]
        )

    @classmethod
    def from_fingerprint(
        cls,
        fingerprint: Fingerprint,
        *,
        date: str,
        note: str,
        source_type: str = "manual",
        account_id: str = "",
    ) -> "Manifest":
        return cls(
            fingerprint=fingerprint.digest,
            date=date,
            note=note,
            source_type=source_type,
            account_id=account_id,
            file_count=fingerprint.file_count,
            extracted_at=util.iso_now(),
            algorithm=ALGORITHM,
            version=VERSION,
            files=dict(fingerprint.files),
        )


def load(path: Path) -> Manifest | None:
    """读取 manifest；不存在或损坏时返回 None（调用方负责提示）。"""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return Manifest.from_dict(data)


def save(path: Path, manifest: Manifest) -> None:
    """原子写入，避免断电/中断留下半个 JSON。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(
        json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    util.make_writable(path)
    os.replace(temp, path)

