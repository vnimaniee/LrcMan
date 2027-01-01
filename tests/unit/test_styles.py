"""Unit tests for accent color resolution and palette derivation."""

from __future__ import annotations

import pytest

from lrcman.core.settings import ACCENT_PRESETS
from lrcman.ui import styles


def test_resolve_accent_color(monkeypatch: pytest.MonkeyPatch) -> None:
    assert styles.resolve_accent_color("teal") == ACCENT_PRESETS["teal"]
    assert styles.resolve_accent_color("#123456") == "#123456"
    # Without an OS accent, auto falls back to blue.
    assert styles.resolve_accent_color("auto") == ACCENT_PRESETS["blue"]
    monkeypatch.setattr(styles, "detect_system_accent", lambda _app=None: "#744da9")
    assert styles.resolve_accent_color("auto") == "#744da9"
    assert styles._abgr_to_hex(0xFFA94D74) == "#744da9"


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize(
    "accent", [*ACCENT_PRESETS.values(), "#ffff00", "#ffffff", "#000000", "#00008b"]
)
def test_accent_tokens_stay_readable(mode: str, accent: str) -> None:
    styles.set_accent_color(accent)
    p = styles.get_theme_palette(mode)
    assert styles.contrast_ratio(p.accent, p.bg) >= 4.5
    assert styles.contrast_ratio(p.accent, p.accent_soft) >= 4.5
    assert styles.contrast_ratio(p.lyric_word_sung, p.lyric_active_bg) >= 4.5
    assert (
        styles.contrast_ratio(p.lyric_word_current_fg, p.lyric_word_current_bg) >= 4.5
    )
