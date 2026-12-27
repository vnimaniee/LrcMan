"""Player-style synced lyrics visual renderer and audio playback widget."""

from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from lrcman.core.models import LyricsDocument, LyricsLine, SyncLevel
from lrcman.i18n.translator import Translator
from lrcman.services.lyrics_apply import format_lrc_timestamp, format_plain


def _format_clock(ms: int) -> str:
    """Format milliseconds as M:SS for playback clock display."""
    clamped = max(0, int(ms))
    total_seconds = clamped // 1000
    minutes, seconds = divmod(total_seconds, 60)
    return f"{minutes}:{seconds:02d}"


def _make_player_icon(kind: str, *, color: str = "#344054") -> QIcon:
    """Draw a crisp 16x16 monochrome vector icon for media player controls."""
    size = 32  # Draw at 2x for crisp HiDPI rendering.
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    fg = QColor(color)

    if kind == "play":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        triangle = QPolygonF(
            [QPointF(9.0, 6.0), QPointF(25.0, 16.0), QPointF(9.0, 26.0)]
        )
        painter.drawPolygon(triangle)
    elif kind == "pause":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(8.0, 6.5, 5.5, 19.0), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(18.5, 6.5, 5.5, 19.0), 1.5, 1.5)
    elif kind == "stop":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(7.5, 7.5, 17.0, 17.0), 2.5, 2.5)
    elif kind in ("volume", "muted"):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        speaker = QPolygonF(
            [
                QPointF(4.0, 12.0),
                QPointF(10.0, 12.0),
                QPointF(16.5, 6.5),
                QPointF(16.5, 25.5),
                QPointF(10.0, 20.0),
                QPointF(4.0, 20.0),
            ]
        )
        painter.drawPolygon(speaker)
        pen = QPen(fg, 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if kind == "volume":
            painter.drawArc(QRectF(14.5, 10.0, 8.5, 12.0), -50 * 16, 100 * 16)
            painter.drawArc(QRectF(15.5, 6.5, 12.5, 19.0), -50 * 16, 100 * 16)
        else:
            painter.drawLine(QPointF(20.5, 11.5), QPointF(28.0, 20.5))
            painter.drawLine(QPointF(28.0, 11.5), QPointF(20.5, 20.5))

    painter.end()
    pixmap.setDevicePixelRatio(2.0)
    return QIcon(pixmap)


def render_word_synced_html(
    line: LyricsLine,
    position_ms: int | None,
    *,
    is_active: bool,
    is_past: bool,
) -> str:
    """Render a LyricsLine with word-level karaoke colors as rich HTML."""
    if not line.words:
        color = "#111827" if is_active else ("#667085" if is_past else "#98a2b3")
        return f'<span style="color: {color};">{escape(line.text)}</span>'

    # Static preview mode (no active playback cursor): render clean readable text.
    if position_ms is None:
        return "".join(
            f'<span style="color: #1f2937;">{escape(w.text)}</span>'
            for w in line.words
        )

    if not is_active:
        color = "#667085" if is_past else "#98a2b3"
        return f'<span style="color: {color};">{escape(line.text)}</span>'

    # Active karaoke line: distinguish sung, currently singing, and upcoming words.
    parts: list[str] = []
    word_count = len(line.words)
    for idx, word in enumerate(line.words):
        w_start = word.start_ms
        if word.end_ms is not None:
            w_end = word.end_ms
        elif idx + 1 < word_count:
            w_end = line.words[idx + 1].start_ms
        elif line.end_ms is not None:
            w_end = line.end_ms
        else:
            w_end = w_start + 400

        escaped = escape(word.text)
        if position_ms >= w_end:
            parts.append(
                f'<span style="color: #1d4ed8; font-weight: 700;">{escaped}</span>'
            )
        elif position_ms >= w_start:
            parts.append(
                '<span style="background-color: #dbeafe; color: #1e3a8a; '
                f'font-weight: 700;">{escaped}</span>'
            )
        else:
            parts.append(f'<span style="color: #94a3b8;">{escaped}</span>')
    return "".join(parts)


class _LyricLineCard(QFrame):
    """Visual block representing a single lyrics line in player style."""

    clicked = Signal(int)  # start_ms

    def __init__(
        self,
        line: LyricsLine,
        *,
        interactive: bool,
        word_wrap: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._line = line
        self._interactive = interactive
        self._state = "static"

        self.setFrameShape(QFrame.Shape.NoFrame)
        if interactive and line.start_ms is not None:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(10)

        self._ts_label = QLabel(self)
        self._ts_label.setAlignment(
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignRight
        )
        self._ts_label.setFixedWidth(64)
        if line.start_ms is not None:
            self._ts_label.setText(format_lrc_timestamp(line.start_ms))
        else:
            self._ts_label.setVisible(False)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self.main_label = QLabel(self)
        self.main_label.setTextFormat(Qt.TextFormat.RichText)
        self.main_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.NoTextInteraction
        )
        self.main_label.setWordWrap(word_wrap)
        self.main_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        text_col.addWidget(self.main_label)

        self._sub_labels: list[QLabel] = []
        if line.translation:
            tr_label = QLabel(line.translation, self)
            tr_label.setWordWrap(word_wrap)
            tr_label.setStyleSheet("color: #64748b; font-size: 9.5pt;")
            text_col.addWidget(tr_label)
            self._sub_labels.append(tr_label)
        if line.romanization:
            rm_label = QLabel(line.romanization, self)
            rm_label.setWordWrap(word_wrap)
            rm_label.setStyleSheet(
                "color: #94a3b8; font-size: 9pt; font-style: italic;"
            )
            text_col.addWidget(rm_label)
            self._sub_labels.append(rm_label)

        layout.addWidget(self._ts_label)
        layout.addLayout(text_col, stretch=1)

        self.update_visual_state(
            state="upcoming" if interactive else "static",
            position_ms=None,
            force=True,
        )

    @property
    def line(self) -> LyricsLine:
        return self._line

    def set_word_wrap(self, enabled: bool) -> None:
        self.main_label.setWordWrap(enabled)
        for sub in self._sub_labels:
            sub.setWordWrap(enabled)

    def update_visual_state(
        self,
        *,
        state: str,
        position_ms: int | None,
        force: bool = False,
    ) -> None:
        """Update typography, card highlight, and word-level karaoke spans."""
        is_active = state == "active"
        is_past = state == "past"

        if force or state != self._state:
            self._state = state
            if is_active:
                self.setStyleSheet(
                    "_LyricLineCard { "
                    "background-color: #eef4ff; "
                    "border-left: 3px solid #2563eb; "
                    "border-radius: 6px; "
                    "}"
                )
                self._ts_label.setStyleSheet(
                    "color: #2563eb; font-size: 8.5pt; font-weight: 600; "
                    "font-family: Consolas, monospace;"
                )
                self.main_label.setStyleSheet("font-size: 13pt; font-weight: 700;")
            elif state == "static":
                self.setStyleSheet(
                    "_LyricLineCard { background-color: transparent; border-radius: 4px; }"
                )
                self._ts_label.setStyleSheet(
                    "color: #94a3b8; font-size: 8.5pt; "
                    "font-family: Consolas, monospace;"
                )
                self.main_label.setStyleSheet("font-size: 11pt; font-weight: 500;")
            else:
                self.setStyleSheet(
                    "_LyricLineCard { background-color: transparent; border-radius: 4px; }"
                )
                self._ts_label.setStyleSheet(
                    "color: #94a3b8; font-size: 8.5pt; "
                    "font-family: Consolas, monospace;"
                )
                self.main_label.setStyleSheet("font-size: 10.5pt; font-weight: 400;")

        if state == "static":
            if self._line.words:
                html = render_word_synced_html(
                    self._line, None, is_active=False, is_past=False
                )
            else:
                html = f'<span style="color: #1f2937;">{escape(self._line.text)}</span>'
            self.main_label.setText(html)
            return

        if force or is_active or state != "upcoming" or not self.main_label.text():
            html = render_word_synced_html(
                self._line,
                position_ms if is_active else 0,
                is_active=is_active,
                is_past=is_past,
            )
            self.main_label.setText(html)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if (
            self._interactive
            and self._line.start_ms is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self.clicked.emit(self._line.start_ms)
            event.accept()
            return
        super().mousePressEvent(event)


class SyncedLyricsView(QScrollArea):
    """Player-style visual lyrics canvas supporting static or live-synced modes."""

    line_clicked = Signal(int)  # start_ms

    def __init__(
        self,
        *,
        interactive_playback: bool = False,
        word_wrap: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._interactive = interactive_playback
        self._word_wrap = word_wrap
        self._document: LyricsDocument | None = None
        self._cards: list[_LyricLineCard] = []
        self._active_index: int = -1
        self._placeholder_text: str = ""

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "SyncedLyricsView { background-color: #fbfcfe; "
            "border: 1px solid #dcdfe6; border-radius: 4px; }"
        )

        self._content = QWidget(self)
        self._content.setStyleSheet("background-color: #fbfcfe;")
        self._layout = QVBoxLayout(self._content)
        self._layout.setContentsMargins(10, 12, 10, 16)
        self._layout.setSpacing(4)

        self._placeholder_label = QLabel(self._content)
        self._placeholder_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder_label.setWordWrap(True)
        self._placeholder_label.setStyleSheet("color: #98a2b3; font-size: 10pt;")
        self._layout.addWidget(self._placeholder_label)
        self._layout.addStretch(1)

        self.setWidget(self._content)

    @property
    def active_line_index(self) -> int:
        """Return index of the currently highlighted lyrics line (-1 if none)."""
        return self._active_index

    @property
    def line_count(self) -> int:
        """Return number of rendered lyric line cards."""
        return len(self._cards)

    def active_line_html(self) -> str:
        """Return the rendered HTML of the currently active line (or empty)."""
        if 0 <= self._active_index < len(self._cards):
            return self._cards[self._active_index].main_label.text()
        return ""

    def plain_preview_text(self) -> str:
        """Return joined plain text of the currently rendered document."""
        if self._document is None:
            return ""
        return format_plain(self._document)

    def set_placeholder_text(self, text: str) -> None:
        self._placeholder_text = text
        self._placeholder_label.setText(text)

    def set_word_wrap(self, enabled: bool) -> None:
        self._word_wrap = enabled
        for card in self._cards:
            card.set_word_wrap(enabled)

    def clear(self) -> None:
        """Remove all lyric line cards and show the placeholder."""
        self._document = None
        self._active_index = -1
        self._clear_cards()
        self._placeholder_label.setVisible(True)

    def set_document(self, doc: LyricsDocument | None) -> None:
        """Render a LyricsDocument in player-style visual cards."""
        self._clear_cards()
        self._document = doc
        self._active_index = -1

        if doc is None or (not doc.lines and not doc.plain_text.strip()):
            self._placeholder_label.setVisible(True)
            return

        self._placeholder_label.setVisible(False)
        lines = (
            doc.lines
            if doc.lines
            else tuple(
                LyricsLine(text=line)
                for line in doc.plain_text.splitlines()
                if line.strip()
            )
        )

        # Insert cards before the trailing stretch item.
        insert_pos = self._layout.count() - 1
        for line in lines:
            card = _LyricLineCard(
                line,
                interactive=self._interactive,
                word_wrap=self._word_wrap,
                parent=self._content,
            )
            if self._interactive:
                card.clicked.connect(self.line_clicked.emit)
            self._layout.insertWidget(insert_pos, card)
            insert_pos += 1
            self._cards.append(card)

        self.verticalScrollBar().setValue(0)

    def set_position_ms(self, position_ms: int) -> None:
        """Highlight the active line and karaoke word for the given playback position."""
        if not self._interactive or not self._cards:
            return

        new_active = self._find_active_line_index(position_ms)
        previous = self._active_index

        if new_active != previous:
            self._active_index = new_active
            for idx, card in enumerate(self._cards):
                if idx == new_active:
                    state = "active"
                elif new_active >= 0 and idx < new_active:
                    state = "past"
                else:
                    state = "upcoming"
                card.update_visual_state(
                    state=state,
                    position_ms=position_ms if idx == new_active else None,
                    force=True,
                )
            if 0 <= new_active < len(self._cards):
                margin = max(60, self.viewport().height() // 3)
                self.ensureWidgetVisible(self._cards[new_active], 0, margin)
        elif 0 <= new_active < len(self._cards):
            # Re-render active card for smooth word-by-word karaoke progression.
            card = self._cards[new_active]
            if card.line.has_word_sync:
                card.update_visual_state(
                    state="active",
                    position_ms=position_ms,
                    force=False,
                )

    def _find_active_line_index(self, position_ms: int) -> int:
        active = -1
        for idx, card in enumerate(self._cards):
            start = card.line.start_ms
            if start is None:
                continue
            if start <= position_ms:
                active = idx
            else:
                break
        return active

    def _clear_cards(self) -> None:
        for card in self._cards:
            self._layout.removeWidget(card)
            card.deleteLater()
        self._cards.clear()


class LyricsPlayerWidget(QWidget):
    """Synced lyrics preview with integrated QMediaPlayer audio playback."""

    def __init__(
        self,
        translator: Translator,
        *,
        word_wrap: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._translator = translator
        self._audio_path: Path | None = None
        self._duration_ms: int = 0
        self._document: LyricsDocument | None = None
        self._slider_dragging = False

        # Fallback simulation clock used when no audio source is attached.
        self._sim_playing = False
        self._sim_base_ms = 0
        self._sim_clock = QElapsedTimer()

        # Lazily created on first real audio playback to avoid idle file locks
        # and background demuxer overhead when browsing tracks.
        self._media_player: QMediaPlayer | None = None
        self._audio_output: QAudioOutput | None = None
        self._media_loaded_path: Path | None = None
        self._volume = 0.8
        self._muted = False

        self._icon_play = _make_player_icon("play")
        self._icon_pause = _make_player_icon("pause")
        self._icon_stop = _make_player_icon("stop")
        self._icon_volume = _make_player_icon("volume")
        self._icon_muted = _make_player_icon("muted")

        # High-frequency timer (~30 FPS) for smooth word-level karaoke highlighting.
        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(33)
        self._tick_timer.timeout.connect(self._on_tick)

        self._build_ui(word_wrap=word_wrap)
        self.retranslate_ui()
        self._update_controls_state()

    def _build_ui(self, *, word_wrap: bool) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.lyrics_view = SyncedLyricsView(
            interactive_playback=True,
            word_wrap=word_wrap,
            parent=self,
        )
        self.lyrics_view.line_clicked.connect(self.seek_ms)
        root.addWidget(self.lyrics_view, stretch=1)

        controls_bar = QFrame(self)
        controls_bar.setStyleSheet(
            "QFrame { background-color: #f8fafc; "
            "border: 1px solid #dcdfe6; border-radius: 6px; }"
        )
        controls_layout = QHBoxLayout(controls_bar)
        controls_layout.setContentsMargins(8, 6, 8, 6)
        controls_layout.setSpacing(8)

        self.play_pause_button = QPushButton(self)
        self.play_pause_button.setAutoDefault(False)
        self.play_pause_button.setDefault(False)
        self.play_pause_button.setFixedSize(32, 28)
        self.play_pause_button.setIconSize(QSize(15, 15))
        self.play_pause_button.setStyleSheet("padding: 0px;")
        self.play_pause_button.clicked.connect(self.toggle_play_pause)

        self.stop_button = QPushButton(self)
        self.stop_button.setAutoDefault(False)
        self.stop_button.setDefault(False)
        self.stop_button.setFixedSize(32, 28)
        self.stop_button.setIconSize(QSize(14, 14))
        self.stop_button.setIcon(self._icon_stop)
        self.stop_button.setStyleSheet("padding: 0px;")
        self.stop_button.clicked.connect(self.stop)

        self.time_label = QLabel("0:00 / 0:00", self)
        self.time_label.setStyleSheet(
            "border: none; color: #344054; font-family: Consolas, monospace; font-size: 9pt;"
        )

        self.position_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.position_slider.setRange(0, 0)
        self.position_slider.sliderPressed.connect(self._on_slider_pressed)
        self.position_slider.sliderMoved.connect(self._on_slider_moved)
        self.position_slider.sliderReleased.connect(self._on_slider_released)

        self.mute_button = QPushButton(self)
        self.mute_button.setAutoDefault(False)
        self.mute_button.setDefault(False)
        self.mute_button.setFixedSize(30, 28)
        self.mute_button.setIconSize(QSize(15, 15))
        self.mute_button.setIcon(self._icon_volume)
        self.mute_button.setStyleSheet(
            "QPushButton { border: none; background: transparent; padding: 0px; } "
            "QPushButton:hover { background-color: #e2e8f0; border-radius: 4px; }"
        )
        self.mute_button.clicked.connect(self.toggle_mute)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal, self)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(80)
        self.volume_slider.setFixedWidth(70)
        self.volume_slider.valueChanged.connect(self._on_volume_changed)

        controls_layout.addWidget(self.play_pause_button)
        controls_layout.addWidget(self.stop_button)
        controls_layout.addWidget(self.position_slider, stretch=1)
        controls_layout.addWidget(self.time_label)
        controls_layout.addWidget(self.mute_button)
        controls_layout.addWidget(self.volume_slider)

        root.addWidget(controls_bar)

    def _ensure_media_player(self) -> QMediaPlayer:
        if self._media_player is None:
            player = QMediaPlayer(self)
            audio_out = QAudioOutput(self)
            audio_out.setVolume(self._volume)
            audio_out.setMuted(self._muted)
            player.setAudioOutput(audio_out)
            player.durationChanged.connect(self._on_media_duration_changed)
            player.playbackStateChanged.connect(self._on_media_state_changed)
            player.errorOccurred.connect(self._on_media_error)
            self._media_player = player
            self._audio_output = audio_out
        return self._media_player

    @property
    def position_ms(self) -> int:
        """Return current playback position in milliseconds."""
        if (
            self._media_player is not None
            and self._media_loaded_path is not None
            and self._media_player.playbackState()
            != QMediaPlayer.PlaybackState.StoppedState
        ):
            return int(self._media_player.position())
        if self._sim_playing:
            return self._sim_base_ms + int(self._sim_clock.elapsed())
        return self._sim_base_ms

    @property
    def is_playing(self) -> bool:
        """Return True if audio or simulation playback is currently active."""
        if (
            self._media_player is not None
            and self._media_player.playbackState()
            == QMediaPlayer.PlaybackState.PlayingState
        ):
            return True
        return self._sim_playing

    def retranslate_ui(self) -> None:
        self._update_play_pause_button()
        stop_label = self._translator.t("player.stop")
        self.stop_button.setToolTip(stop_label)
        self.stop_button.setAccessibleName(stop_label)
        self._update_mute_button()
        self.volume_slider.setToolTip(self._translator.t("player.volume"))
        self.lyrics_view.set_placeholder_text(
            self._translator.t("placeholder.no_preview")
        )

    def set_word_wrap(self, enabled: bool) -> None:
        self.lyrics_view.set_word_wrap(enabled)

    def set_audio_path(
        self, audio_path: Path | None, *, duration_ms: int | None = None
    ) -> None:
        """Associate an audio file for on-demand QMediaPlayer playback."""
        self.release_media()
        self._audio_path = audio_path
        self._duration_ms = duration_ms if duration_ms and duration_ms > 0 else 0
        self._sim_base_ms = 0

        self._sync_duration_range()
        self._update_time_display(0)
        self._update_controls_state()

    def release_media(self) -> None:
        """Stop playback and release any OS file lock held by QMediaPlayer."""
        self._tick_timer.stop()
        self._sim_playing = False
        self._media_loaded_path = None
        if self._media_player is not None:
            self._media_player.stop()
            self._media_player.setSource(QUrl())
        self._update_play_pause_button()

    def set_document(self, doc: LyricsDocument | None) -> None:
        """Load a LyricsDocument into the player-style synced lyrics canvas."""
        self._document = doc
        self.lyrics_view.set_document(doc)
        if doc is not None and self._duration_ms <= 0:
            self._duration_ms = self._infer_doc_duration(doc)
            self._sync_duration_range()
        if doc is not None:
            self.lyrics_view.set_position_ms(self.position_ms)
        self._update_controls_state()

    def clear_document(self) -> None:
        """Clear displayed lyrics without detaching the audio track."""
        self._document = None
        self.lyrics_view.clear()
        self._update_controls_state()

    def toggle_play_pause(self) -> None:
        if self.is_playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if self._audio_path is not None and self._audio_path.is_file():
            player = self._ensure_media_player()
            if self._media_loaded_path != self._audio_path:
                player.setSource(QUrl.fromLocalFile(str(self._audio_path)))
                self._media_loaded_path = self._audio_path
                if self._sim_base_ms > 0:
                    player.setPosition(self._sim_base_ms)
            player.play()
            self._tick_timer.start()
        elif self._document is not None:
            self._sim_playing = True
            self._sim_clock.start()
            self._tick_timer.start()
        self._update_play_pause_button()

    def pause(self) -> None:
        if (
            self._media_player is not None
            and self._media_player.playbackState()
            == QMediaPlayer.PlaybackState.PlayingState
        ):
            self._sim_base_ms = int(self._media_player.position())
            self._media_player.pause()
        elif self._sim_playing:
            self._sim_base_ms += int(self._sim_clock.elapsed())
            self._sim_playing = False
        self._tick_timer.stop()
        self._update_play_pause_button()

    def stop(self) -> None:
        self._tick_timer.stop()
        self._sim_playing = False
        self._sim_base_ms = 0
        if self._media_player is not None:
            self._media_player.stop()
        self._update_time_display(0)
        self.lyrics_view.set_position_ms(0)
        self._update_play_pause_button()

    def toggle_mute(self) -> None:
        """Toggle audio mute state and update volume icon."""
        self._muted = not self._muted
        if self._audio_output is not None:
            self._audio_output.setMuted(self._muted)
        self._update_mute_button()

    def seek_ms(self, position_ms: int) -> None:
        """Seek playback and immediately highlight lyrics at position_ms."""
        target = max(0, int(position_ms))
        if self._duration_ms > 0:
            target = min(target, self._duration_ms)

        self._sim_base_ms = target
        if (
            self._media_player is not None
            and self._media_loaded_path is not None
        ):
            self._media_player.setPosition(target)
        elif self._sim_playing:
            self._sim_clock.restart()

        self._update_time_display(target)
        self.lyrics_view.set_position_ms(target)

    # ------------------------------------------------------------------
    # Internal slots
    # ------------------------------------------------------------------
    def _on_tick(self) -> None:
        pos = self.position_ms
        if (
            self._media_loaded_path is None
            and self._duration_ms > 0
            and pos >= self._duration_ms
        ):
            self.stop()
            return
        if not self._slider_dragging:
            self._update_time_display(pos)
        self.lyrics_view.set_position_ms(pos)

    def _on_media_duration_changed(self, duration: int) -> None:
        if duration > 0:
            self._duration_ms = int(duration)
            self._sync_duration_range()
            self._update_time_display(self.position_ms)

    def _on_media_state_changed(
        self, state: QMediaPlayer.PlaybackState
    ) -> None:
        if state == QMediaPlayer.PlaybackState.PlayingState:
            if not self._tick_timer.isActive():
                self._tick_timer.start()
        elif not self._sim_playing:
            self._tick_timer.stop()
        self._update_play_pause_button()

    def _on_media_error(self, *_args: object) -> None:
        # Fall back to simulation clock if the media backend cannot play the file.
        self._media_loaded_path = None
        if self._document is not None:
            self._sim_playing = True
            self._sim_clock.start()
            if not self._tick_timer.isActive():
                self._tick_timer.start()
        self._update_play_pause_button()

    def _on_slider_pressed(self) -> None:
        self._slider_dragging = True

    def _on_slider_moved(self, value: int) -> None:
        self.time_label.setText(
            f"{_format_clock(value)} / {_format_clock(self._duration_ms)}"
        )
        self.lyrics_view.set_position_ms(value)

    def _on_slider_released(self) -> None:
        self._slider_dragging = False
        self.seek_ms(self.position_slider.value())

    def _on_volume_changed(self, value: int) -> None:
        self._volume = max(0.0, min(1.0, value / 100.0))
        if value > 0 and self._muted:
            self._muted = False
        if self._audio_output is not None:
            self._audio_output.setVolume(self._volume)
            self._audio_output.setMuted(self._muted)
        self._update_mute_button()

    def _sync_duration_range(self) -> None:
        self.position_slider.blockSignals(True)
        self.position_slider.setRange(0, max(0, self._duration_ms))
        self.position_slider.blockSignals(False)

    def _update_time_display(self, pos_ms: int) -> None:
        self.position_slider.blockSignals(True)
        self.position_slider.setValue(min(pos_ms, self.position_slider.maximum()))
        self.position_slider.blockSignals(False)
        self.time_label.setText(
            f"{_format_clock(pos_ms)} / {_format_clock(self._duration_ms)}"
        )

    def _update_play_pause_button(self) -> None:
        is_active = self.is_playing
        label = self._translator.t("player.pause" if is_active else "player.play")
        self.play_pause_button.setIcon(
            self._icon_pause if is_active else self._icon_play
        )
        self.play_pause_button.setToolTip(label)
        self.play_pause_button.setAccessibleName(label)

    def _update_mute_button(self) -> None:
        effectively_muted = self._muted or self.volume_slider.value() == 0
        self.mute_button.setIcon(
            self._icon_muted if effectively_muted else self._icon_volume
        )
        label = self._translator.t(
            "player.unmute" if effectively_muted else "player.mute"
        )
        self.mute_button.setToolTip(label)
        self.mute_button.setAccessibleName(label)

    def _update_controls_state(self) -> None:
        can_play = self._audio_path is not None or self._document is not None
        self.play_pause_button.setEnabled(can_play)
        self.stop_button.setEnabled(can_play)
        self.position_slider.setEnabled(can_play and self._duration_ms > 0)

    @staticmethod
    def _infer_doc_duration(doc: LyricsDocument) -> int:
        last_ms = 0
        for line in doc.lines:
            if line.end_ms is not None:
                last_ms = max(last_ms, line.end_ms)
            elif line.start_ms is not None:
                last_ms = max(last_ms, line.start_ms + 3000)
        return last_ms
