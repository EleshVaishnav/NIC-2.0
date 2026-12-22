"""Lightweight zero-dependency arrow-key terminal selector for Parmana."""

from __future__ import annotations

import os
import shutil
import sys
from typing import Callable, Optional, Sequence, Tuple

OptionItem = Tuple[str, str]  # (value, display_label)


def read_key_posix(fd: int) -> str:
    """Read one keypress (including ANSI arrow sequences) from a raw TTY fd."""
    ch = os.read(fd, 1)
    if ch in (b"\r", b"\n"):
        return "ENTER"
    if ch == b"\x03":
        return "CTRL_C"
    if ch == b"\x1b":
        # Check for ANSI CSI / SS3 arrow sequence without blocking indefinitely
        import select
        if select.select([fd], [], [], 0.03)[0]:
            ch2 = os.read(fd, 1)
            if ch2 in (b"[", b"O") and select.select([fd], [], [], 0.03)[0]:
                ch3 = os.read(fd, 1)
                if ch3 == b"A":
                    return "UP"
                if ch3 == b"B":
                    return "DOWN"
        return "ESC"
    if ch in (b"k", b"K"):
        return "UP"
    if ch in (b"j", b"J"):
        return "DOWN"
    if ch in (b"q", b"Q"):
        return "ESC"
    return ch.decode("utf-8", errors="ignore")


def _read_key_windows() -> str:
    import msvcrt

    ch = msvcrt.getwch()
    if ch in ("\r", "\n"):
        return "ENTER"
    if ch == "\x03":
        return "CTRL_C"
    if ch == "\x1b":
        return "ESC"
    if ch in ("\x00", "\xe0"):
        code = msvcrt.getwch()
        if code == "H":
            return "UP"
        if code == "P":
            return "DOWN"
        return ""
    if ch in ("k", "K"):
        return "UP"
    if ch in ("j", "J"):
        return "DOWN"
    if ch in ("q", "Q"):
        return "ESC"
    return ch


def compute_window(index: int, total: int, max_visible: int) -> tuple[int, int]:
    """Compute [start, end) slice for scrollable option lists."""
    if total <= max_visible:
        return 0, total
    half = max_visible // 2
    start = max(0, index - half)
    end = start + max_visible
    if end > total:
        end = total
        start = max(0, end - max_visible)
    return start, end


def select_option(
    title: str,
    options: Sequence[OptionItem],
    *,
    max_visible: int = 10,
    key_reader: Optional[Callable[[], str]] = None,
    stream=None,
) -> Optional[str]:
    """
    Display an interactive arrow-key selector and return the chosen value,
    or None if cancelled / non-interactive.
    """
    if not options:
        return None

    out = stream or sys.stdout
    if key_reader is None and not (sys.stdin.isatty() and out.isatty()):
        return None

    idx = 0
    total = len(options)
    rendered_lines = 0

    def _fit(text: str, limit: int) -> str:
        return text if len(text) <= limit else text[: max(1, limit - 1)] + "…"

    def _render() -> int:
        nonlocal rendered_lines
        cols = max(36, shutil.get_terminal_size((80, 24)).columns - 1)
        if rendered_lines > 0:
            out.write(f"\x1b[{rendered_lines}A\r\x1b[J")

        start, end = compute_window(idx, total, max_visible)
        header = _fit(f"{title} (↑/↓ move, Enter select, Esc cancel)", cols)
        lines: list[str] = [f"\x1b[1m{header}\x1b[0m"]
        if start > 0:
            lines.append(f"  \x1b[2m↑ {start} more\x1b[0m")
        for i in range(start, end):
            _, label = options[i]
            trimmed = _fit(label, cols - 4)
            if i == idx:
                lines.append(f"  \x1b[32;1m❯ {trimmed}\x1b[0m")
            else:
                lines.append(f"    \x1b[2m{trimmed}\x1b[0m")
        if end < total:
            lines.append(f"  \x1b[2m↓ {total - end} more\x1b[0m")

        out.write("\r\n".join(lines) + "\r\n")
        out.flush()
        rendered_lines = len(lines)
        return rendered_lines

    def _clear() -> None:
        nonlocal rendered_lines
        if rendered_lines > 0:
            out.write(f"\x1b[{rendered_lines}A\r\x1b[J")
            out.flush()
            rendered_lines = 0

    def _run_loop(read_fn: Callable[[], str]) -> Optional[str]:
        nonlocal idx
        out.write("\x1b[?25l")
        try:
            _render()
            while True:
                key = read_fn()
                if key == "UP":
                    idx = (idx - 1) % total
                    _render()
                elif key == "DOWN":
                    idx = (idx + 1) % total
                    _render()
                elif key == "ENTER":
                    _clear()
                    return options[idx][0]
                elif key in ("ESC", "CTRL_C"):
                    _clear()
                    return None
        finally:
            out.write("\x1b[?25h")
            out.flush()

    if key_reader is not None:
        return _run_loop(key_reader)

    if os.name == "nt":
        return _run_loop(_read_key_windows)

    import termios
    import tty

    fd = sys.stdin.fileno()
    old_attrs = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        return _run_loop(lambda: read_key_posix(fd))
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_attrs)
