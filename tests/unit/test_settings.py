"""Unit tests for persistent AppSettings load/save behavior."""

from __future__ import annotations

from pathlib import Path

from lrcman.core.settings import AppSettings


def test_settings_save_and_reload(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    original = AppSettings(
        language="ko",
        apply_sidecar=True,
        sidecar_format="ttml",
        apply_embed=False,
        embed_format="lrc",
        preview_word_wrap=True,
        use_free_query=True,
        debug_logging=True,
        enabled_providers=["lrclib", "netease"],
        last_open_dir="C:/Music",
    )
    original.save(cfg)

    loaded = AppSettings.load(cfg)
    assert loaded == original


def test_settings_corrupt_or_missing_returns_defaults(tmp_path: Path) -> None:
    missing = AppSettings.load(tmp_path / "missing.json")
    assert missing.language == "auto"
    assert missing.apply_sidecar is True
    assert missing.apply_embed is True
    assert missing.preview_word_wrap is False
    assert missing.use_free_query is False
    assert missing.debug_logging is False

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    recovered = AppSettings.load(corrupt)
    assert recovered.language == "auto"
