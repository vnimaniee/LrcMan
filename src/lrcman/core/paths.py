"""Resource path resolution for both development and PyInstaller bundle runs."""

from pathlib import Path
import sys


def get_resources_root() -> Path:
    """Return the root directory containing bundled static resources."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "lrcman" / "resources"
    return Path(__file__).resolve().parent.parent / "resources"


def get_resource_path(*parts: str) -> Path:
    """Resolve a path relative to the static resources root directory."""
    return get_resources_root().joinpath(*parts)
