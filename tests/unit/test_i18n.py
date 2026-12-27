"""Unit tests for i18n locale detection and translation fallback."""

import json
from pathlib import Path

from lrcman.i18n.translator import Translator, detect_system_language


def test_detect_system_language_supported_and_fallback() -> None:
    assert detect_system_language("ko_KR") == "ko"
    assert detect_system_language("ko-KR") == "ko"
    assert detect_system_language("Korean_Korea") == "ko"
    assert detect_system_language("en_US") == "en"
    assert detect_system_language("ja_JP") == "en"
    assert detect_system_language("") == "en"


def test_translator_loads_default_and_fallback_keys(tmp_path: Path) -> None:
    (tmp_path / "en.json").write_text(
        json.dumps({"app.title": "lrcman", "only.en": "English Only"}),
        encoding="utf-8",
    )
    (tmp_path / "ko.json").write_text(
        json.dumps({"app.title": "lrcman-ko"}),
        encoding="utf-8",
    )

    translator = Translator(language="ko", locales_dir=tmp_path)
    assert translator.language == "ko"
    assert translator.t("app.title") == "lrcman-ko"
    assert translator.t("only.en") == "English Only"
    assert translator.t("missing.key") == "missing.key"


def test_translator_unsupported_language_falls_back_to_english(tmp_path: Path) -> None:
    (tmp_path / "en.json").write_text(
        json.dumps({"app.title": "lrcman"}),
        encoding="utf-8",
    )

    translator = Translator(language="fr_FR", locales_dir=tmp_path)
    assert translator.language == "en"
    assert translator.t("app.title") == "lrcman"
