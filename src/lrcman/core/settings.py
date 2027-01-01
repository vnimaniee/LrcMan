"""Persistent user settings stored in an OS-standard writable directory."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import re
import sys

DEFAULT_PROVIDER_IDS: tuple[str, ...] = (
    "lrclib",
    "amll_ttml",
    "netease",
    "qqmusic",
    "musixmatch",
)


# Accent presets selectable by id; "auto" follows the OS accent color instead.
ACCENT_PRESETS: dict[str, str] = {
    "blue": "#2563eb",
    "teal": "#0d9488",
    "green": "#16a34a",
    "orange": "#ea580c",
    "red": "#dc2626",
    "pink": "#db2777",
    "purple": "#7c3aed",
    "gray": "#64748b",
}


def normalize_accent_preference(value: object) -> str:
    """Return a valid accent preference: 'auto', a preset id, or '#rrggbb'."""
    text = str(value).strip().lower()
    if text in ACCENT_PRESETS or re.fullmatch(r"#[0-9a-f]{6}", text):
        return text
    return "auto"


def get_config_dir(app_name: str = "lrcman") -> Path:
    """Return a writable OS-standard directory for user configuration."""
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        if appdata:
            return Path(appdata) / app_name
        return Path.home() / "AppData" / "Roaming" / app_name
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / app_name
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / app_name
    return Path.home() / ".config" / app_name


@dataclass
class AppSettings:
    """User preferences persisted across application restarts."""

    language: str = "auto"
    theme: str = "auto"
    accent_color: str = "auto"
    apply_sidecar: bool = True
    sidecar_format: str = "auto"
    apply_embed: bool = True
    embed_format: str = "auto"
    preview_word_wrap: bool = False
    use_free_query: bool = False
    debug_logging: bool = False
    word_sync_engine: str = "vocalrc"
    enabled_providers: list[str] = field(
        default_factory=lambda: list(DEFAULT_PROVIDER_IDS)
    )
    last_open_dir: str = ""

    @classmethod
    def load(cls, path: Path | None = None) -> AppSettings:
        """Load settings from JSON, falling back to defaults on missing/corrupt data."""
        config_path = path if path is not None else get_config_dir() / "settings.json"
        if not config_path.is_file():
            return cls()
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            return cls()
        if not isinstance(raw, dict):
            return cls()

        defaults = cls()
        language = str(raw.get("language", defaults.language))
        if language not in ("auto", "en", "ko"):
            language = "auto"

        theme = str(raw.get("theme", defaults.theme))
        if theme not in ("auto", "light", "dark"):
            theme = "auto"

        sidecar_format = str(raw.get("sidecar_format", defaults.sidecar_format))
        if sidecar_format not in ("auto", "ttml", "elrc", "lrc"):
            sidecar_format = "auto"

        embed_format = str(raw.get("embed_format", defaults.embed_format))
        if embed_format not in ("auto", "elrc", "lrc", "plain"):
            embed_format = "auto"

        raw_providers = raw.get("enabled_providers")
        if isinstance(raw_providers, list):
            providers = [str(p) for p in raw_providers if isinstance(p, str)]
        else:
            providers = list(DEFAULT_PROVIDER_IDS)

        return cls(
            language=language,
            theme=theme,
            accent_color=normalize_accent_preference(
                raw.get("accent_color", defaults.accent_color)
            ),
            apply_sidecar=bool(raw.get("apply_sidecar", defaults.apply_sidecar)),
            sidecar_format=sidecar_format,
            apply_embed=bool(raw.get("apply_embed", defaults.apply_embed)),
            embed_format=embed_format,
            preview_word_wrap=bool(
                raw.get("preview_word_wrap", defaults.preview_word_wrap)
            ),
            use_free_query=bool(
                raw.get("use_free_query", defaults.use_free_query)
            ),
            debug_logging=bool(
                raw.get("debug_logging", defaults.debug_logging)
            ),
            word_sync_engine=str(
                raw.get("word_sync_engine", defaults.word_sync_engine)
            ),
            enabled_providers=providers,
            last_open_dir=str(raw.get("last_open_dir", "")),
        )

    def save(self, path: Path | None = None) -> Path:
        """Persist settings as UTF-8 JSON and return the written path."""
        config_path = path if path is not None else get_config_dir() / "settings.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return config_path
