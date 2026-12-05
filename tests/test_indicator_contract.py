"""Tests voor het gedeelde indicator-contract (geen GUI)."""

from __future__ import annotations

import pytest

from indicator import RecordingState, notify_state, push_level, reset_levels
from indicator._contract import (
    DestinationPillModel,
    chunk_led_snapshot,
    clear_queue_meter,
    destination_display_name,
    drain_status_queue,
    push_loopback_level,
    push_mic_level,
    queue_meter_level,
    queue_meter_snapshot,
    reset_source_levels,
    set_chunk_leds_enabled,
    set_queue_meter,
    signal_chunk_trigger,
    snapshot_levels,
    snapshot_loopback_levels,
    snapshot_mic_levels,
)


def test_recording_state_values() -> None:
    assert {s.name for s in RecordingState} == {
        "IDLE",
        "PREPARING",
        "RECORDING",
        "TRANSCRIBING",
        "CANCELLED",
        "ERROR",
    }


def test_notify_state_queues() -> None:
    """Queue-items zijn (state, mode, hint); zonder hint → lege string."""

    drain_status_queue()
    notify_state(RecordingState.RECORDING, "toggle")
    notify_state(RecordingState.TRANSCRIBING, "ptt")
    items = drain_status_queue()
    assert items == [
        (RecordingState.RECORDING, "toggle", ""),
        (RecordingState.TRANSCRIBING, "ptt", ""),
    ]


def test_notify_state_carries_hint_on_error_and_preparing() -> None:
    drain_status_queue()
    notify_state(RecordingState.PREPARING, "toggle", hint="Model laden…")
    notify_state(RecordingState.ERROR, "ptt", hint="Microfoon niet beschikbaar")
    items = drain_status_queue()
    assert items == [
        (RecordingState.PREPARING, "toggle", "Model laden…"),
        (RecordingState.ERROR, "ptt", "Microfoon niet beschikbaar"),
    ]


def test_notify_state_clears_hint_on_idle_and_active_states() -> None:
    drain_status_queue()
    notify_state(RecordingState.ERROR, "toggle", hint="Fout")
    notify_state(RecordingState.IDLE, "toggle", hint="wordt genegeerd")
    notify_state(RecordingState.PREPARING, "toggle", hint="Voorbereiden")
    notify_state(RecordingState.RECORDING, "toggle", hint="ook genegeerd")
    notify_state(RecordingState.ERROR, "toggle", hint="Fout 2")
    notify_state(RecordingState.TRANSCRIBING, "toggle", hint="genegeerd")
    items = drain_status_queue()
    assert items == [
        (RecordingState.ERROR, "toggle", "Fout"),
        (RecordingState.IDLE, "toggle", ""),
        (RecordingState.PREPARING, "toggle", "Voorbereiden"),
        (RecordingState.RECORDING, "toggle", ""),
        (RecordingState.ERROR, "toggle", "Fout 2"),
        (RecordingState.TRANSCRIBING, "toggle", ""),
    ]


def test_notify_state_without_hint_is_compatible() -> None:
    drain_status_queue()
    notify_state(RecordingState.ERROR, "toggle")
    notify_state(RecordingState.PREPARING, "meeting")
    items = drain_status_queue()
    assert items == [
        (RecordingState.ERROR, "toggle", ""),
        (RecordingState.PREPARING, "meeting", ""),
    ]


def test_levels_buffer() -> None:
    reset_levels()
    push_level(0.1)
    push_level(0.2)
    assert snapshot_levels() == [0.1, 0.2]
    reset_levels()
    assert snapshot_levels() == []


def test_source_levels_are_independent() -> None:
    reset_source_levels()
    push_mic_level(0.3)
    push_loopback_level(0.7)
    assert snapshot_mic_levels() == [0.3]
    assert snapshot_loopback_levels() == [0.7]
    reset_source_levels()
    assert snapshot_mic_levels() == []
    assert snapshot_loopback_levels() == []


def test_source_levels_respect_maxlen() -> None:
    from indicator._contract import NUM_BARS

    reset_source_levels()
    for i in range(NUM_BARS + 5):
        push_mic_level(i * 0.01)
        push_loopback_level(0.0)
    mic = snapshot_mic_levels()
    assert len(mic) == NUM_BARS
    assert mic[0] == pytest.approx(5 * 0.01)


def test_destination_display_name_truncates() -> None:
    assert destination_display_name(None) == ""
    assert destination_display_name("  kort  ") == "kort"
    long = "a" * 40
    shown = destination_display_name(long)
    assert shown.endswith("…")
    assert len(shown) == 24


def test_destination_pill_visible_when_active() -> None:
    model = DestinationPillModel()
    assert not model.idle_visible
    model.set_destination("Boodschappen")
    assert model.idle_visible
    assert model.name == "Boodschappen"


def test_destination_pill_dismiss_hides_but_keeps_name() -> None:
    model = DestinationPillModel()
    model.set_destination("Notities")
    model.dismiss()
    assert not model.idle_visible
    assert model.name == "Notities"


def test_destination_pill_reshown_on_recording_started() -> None:
    model = DestinationPillModel()
    model.set_destination("Werk")
    model.dismiss()
    model.on_recording_started()
    assert model.idle_visible
    assert model.name == "Werk"


def test_destination_pill_reshown_on_set_destination() -> None:
    model = DestinationPillModel()
    model.set_destination("A")
    model.dismiss()
    model.set_destination("A")  # opnieuw dezelfde ook
    assert model.idle_visible
    model.dismiss()
    model.set_destination("B")
    assert model.idle_visible
    assert model.name == "B"


def test_destination_pill_clear_hides() -> None:
    model = DestinationPillModel()
    model.set_destination("X")
    model.set_destination(None)
    assert not model.idle_visible
    assert model.name is None


def test_destination_pill_dismiss_noop_without_destination() -> None:
    model = DestinationPillModel()
    model.dismiss()
    assert not model.idle_visible


def test_mode_tag_meeting() -> None:
    from indicator._contract import mode_tag

    assert "meeting" in mode_tag("meeting").lower()


def test_chunk_leds_disabled_ignore_triggers() -> None:
    set_chunk_leds_enabled(False)
    signal_chunk_trigger("vad")
    signal_chunk_trigger("fixed")
    assert chunk_led_snapshot() == (False, False, False)


def test_chunk_leds_flash_on_trigger() -> None:
    set_chunk_leds_enabled(True)
    assert chunk_led_snapshot() == (True, False, False)
    signal_chunk_trigger("vad")
    enabled, vad_on, fixed_on = chunk_led_snapshot()
    assert enabled and vad_on and not fixed_on
    signal_chunk_trigger("fixed")
    enabled, vad_on, fixed_on = chunk_led_snapshot()
    assert enabled and vad_on and fixed_on
    set_chunk_leds_enabled(False)
    assert chunk_led_snapshot() == (False, False, False)


def test_queue_meter_publishes_depth_and_capacity() -> None:
    clear_queue_meter()
    assert queue_meter_snapshot() == (False, 0, 0)
    set_queue_meter(2, 4)
    assert queue_meter_snapshot() == (True, 2, 4)
    clear_queue_meter()
    assert queue_meter_snapshot() == (False, 0, 0)


def test_queue_meter_clamps_negative_values() -> None:
    set_queue_meter(-3, -1)
    assert queue_meter_snapshot() == (False, 0, 0)


def test_queue_meter_hidden_when_chunk_leds_disabled() -> None:
    set_queue_meter(1, 4)
    set_chunk_leds_enabled(False)
    assert queue_meter_snapshot() == (False, 0, 0)


@pytest.mark.parametrize(
    ("depth", "capacity", "level"),
    [
        (0, 4, "ok"),
        (2, 4, "ok"),
        (3, 4, "near"),
        (4, 4, "full"),
        (6, 4, "full"),
        (0, 0, "ok"),
        (7, 10, "near"),
        (6, 10, "ok"),
    ],
)
def test_queue_meter_level_thresholds(depth: int, capacity: int, level: str) -> None:
    assert queue_meter_level(depth, capacity) == level
