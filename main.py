#!/usr/bin/env python3
"""CS2 设置同步器（CS2 Settings Sync）—— 入口。

由 DeepSeek-V4.1-Flash 生成。

用法：
    python main.py                  进入菜单
    python main.py sync             直接同步
    python main.py sync --force     用「强制替换」回退
    python main.py status           查看状态
    python main.py doctor           体检
    python main.py --help           全部命令

只依赖 Python 3.10+ 标准库，不需要安装任何第三方包。
"""

from __future__ import annotations

import sys

MIN_VERSION = (3, 10)


def _check_python() -> None:
    if sys.version_info < MIN_VERSION:
        current = ".".join(str(part) for part in sys.version_info[:3])
        print(f"[错误] 需要 Python 3.10 或更高版本，当前是 {current}。")
        print("请从 https://www.python.org/downloads/ 安装新版 Python。")
        raise SystemExit(1)


def main() -> int:
    _check_python()
    from cs2sync.cli import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())


