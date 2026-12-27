"""运行环境：配置、路径、基准指纹、账号扫描。

App 是整个工具的上下文对象，菜单和各个命令都通过它访问配置与目录。
"""

from __future__ import annotations

from pathlib import Path

from . import accounts as accounts_mod
from . import archive, config as config_mod, fingerprint, manifest as manifest_mod, markers, paths, steamuser, ui, util
from .accounts import Account
from .config import Config
from .errors import ToolError, UserAbort
from .fingerprint import Fingerprint
from .manifest import Manifest


class App:
    """配置 + 路径 + 常用操作。"""

    def __init__(self, root: Path, config: Config) -> None:
        self.root = root
        self.config = config
        self._manifest_cache: Manifest | None | object = _UNSET
        self._base_fp_cache: Fingerprint | object = _UNSET

    # ------------------------------------------------------------------
    # 初始化
    # ------------------------------------------------------------------
    @classmethod
    def bootstrap(
        cls,
        root: Path | None = None,
        *,
        color: bool = True,
        pause: bool = True,
        interactive: bool = True,
    ) -> "App":
        root = (root or paths.project_root()).resolve()
        config = Config.load(root)
        ui.setup(color=color, pause=pause, log_path=config.log_path)
        if config.window_enabled:
            ui.resize_console(
                config.window_cols,
                config.window_rows,
                font_size=config.window_font_size,
                font=config.window_font,
            )
        app = cls(root, config)
        app._migrate_legacy()
        app._ensure_userdata(interactive=interactive)
        config.ensure_dirs()
        config.save()
        return app

    def _migrate_legacy(self) -> None:
        """把旧 bat 的 config.txt 改名，避免两份配置让人困惑（数据已迁移到 config.json）。"""
        legacy = self.root / config_mod.LEGACY_CONFIG_NAME
        if not legacy.exists():
            return
        if not self.config.loaded_from_legacy and not (self.root / config_mod.CONFIG_NAME).exists():
            return
        backup = legacy.with_name(legacy.name + ".legacy")
        try:
            self.config.save()  # 先落盘，避免后续步骤失败时迁移结果丢失
            legacy.rename(backup)
            ui.info(f"已把旧配置文件重命名为 {backup.name}（设置已迁移到 config.json）")
        except OSError:
            ui.info(f"设置已迁移到 config.json；旧的 {legacy.name} 暂时没能改名，可以手动删除")

    def _ensure_userdata(self, *, interactive: bool) -> None:
        """确定 Steam userdata 路径：配置 → 自动检测 → 询问。"""
        configured = self.config.userdata
        if configured is not None:
            ok, reason = paths.validate_userdata(configured)
            if ok:
                return
            # 目录本身正常、只是还没有任何 730（CS2 没启动过）：可以继续，后面会提示
            if configured.is_dir() and paths.account_dirs(configured):
                ui.warn(f"Steam userdata 里还没有任何 730：{configured}")
                ui.info("先启动一次 CS2 让它生成设置，再回来同步或提取。")
                return
            ui.warn(f"配置里的 Steam 路径不可用：{configured}（{reason}）")
            if not interactive:
                raise ToolError(
                    "Steam userdata 路径无效。请确认 Steam 至少登录过一次，"
                    "或用「设置」菜单选择正确的 userdata 文件夹。"
                )

        candidates = paths.candidate_userdata_paths()
        valid: list[Path] = []
        for candidate in candidates:
            ok, _ = paths.validate_userdata(candidate)
            if ok:
                valid.append(candidate)

        if not valid:
            if not interactive:
                raise ToolError("没有自动找到 Steam userdata，请先运行一次「设置」指定路径")
            ui.warn("没有自动找到含 CS2 账号的 Steam userdata 目录")
            self._ask_userdata_manually()
            return

        if len(valid) == 1:
            chosen = valid[0]
            ui.info(f"已自动检测到 Steam userdata：{chosen}")
        elif not interactive:
            chosen = valid[0]
        else:
            ui.info("检测到多个 Steam userdata 目录：")
            options = [str(path) for path in valid]
            index = ui.choose("请选择要同步的 Steam userdata", options, default=1)
            chosen = valid[index]

        self.config.steam_userdata_raw = self._store_path(chosen)
        self.config.save()

    def _ask_userdata_manually(self) -> None:
        ui.say("请把 Steam 的 userdata 文件夹完整路径粘贴进来（例如 D:\\Steam\\userdata）。")
        while True:
            raw = ui.ask("Steam userdata 路径", "")
            if not raw:
                raise UserAbort("已取消")
            path = Path(raw.strip().strip('"'))
            ok, reason = paths.validate_userdata(path)
            if not ok:
                ui.error(f"{path} 不像可用的 userdata：{reason}")
                continue
            self.config.steam_userdata_raw = self._store_path(path)
            self.config.save()
            ui.ok(f"已保存 Steam userdata：{path}")
            return

    def _store_path(self, path: Path) -> str:
        """项目内路径存相对路径，项目外存绝对路径。"""
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except (ValueError, OSError):
            return str(path)

    def save_config(self) -> None:
        self.config.save()

    def audit(self, message: str) -> None:
        ui.audit(message)

    # ------------------------------------------------------------------
    # 路径
    # ------------------------------------------------------------------
    @property
    def userdata(self) -> Path:
        path = self.config.userdata
        if path is None:
            raise ToolError("还没有配置 Steam userdata 路径")
        return path

    @property
    def latest_dir(self) -> Path:
        return self.config.latest_dir

    @property
    def latest730(self) -> Path:
        return self.latest_dir / "730"

    @property
    def archive_dir(self) -> Path:
        return self.config.archive_dir

    @property
    def force_dir(self) -> Path:
        return self.config.force_dir

    @property
    def force730(self) -> Path:
        return self.force_dir / "730"

    @property
    def manifest_path(self) -> Path:
        return self.config.manifest_path

    # ------------------------------------------------------------------
    # 指纹
    # ------------------------------------------------------------------
    def compute(self, folder: Path, *, schema: dict[str, set[str]] | None = None) -> Fingerprint:
        """计算指纹；传 schema 时只比较基准里存在的设置项。"""
        return fingerprint.compute(
            folder,
            self.config.include_patterns,
            self.config.exclude_patterns,
            schema=schema,
            volatile_keys=self.config.volatile_keys,
        )

    def base_fingerprint(self) -> Fingerprint:
        cached = self._base_fp_cache
        if not isinstance(cached, Fingerprint):
            cached = self.compute(self.latest730)
            self._base_fp_cache = cached
        return cached

    def base_schema(self) -> dict[str, set[str]] | None:
        """基准的设置项范围；没有基准时返回 None（退化为全量比较）。"""
        base = self.base_fingerprint()
        if base.is_empty:
            return None
        return fingerprint.schema_of(base)

    def base_marker(self) -> markers.Marker | None:
        """「最新设置」的标记：优先 730 内，兼容旧版放在最新设置根目录的 txt。"""
        return markers.best_with_legacy(self.latest730, self.latest_dir)

    def write_base_marker(
        self,
        fp: Fingerprint,
        *,
        date: str,
        note: str,
        source: str = "最新设置",
        synced_at: str = "",
    ) -> None:
        """把「最新设置」的标记写进 730 内，并清掉旧位置的标记 txt。"""
        markers.write(
            self.latest730,
            date=date,
            note=note,
            fingerprint=fp.digest,
            template=self.config.marker_template,
            synced_at=synced_at,
            source=source,
            delete_stale=self.config.delete_stale_markers,
        )
        markers.purge(self.latest_dir)

    def archives(self) -> list[archive.ArchiveEntry]:
        return archive.list_entries(
            self.archive_dir,
            self.config.include_patterns,
            self.config.exclude_patterns,
            schema=self.base_schema(),
            volatile_keys=self.config.volatile_keys,
        )

    # ------------------------------------------------------------------
    # manifest
    # ------------------------------------------------------------------
    def load_manifest(self) -> Manifest | None:
        if self._manifest_cache is _UNSET:
            self._manifest_cache = manifest_mod.load(self.manifest_path)
        cached = self._manifest_cache
        return cached if isinstance(cached, Manifest) else None

    def save_manifest(
        self,
        fp: Fingerprint,
        *,
        date: str,
        note: str,
        source_type: str = "manual",
        account_id: str = "",
    ) -> Manifest:
        manifest = Manifest.from_fingerprint(
            fp,
            date=date,
            note=note,
            source_type=source_type,
            account_id=account_id,
        )
        manifest_mod.save(self.manifest_path, manifest)
        self._manifest_cache = manifest
        return manifest

    def invalidate_base(self) -> None:
        """基准内容被替换后调用，让 manifest 与指纹缓存一起失效。"""
        self._manifest_cache = _UNSET
        self._base_fp_cache = _UNSET

    def ensure_base(self, *, interactive: bool = True, auto: bool = False) -> Manifest:
        """确认「最新设置」可用，并且 manifest 与磁盘内容一致。

        auto=True 时不再交互：manifest 缺失或内容变化都直接按标记文件/现有记录更新。
        """
        folder = self.latest730
        if not folder.is_dir():
            raise ToolError(
                f"「最新设置」里还没有 730 文件夹：{self.latest_dir}\n"
                "请把 730 文件夹复制到这个目录，或用菜单 2「从账号提取」。"
            )
        base_fp = self.compute(folder)
        if base_fp.is_empty:
            raise ToolError(
                f"「最新设置/730」里没有可识别的设置文件：{folder}\n"
                "请换一份包含 local/cfg 设置文件的 730，或用菜单 2「从账号提取」。"
            )

        marker = self.base_marker()
        manifest = self.load_manifest()

        if manifest is not None and manifest.fingerprint == base_fp.digest:
            date = (marker.date if marker else "") or manifest.date or util.today_str()
            note = (marker.note if marker else "") or manifest.note or self.config.marker_note
            if date != manifest.date or note != manifest.note:
                # 用户直接改了标记 txt 里的日期/说明：以 txt 为准，并记进 manifest
                manifest = self.save_manifest(
                    base_fp,
                    date=date,
                    note=note,
                    source_type=manifest.source_type or "manual",
                    account_id=manifest.account_id,
                )
                ui.info(
                    "已按标记文件更新基准："
                    f"{util.date_label(date)} {util.note_label(note)}"
                )
            try:
                self.write_base_marker(base_fp, date=date, note=note)
            except OSError:
                pass
            return manifest

        was_missing = manifest is None
        if was_missing:
            ui.warn("没有找到基准指纹记录 manifest.json（第一次使用，或记录被删掉了）")
            ui.detail("最新设置", str(folder))
            ui.detail("内容指纹", f"{base_fp.short}（{base_fp.file_count} 个文件 / {base_fp.key_count} 个设置项）")
            if not auto:
                if not interactive:
                    raise ToolError("缺少 manifest.json：请先运行「维护基准」建立指纹")
                if not ui.confirm("是否以当前「最新设置/730」作为基准并写入 manifest？", default=True):
                    raise UserAbort("已取消：没有可用的基准")
            date = (marker.date if marker else "") or util.today_str()
            note = (marker.note if marker else "") or self.config.marker_note
        else:
            assert manifest is not None
            diff = fingerprint.diff(Fingerprint(manifest.fingerprint, dict(manifest.files), {}, 0), base_fp)
            ui.warn("「最新设置」的内容和上次记录的基准指纹不一致（可能刚换过 730）")
            ui.detail("上次基准", f"{manifest.short}（{util.date_label(manifest.date, '无日期')}）")
            ui.detail("当前内容", f"{base_fp.short}（{base_fp.file_count} 个文件 / {base_fp.key_count} 个设置项）")
            ui.detail("差异", diff.summary())
            if not auto:
                if not interactive:
                    raise ToolError("「最新设置」已变化但 manifest 未更新，请先运行「维护基准」")
                if not ui.confirm("是否把当前内容确认为新的基准（更新 manifest 与标记文件）？", default=True):
                    raise UserAbort("已取消：基准未更新")
            date = (marker.date if marker else "") or manifest.date or util.today_str()
            note = (marker.note if marker else "") or manifest.note or self.config.marker_note

        if not auto:
            date, note = self._ask_date_note(default_date=date, default_note=note)

        new_manifest = self.save_manifest(base_fp, date=date, note=note, source_type="manual")
        self.write_base_marker(base_fp, date=date, note=note)
        ui.ok(f"基准已{'建立' if was_missing else '更新'}：{new_manifest.short}")
        return new_manifest

    def _ask_date_note(self, *, default_date: str, default_note: str) -> tuple[str, str]:
        """询问日期与说明，直接回车沿用默认值。"""
        while True:
            raw = ui.ask("设置日期（YYYY-MM-DD，回车沿用）", default_date or util.today_str())
            date = util.parse_date(raw) if raw else None
            if date:
                break
            ui.warn("日期格式应为 YYYY-MM-DD，例如 2026-10-07")
        note = ui.ask("说明文字（括号里的内容，回车沿用上面的默认说明）", default_note)
        return date, note

    # ------------------------------------------------------------------
    # 账号
    # ------------------------------------------------------------------
    def scan(self, *, verbose: bool = True) -> list[Account]:
        userdata = self.userdata
        if not userdata.is_dir():
            raise ToolError(f"Steam userdata 目录不存在：{userdata}")
        if verbose:
            ui.info(f"正在扫描账号：{userdata}")
        accounts: list[Account] = []

        label = steamuser.labeler(self.config, userdata=self.config.userdata) if verbose else (lambda account_id: account_id)

        def _progress(account: Account) -> None:
            if not verbose:
                return
            if account.has_settings:
                ui.detail(f"账号 {label(account.account_id)}", f"指纹 {account.short} · 日期 {util.date_label(account.date, '无')}")
            else:
                ui.detail(f"账号 {label(account.account_id)}", account.error or "跳过")

        accounts = accounts_mod.scan(
            userdata,
            self.config.include_patterns,
            self.config.exclude_patterns,
            schema=self.base_schema(),
            volatile_keys=self.config.volatile_keys,
            on_account=_progress,
        )
        return accounts

    def check_cs2(self) -> bool:
        """CS2 运行中时提示并返回 False。"""
        if not self.config.check_cs2_running:
            return True
        if paths.is_cs2_running():
            ui.error("检测到 CS2 正在运行，请先完全退出游戏再操作。")
            ui.info("游戏运行时会持续写入 730，此时覆盖容易造成设置损坏。")
            return False
        return True

_UNSET = object()








