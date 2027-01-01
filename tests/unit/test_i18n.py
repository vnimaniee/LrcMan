"""Unit tests for i18n locale detection and translation fallback."""

import json
from pathlib import Path
from string import Formatter

from lrcman.core.paths import get_resource_path
from lrcman.i18n.translator import (
    SUPPORTED_LANGUAGES,
    Translator,
    detect_system_language,
)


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


def test_catalogs_have_the_same_keys_and_placeholders() -> None:
    catalogs = [
        json.loads(get_resource_path("locales", f"{lang}.json").read_text("utf-8"))
        for lang in SUPPORTED_LANGUAGES
    ]
    for catalog in catalogs[1:]:
        assert catalog.keys() == catalogs[0].keys()
        for key, text in catalog.items():
            fields = {name for _, name, _, _ in Formatter().parse(catalogs[0][key]) if name}
            assert {name for _, name, _, _ in Formatter().parse(text) if name} == fields, key
