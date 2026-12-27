"""Centralized application logging configuration for desktop and CLI runs."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import tempfile
import threading

from lrcman.core.settings import get_config_dir

LOGGER_NAME = "lrcman"
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(threadName)s %(name)s: %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 3

_lock = threading.RLock()
_debug_enabled = False
_active_log_file: Path | None = None
_managed_handlers: list[logging.Handler] = []


def get_log_dir(app_name: str = "lrcman") -> Path:
    """Return the default writable directory for application log files."""
    return get_config_dir(app_name) / "logs"


def get_default_log_file(app_name: str = "lrcman") -> Path:
    """Return the default log file path inside the user config directory."""
    return get_log_dir(app_name) / "lrcman.log"


def get_active_log_file() -> Path:
    """Return the currently configured log file path (or the default path)."""
    with _lock:
        return _active_log_file if _active_log_file is not None else get_default_log_file()


def is_debug_logging_enabled() -> bool:
    """Return True when debug logging is currently active."""
    with _lock:
        return _debug_enabled


def _detach_managed_handlers_locked() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    for handler in _managed_handlers:
        logger.removeHandler(handler)
        try:
            handler.flush()
        except Exception:
            pass
        try:
            handler.close()
        except Exception:
            pass
    _managed_handlers.clear()


def configure_logging(
    debug: bool,
    *,
    log_file: Path | None = None,
    console: bool | None = None,
) -> Path | None:
    """Configure lrcman logging level and rotating file/console handlers.

    When debug is True, writes DEBUG+ records for the ``lrcman`` logger hierarchy
    to a UTF-8 rotating log file and (when available) stderr. When debug is False,
    detaches managed handlers cleanly and raises the logger level to WARNING.
    """
    global _debug_enabled, _active_log_file

    with _lock:
        _detach_managed_handlers_locked()
        logger = logging.getLogger(LOGGER_NAME)
        target_path = (
            Path(log_file)
            if log_file is not None
            else (_active_log_file or get_default_log_file())
        )
        _active_log_file = target_path

        if not debug:
            _debug_enabled = False
            logger.setLevel(logging.WARNING)
            return None

        formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)
        file_handler: RotatingFileHandler | None = None
        candidate_paths = [target_path]
        fallback_path = Path(tempfile.gettempdir()) / "lrcman" / "lrcman.log"
        if fallback_path != target_path:
            candidate_paths.append(fallback_path)

        resolved_path: Path | None = None
        for candidate in candidate_paths:
            try:
                candidate.parent.mkdir(parents=True, exist_ok=True)
                file_handler = RotatingFileHandler(
                    candidate,
                    maxBytes=LOG_MAX_BYTES,
                    backupCount=LOG_BACKUP_COUNT,
                    encoding="utf-8",
                )
                resolved_path = candidate
                break
            except OSError:
                continue

        if file_handler is not None and resolved_path is not None:
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
            _managed_handlers.append(file_handler)
            _active_log_file = resolved_path

        attach_console = (sys.stderr is not None) if console is None else console
        if attach_console and sys.stderr is not None:
            stream_handler = logging.StreamHandler(sys.stderr)
            stream_handler.setLevel(logging.DEBUG)
            stream_handler.setFormatter(formatter)
            logger.addHandler(stream_handler)
            _managed_handlers.append(stream_handler)

        logger.setLevel(logging.DEBUG)
        _debug_enabled = True
        logger.info("Debug logging enabled (log_file=%s)", resolved_path or "console-only")
        return resolved_path


def clear_log_file(log_file: Path | None = None) -> Path:
    """Truncate the log file safely, reopening active file handlers if needed."""
    with _lock:
        target_path = Path(log_file) if log_file is not None else get_active_log_file()
        was_enabled = _debug_enabled
        had_console = any(
            isinstance(h, logging.StreamHandler)
            and not isinstance(h, RotatingFileHandler)
            for h in _managed_handlers
        )
        if was_enabled:
            _detach_managed_handlers_locked()

        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text("", encoding="utf-8")

        if was_enabled:
            configure_logging(True, log_file=target_path, console=had_console)
        return target_path


def shutdown_logging() -> None:
    """Close and detach all managed logging handlers."""
    global _debug_enabled
    with _lock:
        _detach_managed_handlers_locked()
        _debug_enabled = False
        logging.getLogger(LOGGER_NAME).setLevel(logging.WARNING)
