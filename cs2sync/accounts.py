"""账号扫描与「多数投票」。

旧脚本靠 txt 文件名里的日期判断谁是最新，容易被手写日期和云同步污染误导。
这里改为：先算每个账号 730 的指纹，再看哪种内容在账号里出现次数最多。
被云同步覆盖过的账号通常是少数派，投票就能把它剔除。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import fingerprint, markers, paths, util
from .fingerprint import Fingerprint
from .markers import Marker


@dataclass
class Account:
    """一个 Steam 账号的 730 设置。"""

    account_id: str
    root: Path
    folder730: Path
    marker: Marker | None = None
    fp: Fingerprint | None = None
    date_from_mtime: bool = False
    error: str = ""

    @property
    def has_settings(self) -> bool:
        return self.folder730.is_dir() and self.fp is not None and not self.fp.is_empty

    @property
    def date(self) -> str:
        if self.marker and self.marker.date:
            return self.marker.date
        return ""

    @property
    def note(self) -> str:
        return self.marker.note if self.marker else ""

    @property
    def short(self) -> str:
        return self.fp.short if self.fp else "-"

    @property
    def label(self) -> str:
        text = f"{self.account_id} {util.date_label(self.date, '无日期')}"
        if self.note:
            text += f" {util.note_label(self.note)}"
        return text


def load_account(
    root: Path,
    include: list[str],
    exclude: list[str],
    *,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> Account:
    """读取单个账号目录的标记和指纹（有基准时只比较基准里的设置项）。"""
    folder730 = root / "730"
    account = Account(account_id=root.name, root=root, folder730=folder730)
    if not folder730.is_dir():
        account.error = "没有 730 文件夹"
        return account
    # 标记优先读 730 内的（新版），兼容旧版放在账号目录根下的 txt
    account.marker = markers.best_with_legacy(folder730, root)
    account.fp = fingerprint.compute(
        folder730, include, exclude, schema=schema, volatile_keys=volatile_keys
    )
    if account.fp.is_empty:
        account.error = "730 目录为空（没有可识别的设置文件）"
        return account
    if not account.marker or not account.marker.date:
        derived = markers.derive_date(folder730, include, exclude)
        if derived:
            account.date_from_mtime = True
            if account.marker is None:
                account.marker = Marker(date=derived, note="")
            else:
                account.marker.date = derived
    return account


def scan(
    userdata: Path,
    include: list[str],
    exclude: list[str],
    *,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
    on_account=None,
) -> list[Account]:
    """扫描 userdata 下所有账号目录。"""
    accounts: list[Account] = []
    for folder in paths.account_dirs(userdata):
        account = load_account(
            folder, include, exclude, schema=schema, volatile_keys=volatile_keys
        )
        accounts.append(account)
        if on_account is not None:
            on_account(account)
    return accounts


@dataclass
class VoteGroup:
    """内容相同的一组账号。"""

    digest: str
    accounts: list[Account] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.accounts)

    @property
    def representative(self) -> Account:
        """组内代表：标记日期最新；日期相同取账号 ID 最小的，保证结果稳定。"""
        newest = max((a.date for a in self.accounts), default="")
        candidates = [a for a in self.accounts if a.date == newest] or self.accounts
        return min(
            candidates,
            key=lambda a: (0, int(a.account_id)) if a.account_id.isdigit() else (1, a.account_id.lower()),
        )

    @property
    def short(self) -> str:
        return self.digest[:12]

    @property
    def date(self) -> str:
        return max((a.date for a in self.accounts if a.date), default="")

    @property
    def note(self) -> str:
        return self.representative.note


@dataclass
class VoteResult:
    """投票结果。groups 按票数从多到少排序。"""

    groups: list[VoteGroup] = field(default_factory=list)
    skipped: list[Account] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(group.count for group in self.groups)

    @property
    def winner(self) -> VoteGroup | None:
        return self.groups[0] if self.groups else None

    @property
    def tie(self) -> bool:
        return len(self.groups) > 1 and self.groups[0].count == self.groups[1].count

    @property
    def unanimous(self) -> bool:
        return len(self.groups) == 1

    def group_of(self, account: Account) -> VoteGroup | None:
        if account.fp is None:
            return None
        for group in self.groups:
            if group.digest == account.fp.digest:
                return group
        return None


def vote(accounts: Iterable[Account]) -> VoteResult:
    """按指纹给账号分组并排序。"""
    result = VoteResult()
    by_digest: dict[str, VoteGroup] = {}
    for account in accounts:
        if not account.has_settings or account.fp is None:
            result.skipped.append(account)
            continue
        group = by_digest.get(account.fp.digest)
        if group is None:
            group = VoteGroup(account.fp.digest, [])
            by_digest[account.fp.digest] = group
        group.accounts.append(account)
    result.groups = sorted(by_digest.values(), key=lambda g: (-g.count, g.digest))
    for group in result.groups:
        group.accounts.sort(key=lambda a: a.account_id)
    return result


