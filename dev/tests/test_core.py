"""核心逻辑单元测试（标准库 unittest，无需第三方依赖）。

运行：
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cs2sync import archive, config, fingerprint, fsutil, markers, opener, reset, sync, util  # noqa: E402
from cs2sync.accounts import Account, VoteGroup, vote  # noqa: E402
from cs2sync.fingerprint import Fingerprint  # noqa: E402

# 临时目录放在仓库根下（dev/tests/.tmp 在部分受限环境里可能不可写）
_TMP_BASE = Path(__file__).resolve().parents[2] / ".tmp-tests"
_counter = 0


@contextlib.contextmanager
def temp_dir():
    """在 tests/.tmp 下创建一个唯一目录，用完删除。"""
    global _counter
    _counter += 1
    _TMP_BASE.mkdir(parents=True, exist_ok=True)
    path = _TMP_BASE / f"t{os.getpid()}_{_counter}"
    fsutil.safe_rmtree(path)
    path.mkdir(parents=True)
    try:
        yield path
    finally:
        fsutil.safe_rmtree(path)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def fake_account(base: Path, account_id: str, digest: str, date: str = "2026-09-20") -> Account:
    root = base / account_id
    (root / "730").mkdir(parents=True, exist_ok=True)
    account = Account(account_id=account_id, root=root, folder730=root / "730")
    account.fp = Fingerprint(digest, {"a": "b"}, {}, 1)
    account.marker = markers.Marker(date=date, note="n")
    return account


class FingerprintTest(unittest.TestCase):
    def test_glob_semantics(self) -> None:
        self.assertTrue(fingerprint.matches("local/cfg/cs2_video.txt", "local/cfg/*.txt"))
        self.assertFalse(fingerprint.matches("local/cfg/sub/a.txt", "local/cfg/*.txt"))
        self.assertTrue(fingerprint.matches("local/cfg/sub/a.txt", "local/cfg/**"))
        self.assertTrue(fingerprint.matches("a.log", "**/*.log"))
        self.assertTrue(fingerprint.matches("x/y/a.log", "**/*.log"))
        self.assertFalse(fingerprint.matches("x/y/a.txt", "**/*.log"))
        self.assertTrue(fingerprint.matches("LOCAL/CFG/CS2_VIDEO.TXT", "local/cfg/*.txt"))

    def test_only_key_files_count(self) -> None:
        with temp_dir() as root:
            write(root / "local/cfg/cs2_video.txt", "video")
            write(root / "local/cfg/cs2_user_convars_0_slot0.vcfg", "convars")
            write(root / "local/socache.dt", "noise-1")
            include = ["local/cfg/*.txt", "local/cfg/*.vcfg"]
            first = fingerprint.compute(root, include, [])
            self.assertEqual(first.file_count, 2)
            write(root / "local/socache.dt", "noise-2")
            second = fingerprint.compute(root, include, [])
            self.assertEqual(first.digest, second.digest)
            write(root / "local/cfg/cs2_video.txt", "video-2")
            third = fingerprint.compute(root, include, [])
            self.assertNotEqual(first.digest, third.digest)
            diff = fingerprint.diff(first, third)
            self.assertIn("local/cfg/cs2_video.txt", diff.changed)

    def test_exclude_wins(self) -> None:
        with temp_dir() as root:
            write(root / "local/cfg/cs2_video.txt", "video")
            write(root / "local/cfg/cs2_video.txt_lastclouded", "cloud")
            result = fingerprint.compute(root, ["local/cfg/**"], ["**/*_lastclouded"])
            self.assertEqual(result.file_count, 1)

    def test_empty_directory(self) -> None:
        with temp_dir() as root:
            result = fingerprint.compute(root, ["local/**"], [])
            self.assertTrue(result.is_empty)

    def test_marker_txt_excluded_from_fingerprint(self) -> None:
        with temp_dir() as root:
            write(root / "local/cfg/cs2_video.txt", "video")
            write(root / "[2026-10-07]最后一次变更730(说明).txt", "marker")
            # 正常 include 不会匹配标记 txt
            self.assertEqual(fingerprint.compute(root, ["local/cfg/*.txt"], []).file_count, 1)
            # 即使规则一个都没匹配上、回退到全目录，标记 txt 也不参与
            self.assertEqual(fingerprint.compute(root, ["nothing/**.cfg"], []).file_count, 1)

    def test_exclude_only_fingerprint(self) -> None:
        """只写排除规则：新出现的设置文件会自动参与，被排除的文件不影响指纹。"""
        with temp_dir() as root:
            convars = root / "local/cfg/cs2_user_convars_0_slot0.vcfg"
            write(convars, '"config"\n{\n\t"convars"\n\t{\n\t\t"sensitivity"\t\t"1.52"\n\t}\n}\n')
            write(root / "remote/voice_ban.dt", "users=null")
            write(root / "local/socache.dt", "x")
            exclude = ["**/voice_ban.dt", "**/socache.dt"]
            first = fingerprint.compute(root, [], exclude)
            self.assertEqual(first.file_count, 1)
            write(root / "remote/voice_ban.dt", "users=changed")
            write(root / "local/socache.dt", "y")
            self.assertEqual(first.digest, fingerprint.compute(root, [], exclude).digest)
            # 游戏以后新增一个没见过名字的设置文件：不需要改规则也会参与比较
            write(
                root / "local/cfg/cs2_user_convars_1_slot0.vcfg",
                '"config"\n{\n\t"convars"\n\t{\n\t\t"sensitivity"\t\t"2.00"\n\t}\n}\n',
            )
            self.assertNotEqual(first.digest, fingerprint.compute(root, [], exclude).digest)


class VoteTest(unittest.TestCase):
    def setUp(self) -> None:
        _TMP_BASE.mkdir(parents=True, exist_ok=True)
        self.base = _TMP_BASE / f"vote-{self._testMethodName}"
        fsutil.safe_rmtree(self.base)
        self.base.mkdir(parents=True)

    def tearDown(self) -> None:
        fsutil.safe_rmtree(self.base)

    def test_majority(self) -> None:
        accounts = [
            fake_account(self.base, "111", "a" * 64),
            fake_account(self.base, "222", "a" * 64),
            fake_account(self.base, "333", "b" * 64, "2026-09-25"),
        ]
        result = vote(accounts)
        self.assertFalse(result.tie)
        self.assertIsNotNone(result.winner)
        assert result.winner is not None
        self.assertEqual(result.winner.count, 2)
        self.assertEqual(result.winner.representative.account_id, "111")

    def test_tie(self) -> None:
        result = vote([fake_account(self.base, "111", "a" * 64), fake_account(self.base, "222", "b" * 64)])
        self.assertTrue(result.tie)
        self.assertEqual(result.total, 2)

    def test_representative_prefers_newest_date(self) -> None:
        group = VoteGroup(
            "c" * 64,
            [
                fake_account(self.base, "222", "c" * 64, "2026-09-30"),
                fake_account(self.base, "111", "c" * 64, "2026-09-20"),
            ],
        )
        self.assertEqual(group.representative.account_id, "222")

    def test_skips_empty(self) -> None:
        empty = Account(account_id="444", root=self.base / "444", folder730=self.base / "444/730")
        empty.fp = Fingerprint("e" * 64, {}, {}, 0)
        result = vote([empty])
        self.assertEqual(result.total, 0)
        self.assertEqual(len(result.skipped), 1)


class SemanticFingerprintTest(unittest.TestCase):
    """语义指纹：忽略易变项与游戏新增项，只比较设置值。"""

    CONVARS = """\
"config"
{
\t"convars"
\t{
\t\t"sensitivity"\t\t"1.52"
\t\t"zoom_sensitivity_ratio"\t\t"0.62"
\t\t"name"\t\t"hub?"
\t\t"player_teamplayedlast"\t\t"2"
\t}
}
"""

    def _write(self, root: Path, text: str) -> None:
        write(root / "local/cfg/cs2_user_convars_0_slot0.vcfg", text)

    def test_ignore_volatile_and_new_keys(self) -> None:
        with temp_dir() as root:
            base = root / "base"
            account = root / "account"
            self._write(base, self.CONVARS)
            self._write(
                account,
                self.CONVARS.replace('"hub?"', '"hum?"')
                .replace('"player_teamplayedlast"\t\t"2"', '"player_teamplayedlast"\t\t"3"')
                .replace('\t\t"sensitivity"', '\t\t"cl_brand_new_setting"\t\t"false"\n\t\t"sensitivity"'),
            )
            include = ["local/cfg/*.vcfg"]
            base_fp = fingerprint.compute(base, include, [])
            schema = fingerprint.schema_of(base_fp)
            account_fp = fingerprint.compute(account, include, [], schema=schema)
            self.assertEqual(base_fp.digest, account_fp.digest)
            # 不加 schema 时（全量比较）会因为 name/新增键而不同
            self.assertNotEqual(base_fp.digest, fingerprint.compute(account, include, []).digest)

    def test_real_value_change_detected(self) -> None:
        with temp_dir() as root:
            base = root / "base"
            account = root / "account"
            self._write(base, self.CONVARS)
            self._write(account, self.CONVARS.replace('"1.52"', '"2.00"'))
            include = ["local/cfg/*.vcfg"]
            base_fp = fingerprint.compute(base, include, [])
            schema = fingerprint.schema_of(base_fp)
            account_fp = fingerprint.compute(account, include, [], schema=schema)
            self.assertNotEqual(base_fp.digest, account_fp.digest)

    def test_missing_setting_detected(self) -> None:
        with temp_dir() as root:
            base = root / "base"
            account = root / "account"
            self._write(base, self.CONVARS)
            self._write(account, self.CONVARS.replace('\t\t"zoom_sensitivity_ratio"\t\t"0.62"\n', ""))
            include = ["local/cfg/*.vcfg"]
            base_fp = fingerprint.compute(base, include, [])
            schema = fingerprint.schema_of(base_fp)
            account_fp = fingerprint.compute(account, include, [], schema=schema)
            self.assertNotEqual(base_fp.digest, account_fp.digest)

    def test_same_key_in_different_sections(self) -> None:
        text = '"Root"\n{\n\t"A"\n\t{\n\t\t"0"\t\t"x"\n\t}\n\t"B"\n\t{\n\t\t"0"\t\t"y"\n\t}\n}\n'
        pairs = fingerprint.parse_pairs(text, set())
        self.assertEqual(pairs["Root/A/0"], "x")
        self.assertEqual(pairs["Root/B/0"], "y")

    def test_bind_with_spaces_and_chinese(self) -> None:
        text = '"config"\n{\n\t"bindings"\n\t{\n\t\t"-"\t\t"bot_kick;say 已踢出所有人机"\n\t}\n}\n'
        pairs = fingerprint.parse_pairs(text, set())
        self.assertEqual(pairs["config/bindings/-"], "bot_kick;say 已踢出所有人机")

    def test_non_keyvalues_falls_back_to_raw_hash(self) -> None:
        with temp_dir() as root:
            write(root / "remote/cfg/save_1.txt", "not a keyvalues file at all")
            fp = fingerprint.compute(root, ["remote/cfg/*.txt"], [])
            self.assertEqual(fp.file_count, 1)
            self.assertIn("<raw>", next(iter(fp.pairs.values())))


class BatLauncherTest(unittest.TestCase):
    """启动/打包脚本必须是无 BOM 的 CRLF，否则 cmd 会把命令回显出来。"""

    def test_bats_are_plain_crlf_without_bom(self) -> None:
        root = Path(__file__).resolve().parents[2]
        for name in ("一键替换.bat", "build_exe.bat"):
            data = (root / name).read_bytes()
            self.assertFalse(data.startswith(b"\xef\xbb\xbf"), f"{name} 不能带 UTF-8 BOM")
            self.assertNotIn(b"\n", data.replace(b"\r\n", b""), f"{name} 必须全部是 CRLF 换行")
            self.assertIn(b"@echo off", data.split(b"\r\n")[0], f"{name} 第一行必须是 @echo off")


class MarkerTest(unittest.TestCase):
    TEMPLATE = "[{date}]最后一次变更730({note}).txt"

    def test_filename_with_note(self) -> None:
        name = markers.build_filename(self.TEMPLATE, "2026-10-07", "灵敏度应为1.52 0.62")
        self.assertEqual(name, "[2026-10-07]最后一次变更730(灵敏度应为1.52 0.62).txt")

    def test_filename_without_note(self) -> None:
        name = markers.build_filename(self.TEMPLATE, "2026-10-07", "")
        self.assertEqual(name, "[2026-10-07]最后一次变更730.txt")

    def test_bracket_names_are_markers(self) -> None:
        self.assertTrue(markers.is_marker_name("[2026-10-07]最后一次变更730(说明).txt"))
        # 旧格式仍然识别
        self.assertTrue(markers.is_marker_name("2026-10-07最后一次变更730(说明).txt"))
        self.assertFalse(markers.is_marker_name("我的笔记.txt"))

    def test_parse(self) -> None:
        with temp_dir() as root:
            path = write(root / "[2026-09-24]最后一次变更730(旧说明).txt", "说明: 文件里的说明\n指纹: abc\n")
            marker = markers.parse_file(path)
            self.assertEqual(marker.date, "2026-09-24")
            self.assertEqual(marker.note, "文件里的说明")
            self.assertEqual(marker.fingerprint, "abc")

    def test_edit_content_wins_over_filename(self) -> None:
        """改了文件里的说明、但没改文件名：以内容为准。"""
        with temp_dir() as root:
            path = write(
                root / "[2026-09-24]最后一次变更730(旧说明).txt",
                "日期: 2026-09-24\n说明: 新说明\n最后同步: 2020-01-01 00:00:00\n",
            )
            marker = markers.parse_file(path)
            self.assertEqual(marker.note, "新说明")

    def test_rename_wins_over_content(self) -> None:
        """只重命名了文件（内容没动）：以文件名里的日期/说明为准。"""
        with temp_dir() as root:
            path = write(
                root / "[2026-09-25]最后一次变更730(改名后的说明).txt",
                f"日期: 2026-09-24\n说明: 旧说明\n最后同步: {util.now_str()}\n",
            )
            marker = markers.parse_file(path)
            self.assertEqual(marker.date, "2026-09-25")
            self.assertEqual(marker.note, "改名后的说明")

    def test_write_and_stale_cleanup(self) -> None:
        with temp_dir() as root:
            write(root / "2026-09-01最后一次变更730(旧).txt", "old")
            write(root / "我的笔记.txt", "keep me")
            target = markers.write(
                root,
                date="2026-10-07",
                note="新",
                fingerprint="f" * 64,
                template=self.TEMPLATE,
                synced_at="2026-10-07 12:00:00",
            )
            self.assertTrue(target.exists())
            self.assertFalse((root / "2026-09-01最后一次变更730(旧).txt").exists())
            self.assertTrue((root / "我的笔记.txt").exists())
            self.assertIn("说明: 新", target.read_text(encoding="utf-8"))


class AccountMarkerTest(unittest.TestCase):
    """账号的标记 txt 放在 730 内，旧位置仍然兼容读取。"""

    def test_reads_marker_inside_730(self) -> None:
        from cs2sync import accounts

        with temp_dir() as root:
            write(root / "111/730/local/cfg/cs2_video.txt", "video")
            write(root / "111/730/[2026-09-24]最后一次变更730(730内).txt", "")
            account = accounts.load_account(root / "111", ["local/cfg/*.txt"], [])
            self.assertEqual(account.date, "2026-09-24")
            self.assertEqual(account.note, "730内")

    def test_reads_legacy_marker_in_account_root(self) -> None:
        from cs2sync import accounts

        with temp_dir() as root:
            write(root / "222/730/local/cfg/cs2_video.txt", "video")
            write(root / "222/2026-09-24最后一次变更730(旧位置).txt", "")
            account = accounts.load_account(root / "222", ["local/cfg/*.txt"], [])
            self.assertEqual(account.note, "旧位置")


class ArchiveTest(unittest.TestCase):
    @staticmethod
    def _make_settings(folder: Path, tag: str) -> None:
        write(folder / "local/cfg/cs2_video.txt", f"video-{tag}")
        write(folder / "local/cfg/cs2_user_convars_0_slot0.vcfg", f"convars-{tag}")
        write(folder / "local/socache.dt", f"noise-{tag}")

    def test_create_then_reuse_same_content(self) -> None:
        with temp_dir() as root:
            source = root / "src/730"
            self._make_settings(source, "a")
            include = ["local/cfg/*"]
            digest = fingerprint.compute(source, include, []).digest
            archive_dir = root / "旧版设置"

            entry, created = archive.create(
                archive_dir,
                source,
                date="2026-09-24",
                note="测试",
                digest=digest,
                source_account="111",
                marker_template="{date}最后一次变更730({note}).txt",
                include=include,
                exclude=[],
            )
            self.assertTrue(created)
            self.assertEqual(entry.name, "2026-09-24")
            self.assertTrue((entry.path / "730" / "local/cfg/cs2_video.txt").exists())
            self.assertTrue((entry.path / "730" / "local/socache.dt").exists())  # 归档保留完整 730
            self.assertTrue((entry.path / ".archive.json").exists())

            again, created_again = archive.create(
                archive_dir,
                source,
                date="2026-09-24",
                note="测试",
                digest=digest,
                source_account="222",
                marker_template="{date}最后一次变更730({note}).txt",
                include=include,
                exclude=[],
            )
            self.assertFalse(created_again)
            self.assertEqual(again.name, entry.name)

    def test_collision_gets_account_suffix(self) -> None:
        with temp_dir() as root:
            archive_dir = root / "旧版设置"
            include = ["local/cfg/*"]
            names = []
            for index, tag in enumerate(("a", "b")):
                source = root / f"src{index}/730"
                self._make_settings(source, tag)
                digest = fingerprint.compute(source, include, []).digest
                entry, _ = archive.create(
                    archive_dir,
                    source,
                    date="2026-09-24",
                    note="测试",
                    digest=digest,
                    source_account="111",
                    marker_template="{date}最后一次变更730({note}).txt",
                    include=include,
                    exclude=[],
                )
                names.append(entry.name)
            self.assertEqual(names[0], "2026-09-24")
            self.assertEqual(names[1], "2026-09-24_111")

    def test_force_ready_and_clear(self) -> None:
        with temp_dir() as root:
            force = root / "强制替换"
            write(force / "730/local/cfg/cs2_video.txt", "video")
            write(force / "2026-09-24最后一次变更730(说明).txt", "x")
            self.assertTrue(archive.force_is_ready(force))
            removed = archive.clear_force(force)
            self.assertIn("730", removed)
            self.assertFalse(archive.force_is_ready(force))

    def test_force_with_only_marker_is_not_ready(self) -> None:
        with temp_dir() as root:
            force = root / "强制替换"
            write(force / "730/[2026-09-24]最后一次变更730(说明).txt", "x")
            self.assertFalse(archive.force_is_ready(force))

    def test_archive_puts_marker_inside_730(self) -> None:
        with temp_dir() as root:
            source = root / "src/730"
            self._make_settings(source, "a")
            include = ["local/cfg/*"]
            digest = fingerprint.compute(source, include, []).digest
            entry, created = archive.create(
                root / "旧版设置",
                source,
                date="2026-09-24",
                note="测试",
                digest=digest,
                source_account="111",
                marker_template=MarkerTest.TEMPLATE,
                include=include,
                exclude=[],
            )
            self.assertTrue(created)
            self.assertTrue((entry.path / "730" / "[2026-09-24]最后一次变更730(测试).txt").exists())
            self.assertFalse(list(entry.path.glob("*.txt")))

    def test_prepare_force_puts_marker_inside_730(self) -> None:
        with temp_dir() as root:
            source = root / "src/730"
            self._make_settings(source, "a")
            include = ["local/cfg/*"]
            digest = fingerprint.compute(source, include, []).digest
            entry = archive.ArchiveEntry(
                name="2026-09-24",
                path=root / "src",
                date="2026-09-24",
                note="说明",
                fingerprint=digest,
                folder730=source,
            )
            force = root / "强制替换"
            archive.prepare_force(
                force,
                entry,
                include=include,
                exclude=[],
                marker_template=MarkerTest.TEMPLATE,
            )
            self.assertTrue((force / "730" / "[2026-09-24]最后一次变更730(说明).txt").exists())
            self.assertFalse(list(force.glob("*.txt")))


class ConfigTest(unittest.TestCase):
    def test_legacy_migration(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            (root / "config.txt").write_text(
                f"STEAM_USERDATA={userdata}\n"
                f"LATEST_SETTINGS={root / '最新设置'}\n"
                f"OLD_SETTINGS={root / '旧版设置'}\n"
                f"FORCE_SETTINGS={root / '强制替换'}\n",
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertTrue(cfg.loaded_from_legacy)
            self.assertEqual(cfg.userdata, userdata.resolve())
            self.assertEqual(cfg.data["dirs"]["latest"], "最新设置")
            self.assertEqual(cfg.marker_note, "灵敏度应为1.52 0.62")

    def test_v1_config_migrates_fingerprint_rules(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "version": 1,
                        "fingerprint": {"include": ["remote/cfg/cs2_*.txt"], "exclude": []},
                    }
                ),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.data["version"], 9)
            # v5：指纹不再写包含规则，改为扫描全部文件 + 排除清单
            self.assertEqual(cfg.include_patterns, [])
            self.assertIn("**/gamestate_integration_*.cfg", cfg.exclude_patterns)
            self.assertIn("name", cfg.volatile_keys)

    def test_v2_config_keeps_custom_rules(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "fingerprint": {"include": ["local/cfg/my_*.txt"], "exclude": []},
                    }
                ),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.include_patterns, ["local/cfg/my_*.txt"])

    def test_v2_default_marker_template_migrates(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "marker": {"filename_template": "{date}最后一次变更730({note}).txt"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.marker_template, "[{date}]最后一次变更730({note}).txt")

    def test_v2_custom_marker_template_kept(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "marker": {"filename_template": "我的{date}-{note}.txt"},
                    }
                ),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.marker_template, "我的{date}-{note}.txt")

    def test_defaults_on_empty(self) -> None:
        with temp_dir() as root:
            cfg = config.Config.load(root)
            self.assertEqual(cfg.latest_dir, root.resolve() / "设置数据" / "最新设置")
            self.assertTrue(cfg.always_overwrite)
            self.assertEqual(cfg.include_patterns, [])
            self.assertEqual(cfg.skip_files, ["**/workshop_saves/**"])
            self.assertEqual(cfg.delete_files, ["**/voice_ban.dt"])
            self.assertTrue(cfg.show_persona)
            self.assertTrue(cfg.show_account_name)
            self.assertFalse(cfg.show_steam_id)
            self.assertTrue(cfg.confirm_sync)
            self.assertTrue(cfg.confirm_extract_sync)
            self.assertTrue(cfg.open_userdata_after_sync)
            self.assertTrue(cfg.window_enabled)
            self.assertEqual((cfg.window_cols, cfg.window_rows), (120, 30))
            self.assertEqual((cfg.window_font, cfg.window_font_size), ("SimHei", 24))

    def test_v8_config_migrates_window_font_defaults(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 8, "window": {"enabled": True, "cols": 120, "rows": 36}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual((cfg.window_cols, cfg.window_rows), (120, 30))
            self.assertEqual((cfg.window_font, cfg.window_font_size), ("SimHei", 24))

    def test_v7_config_gets_window_defaults(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 7, "window": {"enabled": False}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertFalse(cfg.window_enabled)
            self.assertEqual((cfg.window_cols, cfg.window_rows), (120, 30))

    def test_v6_config_gets_confirm_defaults(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 6, "sync": {"confirm_sync": False}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertFalse(cfg.confirm_sync)
            self.assertTrue(cfg.confirm_extract_sync)
            self.assertTrue(cfg.open_userdata_after_sync)

    def test_v5_config_gets_display_flags(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 5, "display": {"show_steam_id": True}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertTrue(cfg.show_steam_id)
            self.assertTrue(cfg.show_persona)
            self.assertTrue(cfg.show_account_name)

    def test_v3_config_gets_skip_and_delete_files(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 3, "sync": {"always_overwrite": False}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertIn("**/workshop_saves/**", cfg.skip_files)
            self.assertIn("**/voice_ban.dt", cfg.delete_files)
            self.assertFalse(cfg.always_overwrite)

    def test_v3_custom_skip_files_kept(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps({"version": 3, "sync": {"skip_files": ["**/我的笔记.txt"]}}),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.skip_files, ["**/我的笔记.txt"])
            self.assertEqual(cfg.delete_files, ["**/voice_ban.dt"])

    def test_v4_migrates_to_exclude_only(self) -> None:
        with temp_dir() as root:
            (root / "config.json").write_text(
                json.dumps(
                    {
                        "version": 4,
                        "fingerprint": {
                            "include": list(config.LEGACY_INCLUDE),
                            "exclude": list(config.LEGACY_EXCLUDE),
                        },
                        "sync": {"skip_files": ["**/voice_ban.dt"]},
                    }
                ),
                encoding="utf-8",
            )
            cfg = config.Config.load(root)
            self.assertEqual(cfg.include_patterns, [])
            self.assertIn("**/cs2_preferred_items.txt", cfg.exclude_patterns)
            self.assertIn("**/cache/**", cfg.exclude_patterns)
            self.assertEqual(cfg.skip_files, ["**/workshop_saves/**"])
            self.assertEqual(cfg.delete_files, ["**/voice_ban.dt"])


class SteamUserTest(unittest.TestCase):
    """userdata 账号 ID ↔ Steam64ID / 游戏名称（本地 loginusers.vdf）。"""

    def test_steam_id_conversion(self) -> None:
        from cs2sync import steamuser

        self.assertEqual(steamuser.to_steam_id64("1037580669"), 76561198997846397)
        self.assertEqual(steamuser.from_steam_id64(76561198997846397), 1037580669)
        self.assertIsNone(steamuser.to_steam_id64("anonymous"))
        self.assertIsNone(steamuser.from_steam_id64("123"))

    def test_describe(self) -> None:
        from cs2sync import steamuser

        users = {
            "76561198997846397": {
                "personaname": "hum?",
                "accountname": "0zhangshuaibi0",
            }
        }
        self.assertEqual(
            steamuser.describe("1037580669", users=users),
            "1037580669 hum?（0zhangshuaibi0）",
        )
        self.assertEqual(
            steamuser.describe("1037580669", persona=False, users=users),
            "1037580669（0zhangshuaibi0）",
        )
        self.assertEqual(
            steamuser.describe(
                "1037580669", account_name=False, steam_id=True, users=users
            ),
            "1037580669 hum? [Steam64ID 76561198997846397]",
        )
        self.assertEqual(steamuser.describe("999", users=users), "999")

    def test_load_login_users(self) -> None:
        from cs2sync import steamuser

        with temp_dir() as root:
            vdf = root / "config" / "loginusers.vdf"
            write(
                vdf,
                '"users"\n{\n'
                '\t"76561198997846397"\n\t{\n'
                '\t\t"AccountName"\t\t"0zhangshuaibi0"\n'
                '\t\t"PersonaName"\t\t"hum?"\n'
                '\t\t"MostRecent"\t\t"1"\n'
                "\t}\n}\n",
            )
            with mock.patch.object(steamuser.paths, "_registry_steam_paths", return_value=[root]):
                users = steamuser.load_login_users()
            self.assertEqual(users["76561198997846397"]["personaname"], "hum?")
            self.assertEqual(users["76561198997846397"]["accountname"], "0zhangshuaibi0")


class AccountLabelTest(unittest.TestCase):
    """账号展示文本：ID + 游戏名称 + 账号名称；识别不到就只显示 ID。"""

    def test_label_with_config(self) -> None:
        from types import SimpleNamespace

        from cs2sync import steamuser

        users = {"76561198997846397": {"personaname": "hum?", "accountname": "0zhangshuaibi0"}}
        cfg = SimpleNamespace(show_persona=True, show_account_name=True, show_steam_id=False)
        self.assertEqual(
            steamuser.label("1037580669", cfg, users=users),
            "1037580669 hum?（0zhangshuaibi0）",
        )
        self.assertEqual(steamuser.label("最新设置", cfg, users=users), "最新设置")
        self.assertEqual(steamuser.label("42", cfg, users=users), "42")

    def test_print_plan_uses_columns_for_all_accounts(self) -> None:
        from cs2sync import sync
        from cs2sync.accounts import Account

        accounts = [
            Account(account_id="631992880", root=Path("/x"), folder730=Path("/x/730")),
            Account(account_id="1037580669", root=Path("/x"), folder730=Path("/x/730")),
        ]
        actions = [
            sync.Action(accounts[0], "skip", "没有 730"),
            sync.Action(accounts[1], "overwrite", "内容不同"),
        ]
        info = {
            "631992880": ("玩家A", "loginA"),
            "1037580669": ("hum?", "0zhangshuaibi0"),
        }
        captured: list[list[str]] = []

        def steam64(account_ids) -> None:
            captured.append(list(account_ids))

        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            sync.print_plan(
                actions, [], dry_run=True, columns=lambda account_id: info[account_id], steam64=steam64
            )
        text = buffer.getvalue()
        for name in ("账号ID", "游戏名称", "账号名称", "玩家A", "loginA", "hum?", "0zhangshuaibi0", "631992880"):
            self.assertIn(name, text)
        self.assertEqual(captured, [["631992880", "1037580669"]])

    def test_print_steam64_table(self) -> None:
        from types import SimpleNamespace

        from cs2sync import steamuser

        users = {
            "76561198592258608": {"personaname": "玩家A", "accountname": "loginA"},
            "76561198997846397": {"personaname": "hum?", "accountname": "0zhangshuaibi0"},
        }
        cfg = SimpleNamespace(show_persona=True, show_account_name=True, show_steam_id=True)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            steamuser.print_steam64(cfg, ["0", "631992880", "1037580669", "999"], users=users)
        text = buffer.getvalue()
        self.assertIn("Steam64ID", text)
        self.assertIn("76561198592258608", text)
        self.assertIn("76561198997846397", text)
        # 匿名账号 0 和识别不到的账号不列
        self.assertNotIn("76561197960265728", text)
        self.assertNotIn("999", text)

        off = SimpleNamespace(show_persona=True, show_account_name=True, show_steam_id=False)
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            steamuser.print_steam64(off, ["1037580669"], users=users)
        self.assertEqual(buffer.getvalue(), "")

    def test_print_plan_marks_archived_accounts(self) -> None:
        from cs2sync import sync
        from cs2sync.accounts import Account, VoteGroup
        from cs2sync.fingerprint import Fingerprint

        account = Account(account_id="1037580669", root=Path("/x"), folder730=Path("/x/730"))
        account.fp = Fingerprint("a" * 64, {"x": "y"}, {}, 1)
        group = VoteGroup("a" * 64, [account])
        tasks = [sync.ArchiveTask(group, "多数账号的旧设置")]
        actions = [sync.Action(account, "overwrite", "内容不同")]
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            sync.print_plan(
                actions,
                tasks,
                dry_run=True,
                columns=lambda _account_id: ("hum?", "0zhangshuaibi0"),
            )
        text = buffer.getvalue()
        self.assertIn("归档覆盖", text)
        self.assertIn("覆盖前先把这份旧设置归档", text)


class ResizeConsoleTest(unittest.TestCase):
    def test_resize_console_returns_bool(self) -> None:
        from cs2sync import ui

        self.assertIsInstance(ui.resize_console(120, 30, font_size=24, font="SimHei"), bool)


class ChooseTest(unittest.TestCase):
    """0 = 返回的菜单选择。"""

    def test_zero_returns(self) -> None:
        from cs2sync import ui

        with mock.patch.object(ui, "_read_line", return_value="0"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ui.choose("选", ["a", "b"], default=0, zero_returns=True), -1)

    def test_number_choice(self) -> None:
        from cs2sync import ui

        with mock.patch.object(ui, "_read_line", return_value="2"), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ui.choose("选", ["a", "b"], default=1, zero_returns=True), 1)

    def test_enter_defaults_to_zero_return(self) -> None:
        from cs2sync import ui

        with mock.patch.object(ui, "_read_line", return_value=""), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ui.choose("选", ["a", "b"], default=0, zero_returns=True), -1)


class UtilTest(unittest.TestCase):
    def test_parse_date(self) -> None:
        self.assertEqual(util.parse_date("2026-10-07"), "2026-10-07")
        self.assertIsNone(util.parse_date("2026-13-07"))
        self.assertIsNone(util.parse_date("2026-1-1"))
        self.assertIsNone(util.parse_date(None))

    def test_display_width_and_pad(self) -> None:
        self.assertEqual(util.display_width("账号"), 4)
        self.assertEqual(util.display_width("abc"), 3)
        self.assertEqual(util.pad("账号", 10), "账号" + " " * 6)
        self.assertEqual(util.pad("超宽文本", 2), "超宽文本")  # 不截断

    def test_sanitize_filename(self) -> None:
        self.assertEqual(util.sanitize_filename('a/b:c*?"<>|'), "a_b_c")
        self.assertEqual(util.sanitize_filename("   "), "未命名")

    def test_date_note_labels(self) -> None:
        self.assertEqual(util.date_label("2026-11-27"), "[2026-11-27]")
        self.assertEqual(util.date_label(""), "（无）")
        self.assertEqual(util.note_label("灵敏度为1.52 0.62"), "(灵敏度为1.52 0.62)")
        self.assertEqual(util.note_label(""), "（无）")


class ResetTest(unittest.TestCase):
    """重置只删除工具目录内的数据，不碰程序文件。"""

    @staticmethod
    def make_app(root: Path):
        from types import SimpleNamespace

        settings = root / "设置数据"
        return SimpleNamespace(
            root=root,
            latest_dir=settings / "最新设置",
            archive_dir=settings / "旧版设置",
            force_dir=settings / "强制替换",
            config=SimpleNamespace(path=root / "config.json", log_path=root / "logs" / "run.log"),
            manifest_path=root / "manifest.json",
        )

    @staticmethod
    def populate(root: Path) -> None:
        write(root / "main.py", "print('program')")
        write(root / "config.json", "{}")
        write(root / "manifest.json", "{}")
        write(root / "logs" / "run.log", "log")
        write(root / "设置数据" / "最新设置" / "730" / "local/cfg/cs2_video.txt", "video")
        write(root / "设置数据" / "旧版设置" / "2026-09-24" / "730" / "local/cfg/cs2_video.txt", "old")
        write(root / "设置数据" / "强制替换" / "730" / "local/cfg/cs2_video.txt", "force")

    def test_full_collects_all_parts(self) -> None:
        with temp_dir() as root:
            self.populate(root)
            app = self.make_app(root)
            targets, skipped = reset.collect(app, "full")
            labels = {target.label for target in targets}
            self.assertEqual(labels, {"最新设置", "旧版设置", "强制替换", "配置文件", "基准记录", "日志"})
            self.assertEqual(skipped, [])

    def test_run_full_deletes_data_and_keeps_program(self) -> None:
        with temp_dir() as root:
            self.populate(root)
            app = self.make_app(root)
            self.assertTrue(reset.run(app, "full", auto=True))
            self.assertTrue((root / "main.py").exists())
            self.assertFalse((root / "config.json").exists())
            self.assertFalse((root / "manifest.json").exists())
            self.assertFalse((root / "logs").exists())
            self.assertFalse((root / "设置数据" / "最新设置").exists())
            self.assertFalse((root / "设置数据").exists())

    def test_archives_scope_keeps_base(self) -> None:
        with temp_dir() as root:
            self.populate(root)
            app = self.make_app(root)
            self.assertTrue(reset.run(app, "archives", auto=True))
            self.assertTrue((root / "设置数据" / "最新设置" / "730").exists())
            self.assertFalse((root / "设置数据" / "旧版设置" / "2026-09-24").exists())
            self.assertTrue((root / "config.json").exists())

    def test_outside_root_is_skipped(self) -> None:
        with temp_dir() as root, temp_dir() as outside:
            app = self.make_app(root)
            app.archive_dir = outside / "旧版设置"
            write(app.archive_dir / "keep.txt", "outside")
            targets, skipped = reset.collect(app, "archives")
            self.assertEqual(targets, [])
            self.assertTrue(skipped)
            self.assertFalse(reset.run(app, "archives", auto=True))
            self.assertTrue((app.archive_dir / "keep.txt").exists())


class ReadOnlyTest(unittest.TestCase):
    """730 文件不能留只读属性，否则游戏无法保存设置。"""

    def test_replace_tree_clears_readonly(self) -> None:
        import os
        import stat

        with temp_dir() as root:
            src = root / "src"
            dst = root / "dst"
            write(src / "local/cfg/cs2_video.txt", "new")
            write(dst / "old.txt", "old")
            os.chmod(src / "local/cfg/cs2_video.txt", stat.S_IREAD)
            cleared = fsutil.replace_tree(src, dst)
            self.assertGreaterEqual(cleared, 1)
            self.assertTrue(os.access(dst / "local/cfg/cs2_video.txt", os.W_OK))

    def test_clear_readonly(self) -> None:
        import os
        import stat

        with temp_dir() as root:
            path = write(root / "a.txt", "x")
            os.chmod(path, stat.S_IREAD)
            self.assertGreaterEqual(fsutil.clear_readonly(root), 1)
            self.assertTrue(os.access(path, os.W_OK))


class SkipFilesTest(unittest.TestCase):
    """同步跳过的文件：不覆盖、不删除账号里已有的那一份。"""

    def test_replace_tree_keeps_skipped_files(self) -> None:
        with temp_dir() as root:
            src = root / "src"
            dst = root / "dst"
            write(src / "local/cfg/cs2_video.txt", "new")
            write(src / "remote/voice_ban.dt", "from-source")
            write(dst / "local/cfg/cs2_video.txt", "old")
            write(dst / "remote/voice_ban.dt", "keep-me")
            write(dst / "old-only.txt", "gone")
            fsutil.replace_tree(src, dst, skip=["**/voice_ban.dt"])
            self.assertEqual((dst / "local/cfg/cs2_video.txt").read_text(encoding="utf-8"), "new")
            self.assertEqual((dst / "remote/voice_ban.dt").read_text(encoding="utf-8"), "keep-me")
            self.assertFalse((dst / "old-only.txt").exists())

    def test_replace_tree_without_skip_copies_everything(self) -> None:
        with temp_dir() as root:
            src = root / "src"
            dst = root / "dst"
            write(src / "remote/voice_ban.dt", "from-source")
            write(dst / "remote/voice_ban.dt", "keep-me")
            fsutil.replace_tree(src, dst)
            self.assertEqual((dst / "remote/voice_ban.dt").read_text(encoding="utf-8"), "from-source")

    def test_replace_tree_drops_files(self) -> None:
        with temp_dir() as root:
            src = root / "src"
            dst = root / "dst"
            write(src / "local/cfg/cs2_video.txt", "new")
            write(dst / "local/cfg/cs2_video.txt", "old")
            write(dst / "remote/voice_ban.dt", "delete-me")
            fsutil.replace_tree(src, dst, drop=["**/voice_ban.dt"])
            self.assertEqual((dst / "local/cfg/cs2_video.txt").read_text(encoding="utf-8"), "new")
            self.assertFalse((dst / "remote/voice_ban.dt").exists())

    def test_replace_tree_drop_wins_over_skip(self) -> None:
        with temp_dir() as root:
            src = root / "src"
            dst = root / "dst"
            write(src / "local/cfg/cs2_video.txt", "new")
            write(dst / "remote/voice_ban.dt", "keep?")
            fsutil.replace_tree(
                src, dst, skip=["**/voice_ban.dt"], drop=["**/voice_ban.dt"]
            )
            self.assertFalse((dst / "remote/voice_ban.dt").exists())


class RenameRetryTest(unittest.TestCase):
    """730 被资源管理器占用时，先重试再给出可读的错误。"""

    def test_retry_until_success(self) -> None:
        calls: list[tuple] = []

        def side_effect(*args, **kwargs):
            calls.append(args)
            if len(calls) < 3:
                raise PermissionError("拒绝访问")
            return None

        with mock.patch.object(Path, "rename", side_effect=side_effect), \
             mock.patch.object(fsutil.time, "sleep"):
            fsutil._rename_with_retry(Path("a"), Path("b"))
        self.assertEqual(len(calls), 3)

    def test_retry_still_fails(self) -> None:
        with mock.patch.object(Path, "rename", side_effect=PermissionError("拒绝访问")), \
             mock.patch.object(fsutil.time, "sleep"):
            with self.assertRaises(PermissionError):
                fsutil._rename_with_retry(Path("a"), Path("b"))


class ManifestTest(unittest.TestCase):
    def test_roundtrip(self) -> None:
        from cs2sync import manifest as manifest_mod

        with temp_dir() as root:
            path = root / "manifest.json"
            fp = Fingerprint("a" * 64, {"x": "y"}, {}, 3)
            item = manifest_mod.Manifest.from_fingerprint(fp, date="2026-10-07", note="n")
            manifest_mod.save(path, item)
            loaded = manifest_mod.load(path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.fingerprint, "a" * 64)
            self.assertEqual(loaded.note, "n")
            self.assertEqual(loaded.files, {"x": "y"})

    def test_reject_invalid(self) -> None:
        from cs2sync import manifest as manifest_mod

        with temp_dir() as root:
            path = root / "manifest.json"
            path.write_text(json.dumps({"fingerprint": "not-a-hash"}), encoding="utf-8")
            self.assertIsNone(manifest_mod.load(path))


class OpenerTest(unittest.TestCase):
    """打开 userdata / 账号 730，便于确认是否写入成功。"""

    @staticmethod
    def _app(userdata: Path):
        from types import SimpleNamespace

        from cs2sync.fingerprint import empty_fingerprint

        return SimpleNamespace(
            config=SimpleNamespace(
                userdata=userdata,
                show_persona=True,
                show_account_name=True,
                show_steam_id=False,
            ),
            base_fingerprint=empty_fingerprint,
            base_schema=lambda: None,
            compute=lambda folder, schema=None: empty_fingerprint(),
        )

    def test_open_folder_missing_path(self) -> None:
        with temp_dir() as root:
            self.assertFalse(opener.open_folder(root / "不存在"))

    def test_account_folder_prefers_730(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            (userdata / "222").mkdir()
            self.assertEqual(opener.account_folder(userdata, "111"), userdata / "111/730")
            self.assertEqual(opener.account_folder(userdata, "222"), userdata / "222")
            self.assertIsNone(opener.account_folder(userdata, "333"))

    def test_open_userdata_account(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            calls: list[Path] = []
            app = self._app(userdata)
            with mock.patch.object(opener, "open_folder", side_effect=lambda p: calls.append(p) or True):
                self.assertEqual(opener.open_userdata(app, "111"), 0)
            self.assertEqual(calls, [userdata / "111/730"])

    def test_open_userdata_then_pick_account_by_number(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            write(userdata / "111/730/[2026-10-07]最后一次变更730(说明).txt", "")
            calls: list[Path] = []
            app = self._app(userdata)
            with mock.patch.object(opener, "open_folder", side_effect=lambda p: calls.append(p) or True), \
                 mock.patch.object(opener.ui, "ask", return_value="1"), \
                 mock.patch.object(opener.ui, "input_exhausted", return_value=False), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(opener.open_userdata(app, ask=True), 0)
            # 菜单里输入编号时直接打开该账号的 730，不再先打开 userdata
            self.assertEqual(calls, [userdata / "111/730"])

    def test_open_userdata_ask_zero_opens_root(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            calls: list[Path] = []
            app = self._app(userdata)
            with mock.patch.object(opener, "open_folder", side_effect=lambda p: calls.append(p) or True), \
                 mock.patch.object(opener.ui, "ask", return_value="0"), \
                 mock.patch.object(opener.ui, "input_exhausted", return_value=False), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(opener.open_userdata(app, ask=True), 0)
            self.assertEqual(calls, [userdata])

    def test_open_userdata_ask_empty_cancels(self) -> None:
        with temp_dir() as root:
            userdata = root / "userdata"
            (userdata / "111/730").mkdir(parents=True)
            calls: list[Path] = []
            app = self._app(userdata)
            with mock.patch.object(opener, "open_folder", side_effect=lambda p: calls.append(p) or True), \
                 mock.patch.object(opener.ui, "ask", return_value=""), \
                 mock.patch.object(opener.ui, "input_exhausted", return_value=False), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(opener.open_userdata(app, ask=True), 0)
            self.assertEqual(calls, [])

    def test_open_userdata_without_configured_path(self) -> None:
        from types import SimpleNamespace

        app = SimpleNamespace(config=SimpleNamespace(userdata=None))
        self.assertEqual(opener.open_userdata(app), 1)


class AfterSyncTipTest(unittest.TestCase):
    """同步后必须提醒：启动游戏确认生效，没生效说明被云同步覆盖。"""

    def _text(self, *, force: bool) -> str:
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            sync.print_after_sync_tip(force=force)
        return buffer.getvalue()

    def test_normal_sync_tip(self) -> None:
        text = self._text(force=False)
        self.assertIn("启动 CS2", text)
        self.assertIn("云同步覆盖", text)
        self.assertIn("再同步一次", text)

    def test_force_sync_tip(self) -> None:
        text = self._text(force=True)
        self.assertIn("启动 CS2", text)
        self.assertIn("回退模式", text)


class MenuTest(unittest.TestCase):
    def test_menu_has_open_entry(self) -> None:
        from cs2sync import menu

        keys = {key for key, _, _ in menu.MENU_ITEMS}
        self.assertIn("O", keys)


if __name__ == "__main__":
    unittest.main()



