"""控制台输出与交互：颜色、标题框、表格、确认、日志。

所有面向用户的文字都集中在这里，方便统一风格，也方便以后做英文版。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Iterable, Sequence

from . import util

_CODES = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "red": "\033[31m",
    "green": "\033[32m",
    "yellow": "\033[33m",
    "blue": "\033[34m",
    "magenta": "\033[35m",
    "cyan": "\033[36m",
}

_state: dict[str, object] = {"color": False, "pause": True, "log": None, "eof": False}


# --------------------------------------------------------------------------
# 初始化
# --------------------------------------------------------------------------
def setup(*, color: bool = True, pause: bool = True, log_path: Path | None = None) -> None:
    """初始化控制台。color=False 时输出纯文本；pause=False 时不再等待回车。"""
    enable = color and _supports_color()
    if enable:
        _enable_ansi()
    _state["color"] = enable
    _state["pause"] = pause
    if log_path is not None:
        _state["log"] = log_path


def resize_console(cols: int, rows: int, *, font_size: int = 0, font: str = "") -> bool:
    """把当前 CMD 控制台窗口调整为 cols x rows 个字符（可同时设置字号/字体，启动时调用一次）。

    只在传统 Windows 控制台（conhost）有效；Windows Terminal、管道输出、
    非 Windows 系统会安静跳过并返回 False。字体设置失败时仍会调整窗口大小。
    """
    if os.name != "nt" or not sys.stdout.isatty():
        return False
    if os.environ.get("WT_SESSION"):
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        kernel32.GetStdHandle.argtypes = [ctypes.c_int]
        kernel32.GetStdHandle.restype = ctypes.c_void_p
        kernel32.GetConsoleWindow.restype = ctypes.c_void_p
        handle = kernel32.GetStdHandle(-11)
        if not handle or handle == ctypes.c_void_p(-1).value:
            return False
        if not kernel32.GetConsoleWindow():
            return False

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class SMALL_RECT(ctypes.Structure):
            _fields_ = [
                ("Left", ctypes.c_short),
                ("Top", ctypes.c_short),
                ("Right", ctypes.c_short),
                ("Bottom", ctypes.c_short),
            ]

        class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
            _fields_ = [
                ("dwSize", COORD),
                ("dwCursorPosition", COORD),
                ("wAttributes", ctypes.c_ushort),
                ("srWindow", SMALL_RECT),
                ("dwMaximumWindowSize", COORD),
            ]

        kernel32.GetConsoleScreenBufferInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO),
        ]
        kernel32.GetConsoleScreenBufferInfo.restype = ctypes.c_bool
        kernel32.SetConsoleScreenBufferSize.argtypes = [ctypes.c_void_p, COORD]
        kernel32.SetConsoleScreenBufferSize.restype = ctypes.c_bool
        kernel32.SetConsoleWindowInfo.argtypes = [
            ctypes.c_void_p,
            ctypes.c_bool,
            ctypes.POINTER(SMALL_RECT),
        ]
        kernel32.SetConsoleWindowInfo.restype = ctypes.c_bool

        # 先设置字体（字号 / 字体名），再按新字体的最大可容纳窗口重新计算尺寸
        if font_size or font:
            try:
                set_font = getattr(kernel32, "SetCurrentConsoleFontEx", None)
                if set_font is not None:

                    class CONSOLE_FONT_INFOEX(ctypes.Structure):
                        _fields_ = [
                            ("cbSize", ctypes.c_ulong),
                            ("nFont", ctypes.c_ulong),
                            ("dwFontSize", COORD),
                            ("FontFamily", ctypes.c_uint),
                            ("FontWeight", ctypes.c_uint),
                            ("FaceName", ctypes.c_wchar * 32),
                        ]

                    set_font.argtypes = [
                        ctypes.c_void_p,
                        ctypes.c_bool,
                        ctypes.POINTER(CONSOLE_FONT_INFOEX),
                    ]
                    set_font.restype = ctypes.c_bool
                    candidates: list[str] = []
                    if font:
                        candidates.append(font)
                    for name in ("SimHei", "黑体"):
                        if name not in candidates:
                            candidates.append(name)
                    size = max(8, int(font_size or 24))
                    for name in candidates:
                        font_info = CONSOLE_FONT_INFOEX()
                        font_info.cbSize = ctypes.sizeof(CONSOLE_FONT_INFOEX)
                        font_info.nFont = 0
                        font_info.dwFontSize = COORD(0, size)
                        font_info.FontFamily = 0x36  # FF_MODERN | TMPF_TRUETYPE
                        font_info.FontWeight = 400
                        font_info.FaceName = name
                        if set_font(handle, False, ctypes.byref(font_info)):
                            break
            except Exception:  # noqa: BLE001 - 字体设置失败继续调整窗口
                pass

        info = CONSOLE_SCREEN_BUFFER_INFO()
        if not kernel32.GetConsoleScreenBufferInfo(handle, ctypes.byref(info)):
            return False
        max_cols = max(20, int(info.dwMaximumWindowSize.X))
        max_rows = max(5, int(info.dwMaximumWindowSize.Y))
        cols = max(20, min(int(cols), max_cols))
        rows = max(5, min(int(rows), max_rows))
        window_cols = info.srWindow.Right - info.srWindow.Left + 1
        window_rows = info.srWindow.Bottom - info.srWindow.Top + 1
        # 先把缓冲区调到至少和当前窗口、目标一样大
        if not kernel32.SetConsoleScreenBufferSize(
            handle, COORD(max(cols, window_cols), max(rows, window_rows))
        ):
            return False
        # 再把窗口设到目标大小
        rect = SMALL_RECT(0, 0, cols - 1, rows - 1)
        if not kernel32.SetConsoleWindowInfo(handle, True, ctypes.byref(rect)):
            return False
        # 最后把缓冲区收成和窗口一样大（不留滚动条，输出自动滚屏）
        kernel32.SetConsoleScreenBufferSize(handle, COORD(cols, rows))
        return True
    except Exception:  # noqa: BLE001 - 设置窗口失败不影响正常使用
        return False


def _supports_color() -> bool:
    if os.environ.get("NO_COLOR") is not None:
        return False
    stream = sys.stdout
    if not (hasattr(stream, "isatty") and stream.isatty()):
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:  # noqa: BLE001 - 老系统或非控制台时安静降级
        return False


def _enable_ansi() -> None:
    """让 Windows 控制台解释 ANSI 转义；失败就算了。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            kernel32.SetConsoleMode(handle, mode.value | 0x0004)
    except Exception:  # noqa: BLE001
        pass


def paint(text: str, color: str, *, bold: bool = False) -> str:
    """给文本上色；未启用颜色时原样返回。"""
    if not _state["color"] or not sys.stdout.isatty():
        return text
    code = _CODES.get(color)
    if not code:
        return text
    prefix = (_CODES["bold"] if bold else "") + code
    return f"{prefix}{text}{_CODES['reset']}"


# --------------------------------------------------------------------------
# 日志
# --------------------------------------------------------------------------
def audit(message: str) -> None:
    """把关键操作追加到日志文件（不含颜色）。"""
    path = _state["log"]
    if not isinstance(path, Path):
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(f"[{util.now_str()}] {message}\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# 基础输出
# --------------------------------------------------------------------------
def say(text: str = "") -> None:
    print(text, flush=True)


def blank() -> None:
    print(flush=True)


def section(title: str, *, width: int = 62) -> None:
    """画一个带标题的分隔区。"""
    line = "─" * width
    print(paint(line, "dim"))
    print(paint(f" {title}", "cyan", bold=True))
    print(paint(line, "dim"))


def ok(text: str) -> None:
    print(f"{paint('[成功]', 'green', bold=True)} {text}", flush=True)


def info(text: str) -> None:
    print(f"{paint('[信息]', 'blue')} {text}", flush=True)


def warn(text: str) -> None:
    print(f"{paint('[注意]', 'yellow', bold=True)} {text}", flush=True)


def error(text: str) -> None:
    print(f"{paint('[错误]', 'red', bold=True)} {text}", file=sys.stderr, flush=True)


def step(text: str) -> None:
    print(f"{paint('›', 'green')} {text}", flush=True)


def detail(label: str, value: str) -> None:
    print(f"  {paint(util.pad(label, 10), 'dim')} {value}", flush=True)


# --------------------------------------------------------------------------
# 表格
# --------------------------------------------------------------------------
def table(
    headers: Sequence[str],
    rows: Iterable[Sequence[str]],
    *,
    aligns: Sequence[str] | None = None,
) -> None:
    """打印对齐的表格（按中文显示宽度计算）。"""
    data = [[str(cell) for cell in row] for row in rows]
    if not data:
        return
    cols = len(headers)
    align_list = list(aligns or ["left"] * cols)
    widths = [util.display_width(h) for h in headers]
    for row in data:
        for idx in range(cols):
            if idx < len(row):
                widths[idx] = max(widths[idx], util.display_width(row[idx]))

    header_line = "  ".join(util.pad(h, widths[i], "center") for i, h in enumerate(headers))
    print(paint(header_line, "cyan"))
    print(paint("  ".join("─" * w for w in widths), "dim"))
    for row in data:
        cells = [util.pad(row[i] if i < len(row) else "", widths[i], align_list[i]) for i in range(cols)]
        print("  ".join(cells))
    print(flush=True)
    total = sum(widths) + 2 * (cols - 1)
    if sys.stdout.isatty():
        try:
            window = shutil.get_terminal_size().columns
        except OSError:
            window = 0
        if window and total > window:
            warn(
                f"当前窗口 {window} 列，这个表格需要 {total} 列：标题可能显示不全或错位，"
                "把 CMD / PowerShell 窗口拉大（或最大化）即可。"
            )


# --------------------------------------------------------------------------
# 输入
# --------------------------------------------------------------------------
def _read_line(prompt: str) -> str | None:
    """读一行；输入流结束（EOF）时返回 None，避免脚本在管道里死循环。"""
    try:
        return input(prompt)
    except EOFError:
        _state["eof"] = True
        return None


def input_exhausted() -> bool:
    """输入流是否已经结束（例如用管道运行且输入用完）。"""
    return bool(_state["eof"])


def ask(prompt: str, default: str | None = None) -> str:
    """读一行输入；直接回车返回 default。"""
    suffix = f" [{default}]" if default not in (None, "") else ""
    answer = _read_line(f"{prompt}{suffix}: ")
    if answer is None:
        blank()
        return default or ""
    return answer.strip() or (default or "")


def confirm(prompt: str, *, default: bool = False) -> bool:
    """是/否确认，非法输入会重新询问；输入流结束时按“否”处理（安全优先）。"""
    hint = "[Y/N]（回车=Y）" if default else "[Y/N]（回车=N）"
    while True:
        answer = _read_line(f"{prompt} {hint}: ")
        if answer is None:
            blank()
            return False
        answer = answer.strip().lower()
        if not answer:
            return default
        if answer in ("y", "yes", "是", "确认"):
            return True
        if answer in ("n", "no", "否", "取消"):
            return False
        warn("请输入 Y 或 N。")


def choose(prompt: str, options: Sequence[str], *, default: int = 1, zero_returns: bool = False) -> int:
    """从 1..N 的列表里选一项，返回 0 基索引。

    zero_returns=True 时额外提供 ``0) 返回``，用户输入 0 返回 -1；
    default 可以设为 0，表示直接回车就返回。
    """
    for idx, option in enumerate(options, start=1):
        print(f"  {paint(str(idx), 'cyan')}) {option}")
    if zero_returns:
        print(f"  {paint('0', 'cyan')}) 返回")
    while True:
        answer = ask(prompt, str(default))
        text = answer.strip()
        if zero_returns and text == "0":
            return -1
        try:
            value = int(text)
        except ValueError:
            warn("请输入数字。")
            continue
        if 1 <= value <= len(options):
            return value - 1
        hint = f"请输入 1 到 {len(options)} 之间的数字" + ("，或 0 返回。" if zero_returns else "。")
        warn(hint)


def pause() -> None:
    """等待用户回车，便于在双击运行时看清结果。"""
    if not _state["pause"]:
        return
    _read_line("\n按回车键继续...")

