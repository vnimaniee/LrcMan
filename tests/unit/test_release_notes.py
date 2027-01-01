"""Unit tests for the release notes script used by the release workflow."""

from __future__ import annotations

import importlib.util
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "release_notes.py"
_spec = importlib.util.spec_from_file_location("release_notes", _SCRIPT)
assert _spec is not None and _spec.loader is not None
release_notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_notes)


def test_changelog_sections_become_markdown() -> None:
    message = """Release v1.0.0: summary

Changelog since v0.9.0

Added:
- First item that is
  wrapped
- Second item

Fixed:
- A bug

Co-Authored-By: Someone <someone@example.com>
"""
    assert release_notes.build_release_notes(message) == (
        "### Added\n\n- First item that is wrapped\n- Second item\n\n"
        "### Fixed\n\n- A bug"
    )


def test_message_without_changelog_gives_no_notes() -> None:
    assert release_notes.build_release_notes("Fix a typo\n\n- detail\n") == ""
