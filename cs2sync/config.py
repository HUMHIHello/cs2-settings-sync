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

#: 指纹默认不设置「包含规则」：扫描 730 里的全部文件，再用排除清单去掉非设置文件。
#: 这样游戏以后新增设置文件（哪怕改了名字）也会自动参与比较，不会因为白名单没更新而漏掉；
#: 就算排除规则以后失效，也只是多比较了文件，不会导致同步失效。
DEFAULT_INCLUDE: list[str] = []

#: 旧版本（v4 及以前）的默认包含规则，升级时用来判断用户是否改过。
LEGACY_INCLUDE = [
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

#: 指纹不统计的文件（排除清单）：日志、缓存、备份、登录/会话、物品引用、工坊存档、第三方接口。
#: 默认不写包含规则，所以这里的每一项都很重要；漏掉的非设置文件会被算进指纹。
DEFAULT_EXCLUDE = [
    # 日志 / 临时 / 崩溃转储 / 缓存目录
    "**/*.log",
    "**/*.tmp",
    "**/*.dmp",
    "**/cache/**",
    # Steam 云同步副本与备份
    "**/*_lastclouded",
    "**/*.bak",
    # 账号私有：语音名单、会话缓存、本机信任记录、国服标记
    "**/voice_ban.dt",
    "**/socache.dt",
    "**/trustedlaunch.cfg",
    "**/cnlauncher.txt",
    # Steam 云缓存
    "**/remotecache.vdf",
    # 第三方数据接口（5E 等）
    "**/gamestate_integration_*.cfg",
    # 物品引用 / 配装 / 随机槽位（账号私有，每局会变）
    "**/cs2_loadout_favorites.txt",
    "**/cs2_preferred_items.txt",
    "**/cs2_shuffle_slots.txt",
    "**/csgo_saved_item_shuffles.txt",
    # 创意工坊练习图存档
    "**/workshop_saves/**",
    # 宠物等游戏过程数据
    "**/pet/**",
]

#: 旧版本（v4 及以前）的默认排除规则，升级时用来判断用户是否改过。
LEGACY_EXCLUDE = [
    "**/*.log",
    "**/*.tmp",
    "**/*.dmp",
    "**/*_lastclouded",
    "**/cache/**",
]

#: 同步时「保留」的文件：不覆盖、不删除账号里已有的，也不会从账号提取到基准。
DEFAULT_SKIP_FILES = [
    "**/workshop_saves/**",
]

#: 同步时「重置」的文件：从所有账号删除，也不会从账号提取到基准。
DEFAULT_DELETE_FILES = [
    "**/voice_ban.dt",
]

CONFIG_VERSION = 9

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
        "skip_files": list(DEFAULT_SKIP_FILES),
        "delete_files": list(DEFAULT_DELETE_FILES),
        "confirm_sync": True,
        "confirm_extract_sync": True,
        "open_userdata_after_sync": True,
    },
    "fingerprint": {
        "include": list(DEFAULT_INCLUDE),
        "exclude": list(DEFAULT_EXCLUDE),
        "volatile_keys": list(DEFAULT_VOLATILE_KEYS),
    },
    "display": {
        "show_persona": True,
        "show_account_name": True,
        "show_steam_id": False,
    },
    "window": {
        "enabled": True,
        "cols": 120,
        "rows": 30,
        "font_size": 24,
        "font": "SimHei",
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
    - v2 → v3：标记文件名改用 ``[日期]`` 前缀；
    - v3 → v4：新增「同步时跳过的文件」清单（默认跳过 voice_ban.dt）；
    - v4 → v5：指纹改成“只写排除清单”，同步清单拆成
      「保留」（workshop_saves）和「重置」（voice_ban.dt）；
    - v5 → v6：新增账号信息显示开关（游戏名称/账号名称默认开，Steam64ID 默认关）；
    - v6 → v7：新增几个同步确认项的默认答案（同步前确认、提取后立即同步、同步后打开 userdata）；
    - v7 → v8：新增「启动时调整 CMD 窗口大小」设置（默认 120 x 36）；
    - v8 → v9：窗口默认改为 120 x 30、黑体 24 号（新增 window.font_size / window.font）。
    """
    version = int(data.get("version") or 1)
    if version >= CONFIG_VERSION:
        return data
    if version < 2:
        fingerprint_cfg = data.setdefault("fingerprint", {})
        fingerprint_cfg["include"] = []
        fingerprint_cfg["exclude"] = list(DEFAULT_EXCLUDE)
        fingerprint_cfg["volatile_keys"] = list(DEFAULT_VOLATILE_KEYS)
    if version < 3:
        marker_cfg = data.setdefault("marker", {})
        template = str(marker_cfg.get("filename_template") or "")
        if not template or template == LEGACY_MARKER_TEMPLATE:
            marker_cfg["filename_template"] = DEFAULTS["marker"]["filename_template"]
    if version < 4:
        sync_cfg = data.setdefault("sync", {})
        if "skip_files" not in sync_cfg:
            sync_cfg["skip_files"] = ["**/voice_ban.dt"]
    if version < 5:
        fingerprint_cfg = data.setdefault("fingerprint", {})
        include = fingerprint_cfg.get("include")
        if not include or list(include) == LEGACY_INCLUDE:
            fingerprint_cfg["include"] = []
        exclude = fingerprint_cfg.get("exclude")
        if not exclude or list(exclude) == LEGACY_EXCLUDE:
            fingerprint_cfg["exclude"] = list(DEFAULT_EXCLUDE)
        sync_cfg = data.setdefault("sync", {})
        if list(sync_cfg.get("skip_files") or []) == ["**/voice_ban.dt"]:
            sync_cfg["skip_files"] = list(DEFAULT_SKIP_FILES)
        if "delete_files" not in sync_cfg:
            sync_cfg["delete_files"] = list(DEFAULT_DELETE_FILES)
    if version < 6:
        display_cfg = data.setdefault("display", {})
        for key, value in DEFAULTS["display"].items():
            display_cfg.setdefault(key, value)
    if version < 7:
        sync_cfg = data.setdefault("sync", {})
        for key in ("confirm_sync", "confirm_extract_sync", "open_userdata_after_sync"):
            sync_cfg.setdefault(key, DEFAULTS["sync"][key])
    if version < 8:
        window_cfg = data.setdefault("window", {})
        for key, value in DEFAULTS["window"].items():
            window_cfg.setdefault(key, value)
    if version < 9:
        window_cfg = data.setdefault("window", {})
        if window_cfg.get("rows") in (None, 36):
            window_cfg["rows"] = 30
        window_cfg.setdefault("enabled", True)
        window_cfg.setdefault("cols", 120)
        window_cfg.setdefault("font_size", 24)
        window_cfg.setdefault("font", "SimHei")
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
    def skip_files(self) -> list[str]:
        """同步时保留的文件 glob（不覆盖、不删除账号里已有的这份）。"""
        return [str(p) for p in self.data["sync"].get("skip_files", DEFAULT_SKIP_FILES)]

    @property
    def delete_files(self) -> list[str]:
        """同步时重置的文件 glob（从账号删除；提取时也不带进基准）。"""
        return [str(p) for p in self.data["sync"].get("delete_files", DEFAULT_DELETE_FILES)]

    @property
    def show_persona(self) -> bool:
        """账号列表里是否显示游戏名称（PersonaName）。"""
        return bool(self.data.get("display", {}).get("show_persona", True))

    @property
    def show_account_name(self) -> bool:
        """账号列表里是否显示账号名称（AccountName）。"""
        return bool(self.data.get("display", {}).get("show_account_name", True))

    @property
    def show_steam_id(self) -> bool:
        """账号列表里是否显示 Steam64ID。"""
        return bool(self.data.get("display", {}).get("show_steam_id", False))

    @property
    def confirm_sync(self) -> bool:
        """同步前“确认开始同步？”的默认答案。"""
        return bool(self.data["sync"].get("confirm_sync", True))

    @property
    def confirm_extract_sync(self) -> bool:
        """提取后“是否立即同步？”的默认答案。"""
        return bool(self.data["sync"].get("confirm_extract_sync", True))

    @property
    def open_userdata_after_sync(self) -> bool:
        """同步后“是否打开 userdata？”的默认答案。"""
        return bool(self.data["sync"].get("open_userdata_after_sync", True))

    @property
    def window_enabled(self) -> bool:
        """启动时是否把 CMD 控制台窗口调整为固定大小。"""
        return bool(self.data.get("window", {}).get("enabled", True))

    @property
    def window_cols(self) -> int:
        try:
            return int(self.data.get("window", {}).get("cols", 120))
        except (TypeError, ValueError):
            return 120

    @property
    def window_rows(self) -> int:
        try:
            return int(self.data.get("window", {}).get("rows", 30))
        except (TypeError, ValueError):
            return 30

    @property
    def window_font_size(self) -> int:
        try:
            return int(self.data.get("window", {}).get("font_size", 24))
        except (TypeError, ValueError):
            return 24

    @property
    def window_font(self) -> str:
        return str(self.data.get("window", {}).get("font") or "SimHei")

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





