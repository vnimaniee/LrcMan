"""Locale detection and JSON-backed translation loader with English fallback."""

from __future__ import annotations

import json
import locale
from pathlib import Path
from typing import Iterable

from lrcman.core.paths import get_resource_path

DEFAULT_LANGUAGE = "en"
SUPPORTED_LANGUAGES: tuple[str, ...] = ("en", "ko")


def _normalize_locale_to_lang(locale_name: str | None) -> str | None:
    """Extract a lowercase ISO-639-1 language code from a locale string."""
    if not locale_name:
        return None
    normalized = locale_name.strip().lower().replace("-", "_")
    if not normalized:
        return None
    primary = normalized.split("_", 1)[0]
    if primary in ("korean", "kor"):
        return "ko"
    if primary in ("english", "eng"):
        return "en"
    return primary


def _get_os_locale_name() -> str | None:
    """Read the OS locale name, preferring Qt's normalized QLocale when available."""
    try:
        from PySide6.QtCore import QLocale

        qt_locale = QLocale.system().name()
        if qt_locale:
            return qt_locale
    except Exception:
        pass

    try:
        loc, _ = locale.getlocale()
        return loc
    except Exception:
        return None


def detect_system_language(
    locale_name: str | None = None,
    supported: Iterable[str] = SUPPORTED_LANGUAGES,
    default: str = DEFAULT_LANGUAGE,
) -> str:
    """Select a supported language from a locale name, falling back to default."""
    supported_set = set(supported)
    raw_locale = locale_name if locale_name is not None else _get_os_locale_name()
    lang = _normalize_locale_to_lang(raw_locale)
    if lang and lang in supported_set:
        return lang
    return default


class Translator:
    """Loads translation strings from JSON catalogs with fallback to English."""

    def __init__(
        self,
        language: str | None = None,
        locales_dir: Path | None = None,
    ) -> None:
        self._locales_dir = (
            locales_dir if locales_dir is not None else get_resource_path("locales")
        )
        self._fallback_catalog: dict[str, str] = self._load_catalog(DEFAULT_LANGUAGE)
        self._language = DEFAULT_LANGUAGE
        self._catalog: dict[str, str] = self._fallback_catalog

        target_language = language if language is not None else detect_system_language()
        self.set_language(target_language)

    @property
    def language(self) -> str:
        """Return the active language code."""
        return self._language

    def set_language(self, language: str) -> None:
        """Switch active language, falling back to English if unsupported."""
        normalized = _normalize_locale_to_lang(language) or DEFAULT_LANGUAGE
        if normalized not in SUPPORTED_LANGUAGES:
            normalized = DEFAULT_LANGUAGE
        self._language = normalized
        if normalized == DEFAULT_LANGUAGE:
            self._catalog = self._fallback_catalog
        else:
            self._catalog = self._load_catalog(normalized)

    def _load_catalog(self, language: str) -> dict[str, str]:
        """Load a JSON key-value catalog for the given language code."""
        path = self._locales_dir / f"{language}.json"
        if not path.is_file():
            return {}
        with path.open("r", encoding="utf-8") as fp:
            data = json.load(fp)
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items()}

    def t(self, key: str, **kwargs: object) -> str:
        """Translate a key using the active language, falling back to English."""
        template = self._catalog.get(key)
        if template is None:
            template = self._fallback_catalog.get(key, key)
        if kwargs:
            return template.format(**kwargs)
        return template
