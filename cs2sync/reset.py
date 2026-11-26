"""重置：清空工具生成的数据，回到刚下载的状态。

三种范围：
- archives：只删归档（设置数据/旧版设置）
- state：只删配置、基准记录和日志（config.json、manifest.json、logs）
- full：设置数据下三个文件夹 + 配置 + 记录 + 日志

安全限制：
- 只删除工具目录内的路径，程序、README、dev 等一律不碰；
- 配置里指向工具目录之外的目录会被跳过并要求手动处理；
- 完全重置需要手动输入「重置」两个字确认。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from . import fsutil, ui, util

SCOPES: dict[str, str] = {
    "archives": "只清理归档（设置数据/旧版设置）",
    "state": "只清理配置与记录（config.json、manifest.json、日志）",
    "full": "完全重置（设置数据全部 + 配置 + 记录 + 日志）",
}
ORDER = ("archives", "state", "full")


@dataclass
class Target:
    """一个待删除的文件或目录。"""

    label: str
    path: Path
    is_dir: bool
    files: int = 0
    size: int = 0

    @property
    def info(self) -> str:
        if self.is_dir:
            return f"{self.files} 个文件 · {util.format_size(self.size)}"
        try:
            return util.format_size(self.path.stat().st_size)
        except OSError:
            return "-"


def _inside(root: Path, path: Path) -> bool:
    """只允许操作工具目录内的路径。"""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, ValueError):
        return False


def collect(app, scope: str) -> tuple[list[Target], list[str]]:
    """列出该范围下要删除的内容；不在工具目录内的会被跳过。"""
    candidates: list[tuple[str, Path]] = []
    if scope in ("archives", "full"):
        candidates.append(("旧版设置", app.archive_dir))
    if scope == "full":
        candidates.append(("最新设置", app.latest_dir))
        candidates.append(("强制替换", app.force_dir))
    if scope in ("state", "full"):
        candidates.append(("配置文件", app.config.path))
        candidates.append(("基准记录", app.manifest_path))
        log_path = app.config.log_path
        if log_path is not None:
            candidates.append(("日志", log_path.parent))

    targets: list[Target] = []
    skipped: list[str] = []
    seen: set[str] = set()
    for label, path in candidates:
        if not path.exists():
            continue
        key = str(path.resolve()).lower()
        if key in seen:
            continue
        seen.add(key)
        if not _inside(app.root, path):
            skipped.append(f"{label} 不在工具目录内，已跳过：{path}")
            continue
        is_dir = path.is_dir()
        files, size = fsutil.dir_stats(path) if is_dir else (0, 0)
        targets.append(Target(label, path, is_dir, files, size))
    return targets, skipped


def _print_targets(targets: list[Target]) -> None:
    ui.blank()
    for target in targets:
        ui.detail(target.label, f"{target.path}")
        ui.detail("", target.info)


def _confirm(scope: str) -> bool:
    if scope == "full":
        ui.warn("完全重置会删除「最新设置」「旧版设置」「强制替换」以及配置和日志，无法恢复。")
        answer = ui.ask("确认请输入「重置」两个字，其他任何输入都会取消", "")
        return answer.strip() == "重置"
    return ui.confirm("确认删除以上内容？", default=False)


def run(app, scope: str, *, auto: bool = False) -> bool:
    """执行重置；返回是否真的删除了东西。"""
    if scope not in SCOPES:
        ui.error(f"未知的重置范围：{scope}")
        return False
    targets, skipped = collect(app, scope)
    if not targets and not skipped:
        ui.info("没有需要清理的内容，已经是干净状态。")
        return False

    ui.section(f"重置：{SCOPES[scope]}")
    _print_targets(targets)
    for message in skipped:
        ui.warn(message)
    if not targets:
        ui.warn("没有可删除的内容。")
        return False

    if not auto and not _confirm(scope):
        ui.info("已取消，什么都没有删除。")
        return False

    removed = 0
    failed: list[Target] = []
    parents: set[Path] = set()
    for target in targets:
        if target.is_dir:
            parents.add(target.path.parent)
        ok = fsutil.safe_rmtree(target.path)
        if ok:
            removed += 1
        else:
            failed.append(target)

    # 完全重置后，顺手清掉已经空掉的父目录（比如「设置数据」）
    if scope == "full":
        for parent in parents:
            try:
                if (
                    parent.is_dir()
                    and parent != app.root
                    and parent.resolve().is_relative_to(app.root.resolve())
                    and not any(parent.iterdir())
                ):
                    parent.rmdir()
            except OSError:
                continue

    ui.blank()
    if removed:
        ui.ok(f"已删除 {removed} 项")
    for target in failed:
        ui.error(f"删除失败（可能被占用）：{target.path}")
    if removed and not failed:
        ui.info("重置完成。下次运行会重新检测 Steam 路径。")
    return removed > 0


def menu(app) -> bool:
    """菜单里的重置入口；返回是否执行了删除。"""
    ui.blank()
    ui.section("重置")
    ui.warn("以下操作会删除工具生成的数据，删除后无法恢复。")
    options = [SCOPES[scope] for scope in ORDER] + ["返回"]
    index = ui.choose("请选择重置范围", options, default=4)
    if index == len(ORDER):
        return False
    return run(app, ORDER[index])
