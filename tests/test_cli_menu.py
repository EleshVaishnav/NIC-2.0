"""Tests for core.cli_menu arrow-key navigation and viewport scrolling."""

import io

from core.cli_menu import compute_window, select_option


def test_compute_window_scrolls_cleanly():
    assert compute_window(0, 5, 10) == (0, 5)
    assert compute_window(0, 20, 6) == (0, 6)
    assert compute_window(10, 20, 6) == (7, 13)
    assert compute_window(19, 20, 6) == (14, 20)


def test_select_option_navigates_with_arrows_and_selects():
    keys = iter(["DOWN", "DOWN", "UP", "ENTER"])
    buf = io.StringIO()
    choice = select_option(
        "Pick provider",
        [("openai", "openai"), ("anthropic", "anthropic"), ("groq", "groq")],
        key_reader=lambda: next(keys),
        stream=buf,
    )
    assert choice == "anthropic"


def test_select_option_cancels_on_esc():
    keys = iter(["DOWN", "ESC"])
    buf = io.StringIO()
    choice = select_option(
        "Pick task",
        [("code", "code"), ("fast", "fast")],
        key_reader=lambda: next(keys),
        stream=buf,
    )
    assert choice is None
