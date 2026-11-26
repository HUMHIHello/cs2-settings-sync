"""异常类型。"""

from __future__ import annotations


class ToolError(Exception):
    """可预期的错误：给用户看一句话，不需要堆栈。"""


class UserAbort(ToolError):
    """用户主动取消。"""


class NeedsSetup(ToolError):
    """缺少必要配置，需要先运行一次设置。"""
