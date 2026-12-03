"""
Opname-indicator voor praatMaar.

Gedeeld contract (`RecordingState`, notify/push/reset) plus de Qt status-pill.
`RecordingIndicator` wordt lazy geïmporteerd zodat contracttests geen QApplication
hoeven te maken.
"""

from __future__ import annotations

from typing import Any

from ._contract import (
    RecordingState,
    chunk_led_snapshot,
    clear_queue_meter,
    notify_state,
    push_level,
    push_loopback_level,
    push_mic_level,
    queue_meter_snapshot,
    reset_levels,
    reset_source_levels,
    set_chunk_leds_enabled,
    set_queue_meter,
    set_transcription_progress,
    signal_chunk_trigger,
)

__all__ = [
    "RecordingState",
    "RecordingIndicator",
    "chunk_led_snapshot",
    "clear_queue_meter",
    "notify_state",
    "push_level",
    "push_mic_level",
    "push_loopback_level",
    "queue_meter_snapshot",
    "reset_levels",
    "reset_source_levels",
    "set_chunk_leds_enabled",
    "set_queue_meter",
    "set_transcription_progress",
    "signal_chunk_trigger",
]


def _select_indicator() -> Any:
    from ._qt import RecordingIndicator

    return RecordingIndicator


def __getattr__(name: str) -> Any:
    if name == "RecordingIndicator":
        return _select_indicator()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
