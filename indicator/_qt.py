"""Qt implementation of praatMaar's always-on-top recording status pill."""

from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

import i18n
from ui.app import ensure_app
from ui.marshal import ui_dispatch
from ui.overlay_flags import apply_hud_window_flags, pin_hud_above_fullscreen

from ._contract import (
    CANCELLED_DURATION_MS,
    COLOR_CANCELLED,
    COLOR_CHUNK_LED_FIXED,
    COLOR_CHUNK_LED_IDLE,
    COLOR_CHUNK_LED_VAD,
    COLOR_ERROR,
    COLOR_ERROR_LABEL,
    COLOR_MEETING_DOT,
    COLOR_MEETING_TEXT,
    COLOR_OK,
    COLOR_PREPARING,
    COLOR_QUEUE_OK,
    COLOR_QUEUE_WARN,
    COLOR_RECORDING,
    COLOR_RECORDING_DOT,
    COLOR_TRANSCRIBING,
    COLOR_TRANSCRIBING_TEXT,
    ERROR_DURATION_MS,
    INDICATOR_HEIGHT,
    INDICATOR_WIDTH,
    MODE_TAG_HIT_HEIGHT,
    MODE_TAG_HIT_WIDTH,
    MUTED_COLOR,
    NUM_BARS,
    PILL_BG,
    PILL_BG_ERROR,
    POLL_INTERVAL_IDLE_MS,
    POLL_INTERVAL_MS,
    POSITION_LAST,
    PROGRESS_BAR_HEIGHT,
    PROGRESS_TRACK_COLOR,
    READY_CUE_DURATION_MS,
    SUBTLE_COLOR,
    TAG_TEXT_COLOR,
    TEXT_COLOR,
    WAVEFORM_BAR_MAX_HEIGHT,
    WAVEFORM_BAR_WIDTH,
    WAVEFORM_GAIN,
    WINDOW_ALPHA,
    DestinationPillModel,
    RecordingState,
    chunk_led_snapshot,
    clamp_indicator_xy,
    countdown_fraction,
    destination_display_name,
    destination_path_label,
    drain_status_queue,
    elapsed_label,
    get_transcription_progress,
    hotkey_chips,
    mode_tag_is_filled,
    normalize_indicator_position,
    preset_indicator_xy,
    queue_meter_level,
    queue_meter_snapshot,
    snapshot_levels,
    state_label,
)

_BTN = 32
_BTN_Y = (INDICATOR_HEIGHT - _BTN) // 2
_RIGHT_PAD = 8
# Stop en sprekers tijdens opname/transcriberen: kleiner dan de idle-knoppen.
_ACTION_SIZE = 22
_WAVE_MAX_HALF = 4.5
_WAVE_POINT_PITCH = 3.6
# Chunk-LED’s: geometrisch (geen emoji/letters) zodat Windows-HUD-fonts
# de ruit (stilte) en stopwatch (tijdvenster) altijd tekenen.
_CHUNK_LED_SIZE = 14.0
_CHUNK_LED_GAP = 8.0
# Wachtrij-meter: cellen (1 per wachtende chunk-job), "diepte/capaciteit" en
# een waarschuwingsdriehoek zodra de wachtrij bijna of helemaal vol is.
_QUEUE_CELL_W = 5.0
_QUEUE_CELL_H = 10.0
_QUEUE_CELL_GAP = 3.0
_QUEUE_MAX_CELLS = 8
_QUEUE_TEXT_GAP = 5
_QUEUE_WARN_SIZE = 11.0
SPEAKER_BUTTON_SIZE = 32
_CHIP_PAD_X = 7
_CHIP_GAP = 6


class RecordingIndicator(QWidget):
    """Non-activating Qt status pill with the legacy indicator API."""

    def __init__(
        self,
        position: str = "boven-midden",
        *,
        xy: tuple[int, int] | None = None,
        on_moved: Any | None = None,
        on_control_press: Any | None = None,
        on_control_release: Any | None = None,
        on_context_menu: Any | None = None,
        on_retry: Any | None = None,
        on_mode_toggle: Any | None = None,
        on_speakers_toggle: Any | None = None,
    ) -> None:
        ensure_app()
        super().__init__()
        apply_hud_window_flags(self)
        self.setFixedSize(INDICATOR_WIDTH, INDICATOR_HEIGHT)
        self.setWindowOpacity(WINDOW_ALPHA)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._state = RecordingState.IDLE
        self._mode = "toggle"
        self._status_hint = ""
        self._ready_cue_active = False
        self._frame = 0
        self._position = normalize_indicator_position(position)
        self._xy = xy
        self._on_moved = on_moved
        self._control_press_cb = on_control_press
        self._control_release_cb = on_control_release
        self.on_context_menu = on_context_menu
        self._retry_cb = on_retry
        self._mode_toggle_cb = on_mode_toggle
        self._speakers_toggle_cb = on_speakers_toggle
        self._speakers_enabled = False
        self.state_listener: Any | None = None
        self._drag_offset: QPoint | None = None
        self._drag_moved = False
        self._control_held = False
        self._dest_pill = DestinationPillModel()
        self._stop_requested = False
        self._hotkey_label: str | None = None
        self._recording_started_at: float | None = None
        self._destination_path: str | None = None
        self._hide_remaining_ms: int | None = None
        self._hovered_control: str | None = None

        self._timer = QTimer(self)
        self._timer.setInterval(POLL_INTERVAL_MS)
        self._timer.timeout.connect(self._tick)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._transient_expired)

        self._place_window(self._position)
        # Create ui.marshal's invoker while this QWidget is on the Qt main
        # thread, before worker threads can call ``call_on_main``.
        ui_dispatch(lambda: None)

    def _screen_geometry(self) -> QRect:
        screen = self.screen() or ensure_app().primaryScreen()
        if screen is None:
            return QRect(0, 0, INDICATOR_WIDTH, INDICATOR_HEIGHT)
        return screen.availableGeometry()

    def _current_xy(self) -> tuple[int, int]:
        geometry = self._screen_geometry()
        return self.x() - geometry.x(), self.y() - geometry.y()

    def _apply_xy(self, x: int, y: int) -> None:
        geometry = self._screen_geometry()
        x, y = clamp_indicator_xy(x, y, geometry.width(), geometry.height())
        self._xy = (x, y)
        self.move(geometry.x() + x, geometry.y() + y)

    def _place_window(self, position: str) -> None:
        self._position = normalize_indicator_position(position)
        geometry = self._screen_geometry()
        if self._position == POSITION_LAST and self._xy is not None:
            self._apply_xy(*self._xy)
            return
        self._apply_xy(*preset_indicator_xy(self._position, geometry.width(), geometry.height()))

    def _show_window(self) -> None:
        if not self.isVisible():
            self.show()
        else:
            pin_hud_above_fullscreen(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        pin_hud_above_fullscreen(self)

    def _hide_window(self) -> None:
        if self.isVisible():
            self.hide()

    def _apply_idle_visibility(self) -> None:
        # Zonder sticky bestemming is de pill weg tot de volgende opname.
        if self._ready_cue_active or self._dest_pill.idle_visible:
            self._show_window()
        else:
            self._hide_window()

    def _apply_state(self, state: RecordingState, mode: str, hint: str = "") -> None:
        self._ready_cue_active = False
        self._mode = mode
        self._state = state
        self._status_hint = (
            hint
            if state
            in (
                RecordingState.ERROR,
                RecordingState.PREPARING,
            )
            else ""
        )
        self._notify_listener(state, mode)
        self._hide_timer.stop()

        if state == RecordingState.RECORDING:
            self._dest_pill.on_recording_started()
            if self._recording_started_at is None:
                self._recording_started_at = time.monotonic()
        else:
            self._recording_started_at = None

        if state == RecordingState.IDLE:
            self._apply_idle_visibility()
        else:
            self._show_window()
            if state == RecordingState.CANCELLED:
                self._hide_timer.start(CANCELLED_DURATION_MS)
            elif state == RecordingState.ERROR:
                self._hide_timer.start(ERROR_DURATION_MS)
        self._sync_timer_interval()
        self.update()

    def _transient_expired(self) -> None:
        self._ready_cue_active = False
        self._sync_timer_interval()
        self._state = RecordingState.IDLE
        self._status_hint = ""
        self._notify_listener(RecordingState.IDLE, self._mode)
        self._apply_idle_visibility()
        self.update()

    def _notify_listener(self, state: RecordingState, mode: str) -> None:
        if self.state_listener is not None:
            try:
                self.state_listener(state, mode)
            except Exception:
                pass

    def call_on_main(self, fn: Any) -> None:
        """Queue ``fn`` on the Qt main thread."""
        ui_dispatch(fn)

    def set_position(
        self,
        position: str,
        *,
        xy: tuple[int, int] | None = None,
    ) -> None:
        if xy is not None:
            self._xy = xy
        self._place_window(position)

    def set_destination(self, name: str | None, path: str | None = None) -> None:
        self._destination_path = (path or "").strip() or None
        self._dest_pill.set_destination(name)
        self._sync_destination_tooltip()

    def _sync_destination_tooltip(self) -> None:
        """Volledig pad als tooltip.

        De bestemmingsregel loopt tot aan de knoppen. Naam én pad passen daar
        niet altijd samen op; de tooltip geeft het volle pad zonder ruimte te kosten.
        """

        name = self._dest_pill.name or ""
        path = self._destination_path or ""
        if name and path:
            self.setToolTip(f"{name}\n{path}")
        else:
            self.setToolTip(path or name)
        if self._state == RecordingState.IDLE:
            self._apply_idle_visibility()
            self.update()

    def set_speakers_enabled(self, enabled: bool) -> None:
        """Zet de sprekerschakelaar op de pill (gevuld = aan)."""

        self._speakers_enabled = bool(enabled)
        if self._hovered_control == "speakers":
            self.setToolTip(self._speaker_tooltip())
        self.update()

    def _speaker_tooltip(self) -> str:
        key = "state.speakers.on" if self._speakers_enabled else "state.speakers.off"
        return f"{i18n.t(key)}\n{i18n.t('state.speakers.hint')}"

    def _dictate_tooltip(self) -> str:
        hotkey = self._hotkey_label
        title = i18n.t("state.dictate")
        if hotkey:
            return f"{title}\n{hotkey}"
        return title

    def set_hotkey_label(self, text: str | None) -> None:
        """Set the shortcut shown in the idle subline (e.g. ``Ctrl + Space``)."""
        self._hotkey_label = (text or "").strip() or None
        if self.isVisible():
            self.update()

    def show_ready_cue(self, duration_ms: int = READY_CUE_DURATION_MS) -> None:
        """Korte non-activating gereed-pill na splash (FR-UX-05 B)."""

        self._ready_cue_active = True
        self._state = RecordingState.IDLE
        self._status_hint = ""
        self._hide_timer.stop()
        self._show_window()
        self._hide_timer.start(max(0, int(duration_ms)))
        self._sync_timer_interval()
        self.update()

    _ANIMATED_STATES = (
        RecordingState.PREPARING,
        RecordingState.RECORDING,
        RecordingState.TRANSCRIBING,
    )

    def _is_animated(self) -> bool:
        """True zolang er iets beweegt dat een repaint per frame rechtvaardigt.

        Idle, Geannuleerd en Mislukt staan stil: daar is 20 repaints per seconde
        pure verspilling op een altijd-zichtbare HUD. Krijgt de ready-cue in een
        latere slice zijn eenmalige ring, dan hoort die hier ook bij.
        """

        if self._ready_cue_active:
            # De groene ring speelt eenmalig af; die moet frames krijgen.
            return True
        return self._state in self._ANIMATED_STATES

    def _sync_timer_interval(self) -> None:
        if self._timer is None:
            return
        wanted = POLL_INTERVAL_MS if self._is_animated() else POLL_INTERVAL_IDLE_MS
        if self._timer.interval() != wanted:
            self._timer.setInterval(wanted)

    def _tick(self) -> None:
        if self._stop_requested:
            self._stop()
            return
        changed = False
        for state, mode, hint in drain_status_queue():
            self._apply_state(state, mode, hint)
            changed = True
        self._frame += 1
        # Alleen schilderen als er iets beweegt of net iets veranderd is;
        # _apply_state heeft bij een wissel zelf al update() aangeroepen.
        if self.isVisible() and self._is_animated() and not changed:
            self.update()

    def run(self) -> None:
        """Start polling without owning the QApplication event loop."""
        if not self._timer.isActive():
            self._timer.start()

    def request_stop(self) -> None:
        self._stop_requested = True
        self.call_on_main(self._stop)

    def destroy(self) -> None:
        self._stop()
        self.close()
        self.deleteLater()
        self._timer = None  # type: ignore[assignment]

    def _stop(self) -> None:
        if self._timer is not None:
            self._timer.stop()
        self._hide_timer.stop()
        self._hide_window()

    def enterEvent(self, _event: Any) -> None:  # noqa: N802
        """Cursor boven de pill: auto-hide pauzeren (canvas 07).

        Anders verdwijnt een foutmelding onder je muis weg terwijl je hem leest
        of naar de actieknop beweegt.
        """

        if self._hide_timer.isActive():
            # Qt 6.12 kan remainingTime() iets boven het interval laten uitkomen.
            # Zonder klem zou hover de foutmelding langer laten staan dan bedoeld.
            remaining = self._hide_timer.remainingTime()
            interval = self._hide_timer.interval()
            if interval > 0 and remaining > interval:
                remaining = interval
            self._hide_remaining_ms = remaining
            self._hide_timer.stop()
        super().enterEvent(_event)

    def leaveEvent(self, _event: Any) -> None:  # noqa: N802
        if self._hovered_control is not None:
            was_speakers = self._hovered_control == "speakers"
            self._hovered_control = None
            if was_speakers:
                self._sync_destination_tooltip()
            self.update()
        remaining = self._hide_remaining_ms
        self._hide_remaining_ms = None
        if remaining is not None and self._state in (
            RecordingState.ERROR,
            RecordingState.CANCELLED,
        ):
            self._hide_timer.start(max(0, remaining))
        super().leaveEvent(_event)

    def _dismiss_rect(self) -> QRect:
        return QRect(INDICATOR_WIDTH - _RIGHT_PAD - _BTN, _BTN_Y, _BTN, _BTN)

    def _record_rect(self) -> QRect:
        # Zonder bestemming is er geen ×, dus de opnameknop schuift naar de rand.
        if self._state == RecordingState.IDLE and not self._dest_pill.name:
            return QRect(INDICATOR_WIDTH - _RIGHT_PAD - _BTN, _BTN_Y, _BTN, _BTN)
        return QRect(INDICATOR_WIDTH - _RIGHT_PAD - _BTN * 2 - 10, _BTN_Y, _BTN, _BTN)

    def _speaker_chip_width(self) -> int:
        """Woord naast het icoon buiten de opname: anders leest de knop als een gezicht."""

        label = i18n.t("state.speakers.label")
        text_w = QFontMetrics(self._font(12, bold=True)).horizontalAdvance(label)
        return max(SPEAKER_BUTTON_SIZE, 8 + 20 + 6 + text_w + 10)

    def _speakers_rect(self) -> QRect | None:
        """Sprekerschakelaar. Weg bij de korte fout- en annuleermeldingen.

        Tijdens opnemen alleen het icoon, rechtsonder naast stop.
        """

        if self._state in (RecordingState.CANCELLED, RecordingState.ERROR):
            return None
        if self._state == RecordingState.RECORDING:
            stop = self._stop_rect()
            size = _ACTION_SIZE
            return QRect(stop.left() - 6 - size, stop.center().y() - size // 2, size, size)
        if self._state == RecordingState.TRANSCRIBING:
            # Zelfde hoek als de stopknop: alleen het icoon, rechtsonder.
            return QRect(self._stop_rect())
        size = SPEAKER_BUTTON_SIZE
        y = (INDICATOR_HEIGHT - size) // 2
        if self._state == RecordingState.IDLE:
            record = self._record_rect()
            width = self._speaker_chip_width()
            return QRect(record.left() - 8 - width, y, width, size)
        tag = self._mode_tag_metrics()
        right = (tag[0] - 8) if tag is not None else (INDICATOR_WIDTH - 16)
        width = self._speaker_chip_width()
        return QRect(right - width, y, width, size)

    def _stop_rect(self) -> QRect:
        """Stopknop rechtsonder. Inset houdt hem binnen de ronde kapsulekop."""

        size = _ACTION_SIZE
        right_inset, bottom_inset = 18, 5
        return QRect(
            INDICATOR_WIDTH - right_inset - size,
            INDICATOR_HEIGHT - bottom_inset - size,
            size,
            size,
        )

    def _stacked_text_top(self) -> int:
        """Bovenkant van titel + subregel, optisch gecentreerd in de capsule."""

        return (INDICATOR_HEIGHT - 40) // 2

    def _recording_text_width(self) -> int:
        label = state_label(RecordingState.RECORDING)
        label_w = QFontMetrics(self._font(13, bold=True)).horizontalAdvance(label)
        elapsed = elapsed_label(self._elapsed_seconds())
        elapsed_w = QFontMetrics(self._font(11)).horizontalAdvance(elapsed)
        return max(label_w, elapsed_w)

    def _recording_content_left(self) -> int:
        """Linkerrand van waveform en indicatorgroep, direct rechts van Opname."""

        return self._LEFT + 11 + 10 + self._recording_text_width() + 14

    def _chunk_led_span(self) -> int:
        enabled, _vad, _fixed = chunk_led_snapshot()
        if not enabled:
            return 0
        return int(_CHUNK_LED_SIZE + _CHUNK_LED_GAP + _CHUNK_LED_SIZE)

    def _queue_meter_cells(self, capacity: int) -> int:
        return max(1, min(capacity, _QUEUE_MAX_CELLS))

    def _queue_meter_span(self) -> int:
        visible, _depth, capacity = queue_meter_snapshot()
        if not visible:
            return 0
        cells = self._queue_meter_cells(capacity)
        cells_w = cells * _QUEUE_CELL_W + (cells - 1) * _QUEUE_CELL_GAP
        text_w = QFontMetrics(self._font(11)).horizontalAdvance(f"{capacity}/{capacity}")
        return int(cells_w + _QUEUE_TEXT_GAP + text_w + _QUEUE_TEXT_GAP + _QUEUE_WARN_SIZE)

    def _recording_waveform_band(self) -> tuple[float, float, float, float]:
        """x_left, x_right, cy, max_half. Bovenaan, over de resterende breedte."""

        x_left = float(self._recording_content_left())
        x_right = float(INDICATOR_WIDTH - 16)
        cy = 13.0
        room = self._stop_rect().top() - 6 - cy
        max_half = min(_WAVE_MAX_HALF, max(2.0, room))
        return x_left, x_right, cy, max_half

    def _waveform_point_count(self, region: float) -> int:
        """Dichte strook: veel meer staafjes dan de 18 meetpunten, anders worden het stippen."""

        if region <= 0:
            return 0
        return max(NUM_BARS * 2, int(region / _WAVE_POINT_PITCH))

    def _top_band_right(self) -> float:
        return float(INDICATOR_WIDTH - 16)

    def _transcribing_text_width(self) -> int:
        label = state_label(RecordingState.TRANSCRIBING)
        label_w = QFontMetrics(self._font(13, bold=True)).horizontalAdvance(label)
        percent = get_transcription_progress()
        sub_w = 0
        if percent is not None:
            sub_w = QFontMetrics(self._font(11)).horizontalAdvance(f"{percent} %")
        return max(label_w, sub_w)

    def _transcribing_content_left(self) -> int:
        return self._LEFT + 11 + 10 + self._transcribing_text_width() + 14

    def _recording_indicator_cy(self) -> float:
        return float(self._stop_rect().center().y())

    def _mode_tag_width(self) -> int:
        metrics = QFontMetrics(self._font(11, bold=True))
        pad, gap = 8, 6
        if self._mode == "meeting":
            text_w = metrics.horizontalAdvance(i18n.t("state.tag.meeting"))
            return pad * 2 + 6 + gap + text_w
        glyph = "●" if self._mode == "ptt" else "↔"
        key = "state.tag.ptt" if self._mode == "ptt" else "state.tag.toggle"
        return pad * 2 + metrics.horizontalAdvance(f"{glyph} {i18n.t(key)}")

    def _mode_tag_right_x(self) -> int | None:
        """Rechterrand waar de tag hangt; None als de state geen tag toont."""

        if self._state == RecordingState.RECORDING:
            # Na stilte- en tijd-icoon, op dezelfde onderste rij.
            left = self._recording_content_left()
            leds = self._chunk_led_span()
            if leds:
                left += leds + 10
            meter = self._queue_meter_span()
            if meter:
                left += meter + 10
            return left + self._mode_tag_width()
        if self._state == RecordingState.TRANSCRIBING:
            return self._transcribing_content_left() + self._mode_tag_width()
        return None

    def _mode_tag_metrics(self) -> tuple[int, int] | None:
        """(left, width) van de getekende tag — zonder paint, zodat hit-test en
        schilderwerk niet uit elkaar kunnen lopen."""

        right_x = self._mode_tag_right_x()
        if right_x is None:
            return None
        width = self._mode_tag_width()
        return right_x - width, width

    def _mode_tag_rect(self) -> QRect | None:
        """Klikdoel van de tag: minimaal 56×32 rond de getekende pill (canvas 08)."""

        found = self._mode_tag_metrics()
        if found is None:
            return None
        left, width = found
        hit_w = max(width, MODE_TAG_HIT_WIDTH)
        hit_h = MODE_TAG_HIT_HEIGHT
        center_x = left + width / 2
        if self._state in (RecordingState.RECORDING, RecordingState.TRANSCRIBING):
            top = int(self._recording_indicator_cy() - hit_h / 2)
            top = max(0, min(top, INDICATOR_HEIGHT - hit_h))
        else:
            top = (INDICATOR_HEIGHT - hit_h) // 2
        return QRect(int(center_x - hit_w / 2), top, hit_w, hit_h)

    def _transient_fraction(self) -> float:
        """Resterend deel van een tijdelijke melding (Geannuleerd/Mislukt)."""

        if self._state not in (RecordingState.CANCELLED, RecordingState.ERROR):
            return 0.0
        if not self._hide_timer.isActive():
            return 0.0
        total = self._hide_timer.interval()
        remaining = self._hide_timer.remainingTime()
        if total <= 0 or remaining < 0:
            return 0.0
        return countdown_fraction(total - remaining, total)

    def _retry_rect(self) -> QRect | None:
        """Actieknop bij Mislukt; None in elke andere state (canvas 07)."""

        if self._state != RecordingState.ERROR:
            return None
        width, height = 68, 32
        return QRect(
            INDICATOR_WIDTH - _RIGHT_PAD - width,
            (INDICATOR_HEIGHT - height) // 2,
            width,
            height,
        )

    def _progress_bar_rect(self) -> QRect | None:
        """Balk in de tekstkolom; None als er niets te tonen valt.

        Alleen tijdens TRANSCRIBEREN én met een bekend percentage: bij
        onbekende duur blijven de marching dots het indeterminate-signaal.
        """

        if self._state != RecordingState.TRANSCRIBING:
            return None
        if get_transcription_progress() is None:
            return None
        # Zelfde strook als de waveform: bovenin, over de resterende breedte.
        left = self._transcribing_content_left()
        right = int(self._top_band_right())
        width = right - left
        if width <= 0:
            return None
        top = int(round(13.0 - PROGRESS_BAR_HEIGHT / 2))
        return QRect(left, top, width, PROGRESS_BAR_HEIGHT)

    @staticmethod
    def _progress_fill_width(rect: QRect, percent: int) -> float:
        ratio = max(0, min(100, int(percent))) / 100.0
        return rect.width() * ratio

    def _elapsed_seconds(self) -> int:
        """Looptijd van de huidige opname; 0 zodra er niet opgenomen wordt."""

        started = self._recording_started_at
        if started is None or self._state != RecordingState.RECORDING:
            return 0
        return max(0, int(time.monotonic() - started))

    def _control_rect(self) -> QRect:
        if self._state == RecordingState.RECORDING:
            return self._stop_rect()
        return self._record_rect()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.RightButton:
            if self.on_context_menu is not None:
                point = event.globalPosition().toPoint()
                try:
                    self.on_context_menu(point.x(), point.y())
                except Exception:
                    pass
            event.accept()
            return

        if event.button() != Qt.LeftButton:
            event.ignore()
            return

        speakers = self._speakers_rect()
        if speakers is not None and speakers.contains(event.position().toPoint()):
            self._invoke_callback(self._speakers_toggle_cb)
            event.accept()
            return

        tag = self._mode_tag_rect()
        if tag is not None and tag.contains(event.position().toPoint()):
            self._invoke_callback(self._mode_toggle_cb)
            event.accept()
            return

        if self._state == RecordingState.ERROR:
            retry = self._retry_rect()
            if retry is not None and retry.contains(event.position().toPoint()):
                self._invoke_callback(self._retry_cb)
                event.accept()
                return

        if self._state == RecordingState.IDLE:
            if self._dest_pill.idle_visible and self._dismiss_rect().contains(
                event.position().toPoint()
            ):
                self._dest_pill.dismiss()
                self._apply_idle_visibility()
                self.update()
                event.accept()
                return
            if self._control_rect().contains(event.position().toPoint()):
                self._control_held = True
                self._invoke_callback(self._control_press_cb)
                event.accept()
                return
        elif (
            self._state == RecordingState.RECORDING
            and self._mode != "meeting"
            and self._control_rect().contains(event.position().toPoint())
        ):
            self._control_held = True
            self._invoke_callback(self._control_press_cb)
            event.accept()
            return

        self._drag_offset = event.globalPosition().toPoint() - self.pos()
        self._drag_moved = False
        event.accept()

    def _interactive_rect_at(self, point: Any) -> str | None:
        """Naam van het klikdoel onder ``point``, of None voor de body."""

        speakers = self._speakers_rect()
        if speakers is not None and speakers.contains(point):
            return "speakers"
        tag = self._mode_tag_rect()
        if tag is not None and tag.contains(point):
            return "tag"
        retry = self._retry_rect()
        if retry is not None and retry.contains(point):
            return "retry"
        if self._state == RecordingState.RECORDING:
            if self._stop_rect().contains(point):
                return "control"
        elif self._state == RecordingState.IDLE:
            if self._record_rect().contains(point):
                return "control"
            if self._dest_pill.idle_visible and self._dismiss_rect().contains(point):
                return "dismiss"
        return None

    def _update_hover(self, point: Any) -> None:
        """Cursor + hover-markering bijwerken (canvas: body = open hand)."""

        target = self._interactive_rect_at(point)
        if target != self._hovered_control:
            self._hovered_control = target
            if target == "speakers":
                self.setToolTip(self._speaker_tooltip())
            elif target == "control" and self._state == RecordingState.IDLE:
                self.setToolTip(self._dictate_tooltip())
            else:
                self._sync_destination_tooltip()
            self.update()
        shape = Qt.CursorShape.ArrowCursor if target is not None else Qt.CursorShape.OpenHandCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is None:
            self._update_hover(event.position().toPoint())
            event.ignore()
            return
        target = event.globalPosition().toPoint() - self._drag_offset
        self._apply_xy(
            target.x() - self._screen_geometry().x(),
            target.y() - self._screen_geometry().y(),
        )
        self._drag_moved = True
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        if self._control_held:
            self._control_held = False
            self._invoke_callback(self._control_release_cb)
        elif self._drag_offset is not None and self._drag_moved:
            x, y = self._current_xy()
            self._position = POSITION_LAST
            self._xy = (x, y)
            self._invoke_callback(self._on_moved, POSITION_LAST, x, y)
        self._drag_offset = None
        self._drag_moved = False
        event.accept()

    @staticmethod
    def _invoke_callback(callback: Any, *args: Any) -> None:
        if callback is not None:
            try:
                callback(*args)
            except Exception:
                pass

    # ---- painting (canvas #2a) ---------------------------------------
    _CY = INDICATOR_HEIGHT / 2
    _LEFT = 16

    def _font(self, px: int, *, bold: bool = False) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(px)
        if bold:
            font.setWeight(QFont.Weight.DemiBold)
        return font

    def _control_fill(self, token: str, *, target: str = "control") -> QColor:
        """Knopvulling, +6% helderheid als de cursor erboven hangt (canvas)."""

        color = QColor(token)
        if self._hovered_control == target:
            color = color.lighter(106)
        return color

    def _border_color(self) -> QColor:
        """1 px capsulerand; tint volgt de state-kleur (canvas 1a)."""

        state = self._state
        tinted = {
            RecordingState.RECORDING: (COLOR_RECORDING, 90),
            RecordingState.PREPARING: (COLOR_PREPARING, 51),
            RecordingState.TRANSCRIBING: (COLOR_TRANSCRIBING, 61),
            RecordingState.ERROR: (COLOR_ERROR, 90),
        }
        if state in tinted:
            token, alpha = tinted[state]
            color = QColor(token)
            color.setAlpha(alpha)
            return color
        if state == RecordingState.CANCELLED:
            return QColor(255, 255, 255, 20)
        return QColor(255, 255, 255, 26)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(0.5, 0.5, INDICATOR_WIDTH - 1.0, INDICATOR_HEIGHT - 1.0)
        radius = INDICATOR_HEIGHT / 2
        bg = PILL_BG_ERROR if self._state == RecordingState.ERROR else PILL_BG
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(bg))
        painter.drawRoundedRect(rect, radius, radius)
        border = QPen(self._border_color())
        border.setWidthF(1.0)
        painter.setPen(border)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)

        state = self._state
        if state == RecordingState.IDLE:
            self._paint_idle(painter)
        elif state == RecordingState.PREPARING:
            self._paint_preparing(painter)
        elif state == RecordingState.RECORDING:
            self._paint_recording(painter)
        elif state == RecordingState.TRANSCRIBING:
            self._paint_transcribing(painter)
        elif state == RecordingState.CANCELLED:
            self._paint_cancelled(painter)
        elif state == RecordingState.ERROR:
            self._paint_error(painter)

    def _paint_speaker_button(self, painter: QPainter, rect: QRect) -> None:
        """Twee koppen. Gevuld = aan, alleen omtrek = uit."""

        on = self._speakers_enabled
        hovered = self._hovered_control == "speakers"
        box = QRectF(rect)
        if on:
            fill = QColor(COLOR_MEETING_DOT)
            if hovered:
                fill = fill.lighter(115)
            painter.setPen(Qt.NoPen)
            painter.setBrush(fill)
        else:
            pen = QPen(QColor(TEXT_COLOR))
            pen.setWidthF(1.6)
            painter.setPen(pen)
            painter.setBrush(QColor(255, 255, 255, 36 if hovered else 18))
        painter.drawRoundedRect(box, 10, 10)

        ink = QColor("#FFFFFF") if on else QColor(TEXT_COLOR)
        wide = rect.width() > SPEAKER_BUTTON_SIZE + 4
        if wide:
            glyph = QRectF(rect.left() + 8, rect.center().y() - 8, 20, 16)
        else:
            glyph = QRectF(rect.center().x() - 10, rect.center().y() - 8, 20, 16)
        self._paint_two_people(painter, glyph, ink, filled=on)
        if wide:
            painter.setPen(ink)
            painter.setFont(self._font(12, bold=True))
            painter.drawText(
                QRect(rect.left() + 30, rect.top(), rect.width() - 36, rect.height()),
                Qt.AlignVCenter | Qt.AlignLeft,
                i18n.t("state.speakers.label"),
            )

    def _paint_two_people(
        self, painter: QPainter, box: QRectF, ink: QColor, *, filled: bool
    ) -> None:
        """Twee bustes naast elkaar. Schouders raken elkaar niet, anders wordt het een gezicht."""

        pen = QPen(ink)
        pen.setWidthF(1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        def person(head: QRectF, shoulder: QRectF) -> None:
            painter.setBrush(ink if filled else Qt.NoBrush)
            painter.drawEllipse(head)
            path = QPainterPath()
            path.moveTo(shoulder.left(), shoulder.bottom())
            path.quadTo(shoulder.center().x(), shoulder.top(), shoulder.right(), shoulder.bottom())
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(path)

        x, y, width, height = box.left(), box.top(), box.width(), box.height()
        person(
            QRectF(x + width * 0.02, y + height * 0.05, width * 0.34, height * 0.42),
            QRectF(x, y + height * 0.50, width * 0.40, height * 0.40),
        )
        person(
            QRectF(x + width * 0.52, y, width * 0.40, height * 0.48),
            QRectF(x + width * 0.48, y + height * 0.52, width * 0.50, height * 0.42),
        )

    def _draw_folder(self, painter: QPainter, x: float, color: QColor) -> None:
        painter.setBrush(Qt.NoBrush)
        pen = QPen(color)
        pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.drawRoundedRect(QRectF(x, self._CY - 5.0, 7.0, 4.0), 1.5, 1.5)
        painter.drawRoundedRect(QRectF(x, self._CY - 2.0, 15.0, 9.0), 1.5, 1.5)

    def _pulse_dot(self, painter: QPainter, x: float, base: float, color: QColor) -> None:
        phase = 0.5 + 0.5 * math.cos(2 * math.pi * ((self._frame % 32) / 32.0))
        scale = 0.82 + 0.18 * phase
        alpha = int(255 * (0.5 + 0.5 * phase))
        size = base * scale
        tint = QColor(color)
        tint.setAlpha(alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tint)
        painter.drawEllipse(QRectF(x + (base - size) / 2, self._CY - size / 2, size, size))

    def _slow_pulse_dot(self, painter: QPainter, x: float, base: float, color: QColor) -> None:
        """Gedempte, trage pulse — onderscheidbaar van de opname-dot."""

        phase = 0.5 + 0.5 * math.cos(2 * math.pi * ((self._frame % 64) / 64.0))
        scale = 0.88 + 0.12 * phase
        alpha = int(255 * (0.35 + 0.35 * phase))
        size = base * scale
        tint = QColor(color)
        tint.setAlpha(alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(tint)
        painter.drawEllipse(QRectF(x + (base - size) / 2, self._CY - size / 2, size, size))

    def _paint_ready_ring(self, painter: QPainter) -> None:
        """Groene stip met eenmalige uitdijende ring (canvas 02).

        Speelt af over de eerste ~1,1 s van de cue en valt dan terug op een
        statische stip; de ring is dus een bevestiging, geen doorlopende
        animatie.
        """

        cx = self._LEFT + 5.0
        painter.setPen(Qt.NoPen)
        # Ring: groeit en dooft uit over 22 frames (50 ms per frame).
        progress = min(1.0, (self._frame % 512) / 22.0) if self._frame < 22 else 1.0
        if progress < 1.0:
            ring = QColor(COLOR_OK)
            ring.setAlphaF(0.25 * (1.0 - progress))
            radius = 4.5 + 9.0 * progress
            painter.setBrush(ring)
            painter.drawEllipse(QRectF(cx - radius, self._CY - radius, radius * 2, radius * 2))
        painter.setBrush(QColor(COLOR_OK))
        painter.drawEllipse(QRectF(cx - 4.5, self._CY - 4.5, 9.0, 9.0))

    def _paint_idle(self, painter: QPainter) -> None:
        has_destination = bool(self._dest_pill.name)
        if self._ready_cue_active:
            self._paint_ready_ring(painter)
        elif has_destination:
            self._draw_folder(painter, self._LEFT, QColor(MUTED_COLOR))
        record, dismiss = self._record_rect(), self._dismiss_rect()
        text_left = 40 if has_destination or self._ready_cue_active else 18
        speakers = self._speakers_rect()
        if speakers is not None:
            self._paint_speaker_button(painter, speakers)
            right_limit = speakers.left() - 10
        else:
            right_limit = record.left() - 10

        # Boven: wat je nu doet. De sneltoets staat eronder, niet op dezelfde regel.
        title = i18n.t("state.dictate")
        title_font = self._font(14, bold=True)
        title_width = max(0, right_limit - text_left)
        painter.setPen(QColor(TEXT_COLOR))
        painter.setFont(title_font)
        painter.drawText(
            QRect(text_left, self._stacked_text_top(), title_width, 20),
            Qt.AlignVCenter | Qt.AlignLeft,
            QFontMetrics(title_font).elidedText(title, Qt.TextElideMode.ElideRight, title_width),
        )

        self._paint_idle_subline(painter, text_left, right_limit, has_destination)

        painter.setPen(Qt.NoPen)
        halo = QColor(COLOR_RECORDING)
        halo.setAlpha(36)
        painter.setBrush(halo)
        painter.drawEllipse(record)
        painter.setBrush(self._control_fill(COLOR_RECORDING))
        inner = 13
        painter.drawEllipse(
            record.center().x() - inner // 2 + 1, record.center().y() - inner // 2 + 1, inner, inner
        )
        if has_destination:
            painter.setPen(QColor(SUBTLE_COLOR))
            painter.setFont(self._font(15))
            painter.drawText(dismiss, Qt.AlignCenter, "×")

    def _paint_idle_subline(
        self, painter: QPainter, text_left: int, right_limit: int, has_destination: bool
    ) -> None:
        """Bestemming als die er is, anders de sneltoets als manier om te starten."""

        available = max(0, right_limit - text_left)
        sub_y = self._stacked_text_top() + 24
        if not has_destination:
            span = self._hotkey_chip_widths(right_limit)
            if span is not None:
                _chip_left, widths = span
                total = sum(widths) + _CHIP_GAP * (len(widths) - 1)
                if text_left + total <= right_limit:
                    self._draw_hotkey_chips(painter, right_limit, top=sub_y, left=text_left)
            return

        name = destination_display_name(self._dest_pill.name)
        painter.setPen(QColor(SUBTLE_COLOR))
        painter.setFont(self._font(11))
        metrics = painter.fontMetrics()
        subline = name
        path_label = destination_path_label(self._destination_path)
        chips = self._hotkey_chip_widths(right_limit)
        chip_total = 0
        if chips is not None:
            _left, widths = chips
            chip_total = sum(widths) + _CHIP_GAP * (len(widths) - 1)
        name_room = available
        if chip_total and available - chip_total - 12 >= metrics.horizontalAdvance(name):
            name_room = available - chip_total - 12
            self._draw_hotkey_chips(painter, right_limit, top=sub_y)
        if path_label and path_label != name:
            if not name:
                subline = metrics.elidedText(path_label, Qt.TextElideMode.ElideMiddle, name_room)
            else:
                separator = " · "
                room = name_room - metrics.horizontalAdvance(name + separator)
                if room >= 40:
                    subline = (
                        name
                        + separator
                        + metrics.elidedText(path_label, Qt.TextElideMode.ElideMiddle, room)
                    )
        elif name_room < metrics.horizontalAdvance(name):
            subline = metrics.elidedText(name, Qt.TextElideMode.ElideRight, name_room)
        painter.setPen(QColor(SUBTLE_COLOR))
        painter.setFont(self._font(11))
        painter.drawText(
            QRect(text_left, sub_y, max(0, name_room), 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            subline,
        )

    def _paint_preparing(self, painter: QPainter) -> None:
        """Warm-up: geen waveform; trage muted pulse ≠ Opname."""

        self._slow_pulse_dot(painter, self._LEFT, 10.0, QColor(COLOR_PREPARING))
        tag_left = self._draw_mode_tag(painter, INDICATOR_WIDTH - 16)
        speakers = self._speakers_rect()
        if speakers is not None:
            self._paint_speaker_button(painter, speakers)
            dots_anchor = speakers.left()
        else:
            dots_anchor = tag_left
        # Marching dots i.p.v. een waveform: die zou suggereren dat er al audio
        # binnenkomt terwijl de microfoon nog opengaat (canvas 03).
        dots_left = dots_anchor - 8 - 18
        self._paint_marching_dots(painter, dots_left, QColor(COLOR_PREPARING))
        text_left = int(self._LEFT + 10 + 10)
        text_right = dots_left - 10
        width = max(0, text_right - text_left)

        painter.setPen(QColor(TEXT_COLOR))
        painter.setFont(self._font(14, bold=True))
        label = state_label(RecordingState.PREPARING)
        text_top = self._stacked_text_top()
        if self._status_hint:
            painter.drawText(
                QRect(text_left, text_top, width, 20),
                Qt.AlignVCenter | Qt.AlignLeft,
                label,
            )
            painter.setPen(QColor(SUBTLE_COLOR))
            painter.setFont(self._font(11))
            painter.drawText(
                QRect(text_left, text_top + 20, width, 16),
                Qt.AlignVCenter | Qt.AlignLeft,
                self._status_hint,
            )
        else:
            painter.drawText(
                QRect(text_left, 0, width, INDICATOR_HEIGHT),
                Qt.AlignVCenter | Qt.AlignLeft,
                label,
            )

    def _paint_recording(self, painter: QPainter) -> None:
        self._pulse_dot(painter, self._LEFT, 11.0, QColor(COLOR_RECORDING_DOT))
        label = state_label(RecordingState.RECORDING)
        label_x = self._LEFT + 11 + 10
        text_w = self._recording_text_width()

        # Boven: "Opname" met de waveform over de rest van de breedte.
        # Onder: looptijd, stilte/tijd/modus naast elkaar, sprekersicoon en stop.
        painter.setPen(QColor(COLOR_RECORDING_DOT))
        painter.setFont(self._font(13, bold=True))
        painter.drawText(
            QRect(label_x, 5, text_w + 4, 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            label,
        )
        elapsed = elapsed_label(self._elapsed_seconds())
        elapsed_top = int(self._recording_indicator_cy() - 8)
        painter.setPen(QColor(SUBTLE_COLOR))
        painter.setFont(self._font(11))
        painter.drawText(
            QRect(label_x, elapsed_top, text_w + 4, 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            elapsed,
        )

        x_left, x_right, wave_cy, max_half = self._recording_waveform_band()
        self._paint_waveform(
            painter,
            QColor(COLOR_RECORDING),
            x_left,
            x_right,
            cy=wave_cy,
            max_half=max_half,
            points=self._waveform_point_count(x_right - x_left),
            bar_width=1.7,
            floor=0.6,
        )

        bottom_cy = self._recording_indicator_cy()
        tag_right = self._mode_tag_right_x()
        if tag_right is not None:
            self._draw_mode_tag(painter, tag_right, center_y=bottom_cy)
        leds = self._chunk_led_span()
        if leds:
            self._paint_chunk_leds(painter, self._recording_content_left() + leds, cy=bottom_cy)
        meter = self._queue_meter_span()
        if meter:
            meter_left = self._recording_content_left() + (leds + 10 if leds else 0)
            self._paint_queue_meter(painter, meter_left, cy=bottom_cy)

        speakers = self._speakers_rect()
        if speakers is not None:
            self._paint_speaker_button(painter, speakers)

        stop = self._stop_rect()

        # Canvas 04/10: gevulde knop 36×36 radius 12 met wit vierkant 12×12 —
        # leest als knop, niet als vlak.
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._control_fill(COLOR_RECORDING))
        painter.drawRoundedRect(QRectF(stop), 12, 12)
        painter.setBrush(QColor("#FFFFFF"))
        square = 12.0
        painter.drawRoundedRect(
            QRectF(
                stop.center().x() - square / 2 + 1,
                stop.center().y() - square / 2 + 1,
                square,
                square,
            ),
            3,
            3,
        )

    def _hotkey_chips_left(self, right_x: int) -> int | None:
        """Linkerrand van de toets-chips, of None als er geen sneltoets is."""

        span = self._hotkey_chip_widths(right_x)
        if span is None:
            return None
        left, _widths = span
        return left

    def _hotkey_chip_widths(self, right_x: int) -> tuple[int, list[int]] | None:
        chips = hotkey_chips(self._hotkey_label)
        if not chips:
            return None
        metrics = QFontMetrics(self._font(10))
        pad_x, gap = _CHIP_PAD_X, _CHIP_GAP
        widths = [metrics.horizontalAdvance(chip) + pad_x * 2 for chip in chips]
        total = sum(widths) + gap * (len(widths) - 1)
        return right_x - total, widths

    def _draw_hotkey_chips(
        self,
        painter: QPainter,
        right_x: int,
        *,
        top: float | None = None,
        left: int | None = None,
    ) -> int:
        """Sneltoets als omrande toetsjes; retourneert de linkerrand.

        Chips lezen op 11 px sneller dan "Ctrl+Alt+R" als doorlopende tekst
        (canvas 01). Zonder sneltoets verandert er niets aan de layout.
        """

        chips = hotkey_chips(self._hotkey_label)
        span = self._hotkey_chip_widths(right_x)
        if not chips or span is None:
            return right_x

        aligned_left, widths = span
        if left is not None:
            aligned_left = left
        height, gap = 18, _CHIP_GAP
        y = (INDICATOR_HEIGHT - height) / 2.0 if top is None else top

        x = float(aligned_left)
        for chip, width in zip(chips, widths, strict=True):
            painter.setPen(QPen(QColor(255, 255, 255, 46)))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(x, y, width, height), 4, 4)
            painter.setPen(QColor(SUBTLE_COLOR))
            painter.drawText(QRectF(x, y, width, height), Qt.AlignCenter, chip)
            x += width + gap
        return int(aligned_left)

    def _draw_mode_tag(
        self, painter: QPainter, right_x: int, *, center_y: float | None = None
    ) -> int:
        painter.setFont(self._font(11, bold=True))
        metrics = painter.fontMetrics()
        height, pad, gap = 20, 8, 6
        cy = self._CY if center_y is None else center_y
        y = int(cy - height / 2)
        if self._mode == "meeting":
            text = i18n.t("state.tag.meeting")
            text_w = metrics.horizontalAdvance(text)
            tag_w = pad * 2 + 6 + gap + text_w
            left = right_x - tag_w
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(92, 147, 199, 51))
            painter.drawRoundedRect(QRectF(left, y, tag_w, height), 10, 10)
            painter.setBrush(QColor(COLOR_MEETING_DOT))
            painter.drawEllipse(QRectF(left + pad, cy - 3, 6, 6))
            painter.setPen(QColor(COLOR_MEETING_TEXT))
            painter.drawText(
                QRectF(left + pad + 6 + gap, y, text_w + 2, height),
                Qt.AlignVCenter | Qt.AlignLeft,
                text,
            )
            return int(left)
        glyph = "●" if self._mode == "ptt" else "↔"
        key = "state.tag.ptt" if self._mode == "ptt" else "state.tag.toggle"
        combined = f"{glyph} {i18n.t(key)}"
        text_w = metrics.horizontalAdvance(combined)
        tag_w = pad * 2 + text_w
        left = right_x - tag_w
        # Canvas 08: gevuld = nú actief (ptt ingedrukt), outline = passief. Een
        # vúlverschil, geen kleurverschil — blijft leesbaar zonder kleur.
        filled = mode_tag_is_filled(self._mode, held=self._control_held)
        if filled:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(TAG_TEXT_COLOR))
            painter.drawRoundedRect(QRectF(left, y, tag_w, height), 10, 10)
            painter.setPen(QColor("#151719"))
        else:
            painter.setPen(QPen(QColor(255, 255, 255, 46)))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(QRectF(left, y, tag_w, height), 10, 10)
            painter.setPen(QColor(TAG_TEXT_COLOR))
        painter.drawText(
            QRectF(left + pad, y, text_w + 2, height),
            Qt.AlignVCenter | Qt.AlignLeft,
            combined,
        )
        return int(left)

    def _chunk_led_pen(self, color: QColor, *, lit: bool) -> QPen:
        pen = QPen(color)
        pen.setWidthF(2.0 if lit else 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        return pen

    def _paint_chunk_led_diamond(
        self,
        painter: QPainter,
        cx: float,
        color: QColor,
        *,
        lit: bool,
        cy: float | None = None,
    ) -> None:
        """Ruit = knip bij stilte (VAD)."""

        center = self._CY if cy is None else cy
        half_w, half_h = 5.5, 6.5
        path = QPainterPath()
        path.moveTo(cx, center - half_h)
        path.lineTo(cx + half_w, center)
        path.lineTo(cx, center + half_h)
        path.lineTo(cx - half_w, center)
        path.closeSubpath()
        if lit:
            fill = QColor(color)
            fill.setAlpha(70)
            painter.setBrush(fill)
        else:
            painter.setBrush(Qt.NoBrush)
        painter.setPen(self._chunk_led_pen(color, lit=lit))
        painter.drawPath(path)

    def _paint_chunk_led_clock(
        self,
        painter: QPainter,
        cx: float,
        color: QColor,
        *,
        lit: bool,
        cy: float | None = None,
    ) -> None:
        """Stopwatch = knip op het tijdvenster."""

        center = self._CY if cy is None else cy
        radius = 5.5
        if lit:
            fill = QColor(color)
            fill.setAlpha(70)
            painter.setBrush(fill)
        else:
            painter.setBrush(Qt.NoBrush)
        painter.setPen(self._chunk_led_pen(color, lit=lit))
        painter.drawEllipse(QRectF(cx - radius, center - radius, radius * 2, radius * 2))
        # Kroon boven 12 uur — leest als stopwatch, niet als gewone klok.
        painter.drawLine(QPointF(cx, center - radius), QPointF(cx, center - radius - 2.2))
        painter.drawLine(
            QPointF(cx - 2.2, center - radius - 2.2),
            QPointF(cx + 2.2, center - radius - 2.2),
        )
        # Wijzers: korte naar 12, langere naar ~2 uur.
        painter.drawLine(QPointF(cx, center), QPointF(cx, center - 3.2))
        painter.drawLine(QPointF(cx, center), QPointF(cx + 3.4, center + 0.8))

    def _paint_chunk_leds(self, painter: QPainter, right_x: int, *, cy: float | None = None) -> int:
        """Twee LCD-iconen (ruit stilte, stopwatch tijd), rechts uitgelijnd op ``right_x``."""

        enabled, vad_on, fixed_on = chunk_led_snapshot()
        if not enabled:
            return right_x

        size = _CHUNK_LED_SIZE
        gap = _CHUNK_LED_GAP
        width = size + gap + size
        left = right_x - width
        vad_cx = left + size / 2
        time_cx = left + size + gap + size / 2

        self._paint_chunk_led_diamond(
            painter,
            vad_cx,
            QColor(COLOR_CHUNK_LED_VAD if vad_on else COLOR_CHUNK_LED_IDLE),
            lit=vad_on,
            cy=cy,
        )
        self._paint_chunk_led_clock(
            painter,
            time_cx,
            QColor(COLOR_CHUNK_LED_FIXED if fixed_on else COLOR_CHUNK_LED_IDLE),
            lit=fixed_on,
            cy=cy,
        )
        return int(left)

    def _paint_queue_meter(self, painter: QPainter, left_x: int, *, cy: float) -> int:
        """Wachtrij van Whisper-chunks: cellen, ``diepte/capaciteit`` en waarschuwing.

        Kleur versterkt alleen: bijna vol/vol krijgt óók een driehoek en vette
        tekst, en cellen zijn gevuld versus omlijnd. Rood blijft voor opnemen.
        Retourneert de rechterrand.
        """

        visible, depth, capacity = queue_meter_snapshot()
        if not visible:
            return left_x
        level = queue_meter_level(depth, capacity)
        color = QColor(COLOR_QUEUE_OK if level == "ok" else COLOR_QUEUE_WARN)
        cells = self._queue_meter_cells(capacity)
        filled = cells if depth >= capacity else min(cells, depth * cells // capacity)
        if depth > 0 and filled == 0:
            filled = 1

        pen = QPen(color)
        pen.setWidthF(1.2)
        x = float(left_x)
        for index in range(cells):
            rect = QRectF(x, cy - _QUEUE_CELL_H / 2, _QUEUE_CELL_W, _QUEUE_CELL_H)
            if index < filled:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
            else:
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, 1.5, 1.5)
            x += _QUEUE_CELL_W + _QUEUE_CELL_GAP
        x += _QUEUE_TEXT_GAP - _QUEUE_CELL_GAP

        text = f"{depth}/{capacity}"
        text_w = QFontMetrics(self._font(11)).horizontalAdvance(f"{capacity}/{capacity}")
        painter.setPen(color)
        painter.setFont(self._font(11, bold=level != "ok"))
        painter.drawText(
            QRectF(x, cy - 8, text_w + 2, 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            text,
        )
        x += text_w + _QUEUE_TEXT_GAP

        if level != "ok":
            half = _QUEUE_WARN_SIZE / 2
            tri = QPainterPath()
            tri.moveTo(x + half, cy - half)
            tri.lineTo(x + _QUEUE_WARN_SIZE, cy + half - 1)
            tri.lineTo(x, cy + half - 1)
            tri.closeSubpath()
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(tri)
            painter.drawLine(QPointF(x + half, cy - 2), QPointF(x + half, cy + 1.5))
        return int(x + _QUEUE_WARN_SIZE)

    @staticmethod
    def _resample_levels(levels: list[float], count: int) -> list[float]:
        """Rek de meetpunten uit tot een dichte strook, zonder de buffer te vergroten."""

        if count <= 0:
            return []
        if not levels:
            return [0.0] * count
        if len(levels) == 1 or count == 1:
            return [levels[-1]] * count
        last = len(levels) - 1
        stretched: list[float] = []
        for index in range(count):
            pos = last * index / (count - 1)
            low = int(pos)
            high = min(low + 1, last)
            frac = pos - low
            stretched.append(levels[low] * (1.0 - frac) + levels[high] * frac)
        return stretched

    def _paint_waveform(
        self,
        painter: QPainter,
        color: QColor,
        x_left: float,
        x_right: float,
        *,
        cy: float | None = None,
        max_half: float | None = None,
        points: int | None = None,
        bar_width: float | None = None,
        floor: float = 1.5,
    ) -> None:
        region = max(0.0, x_right - x_left)
        if region <= 0:
            return
        levels = snapshot_levels()
        padded = [0.0] * (NUM_BARS - len(levels)) + levels[-NUM_BARS:]
        samples = padded if points is None else self._resample_levels(padded, points)
        if not samples:
            return
        slot = region / len(samples)
        width = WAVEFORM_BAR_WIDTH if bar_width is None else bar_width
        center = self._CY if cy is None else cy
        amplitude = WAVEFORM_BAR_MAX_HEIGHT / 2.0 if max_half is None else max_half
        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        for index, level in enumerate(samples):
            half = max(floor, min(1.0, level * WAVEFORM_GAIN) * amplitude)
            cx = x_left + slot * index + slot / 2
            painter.drawRoundedRect(QRectF(cx - width / 2, center - half, width, half * 2), 1, 1)

    def _paint_transcribing(self, painter: QPainter) -> None:
        """Zelfde raster als opnemen: titel + strook boven, detail + knoppen onder."""

        painter.setBrush(Qt.NoBrush)
        pen = QPen(QColor(COLOR_TRANSCRIBING))
        pen.setWidthF(2.0)
        painter.setPen(pen)
        diameter = 13.0
        arc = QRectF(self._LEFT, self._CY - diameter / 2, diameter, diameter)
        start = (self._frame * 12) % 360
        painter.drawArc(arc, int(-start * 16), int(300 * 16))

        label_x = self._LEFT + 11 + 10
        text_w = self._transcribing_text_width()
        label = state_label(RecordingState.TRANSCRIBING)
        painter.setPen(QColor(TEXT_COLOR))
        painter.setFont(self._font(13, bold=True))
        painter.drawText(
            QRect(label_x, 5, text_w + 4, 16),
            Qt.AlignVCenter | Qt.AlignLeft,
            label,
        )

        percent = get_transcription_progress()
        if percent is not None:
            painter.setPen(QColor(COLOR_TRANSCRIBING_TEXT))
            painter.setFont(self._font(11))
            painter.drawText(
                QRect(label_x, int(self._recording_indicator_cy() - 8), text_w + 4, 16),
                Qt.AlignVCenter | Qt.AlignLeft,
                f"{percent} %",
            )

        band_left = float(self._transcribing_content_left())
        band_right = self._top_band_right()
        bar = self._progress_bar_rect()
        if bar is not None and percent is not None:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(PROGRESS_TRACK_COLOR))
            radius = PROGRESS_BAR_HEIGHT / 2.0
            painter.drawRoundedRect(QRectF(bar), radius, radius)
            filled = self._progress_fill_width(bar, percent)
            if filled > 0:
                painter.setBrush(QColor(COLOR_TRANSCRIBING))
                painter.drawRoundedRect(
                    QRectF(bar.left(), bar.top(), filled, bar.height()), radius, radius
                )
        else:
            self._paint_band_dots(painter, band_left, band_right, 13.0, QColor(COLOR_TRANSCRIBING))

        bottom_cy = self._recording_indicator_cy()
        tag_right = self._mode_tag_right_x()
        if tag_right is not None:
            self._draw_mode_tag(painter, tag_right, center_y=bottom_cy)
        speakers = self._speakers_rect()
        if speakers is not None:
            self._paint_speaker_button(painter, speakers)

    def _paint_band_dots(
        self, painter: QPainter, x_left: float, x_right: float, cy: float, color: QColor
    ) -> None:
        """Marcherende puntjes over de strook waar bij opname de waveform staat."""

        span = x_right - x_left
        if span < 12:
            return
        step = 8.0
        count = max(3, int(span / step))
        active = (self._frame // 4) % count
        painter.setPen(Qt.NoPen)
        for index in range(count):
            dist = min((index - active) % count, (active - index) % count)
            dot = QColor(color)
            dot.setAlpha(255 if dist == 0 else (150 if dist == 1 else 55))
            painter.setBrush(dot)
            x = x_left + (index + 0.5) * (span / count)
            painter.drawEllipse(QRectF(x - 1.5, cy - 1.5, 3, 3))

    def _paint_marching_dots(
        self, painter: QPainter, x: float, color: QColor | None = None
    ) -> None:
        active = (self._frame // 4) % 3
        painter.setPen(Qt.NoPen)
        base = color if color is not None else QColor(COLOR_TRANSCRIBING)
        for index in range(3):
            dot = QColor(base)
            dot.setAlpha(255 if index == active else 90)
            painter.setBrush(dot)
            painter.drawEllipse(QRectF(x + index * 7, self._CY - 2, 4, 4))

    def _paint_cancelled(self, painter: QPainter) -> None:
        painter.setBrush(Qt.NoBrush)
        pen = QPen(QColor(COLOR_CANCELLED))
        pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.drawEllipse(QRectF(self._LEFT, self._CY - 6, 12, 12))
        painter.drawLine(
            QPointF(self._LEFT + 1, self._CY + 4), QPointF(self._LEFT + 11, self._CY - 4)
        )
        painter.setPen(QColor(MUTED_COLOR))
        painter.setFont(self._font(14, bold=True))
        painter.drawText(
            QRect(self._LEFT + 12 + 11, 0, 180, INDICATOR_HEIGHT),
            Qt.AlignVCenter | Qt.AlignLeft,
            state_label(RecordingState.CANCELLED),
        )
        # Canvas 06: krimpend streepje toont hoe lang de melding nog blijft.
        track_w, track_h = 44, 3
        track_x = INDICATOR_WIDTH - 16 - track_w
        track_y = (INDICATOR_HEIGHT - track_h) / 2.0
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(PROGRESS_TRACK_COLOR))
        painter.drawRoundedRect(QRectF(track_x, track_y, track_w, track_h), 1.5, 1.5)
        remaining = self._transient_fraction()
        if remaining > 0:
            painter.setBrush(QColor("#4C545E"))
            painter.drawRoundedRect(
                QRectF(track_x, track_y, track_w * remaining, track_h), 1.5, 1.5
            )

        painter.setPen(QColor("#6E757D"))
        painter.setFont(self._font(11))
        painter.drawText(
            QRect(0, 0, track_x - 10, INDICATOR_HEIGHT),
            Qt.AlignVCenter | Qt.AlignRight,
            i18n.t("state.cancelled_note"),
        )

    def _paint_error(self, painter: QPainter) -> None:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(COLOR_ERROR))
        top = self._CY - 6
        triangle = QPainterPath()
        triangle.moveTo(self._LEFT + 7, top)
        triangle.lineTo(self._LEFT + 14, top + 12)
        triangle.lineTo(self._LEFT, top + 12)
        triangle.closeSubpath()
        painter.drawPath(triangle)

        text_left = int(self._LEFT + 14 + 10)
        retry = self._retry_rect()
        text_right = (retry.left() - 10) if retry is not None else (INDICATOR_WIDTH - 16)
        text_width = max(0, text_right - text_left)

        painter.setPen(QColor(COLOR_ERROR_LABEL))
        painter.setFont(self._font(13, bold=True))
        label = state_label(RecordingState.ERROR)
        text_top = self._stacked_text_top()
        if self._status_hint:
            painter.drawText(
                QRect(text_left, text_top, text_width, 20),
                Qt.AlignVCenter | Qt.AlignLeft,
                label,
            )
            painter.setPen(QColor(MUTED_COLOR))
            painter.setFont(self._font(11))
            metrics = painter.fontMetrics()
            painter.drawText(
                QRect(text_left, text_top + 20, text_width, 16),
                Qt.AlignVCenter | Qt.AlignLeft,
                metrics.elidedText(self._status_hint, Qt.TextElideMode.ElideRight, text_width),
            )
        else:
            painter.drawText(
                QRect(text_left, 0, text_width, INDICATOR_HEIGHT),
                Qt.AlignVCenter | Qt.AlignLeft,
                label,
            )

        if retry is not None:
            # Gevulde amber knop met donkere tekst: de enige actie in deze
            # state, dus hij mag de aandacht trekken.
            painter.setPen(Qt.NoPen)
            painter.setBrush(self._control_fill(COLOR_ERROR, target="retry"))
            painter.drawRoundedRect(QRectF(retry), 10, 10)
            painter.setPen(QColor("#151719"))
            painter.setFont(self._font(11, bold=True))
            painter.drawText(retry, Qt.AlignCenter, i18n.t("state.error_retry_action"))
