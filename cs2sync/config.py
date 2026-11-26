"""配置读写。

配置保存在工具目录下的 config.json，全部使用相对路径（也允许写绝对路径）。
第一次运行时会尝试从旧版 bat 的 config.txt 迁移，减少升级成本。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from . import util
from .fingerprint import DEFAULT_VOLATILE_KEYS

CONFIG_NAME = "config.json"
MANIFEST_NAME = "manifest.json"
LEGACY_CONFIG_NAME = "config.txt"

#: 指纹只统计这些「设置文件」，账号目录里的缓存、登录态、信任列表、工坊存档不参与比较。
DEFAULT_INCLUDE = [
    "local/cfg/cs2_video.txt",
    "local/cfg/cs2_user_convars_0_slot*.vcfg",
    "local/cfg/cs2_user_keys_0_slot*.vcfg",
    "local/cfg/gamestate_integration_*.cfg",
    "remote/cs2_user_convars.vcfg",
    "remote/cs2_user_keys.vcfg",
    "remote/cfg/cs2_loadout_favorites.txt",
    "remote/cfg/cs2_shuffle_slots.txt",
    "remote/cfg/csgo_saved_item_shuffles.txt",
]

#: 即使被上面命中也要排除的易变文件。
DEFAULT_EXCLUDE = [
    "**/*.log",
    "**/*.tmp",
    "**/*.dmp",
    "**/*_lastclouded",
    "**/cache/**",
]

CONFIG_VERSION = 3

#: v2 及以前使用的标记文件名模板（日期没有方括号），升级时替换成新默认值
LEGACY_MARKER_TEMPLATE = "{date}最后一次变更730({note}).txt"

DEFAULTS: dict[str, Any] = {
    "version": CONFIG_VERSION,
    "steam_userdata": "",
    "dirs": {
        "latest": "设置数据/最新设置",
        "archive": "设置数据/旧版设置",
        "force": "设置数据/强制替换",
    },
    "sync": {
        "always_overwrite": True,
        "archive_before_overwrite": True,
        "delete_stale_markers": True,
        "check_cs2_running": True,
    },
    "fingerprint": {
        "include": list(DEFAULT_INCLUDE),
        "exclude": list(DEFAULT_EXCLUDE),
        "volatile_keys": list(DEFAULT_VOLATILE_KEYS),
    },
    "marker": {
        "filename_template": "[{date}]最后一次变更730({note}).txt",
        "note": "灵敏度应为1.52 0.62",
    },
    "manifest": MANIFEST_NAME,
    "log": {
        "enabled": True,
        "file": "logs/run.log",
    },
}


def _migrate(data: dict[str, Any]) -> dict[str, Any]:
    """升级旧配置。

    - v1 → v2：指纹只比设置项（旧规则会把易变文件也算进去）；
    - v2 → v3：标记文件名改用 ``[日期]`` 前缀。
    """
    version = int(data.get("version") or 1)
    if version >= CONFIG_VERSION:
        return data
    if version < 2:
        fingerprint_cfg = data.setdefault("fingerprint", {})
        fingerprint_cfg["include"] = list(DEFAULT_INCLUDE)
        fingerprint_cfg["exclude"] = list(DEFAULT_EXCLUDE)
        fingerprint_cfg["volatile_keys"] = list(DEFAULT_VOLATILE_KEYS)
    if version < 3:
        marker_cfg = data.setdefault("marker", {})
        template = str(marker_cfg.get("filename_template") or "")
        if not template or template == LEGACY_MARKER_TEMPLATE:
            marker_cfg["filename_template"] = DEFAULTS["marker"]["filename_template"]
    data["version"] = CONFIG_VERSION
    return data


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """把 override 合并进 base 的副本；只处理 dict 层级。"""
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


class Config:
    """配置对象：保留原始字典，便于写入未知字段。"""

    def __init__(self, root: Path, data: dict[str, Any]) -> None:
        self.root = root
        self.data = _deep_merge(DEFAULTS, data or {})
        self.loaded_from_legacy = False

    # ------------------------------------------------------------------
    # 读写
    # ------------------------------------------------------------------
    @property
    def path(self) -> Path:
        return self.root / CONFIG_NAME

    @classmethod
    def load(cls, root: Path) -> "Config":
        path = root / CONFIG_NAME
        data: dict[str, Any] = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, json.JSONDecodeError):
                data = {}
        config = cls(root, _migrate(data) if data else {})
        if not data:
            legacy = cls._read_legacy(root)
            if legacy:
                config = cls(root, _migrate(legacy))
                config.loaded_from_legacy = True
        return config

    def save(self) -> None:
        util.make_writable(self.path)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    @staticmethod
    def _read_legacy(root: Path) -> dict[str, Any]:
        """读旧版 一键替换.bat 的 config.txt。"""
        legacy = root / LEGACY_CONFIG_NAME
        if not legacy.exists():
            return {}
        try:
            text = legacy.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            try:
                text = legacy.read_text(encoding="gbk")
            except (OSError, UnicodeDecodeError):
                return {}
        except OSError:
            return {}

        values: dict[str, str] = {}
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            values[key.strip().upper()] = value.strip()

        if not values:
            return {}
        data: dict[str, Any] = {"steam_userdata": values.get("STEAM_USERDATA", "")}
        dirs = data.setdefault("dirs", {})
        for key, field in (("LATEST_SETTINGS", "latest"), ("OLD_SETTINGS", "archive"), ("FORCE_SETTINGS", "force")):
            if values.get(key):
                dirs[field] = _to_config_path(root, Path(values[key]))
        # 旧脚本曾用「强制替换设置」作为目录名
        legacy_force = root / "强制替换设置"
        if legacy_force.is_dir() and not values.get("FORCE_SETTINGS"):
            dirs["force"] = legacy_force.name
        return data

    # ------------------------------------------------------------------
    # 便捷访问
    # ------------------------------------------------------------------
    @property
    def steam_userdata_raw(self) -> str:
        return str(self.data.get("steam_userdata") or "")

    @steam_userdata_raw.setter
    def steam_userdata_raw(self, value: str) -> None:
        self.data["steam_userdata"] = value

    @property
    def userdata(self) -> Path | None:
        raw = self.steam_userdata_raw.strip()
        if not raw:
            return None
        return util.resolve_relative(self.root, raw)

    @property
    def latest_dir(self) -> Path:
        return util.resolve_relative(self.root, self.data["dirs"]["latest"])

    @property
    def archive_dir(self) -> Path:
        return util.resolve_relative(self.root, self.data["dirs"]["archive"])

    @property
    def force_dir(self) -> Path:
        return util.resolve_relative(self.root, self.data["dirs"]["force"])

    @property
    def manifest_path(self) -> Path:
        return util.resolve_relative(self.root, self.data.get("manifest") or MANIFEST_NAME)

    @property
    def always_overwrite(self) -> bool:
        return bool(self.data["sync"].get("always_overwrite", True))

    @property
    def archive_before_overwrite(self) -> bool:
        return bool(self.data["sync"].get("archive_before_overwrite", True))

    @property
    def delete_stale_markers(self) -> bool:
        return bool(self.data["sync"].get("delete_stale_markers", True))

    @property
    def check_cs2_running(self) -> bool:
        return bool(self.data["sync"].get("check_cs2_running", True))

    @property
    def include_patterns(self) -> list[str]:
        return [str(p) for p in self.data["fingerprint"].get("include", DEFAULT_INCLUDE)]

    @property
    def exclude_patterns(self) -> list[str]:
        return [str(p) for p in self.data["fingerprint"].get("exclude", DEFAULT_EXCLUDE)]

    @property
    def volatile_keys(self) -> list[str]:
        return [str(p) for p in self.data["fingerprint"].get("volatile_keys", DEFAULT_VOLATILE_KEYS)]

    @property
    def marker_template(self) -> str:
        return str(self.data["marker"].get("filename_template") or DEFAULTS["marker"]["filename_template"])

    @property
    def marker_note(self) -> str:
        return str(self.data["marker"].get("note") or "")

    @marker_note.setter
    def marker_note(self, value: str) -> None:
        self.data["marker"]["note"] = value

    @property
    def log_path(self) -> Path | None:
        log_cfg = self.data.get("log") or {}
        if not log_cfg.get("enabled"):
            return None
        return util.resolve_relative(self.root, log_cfg.get("file") or "logs/run.log")

    def set_dir(self, field: str, value: str) -> None:
        self.data["dirs"][field] = value

    # ------------------------------------------------------------------
    # 目录
    # ------------------------------------------------------------------
    def ensure_dirs(self) -> None:
        """三个设置目录不存在时自动创建。"""
        for path in (self.latest_dir, self.archive_dir, self.force_dir):
            path.mkdir(parents=True, exist_ok=True)


def _to_config_path(root: Path, path: Path) -> str:
    """项目内的路径写成相对路径，项目外保留绝对路径。"""
    try:
        relative = path.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return str(path)
    return relative.as_posix() or "."


def write_example_files(root: Path) -> None:
    """在与工具同级的目录生成示例配置（供仓库使用，不覆盖已有文件）。"""
    examples = {
        "config.example.json": DEFAULTS,
        "manifest.example.json": {
            "version": 1,
            "algorithm": "sha256",
            "fingerprint": "0" * 64,
            "file_count": 9,
            "source": {"type": "manual", "account_id": "", "note": "手动放入 最新设置/730"},
            "date": "2026-10-07",
            "note": "灵敏度应为1.52 0.62",
            "extracted_at": "2026-11-26T21:37:00+08:00",
        },
    }
    for name, data in examples.items():
        target = root / name
        if target.exists():
            continue
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")





