#!/usr/bin/env python3
"""把程序打包成单文件 .pyz（只用标准库，无需第三方工具）。

用法：
    python tools/build_pyz.py
产物：
    dist/一键替换.pyz
运行：
    python dist/一键替换.pyz
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "dist" / "一键替换.pyz"


def build() -> Path:
    if sys.version_info < (3, 10):
        raise SystemExit("需要 Python 3.10 或更高版本")
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    if TARGET.exists():
        TARGET.unlink()

    sources = sorted((ROOT / "cs2sync").rglob("*.py"))
    with zipfile.ZipFile(TARGET, "w", zipfile.ZIP_DEFLATED) as archive:
        # zipapp 约定：压缩包根目录的 __main__.py 是入口
        archive.writestr("__main__.py", (ROOT / "main.py").read_text(encoding="utf-8"))
        for path in sources:
            archive.write(path, path.relative_to(ROOT).as_posix())
    return TARGET


if __name__ == "__main__":
    target = build()
    print(f"已生成：{target}（{target.stat().st_size / 1024:.1f} KB）")
    print(f'运行：python "{target}"')

