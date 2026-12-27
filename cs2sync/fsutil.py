"""文件操作：整目录复制/替换、安全删除、原子写入。

覆盖账号 730 采用「先复制到临时目录 → 校验 → 换名」的方式，
中途失败时账号原目录仍然完好，不会出现删到一半没内容的尴尬。
"""

from __future__ import annotations

import os
import secrets
import shutil
import stat
import time
from pathlib import Path

from . import fingerprint


def _rename_with_retry(src: Path, dst: Path, *, attempts: int = 3, delay: float = 0.2) -> None:
    """重命名；被资源管理器/杀软短暂占用时重试几次。"""
    last: OSError | None = None
    for index in range(attempts):
        try:
            src.rename(dst)
            return
        except OSError as exc:
            last = exc
            if index + 1 < attempts:
                time.sleep(delay)
    if last is not None:
        raise last


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def _remove_file(path: Path) -> None:
    """删除文件；遇到只读属性时先去掉只读再试。"""
    try:
        path.unlink()
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        path.unlink()


def safe_rmtree(path: Path) -> bool:
    """删除目录树，失败返回 False 而不抛异常（兼容只读文件与符号链接）。"""
    if not path.exists():
        return True
    if path.is_symlink() or path.is_file():
        try:
            _remove_file(path)
            return True
        except OSError:
            return False
    try:
        for current, dirnames, filenames in os.walk(path, topdown=False):
            current_path = Path(current)
            for name in filenames:
                _remove_file(current_path / name)
            for name in dirnames:
                child = current_path / name
                if child.is_symlink():
                    _remove_file(child)
                else:
                    os.rmdir(child)
    except OSError:
        pass
    try:
        os.rmdir(path)
        return True
    except OSError:
        return False


def copy_tree(src: Path, dst: Path) -> None:
    """复制整个目录到 dst（dst 可以已存在）。"""
    shutil.copytree(src, dst, dirs_exist_ok=True)


def dir_stats(path: Path) -> tuple[int, int]:
    """返回 (文件数, 总字节数)。"""
    count = 0
    total = 0
    if not path.is_dir():
        return 0, 0
    for current, dirnames, filenames in os.walk(path):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        for name in filenames:
            file_path = Path(current) / name
            count += 1
            try:
                total += file_path.stat().st_size
            except OSError:
                continue
    return count, total


def clear_readonly(root: Path) -> int:
    """把目录树里只读的文件/目录恢复为可写，返回处理数量。"""
    if not root.exists():
        return 0
    count = 0
    paths = [root]
    if root.is_dir():
        paths.extend(root.rglob("*"))
    for path in paths:
        try:
            mode = path.stat().st_mode
        except OSError:
            continue
        if mode & stat.S_IWRITE:
            continue
        try:
            os.chmod(path, mode | stat.S_IWRITE)
            count += 1
        except OSError:
            continue
    return count


def _cleanup_stale(parent: Path, name: str) -> None:
    """清理上次中断留下的 .730.new-xxx / .730.old-xxx 临时目录。"""
    for pattern in (f".{name}.new-*", f".{name}.old-*"):
        try:
            for path in parent.glob(pattern):
                safe_rmtree(path)
        except OSError:
            continue


def _skip_ignore(src: Path, skip: list[str]):
    """给 copytree 用：按相对路径的 glob 跳过文件/目录。"""

    def ignore(directory: str, names: list[str]) -> list[str]:
        ignored: list[str] = []
        for name in names:
            full = os.path.join(directory, name)
            try:
                relative = Path(os.path.relpath(full, src)).as_posix()
            except ValueError:
                continue
            if any(fingerprint.matches(relative, pattern) for pattern in skip):
                ignored.append(name)
        return ignored

    return ignore


def _restore_skipped(dst: Path, temp: Path, skip: list[str]) -> None:
    """把目标目录里被跳过的文件复制回临时目录，保证账号原有的这份不被覆盖/删除。"""
    if not dst.is_dir():
        return
    for path in dst.rglob("*"):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(dst).as_posix()
        if not any(fingerprint.matches(relative, pattern) for pattern in skip):
            continue
        target = temp / relative
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        except OSError:
            continue


def replace_tree(
    src: Path,
    dst: Path,
    *,
    verify: bool = True,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    skip: list[str] | None = None,
    drop: list[str] | None = None,
    expected_digest: str | None = None,
    schema: dict[str, set[str]] | None = None,
    volatile_keys: list[str] | None = None,
) -> int:
    """用 src 的内容整体替换 dst，返回被清掉只读属性的文件数。

    步骤：复制到同卷临时目录 → 校验指纹 → 旧目录改名备份 → 临时目录改名 → 删备份。
    任一步失败都会尽量把 dst 恢复原状。复制会保留源文件的只读属性，
    但游戏要能继续写 730，所以最后统一清掉只读。

    skip 里的文件（glob，相对 730 根）不会从 src 复制，且 dst 里原有的这份会被保留，
    既不覆盖也不删除——用于“账号保留自己这份”的文件。
    drop 里的文件同样不会从 src 复制，但 dst 里原有的也不会保留，最终就从 dst 消失了
    ——用于“重置/删除”的文件。两边冲突时 drop 优先。
    """
    if not src.is_dir():
        raise FileNotFoundError(f"源目录不存在：{src}")
    skip_patterns = [str(pattern).strip() for pattern in (skip or []) if str(pattern).strip()]
    drop_patterns = [str(pattern).strip() for pattern in (drop or []) if str(pattern).strip()]
    ignore_patterns = skip_patterns + drop_patterns
    restore_patterns = [pattern for pattern in skip_patterns if pattern not in drop_patterns]
    dst.parent.mkdir(parents=True, exist_ok=True)
    _cleanup_stale(dst.parent, dst.name)
    token = f"{os.getpid()}-{secrets.token_hex(3)}"
    temp = dst.parent / f".{dst.name}.new-{token}"
    backup = dst.parent / f".{dst.name}.old-{token}"

    safe_rmtree(temp)
    try:
        shutil.copytree(
            src, temp, ignore=_skip_ignore(src, ignore_patterns) if ignore_patterns else None
        )
        if restore_patterns:
            _restore_skipped(dst, temp, restore_patterns)
        if verify:
            only = include if include is not None else []
            skip_ = exclude if exclude is not None else []
            copied = fingerprint.compute(
                temp, only, skip_, schema=schema, volatile_keys=volatile_keys
            )
            if expected_digest and copied.digest != expected_digest:
                raise OSError(
                    "复制后指纹校验失败（可能有文件被占用或复制不完整），已保留账号原设置"
                )
        moved_old = False
        if dst.exists():
            if backup.exists():
                safe_rmtree(backup)
            try:
                _rename_with_retry(dst, backup)
            except OSError as exc:
                raise OSError(
                    "无法替换账号的 730：目录正被占用。\n"
                    f"  {dst}\n"
                    "常见原因：资源管理器打开了这个账号的 730，或它里面的 local/cfg 等子文件夹。\n"
                    "请关闭所有 userdata/730 窗口（或直接关掉资源管理器窗口）后再同步。\n"
                    f"（系统错误：{exc}）"
                ) from exc
            moved_old = True
        try:
            temp.rename(dst)
        except OSError:
            if moved_old and not dst.exists() and backup.exists():
                backup.rename(dst)
            raise
        if moved_old:
            safe_rmtree(backup)
        return clear_readonly(dst)
    finally:
        if temp.exists():
            safe_rmtree(temp)


def unique_path(parent: Path, base_name: str) -> Path:
    """避免重名：name 已存在就依次试 name_2、name_3……"""
    candidate = parent / base_name
    if not candidate.exists():
        return candidate
    for index in range(2, 1000):
        candidate = parent / f"{base_name}_{index}"
        if not candidate.exists():
            return candidate
    raise OSError(f"无法为 {base_name} 找到可用的目录名")

