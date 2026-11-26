"""设置指纹：只比较「设置项的值」，不比较文件字节。

为什么不能直接哈希文件：
- 每次进游戏/游戏更新，CS2 都会往 730 里补新设置项（例如新 convar），
  字节级哈希必然变化，但用户其实什么都没改；
- 玩家名（name）、上次玩的地图/阵营（player_teamplayedlast）、视频配置版本号
  （Version）这些东西本来就会变，不属于要同步的设置。

所以这里把 730 里的 KeyValues 文本解析成「路径 + 值」：
    config/convars/sensitivity = 1.52
    config/bindings/i = +radialradio
再丢掉易变键（volatile_keys），只保留基准里存在的键（额外的键视为游戏新增，忽略）。
这样“被云同步改坏”和“游戏自己动了点东西”就能区分开。
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

_CHUNK = 1024 * 1024
_CACHE_DIRS = {"cache", "csgo_cache"}

#: 不属于“设置”、每次进游戏/更新都可能变动的键（按最后一段比较，忽略大小写）。
DEFAULT_VOLATILE_KEYS = [
    "name",                  # 玩家名
    "player_teamplayedlast",  # 上次玩的阵营
    "version",               # cs2_video.txt 的配置版本号
]

#: KeyValues 分词：带引号的字符串，或花括号。
_TOKEN_RE = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])', re.DOTALL)


# --------------------------------------------------------------------------
# 通配符
# --------------------------------------------------------------------------
def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """把 glob 转正则：** 跨目录，* 不跨目录。"""
    pattern = pattern.replace("\\", "/").strip()
    out: list[str] = []
    i = 0
    length = len(pattern)
    while i < length:
        char = pattern[i]
        if char == "*":
            if pattern[i : i + 2] == "**":
                if pattern[i + 2 : i + 3] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
            else:
                out.append("[^/]*")
                i += 1
        elif char == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(char))
            i += 1
    return re.compile("".join(out) + r"\Z", re.IGNORECASE)


def matches(relative: str, pattern: str) -> bool:
    """判断相对路径（正斜杠）是否匹配某个 glob。"""
    return bool(_glob_to_regex(pattern).match(relative))


def _any_match(relative: str, patterns: list[str]) -> bool:
    return any(matches(relative, pattern) for pattern in patterns)


# --------------------------------------------------------------------------
# 数据结构
# --------------------------------------------------------------------------
@dataclass
class Fingerprint:
    """一次目录扫描的结果。"""

    digest: str
    files: dict[str, str] = field(default_factory=dict)  # 相对路径 -> 该文件设置项的哈希
    pairs: dict[str, dict[str, str]] = field(default_factory=dict)  # 相对路径 -> {路径: 值}
    total_bytes: int = 0

    @property
    def file_count(self) -> int:
        return len(self.files)

    @property
    def key_count(self) -> int:
        return sum(len(pairs) for pairs in self.pairs.values())

    @property
    def short(self) -> str:
        return self.digest[:12]

    @property
    def is_empty(self) -> bool:
        return not self.files


@dataclass
class Diff:
    """两个指纹之间的差异（按文件汇总）。"""

    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)

    @property
    def is_same(self) -> bool:
        return not (self.added or self.removed or self.changed)

    @property
    def total(self) -> int:
        return len(self.added) + len(self.removed) + len(self.changed)

    def summary(self, limit: int = 5) -> str:
        if self.is_same:
            return "内容一致"
        parts: list[str] = []
        if self.changed:
            parts.append(f"改动 {len(self.changed)} 个（{', '.join(self.changed[:limit])}）")
        if self.added:
            parts.append(f"新增 {len(self.added)} 个（{', '.join(self.added[:limit])}）")
        if self.removed:
            parts.append(f"缺失 {len(self.removed)} 个（{', '.join(self.removed[:limit])}）")
        return "；".join(parts)


def empty_fingerprint() -> Fingerprint:
    return Fingerprint(hashlib.sha256(b"").hexdigest(), {}, {}, 0)


def diff(old: Fingerprint | None, new: Fingerprint | None) -> Diff:
    old = old or empty_fingerprint()
    new = new or empty_fingerprint()
    result = Diff()
    for relative, digest in new.files.items():
        if relative not in old.files:
            result.added.append(relative)
        elif old.files[relative] != digest:
            result.changed.append(relative)
    for relative in old.files:
        if relative not in new.files:
            result.removed.append(relative)
    result.added.sort()
    result.removed.sort()
    result.changed.sort()
    return result


def schema_of(fingerprint: Fingerprint) -> dict[str, set[str]]:
    """从基准指纹提取“比较范围”：每个文件里有哪些设置项。"""
    return {relative: set(pairs) for relative, pairs in fingerprint.pairs.items() if pairs}


# --------------------------------------------------------------------------
# KeyValues 解析
# --------------------------------------------------------------------------
def parse_pairs(text: str, volatile_keys: set[str]) -> dict[str, str]:
    """把 KeyValues 文本解析成 {路径/键: 值}，并丢掉易变键。

    路径会带上外层段落名，避免不同段落里同名键（如 LoadoutFavorites 的 "0"）互相覆盖。
    解析不出任何键值对时返回空字典，调用方会退化为整文件哈希。
    """
    tokens: list[tuple[str, str]] = []
    for match in _TOKEN_RE.finditer(text):
        if match.group(1) is not None:
            tokens.append(("str", match.group(1)))
        else:
            tokens.append(("brace", match.group(2)))

    pairs: dict[str, str] = {}
    stack: list[str] = []
    index = 0
    total = len(tokens)
    while index < total:
        kind, value = tokens[index]
        if kind == "brace":
            if value == "{":
                stack.append("?")
            elif stack:
                stack.pop()
            index += 1
            continue

        nxt = tokens[index + 1] if index + 1 < total else None
        if nxt is not None and nxt[0] == "brace" and nxt[1] == "{":
            stack.append(value)
            index += 2
            continue
        if nxt is not None and nxt[0] == "str":
            path = "/".join(stack + [value])
            if value.strip().lower() not in volatile_keys:
                pairs[path] = nxt[1]
            index += 2
            continue
        index += 1
    return pairs


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _hash_pairs(pairs: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for key in sorted(pairs):
        digest.update(key.encode("utf-8"))
        digest.update(b"\0")
        digest.update(pairs[key].encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


# --------------------------------------------------------------------------
# 扫描与哈希
# --------------------------------------------------------------------------
def iter_files(folder: Path, *, exclude: list[str] | None = None) -> list[Path]:
    """递归列出目录内文件（跳过 cache 目录与符号链接）。"""
    exclude = exclude or []
    result: list[Path] = []
    if not folder.is_dir():
        return result
    for current, dirnames, filenames in os.walk(folder, followlinks=False):
        dirnames[:] = [name for name in dirnames if name.lower() not in _CACHE_DIRS]
        current_path = Path(current)
        for name in filenames:
            path = current_path / name
            try:
                relative = path.relative_to(folder).as_posix()
            except ValueError:
                continue
            if exclude and _any_match(relative, exclude):
                continue
            result.append(path)
    result.sort(key=lambda p: p.as_posix().lower())
    return result


def select_key_files(folder: Path, include: list[str], exclude: list[str]) -> tuple[list[Path], bool]:
    """挑出参与指纹的文件；返回 (文件列表, 是否回退到全目录)。"""
    all_files = iter_files(folder, exclude=exclude)
    if not include:
        return all_files, False
    key_files = [
        path
        for path in all_files
        if _any_match(path.relative_to(folder).as_posix(), include)
    ]
    if key_files:
        return key_files, False
    # 一个都没匹配上（例如用户自定义了目录结构），退回全目录，避免指纹恒为空
    return all_files, bool(all_files)


def _is_marker_file(path: Path, folder: Path) -> bool:
    """730 顶层的标记 txt 不参与指纹（它只记录日期/说明，不是设置）。"""
    if path.parent != folder:
        return False
    from . import markers  # 局部导入，避免模块循环

    return markers.is_marker_name(path.name)


def compute(
    folder: Path,
    include: list[str],
    exclude: list[str],
    *,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> Fingerprint:
    """计算目录指纹。

    schema 为 None 时使用该目录自身的全部设置项（用于基准/归档自身）。
    传入 schema 时只比较 schema 里列出的键，账号里多出来的键视为游戏新增，忽略。
    """
    if not folder.is_dir():
        return empty_fingerprint()
    volatile = {key.strip().lower() for key in (volatile_keys or DEFAULT_VOLATILE_KEYS)}
    files, _ = select_key_files(folder, include, exclude)
    files = [path for path in files if not _is_marker_file(path, folder)]

    pairs_by_file: dict[str, dict[str, str]] = {}
    total = 0
    for path in files:
        relative = path.relative_to(folder).as_posix()
        try:
            size = path.stat().st_size
            raw = path.read_bytes()
        except OSError:
            continue
        total += size
        pairs = parse_pairs(_decode(raw), volatile)
        if not pairs:
            # 不是 KeyValues（或解析不出来）：退化为整文件哈希
            pairs = {"<raw>": hashlib.sha256(raw).hexdigest()}
        pairs_by_file[relative] = pairs

    if schema is not None:
        restricted: dict[str, dict[str, str]] = {}
        for relative, allowed in schema.items():
            current = pairs_by_file.get(relative)
            if not current:
                continue
            subset = {key: value for key, value in current.items() if key in allowed}
            if subset:
                restricted[relative] = subset
        pairs_by_file = restricted

    file_hashes = {relative: _hash_pairs(pairs) for relative, pairs in pairs_by_file.items()}
    return Fingerprint(_combine(pairs_by_file), file_hashes, pairs_by_file, total)


def _combine(pairs_by_file: dict[str, dict[str, str]]) -> str:
    digest = hashlib.sha256()
    for relative in sorted(pairs_by_file, key=str.lower):
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(_hash_pairs(pairs_by_file[relative]).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()
