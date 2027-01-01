"""Minimal Workspace theme tokens, dynamic QSS generation, and OS titlebar theming."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, replace
from functools import lru_cache
import os
import sys
from typing import Literal

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QFrame, QMenu, QWidget

from lrcman.core.paths import get_resource_path
from lrcman.core.settings import ACCENT_PRESETS, normalize_accent_preference

ThemeMode = Literal["light", "dark"]

DEFAULT_ACCENT = ACCENT_PRESETS["blue"]


@dataclass(frozen=True)
class ThemePalette:
    """Color token set for the Minimal Workspace desktop UI."""

    mode: ThemeMode
    bg: str
    rail_bg: str
    sub_bg: str
    input_bg: str
    border: str
    border_strong: str
    text: str
    text_muted: str
    text_faint: str
    hover: str
    pressed: str
    selection_bg: str
    selection_text: str
    primary_bg: str
    primary_hover: str
    primary_pressed: str
    primary_fg: str
    primary_disabled_bg: str
    primary_disabled_fg: str
    accent: str
    accent_soft: str
    code_bg: str
    warning_bg: str
    warning_border: str
    warning_text: str
    scrollbar_handle: str
    scrollbar_hover: str
    # Lyrics preview & karaoke colors
    lyric_canvas_bg: str
    lyric_active_bg: str
    lyric_hover_bg: str
    lyric_active_border: str
    lyric_active_text: str
    lyric_static_text: str
    lyric_past_text: str
    lyric_upcoming_text: str
    lyric_word_sung: str
    lyric_word_current_bg: str
    lyric_word_current_fg: str
    lyric_word_upcoming: str
    lyric_translation: str
    lyric_romanization: str
    player_icon: str
    player_play_bg: str
    player_play_hover: str
    player_play_icon: str


LIGHT_PALETTE = ThemePalette(
    mode="light",
    bg="#ffffff",
    rail_bg="#f7f7f8",
    sub_bg="#fafafa",
    input_bg="#ffffff",
    border="#e6e7eb",
    border_strong="#d4d4d8",
    text="#18181b",
    text_muted="#71717a",
    text_faint="#a1a1aa",
    hover="#f1f5f9",
    pressed="#e4e4e7",
    selection_bg="#eff3f8",
    selection_text="#18181b",
    primary_bg="#18181b",
    primary_hover="#27272a",
    primary_pressed="#09090b",
    primary_fg="#ffffff",
    primary_disabled_bg="#e4e4e7",
    primary_disabled_fg="#a1a1aa",
    accent="#2563eb",
    accent_soft="#eef4ff",
    code_bg="#fbfbfc",
    warning_bg="#fff7ed",
    warning_border="#fed7aa",
    warning_text="#9a3412",
    scrollbar_handle="#d4d4d8",
    scrollbar_hover="#a1a1aa",
    lyric_canvas_bg="#ffffff",
    lyric_active_bg="#f1f5f9",
    lyric_hover_bg="#f7f9fb",
    lyric_active_border="#2563eb",
    lyric_active_text="#111827",
    lyric_static_text="#18181b",
    lyric_past_text="#667085",
    lyric_upcoming_text="#98a2b3",
    lyric_word_sung="#1d4ed8",
    lyric_word_current_bg="#dbeafe",
    lyric_word_current_fg="#1e3a8a",
    lyric_word_upcoming="#94a3b8",
    lyric_translation="#71717a",
    lyric_romanization="#a1a1aa",
    player_icon="#3f3f46",
    player_play_bg="#18181b",
    player_play_hover="#27272a",
    player_play_icon="#ffffff",
)

DARK_PALETTE = ThemePalette(
    mode="dark",
    bg="#141416",
    rail_bg="#101012",
    sub_bg="#1a1a1e",
    input_bg="#18181c",
    border="#27272c",
    border_strong="#36363e",
    text="#f4f4f5",
    text_muted="#a1a1aa",
    text_faint="#71717a",
    hover="#222228",
    pressed="#2c2c34",
    selection_bg="#25252d",
    selection_text="#ffffff",
    primary_bg="#f4f4f5",
    primary_hover="#e4e4e7",
    primary_pressed="#d4d4d8",
    primary_fg="#141416",
    primary_disabled_bg="#27272c",
    primary_disabled_fg="#52525b",
    accent="#60a5fa",
    accent_soft="#1e293b",
    code_bg="#111114",
    warning_bg="#2a1c12",
    warning_border="#7c2d12",
    warning_text="#fdba74",
    scrollbar_handle="#36363e",
    scrollbar_hover="#52525b",
    lyric_canvas_bg="#141416",
    lyric_active_bg="#1f222c",
    lyric_hover_bg="#1a1b20",
    lyric_active_border="#60a5fa",
    lyric_active_text="#f4f4f5",
    lyric_static_text="#e4e4e7",
    lyric_past_text="#a1a1aa",
    lyric_upcoming_text="#52525b",
    lyric_word_sung="#60a5fa",
    lyric_word_current_bg="#1e3a5f",
    lyric_word_current_fg="#e0f2fe",
    lyric_word_upcoming="#71717a",
    lyric_translation="#a1a1aa",
    lyric_romanization="#71717a",
    player_icon="#d4d4d8",
    player_play_bg="#f4f4f5",
    player_play_hover="#e4e4e7",
    player_play_icon="#141416",
)


# Accent applied to every palette; changed through set_accent_color().
_active_accent = DEFAULT_ACCENT


def set_accent_color(accent: str) -> None:
    """Set the '#rrggbb' accent used by palettes returned from now on."""
    global _active_accent
    _active_accent = accent.lower()


def get_theme_palette(mode: str) -> ThemePalette:
    """Return the ThemePalette for 'light' or 'dark' with the active accent."""
    return _palette_with_accent("dark" if mode == "dark" else "light", _active_accent)


def _luminance(color: QColor) -> float:
    def channel(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return (
        0.2126 * channel(color.redF())
        + 0.7152 * channel(color.greenF())
        + 0.0722 * channel(color.blueF())
    )


def contrast_ratio(first: str | QColor, second: str | QColor) -> float:
    """Return the WCAG contrast ratio between two colors."""
    a, b = _luminance(QColor(first)), _luminance(QColor(second))
    return (max(a, b) + 0.05) / (min(a, b) + 0.05)


def _mix(color: QColor, other: QColor, amount: float) -> QColor:
    """Blend color toward other, where amount is the share of other (0-1)."""
    return QColor(
        round(color.red() + (other.red() - color.red()) * amount),
        round(color.green() + (other.green() - color.green()) * amount),
        round(color.blue() + (other.blue() - color.blue()) * amount),
    )


def _readable(color: QColor, background: QColor, ratio: float, toward: QColor) -> QColor:
    """Shift color toward black or white until it is readable on background."""
    for step in range(51):
        candidate = _mix(color, toward, step / 50)
        if contrast_ratio(candidate, background) >= ratio:
            return candidate
    return toward


@lru_cache(maxsize=32)
def _palette_with_accent(mode: ThemeMode, accent: str) -> ThemePalette:
    """Derive accent tokens that stay readable for any accent color."""
    base = DARK_PALETTE if mode == "dark" else LIGHT_PALETTE
    if accent == DEFAULT_ACCENT:
        return base

    color = QColor(accent)
    bg = QColor(base.bg)
    white, black = QColor("#ffffff"), QColor("#000000")
    if mode == "dark":
        soft = _mix(color, bg, 0.82)
        current_bg = _mix(color, bg, 0.65)
        main = _readable(color, soft, 5.5, white)
        sung = _readable(main, QColor(base.lyric_active_bg), 5.5, white)
        current_fg = _readable(_mix(color, white, 0.85), current_bg, 7.0, white)
    else:
        soft = _mix(color, bg, 0.92)
        current_bg = _mix(color, bg, 0.82)
        main = _readable(color, soft, 4.5, black)
        sung = _readable(main, QColor(base.lyric_active_bg), 6.0, black)
        current_fg = _readable(main, current_bg, 7.0, black)
    return replace(
        base,
        accent=main.name(),
        accent_soft=soft.name(),
        lyric_active_border=main.name(),
        lyric_word_sung=sung.name(),
        lyric_word_current_bg=current_bg.name(),
        lyric_word_current_fg=current_fg.name(),
    )


def _abgr_to_hex(value: int) -> str:
    """Convert a Windows 0xAABBGGRR color value to '#rrggbb'."""
    return f"#{value & 0xFF:02x}{value >> 8 & 0xFF:02x}{value >> 16 & 0xFF:02x}"


def detect_system_accent(app: QApplication | None = None) -> str | None:
    """Return the OS accent color as '#rrggbb', or None when there is none."""
    qapp = app if app is not None else QApplication.instance()
    if not isinstance(qapp, QApplication) or qapp.platformName() in (
        "offscreen",
        "minimal",
    ):
        return None

    if sys.platform == "win32":
        # Qt reports a shade adjusted for the OS theme, so read the base color.
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM"
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AccentColor")
                return _abgr_to_hex(int(value))
        except (OSError, TypeError, ValueError):
            return None

    # apply_app_theme() replaces the palette, so keep the original OS color.
    stored = qapp.property("lrcmanSystemAccent")
    if stored is None:
        stored = qapp.palette().accent().color().name()
        qapp.setProperty("lrcmanSystemAccent", stored)
    return str(stored)


def resolve_accent_color(preference: str, app: QApplication | None = None) -> str:
    """Resolve 'auto', a preset id, or '#rrggbb' into a concrete '#rrggbb' color."""
    normalized = normalize_accent_preference(preference)
    if normalized == "auto":
        return detect_system_accent(app) or DEFAULT_ACCENT
    return ACCENT_PRESETS.get(normalized, normalized)


def detect_system_theme(app: QApplication | None = None) -> ThemeMode:
    """Detect whether the OS currently prefers dark or light appearance."""
    qapp = app if app is not None else QApplication.instance()
    if isinstance(qapp, QApplication):
        try:
            scheme = qapp.styleHints().colorScheme()
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
            if scheme == Qt.ColorScheme.Light:
                return "light"
        except Exception:
            pass

    if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
        return "light"

    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(value) != 0 else "dark"
        except Exception:
            pass

    return "light"


def resolve_theme_mode(
    preference: str, app: QApplication | None = None
) -> ThemeMode:
    """Resolve user preference ('auto', 'light', 'dark') into a concrete ThemeMode."""
    if preference == "dark":
        return "dark"
    if preference == "light":
        return "light"
    return detect_system_theme(app)


def build_qt_palette(mode: str) -> QPalette:
    """Build a matching QPalette so native Qt widgets and dialogs align with QSS."""
    p = get_theme_palette(mode)
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p.bg))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Base, QColor(p.input_bg))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p.sub_bg))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p.sub_bg))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Text, QColor(p.text))
    pal.setColor(QPalette.ColorRole.Button, QColor(p.bg))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p.text))
    pal.setColor(QPalette.ColorRole.BrightText, QColor(p.primary_fg))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p.selection_bg))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p.selection_text))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.text_faint))
    pal.setColor(QPalette.ColorRole.Link, QColor(p.accent))
    pal.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.Text,
        QColor(p.text_faint),
    )
    pal.setColor(
        QPalette.ColorGroup.Disabled,
        QPalette.ColorRole.ButtonText,
        QColor(p.text_faint),
    )
    return pal


def _is_rounded_popup_widget(widget: QWidget) -> bool:
    """Return True for top-level popups (menus, combo popups, tooltips) needing transparent corners."""
    if isinstance(widget, QMenu):
        return True
    class_name = widget.metaObject().className()
    if isinstance(widget, QFrame) and class_name == "QComboBoxPrivateContainer":
        return True
    return class_name == "QTipLabel"


def _configure_rounded_popup(widget: QWidget) -> None:
    """Enable translucent corners and remove square OS drop shadows on popup windows."""
    if widget.isVisible():
        return
    if widget.metaObject().className() == "QComboBoxPrivateContainer":
        if widget.objectName() != "lrcmanComboPopup":
            widget.setObjectName("lrcmanComboPopup")
    flags = widget.windowFlags()
    needed_flags = (
        Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint
    )
    if (
        widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        and (flags & needed_flags) == needed_flags
    ):
        return
    widget.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    widget.setWindowFlags(flags | needed_flags)


class _RoundedPopupEventFilter(QObject):
    """Application-wide filter ensuring every QMenu/ComboBox popup has clean rounded corners."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Polish and isinstance(watched, QWidget):
            if _is_rounded_popup_widget(watched):
                _configure_rounded_popup(watched)
        return False


def _ensure_rounded_popup_filter(app: QApplication) -> None:
    """Install the rounded-popup event filter once per QApplication and update existing popups."""
    if not hasattr(app, "_lrcman_rounded_popup_filter"):
        popup_filter = _RoundedPopupEventFilter(app)
        app.installEventFilter(popup_filter)
        setattr(app, "_lrcman_rounded_popup_filter", popup_filter)

    for widget in app.allWidgets():
        if _is_rounded_popup_widget(widget):
            _configure_rounded_popup(widget)


def apply_app_theme(app: QApplication, mode: str) -> None:
    """Apply Fusion style, QPalette, and Minimal Workspace QSS to the QApplication."""
    detect_system_accent(app)  # Remember the OS accent before replacing the palette.
    _ensure_rounded_popup_filter(app)
    if app.style().objectName().lower() != "fusion":
        app.setStyle("Fusion")
    app.setPalette(build_qt_palette(mode))
    app.setStyleSheet(build_stylesheet(mode))


def apply_window_titlebar_theme(widget: QWidget, mode: str) -> None:
    """Apply immersive dark or light titlebar on Windows 10/11 when possible."""
    if sys.platform != "win32":
        return
    if not widget.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
        return
    try:
        hwnd = int(widget.winId())
        if hwnd <= 0:
            return
        value = ctypes.c_int(1 if mode == "dark" else 0)
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Windows 11 / 10 20H1+), fallback 19.
        res = dwmapi.DwmSetWindowAttribute(
            ctypes.c_void_p(hwnd),
            ctypes.c_uint(20),
            ctypes.byref(value),
            ctypes.sizeof(value),
        )
        if res != 0:
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(19),
                ctypes.byref(value),
                ctypes.sizeof(value),
            )
    except Exception:
        pass


def _icon_url(filename: str) -> str:
    """Return a QSS-safe POSIX path for a bundled UI icon asset."""
    return get_resource_path("icons", filename).as_posix()


def build_stylesheet(mode: str = "light") -> str:
    """Generate the full Minimal Workspace QSS stylesheet for 'light' or 'dark'."""
    p = get_theme_palette(mode)
    suffix = "dark" if p.mode == "dark" else "light"
    chevron_down = _icon_url(f"chevron_down_{suffix}.png")
    chevron_down_disabled = _icon_url(f"chevron_down_{suffix}_disabled.png")
    chevron_up = _icon_url(f"chevron_up_{suffix}.png")
    chevron_up_disabled = _icon_url(f"chevron_up_{suffix}_disabled.png")
    return f"""
QWidget {{
    color: {p.text};
    font-size: 9.5pt;
}}

QMainWindow, QDialog {{
    background-color: {p.bg};
}}

/* Menu Bar & Menus */
QMenuBar {{
    background-color: {p.rail_bg};
    border-bottom: 1px solid {p.border};
    padding: 2px 6px;
    spacing: 2px;
    color: {p.text_muted};
}}

QMenuBar::item {{
    padding: 4px 8px;
    border-radius: 5px;
    background: transparent;
}}

QMenuBar::item:selected {{
    background-color: {p.hover};
    color: {p.text};
}}

QMenu {{
    background-color: {p.bg};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 24px 6px 12px;
    border-radius: 5px;
    color: {p.text};
}}

QMenu::item:selected {{
    background-color: {p.hover};
}}

QMenu::item:disabled {{
    color: {p.text_faint};
}}

QMenu::separator {{
    height: 1px;
    background-color: {p.border};
    margin: 4px 6px;
}}

/* Left Slim Navigation Rail */
QFrame#navRail {{
    background-color: {p.rail_bg};
    border-right: 1px solid {p.border};
}}

QFrame#railSeparator {{
    background-color: {p.border};
    max-height: 1px;
    min-height: 1px;
}}

QToolButton#railButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 0px;
}}

QToolButton#railButton:hover {{
    background-color: {p.hover};
}}

QToolButton#railButton:pressed {{
    background-color: {p.pressed};
}}

QToolButton#railButton:disabled {{
    opacity: 0.4;
}}

/* Hairline Splitters & Panes */
QSplitter::handle {{
    background-color: {p.border};
}}

QSplitter::handle:horizontal {{
    width: 1px;
}}

QSplitter::handle:vertical {{
    height: 1px;
}}

QFrame#paneHeader {{
    background-color: {p.sub_bg};
    border-bottom: 1px solid {p.border};
}}

QLabel#paneTitle {{
    font-weight: 700;
    font-size: 9.5pt;
    color: {p.text};
}}

QLabel#paneMeta {{
    font-size: 8.5pt;
    color: {p.text_muted};
}}

QLabel#sourceBadge {{
    font-size: 8.5pt;
    font-weight: 600;
    color: {p.accent};
    background-color: {p.accent_soft};
    border-radius: 4px;
    padding: 2px 7px;
}}

QLabel#mutedLabel {{
    color: {p.text_muted};
    font-size: 9pt;
}}

QLabel#monoLabel {{
    color: {p.text_muted};
    font-family: "Consolas", "Cascadia Mono", monospace;
    font-size: 9pt;
}}

/* Minimal Underline Tabs */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid {p.border};
    background-color: {p.bg};
}}

QTabBar {{
    background-color: {p.sub_bg};
    qproperty-drawBase: 0;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {p.text_muted};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 8px 14px;
    font-weight: 600;
    font-size: 9pt;
}}

QTabBar::tab:hover {{
    color: {p.text};
}}

QTabBar::tab:selected {{
    color: {p.text};
    border-bottom: 2px solid {p.accent};
}}

/* Corner Widget in Tab Bar */
QWidget#tabCornerBar {{
    background-color: {p.sub_bg};
    border-bottom: 1px solid {p.border};
}}

/* Tables */
QTableWidget {{
    background-color: {p.bg};
    border: none;
    gridline-color: transparent;
    selection-background-color: {p.selection_bg};
    selection-color: {p.selection_text};
    outline: 0;
}}

QTableWidget#borderedTable {{
    border: 1px solid {p.border};
    border-radius: 6px;
}}

QTableWidget::item {{
    padding: 4px 8px;
    border-bottom: 1px solid {p.border};
}}

QTableWidget::item:selected {{
    background-color: {p.selection_bg};
    color: {p.selection_text};
}}

QHeaderView {{
    background-color: {p.sub_bg};
}}

QHeaderView::section {{
    background-color: {p.sub_bg};
    color: {p.text_muted};
    font-weight: 600;
    font-size: 8.5pt;
    border: none;
    border-bottom: 1px solid {p.border};
    padding: 6px 8px;
}}

QTableCornerButton::section {{
    background-color: {p.sub_bg};
    border: none;
    border-bottom: 1px solid {p.border};
}}

/* GroupBox (used in Editor Dialog sections) */
QGroupBox {{
    font-weight: 600;
    font-size: 9pt;
    color: {p.text};
    border: 1px solid {p.border};
    border-radius: 6px;
    background-color: {p.bg};
    margin-top: 10px;
    padding: 12px 8px 8px 8px;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
    color: {p.text_muted};
}}

/* Inputs, Combos & SpinBoxes */
QLineEdit {{
    background-color: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 4px 8px;
    min-height: 22px;
}}

QLineEdit:focus {{
    border-color: {p.accent};
}}

QLineEdit:disabled {{
    background-color: {p.sub_bg};
    color: {p.text_faint};
    border-color: {p.border};
}}

QComboBox {{
    combobox-popup: 0;
    background-color: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 4px 28px 4px 10px;
    min-height: 22px;
}}

QComboBox:hover {{
    border-color: {p.text_muted};
    background-color: {p.hover};
}}

QComboBox:focus, QComboBox:on {{
    border-color: {p.accent};
}}

QComboBox:disabled {{
    background-color: {p.sub_bg};
    color: {p.text_faint};
    border-color: {p.border};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 26px;
    border: none;
    background: transparent;
    border-top-right-radius: 5px;
    border-bottom-right-radius: 5px;
}}

QComboBox::down-arrow {{
    image: url("{chevron_down}");
    width: 12px;
    height: 12px;
}}

QComboBox::down-arrow:disabled {{
    image: url("{chevron_down_disabled}");
}}

QFrame#lrcmanComboPopup {{
    background-color: transparent;
    border: none;
}}

QComboBox QAbstractItemView {{
    background-color: {p.bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 8px;
    padding: 4px;
    selection-background-color: {p.selection_bg};
    selection-color: {p.selection_text};
    outline: 0;
}}

QComboBox QAbstractItemView::item {{
    min-height: 26px;
    padding: 2px 8px;
    border-radius: 5px;
}}

QSpinBox {{
    background-color: {p.input_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 6px;
    padding: 4px 24px 4px 8px;
    min-height: 22px;
}}

QSpinBox:hover {{
    border-color: {p.text_muted};
}}

QSpinBox:focus {{
    border-color: {p.accent};
}}

QSpinBox:disabled {{
    background-color: {p.sub_bg};
    color: {p.text_faint};
    border-color: {p.border};
}}

QSpinBox::up-button, QSpinBox::down-button {{
    subcontrol-origin: border;
    width: 22px;
    border: none;
    background: transparent;
}}

QSpinBox::up-button {{
    subcontrol-position: top right;
    border-top-right-radius: 5px;
}}

QSpinBox::down-button {{
    subcontrol-position: bottom right;
    border-bottom-right-radius: 5px;
}}

QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
    background-color: {p.hover};
}}

QSpinBox::up-arrow {{
    image: url("{chevron_up}");
    width: 10px;
    height: 10px;
}}

QSpinBox::down-arrow {{
    image: url("{chevron_down}");
    width: 10px;
    height: 10px;
}}

QSpinBox::up-arrow:disabled {{
    image: url("{chevron_up_disabled}");
}}

QSpinBox::down-arrow:disabled {{
    image: url("{chevron_down_disabled}");
}}

QPlainTextEdit {{
    background-color: {p.code_bg};
    color: {p.text};
    border: none;
    font-family: Consolas, monospace;
    font-size: 9.5pt;
    padding: 10px 12px;
}}

QPlainTextEdit#borderedEditor {{
    border: 1px solid {p.border};
    border-radius: 6px;
}}

/* Checkboxes & Radio Buttons */
QCheckBox, QRadioButton {{
    spacing: 6px;
    color: {p.text};
}}

QCheckBox:disabled, QRadioButton:disabled {{
    color: {p.text_faint};
}}

QRadioButton::indicator {{
    width: 12px;
    height: 12px;
    border: 1px solid {p.text_faint};
    border-radius: 7px;
    background-color: {p.input_bg};
}}

QRadioButton::indicator:checked {{
    width: 6px;
    height: 6px;
    border: 4px solid {p.accent};
}}

QRadioButton::indicator:disabled {{
    border-color: {p.border_strong};
}}

/* Buttons */
QPushButton {{
    background-color: {p.bg};
    border: 1px solid {p.border_strong};
    border-radius: 5px;
    padding: 5px 12px;
    color: {p.text};
    font-weight: 600;
    font-size: 9pt;
}}

QPushButton:hover {{
    background-color: {p.hover};
}}

QPushButton:pressed {{
    background-color: {p.pressed};
}}

QPushButton:disabled {{
    background-color: {p.sub_bg};
    border-color: {p.border};
    color: {p.text_faint};
}}

QPushButton#primaryButton {{
    background-color: {p.primary_bg};
    border-color: {p.primary_bg};
    color: {p.primary_fg};
    font-weight: 600;
}}

QPushButton#primaryButton:hover {{
    background-color: {p.primary_hover};
    border-color: {p.primary_hover};
}}

QPushButton#primaryButton:pressed {{
    background-color: {p.primary_pressed};
    border-color: {p.primary_pressed};
}}

QPushButton#primaryButton:disabled {{
    background-color: {p.primary_disabled_bg};
    border-color: {p.primary_disabled_bg};
    color: {p.primary_disabled_fg};
}}

QToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    padding: 4px 6px;
    color: {p.text};
}}

QToolButton:hover {{
    background-color: {p.hover};
}}

QToolButton:pressed {{
    background-color: {p.pressed};
}}

/* Player Controls & Apply Footer */
QFrame#playerControlsBar {{
    background-color: {p.sub_bg};
    border-top: 1px solid {p.border};
}}

QFrame#applyFooter {{
    background-color: {p.sub_bg};
    border-top: 1px solid {p.border};
}}

QPushButton#playerPlayButton {{
    background-color: {p.player_play_bg};
    border: none;
    border-radius: 6px;
    padding: 0px;
}}

QPushButton#playerPlayButton:hover {{
    background-color: {p.player_play_hover};
}}

QPushButton#playerPlayButton:disabled {{
    background-color: {p.primary_disabled_bg};
}}

QPushButton#playerIconButton {{
    background-color: transparent;
    border: none;
    border-radius: 5px;
    padding: 0px;
}}

QPushButton#playerIconButton:hover {{
    background-color: {p.hover};
}}

/* Sliders */
QSlider::groove:horizontal {{
    height: 4px;
    background-color: {p.border_strong};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background-color: {p.accent};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
    background-color: {p.text};
    border: none;
}}

QSlider::handle:horizontal:hover {{
    background-color: {p.accent};
}}

/* Progress Bar */
QProgressBar {{
    background-color: {p.border};
    border: none;
    border-radius: 3px;
}}

QProgressBar::chunk {{
    background-color: {p.accent};
    border-radius: 3px;
}}

/* Banners */
QLabel#warningBanner {{
    background-color: {p.warning_bg};
    border: 1px solid {p.warning_border};
    border-radius: 5px;
    color: {p.warning_text};
    padding: 6px 10px;
}}

QLabel#infoBanner {{
    background-color: {p.accent_soft};
    border: 1px solid {p.accent_soft};
    border-radius: 5px;
    color: {p.text};
    padding: 6px 10px;
}}

/* Status Bar */
QStatusBar {{
    background-color: {p.rail_bg};
    border-top: 1px solid {p.border};
    color: {p.text_muted};
    font-size: 8.5pt;
}}

QStatusBar::item {{
    border: none;
}}

/* Thin Modern Scrollbars */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background-color: {p.scrollbar_handle};
    border-radius: 3px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {p.scrollbar_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}

QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}

QScrollBar::handle:horizontal {{
    background-color: {p.scrollbar_handle};
    border-radius: 3px;
    min-width: 24px;
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {p.scrollbar_hover};
}}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}

/* Tooltips */
QToolTip {{
    background-color: {p.sub_bg};
    color: {p.text};
    border: 1px solid {p.border_strong};
    border-radius: 4px;
    padding: 4px 8px;
}}
"""


APP_STYLESHEET = build_stylesheet("light")
