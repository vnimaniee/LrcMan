"""Application entry point for both module execution and PyInstaller bundle."""

from __future__ import annotations

import argparse
import ctypes
import logging
from pathlib import Path
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from lrcman import __version__
from lrcman.core.logging_config import configure_logging, shutdown_logging
from lrcman.core.settings import AppSettings
from lrcman.i18n.translator import Translator, detect_system_language
from lrcman.services.alignment.registry import create_default_engine_registry
from lrcman.ui.main_window import MainWindow, load_app_icon
from lrcman.ui.styles import (
    apply_app_theme,
    resolve_accent_color,
    resolve_theme_mode,
    set_accent_color,
)


def _configure_windows_app_id() -> None:
    """Assign an explicit Windows AppUserModelID so taskbar shows the LrcMan icon."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LrcMan.App")
    except Exception:
        pass


def _word_sync_engines_work() -> bool:
    """Return True if the inference libraries were packaged completely."""
    try:
        for engine in create_default_engine_registry().list_engines():
            engine.check_runtime()
    except Exception:
        logging.getLogger("lrcman").exception("A word sync engine cannot run")
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    """Start the LrcMan GUI application."""
    raw_args = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Open the main window briefly, check bundled libraries, and exit.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable verbose debug logging to console and rotating log file.",
    )
    parser.add_argument(
        "--log-file",
        type=str,
        default=None,
        help="Write debug logs to a specific file path (implies --debug).",
    )
    known, qt_args = parser.parse_known_args(raw_args)

    settings = AppSettings.load()
    custom_log_file = Path(known.log_file) if known.log_file else None
    cli_debug = bool(known.debug or custom_log_file is not None)
    effective_debug = bool(settings.debug_logging or cli_debug)
    configure_logging(effective_debug, log_file=custom_log_file)

    try:
        _configure_windows_app_id()
        app = QApplication([sys.argv[0], *qt_args])
        app.setApplicationName("LrcMan")
        app.setApplicationVersion(__version__)
        app.setApplicationDisplayName(f"LrcMan v{__version__}")
        app.setWindowIcon(load_app_icon())
        set_accent_color(resolve_accent_color(settings.accent_color, app))
        apply_app_theme(app, resolve_theme_mode(settings.theme, app))

        language = (
            detect_system_language()
            if settings.language == "auto"
            else settings.language
        )
        translator = Translator(language=language)
        window = MainWindow(
            translator,
            settings=settings,
            debug_logging_active=effective_debug,
            log_file=custom_log_file,
            confirm_on_close=not known.smoke_test,
        )
        window.show()

        if known.smoke_test:
            QTimer.singleShot(200, app.quit)

        exit_code = app.exec()
        if known.smoke_test and not _word_sync_engines_work():
            exit_code = 1
        return exit_code
    finally:
        shutdown_logging()


if __name__ == "__main__":
    raise SystemExit(main())
