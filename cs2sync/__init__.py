"""CS2 设置同步器（CS2 Settings Sync）——核心包。

把一份基准设置（设置数据/最新设置/730）同步到 Steam userdata 下所有含 730 的账号，
并把被覆盖前的旧设置按设置指纹归档，支持一次性回退。
"""

from __future__ import annotations

__version__ = "2.10.0"
APP_NAME = "CS2 设置同步器"
APP_NAME_EN = "CS2 Settings Sync"
AI_AUTHOR = "DeepSeek-V4.1-Flash"
PROJECT_TAGLINE = "多账号 730 设置的同步、归档与回退"
