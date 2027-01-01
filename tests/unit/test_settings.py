"""Unit tests for persistent AppSettings load/save behavior."""

from __future__ import annotations

from pathlib import Path

from lrcman.core.settings import AppSettings


def test_settings_save_and_reload(tmp_path: Path) -> None:
    cfg = tmp_path / "settings.json"
    original = AppSettings(
        language="ko",
        theme="dark",
        accent_color="#12ab9f",
        apply_sidecar=True,
        sidecar_format="ttml",
        apply_embed=False,
        embed_format="lrc",
        preview_word_wrap=True,
        use_free_query=True,
        debug_logging=True,
        word_sync_engine="other",
        enabled_providers=["lrclib", "netease"],
        last_open_dir="C:/Music",
    )
    original.save(cfg)

    loaded = AppSettings.load(cfg)
    assert loaded == original


def test_settings_corrupt_or_missing_returns_defaults(tmp_path: Path) -> None:
    missing = AppSettings.load(tmp_path / "missing.json")
    assert missing.language == "auto"
    assert missing.theme == "auto"
    assert missing.accent_color == "auto"
    assert missing.apply_sidecar is True
    assert missing.apply_embed is True
    assert missing.preview_word_wrap is False
    assert missing.use_free_query is False
    assert missing.debug_logging is False
    assert missing.word_sync_engine == "vocalrc"

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json", encoding="utf-8")
    recovered = AppSettings.load(corrupt)
    assert recovered.language == "auto"
    assert recovered.theme == "auto"

    invalid_theme = tmp_path / "invalid_theme.json"
    invalid_theme.write_text('{"theme": "neon"}', encoding="utf-8")
    assert AppSettings.load(invalid_theme).theme == "auto"

    accent = tmp_path / "accent.json"
    for raw, expected in (("teal", "teal"), ("#AABBCC", "#aabbcc"), ("#zzz", "auto")):
        accent.write_text(f'{{"accent_color": "{raw}"}}', encoding="utf-8")
        assert AppSettings.load(accent).accent_color == expected
