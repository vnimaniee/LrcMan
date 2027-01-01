"""Shared pytest fixtures for lrcman tests."""

from __future__ import annotations

import pytest

from lrcman.ui import styles


@pytest.fixture(autouse=True)
def _default_accent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep colors independent of the host accent and of other tests."""
    monkeypatch.setattr(styles, "detect_system_accent", lambda _app=None: None)
    styles.set_accent_color(styles.DEFAULT_ACCENT)
