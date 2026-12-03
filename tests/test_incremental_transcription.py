"""Chunk-transcriptie: partials per audio-stuk; finaal = concatenatie (+ staart)."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import numpy as np
import pytest

from modules._contract import CycleEvent, CycleEventType
from opnamesessie import Opnamesessie


class FakeHost:
    def paste(self) -> None:
        pass


class FakeStream:
    def __init__(self) -> None:
        self.started = False
        self.stopped = False
        self.closed = False
        self.active = False

    def start(self) -> None:
        self.started = True
        self.active = True

    def stop(self) -> None:
        self.stopped = True
        self.active = False

    def close(self) -> None:
        self.closed = True
        self.active = False


class FakeSoundDevice:
    def __init__(self) -> None:
        self.last_callback: Any = None
        self.stream = FakeStream()
        self.default_input: dict[str, Any] = {
            "name": "Default Mic",
            "hostapi": 0,
            "max_input_channels": 1,
        }

    def query_devices(self, *args: Any, kind: str | None = None, **_kwargs: Any) -> Any:
        if kind == "input" or not args:
            if kind == "input":
                return dict(self.default_input)
            return [dict(self.default_input)]
        raise ValueError(f"missing device {args[0]}")

    def InputStream(self, **kwargs: Any) -> FakeStream:
        self.last_callback = kwargs.get("callback")
        return self.stream


class SequenceModel:
    """Whisper-stub met vaste teksten per call."""

    def __init__(
        self,
        texts: list[str] | None = None,
        word_timings: list[list[tuple[str, float, float]]] | None = None,
    ) -> None:
        self.texts = list(texts or ["chunk tekst"])
        self.word_timings = word_timings
        self.calls: list[str] = []
        self.kwargs: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self._call_index = 0

    def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
        with self.lock:
            idx = self._call_index
            self._call_index += 1
            self.calls.append(path)
            self.kwargs.append(dict(kwargs))
            text = self.texts[idx] if idx < len(self.texts) else self.texts[-1]
            timings = None
            if self.word_timings is not None:
                timings = (
                    self.word_timings[idx]
                    if idx < len(self.word_timings)
                    else self.word_timings[-1]
                )

        segment = MagicMock()
        segment.text = text
        segment.end = 0.5
        segment.words = (
            [SimpleNamespace(word=word, start=start, end=end) for word, start, end in timings]
            if timings
            else None
        )
        return [segment], MagicMock()


def _write_wav(path: Path, _rate: int, data: np.ndarray) -> None:
    path.write_bytes(b"RIFF" + data.tobytes()[:8])


@pytest.fixture
def events() -> list[CycleEvent]:
    return []


@pytest.fixture
def saves() -> list[Path]:
    return []


def _make_session(
    *,
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
    model: SequenceModel,
    incremental: bool,
    chunk_mode: str = "fixed",
    chunk_seconds: float = 0.12,
    vad_ms: int = 2000,
    min_seconds: float = 0.05,
) -> Opnamesessie:
    sd = FakeSoundDevice()

    def save_transcript(text: str) -> Path:
        path = tmp_path / f"saved-{len(saves)}.txt"
        path.write_text(text, encoding="utf-8")
        saves.append(path)
        return path

    sess = Opnamesessie(
        host=FakeHost(),
        sample_rate=16000,
        channels=1,
        minimum_recording_seconds=0.05,
        auto_paste=False,
        paste_delay_seconds=0.0,
        language="nl",
        delete_temp_audio=True,
        mode="toggle",
        warm_microphone=False,
        incremental_transcription=incremental,
        incremental_min_seconds=min_seconds,
        incremental_chunk_mode=chunk_mode,
        incremental_chunk_seconds=chunk_seconds,
        incremental_vad_ms=vad_ms,
        wait_until_modifiers_clear=lambda: None,
        on_ready=lambda: None,
        notify=lambda *_args, **_kwargs: None,
        push_level=lambda _level: None,
        reset_levels=lambda: None,
        emit_event=events.append,
        copy_text=lambda _text: None,
        save_transcript=save_transcript,
    )
    sess.bind_audio(numpy_mod=np, sounddevice_mod=sd, write_wav=_write_wav)
    sess.model = model
    sess._sd_ref = sd  # type: ignore[attr-defined]
    sess._chunk_poll_seconds = 0.05
    return sess


def _feed_audio(session: Opnamesessie, seconds: float = 0.2) -> None:
    sd = session._sd_ref  # type: ignore[attr-defined]
    assert sd.last_callback is not None
    frames = max(1, int(session.sample_rate * seconds))
    sd.last_callback(np.zeros((frames, 1), dtype=np.float32), frames, None, None)


def _wait_until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("timeout waiting for condition")


def _wait_past_minimum_recording(session: Opnamesessie) -> None:
    """Stop uses wall-clock duration; simulated audio does not advance it."""

    _wait_until(
        lambda: (
            session._recording_started_at is not None
            and (time.monotonic() - session._recording_started_at)
            >= session.minimum_recording_seconds
        ),
        timeout=1.0,
    )


def _chunk_job(
    session: Opnamesessie,
    *,
    seconds: float = 0.1,
    session_id: str = "test-sid",
    commit_end_sample: int | None = None,
) -> Any:
    from dicteercyclus.incremental import _ChunkWhisperJob

    piece = np.zeros(int(session.sample_rate * seconds), dtype=np.float32)
    end = int(piece.shape[0]) if commit_end_sample is None else commit_end_sample
    return _ChunkWhisperJob(
        session_id=session_id,
        audio_1d=piece,
        overlap_seconds=0.0,
        reason="fixed",
        live_generation=0,
        commit_end_sample=end,
    )


def test_incremental_emits_partial_events_without_saving(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["eerste deel"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=0.08,
    )
    session.start()
    _feed_audio(session, seconds=0.2)
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_PARTIAL for e in events),
        timeout=3.0,
    )

    assert saves == []
    assert len(model.calls) >= 1
    partials = [e for e in events if e.type == CycleEventType.TRANSCRIPT_PARTIAL]
    assert partials[0].transcript == "eerste deel"

    session.cancel()


def test_stop_uses_chunk_texts_without_full_buffer_retranscription(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["alfa bravo", "alfa bravo charlie"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=0.1,
    )
    session.start()
    _feed_audio(session, seconds=0.15)
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_PARTIAL for e in events),
        timeout=3.0,
    )
    # Blokkeer verdere knippen; voeg staart toe die bij stop getranscribeerd wordt.
    session._incremental_chunk_seconds = 3600.0
    calls_during = len(model.calls)
    _feed_audio(session, seconds=0.12)
    _wait_past_minimum_recording(session)

    session.stop_and_transcribe()
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events),
        timeout=10.0,
    )

    # Hoogstens één extra Whisper voor de staart — geen volle her-run van alles.
    assert len(model.calls) == calls_during + 1
    assert len(saves) == 1
    # Overlap "alfa bravo" wordt ontdubbeld → "alfa bravo charlie"
    assert saves[0].read_text(encoding="utf-8") == "alfa bravo charlie"


def test_stop_without_chunk_falls_back_to_full_whisper(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["volle run"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=60.0,
        min_seconds=0.01,
    )
    session.minimum_recording_seconds = 0.01
    session.start()
    _feed_audio(session)
    time.sleep(0.15)
    assert len(model.calls) == 0

    session.stop_and_transcribe()
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events),
        timeout=5.0,
    )

    assert len(model.calls) == 1
    assert saves[0].read_text(encoding="utf-8") == "volle run"


def test_incremental_off_always_runs_whisper_on_stop(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["uit"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=False,
    )
    session.minimum_recording_seconds = 0.01
    session.start()
    _feed_audio(session)
    time.sleep(0.15)
    assert len(model.calls) == 0

    session.stop_and_transcribe()
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events),
        timeout=5.0,
    )

    assert len(model.calls) == 1
    assert saves[0].read_text(encoding="utf-8") == "uit"


def test_chunk_job_dedupes_against_committed_text_not_enqueue_snapshot(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Jobs dragen geen transcript-snapshot; merge leest committed state bij commit."""

    from dicteercyclus.incremental import _ChunkWhisperJob

    model = SequenceModel(
        [
            "teugels los.",
            "teugels los. hield het paard",
        ]
    )
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = True
    piece = np.zeros(int(session.sample_rate * 0.1), dtype=np.float32)
    session._process_chunk_job(
        _ChunkWhisperJob(
            session_id="test-sid",
            audio_1d=piece,
            overlap_seconds=1.5,
            reason="fixed",
            live_generation=0,
            commit_end_sample=int(piece.shape[0]),
        )
    )
    session._process_chunk_job(
        _ChunkWhisperJob(
            session_id="test-sid",
            audio_1d=piece,
            overlap_seconds=1.5,
            reason="fixed",
            live_generation=0,
            commit_end_sample=int(piece.shape[0]),
        )
    )
    assert " ".join(session._chunk_transcripts) == "teugels los. hield het paard"


def test_chunk_whisper_loop_stays_alive_until_sentinel(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Stop-signaal + lege queue mag de Whisper-worker niet laten stoppen.

    Jobs die de decide-loop ná ``stop.set()`` (vóór de sentinel) enqueue’t,
    moeten nog verwerkt worden — anders is ``_chunk_transcripts`` leeg bij
    finalize en volgt een volle-buffer hertranscriptie.
    """
    from dicteercyclus.incremental import _ChunkWhisperJob

    model = SequenceModel(["behouden"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session.start()
    _wait_until(
        lambda: (
            session._chunk_whisper_thread is not None and session._chunk_whisper_thread.is_alive()
        ),
        timeout=2.0,
    )
    whisper = session._chunk_whisper_thread
    assert session._incremental_stop is not None
    session._incremental_stop.set()
    # Ruim meer dan de 50ms Empty-timeout in de stopping-tak (probe: ~200ms tot exit).
    time.sleep(0.5)
    assert whisper.is_alive(), "worker mag niet op Empty+stopping stoppen"

    piece = np.zeros(int(session.sample_rate * 0.1), dtype=np.float32)
    with session._lock:
        sid = session._session_id or "test"
        gen = session._live_paste_generation
    session._chunk_jobs.put(
        _ChunkWhisperJob(
            session_id=sid,
            audio_1d=piece,
            overlap_seconds=0.0,
            reason="fixed",
            live_generation=gen,
            commit_end_sample=int(piece.shape[0]),
        )
    )
    session._chunk_jobs.put(None)
    whisper.join(timeout=5.0)
    assert not whisper.is_alive()
    assert session._chunk_transcripts == ["behouden"]

    session.cancel()


def test_orphaned_chunk_whisper_exits_when_worker_replaced(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """wait=False restart must not leave a zombie that steals stop sentinels."""

    model = SequenceModel(["x"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session.start()
    _wait_until(
        lambda: (
            session._chunk_whisper_thread is not None and session._chunk_whisper_thread.is_alive()
        ),
        timeout=2.0,
    )
    orphan = session._chunk_whisper_thread
    session._stop_incremental_worker(wait=False)
    _wait_until(lambda: not orphan.is_alive(), timeout=2.0)
    session.cancel()


def test_each_chunk_whispers_bounded_window_not_full_buffer(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["a", "b", "c"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=0.1,
    )
    seen_sizes: list[int] = []
    original = session.create_temporary_wav

    def spy(chunks: list[Any]) -> Path:
        seen_sizes.append(sum(c.shape[0] for c in chunks))
        return original(chunks)

    session.create_temporary_wav = spy  # type: ignore[method-assign]

    session.start()
    _feed_audio(session, seconds=0.12)
    _wait_until(lambda: len(model.calls) >= 1, timeout=3.0)
    _feed_audio(session, seconds=0.12)
    _wait_until(lambda: len(model.calls) >= 2, timeout=3.0)

    assert len(seen_sizes) >= 2
    # Tweede call mag overlap meenemen, maar niet de hele buffer laten groeien
    # zoals de oude volle-hertranscriptie (die verdubbelde ruwweg).
    max_expected = int(session.sample_rate * (0.1 + 1.5 + 0.05))
    assert seen_sizes[1] <= max_expected
    assert seen_sizes[1] < seen_sizes[0] + int(session.sample_rate * 0.12)

    session.cancel()


def test_first_twenty_second_cut_whispers_fourteen_seconds(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["prefix"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=20.0,
    )
    seen_sizes: list[int] = []
    original = session.create_temporary_wav

    def spy(chunks: list[Any]) -> Path:
        seen_sizes.append(sum(int(c.shape[0]) for c in chunks))
        return original(chunks)

    session.create_temporary_wav = spy  # type: ignore[method-assign]
    session.start()
    _feed_audio(session, seconds=20.0)
    _wait_until(lambda: len(seen_sizes) >= 1, timeout=5.0)
    assert seen_sizes[0] == int(session.sample_rate * 14)
    _wait_until(
        lambda: session._committed_through_samples == int(session.sample_rate * 14),
        timeout=5.0,
    )
    session.cancel()


def test_failed_chunk_whisper_does_not_advance_committed(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    class _FailingModel:
        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
            raise RuntimeError("whisper fail")

    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=_FailingModel(),  # type: ignore[arg-type]
        incremental=True,
        chunk_seconds=20.0,
    )
    session.start()
    _feed_audio(session, seconds=20.0)
    _wait_until(
        lambda: session._transcribed_through_samples >= int(session.sample_rate * 20),
        timeout=5.0,
    )
    time.sleep(0.2)
    assert session._committed_through_samples == 0
    session.cancel()


def test_stop_whispers_from_committed_including_held_tail(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    model = SequenceModel(["prefix", "held tail"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=20.0,
    )
    seen_sizes: list[int] = []
    original = session.create_temporary_wav

    def spy(chunks: list[Any]) -> Path:
        seen_sizes.append(sum(int(c.shape[0]) for c in chunks))
        return original(chunks)

    session.create_temporary_wav = spy  # type: ignore[method-assign]
    session.start()
    _feed_audio(session, seconds=20.0)
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_PARTIAL for e in events),
        timeout=5.0,
    )
    _wait_past_minimum_recording(session)
    session.stop_and_transcribe()
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events),
        timeout=10.0,
    )
    assert saves[0].read_text(encoding="utf-8") == "prefix held tail"
    assert seen_sizes[-1] == int(session.sample_rate * 7.5)


def test_cancelled_chunk_job_does_not_commit(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Na cancel/te-kort: session_id mag nog staan, committed niet terugzetten."""

    model = SequenceModel(["late commit"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = False
    session._processing = False
    session._committed_through_samples = 0

    session._process_chunk_job(_chunk_job(session, commit_end_sample=16000))

    assert session._committed_through_samples == 0
    assert session._chunk_transcripts == []
    assert not any(e.type == CycleEventType.TRANSCRIPT_PARTIAL for e in events)


def test_chunk_job_commits_while_stop_is_processing(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Stop zet _processing en joint; in-flight job moet nog landen."""

    model = SequenceModel(["in flight"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = False
    session._processing = True

    session._process_chunk_job(_chunk_job(session, commit_end_sample=16000))

    assert session._committed_through_samples == 16000
    assert session._chunk_transcripts == ["in flight"]


def test_failed_chunk_whisper_is_logged_without_transcript(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _FailingModel:
        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
            raise RuntimeError("whisper fail")

    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=_FailingModel(),  # type: ignore[arg-type]
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = True

    with caplog.at_level(logging.WARNING, logger="dicteercyclus.incremental"):
        session._process_chunk_job(_chunk_job(session, seconds=1.0, commit_end_sample=16000))

    assert session._committed_through_samples == 0
    assert "chunk.whisper failed" in caplog.text
    assert "window=" in caplog.text
    assert "late commit" not in caplog.text
    assert "secret" not in caplog.text.lower()


def test_empty_whisper_raw_on_silence_advances_committed(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Echte stilte (geen afgekeurde spraaksegmenten) schuift committed wel op."""

    model = SequenceModel([""])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = True

    with caplog.at_level(logging.INFO, logger="dicteercyclus.incremental"):
        session._process_chunk_job(_chunk_job(session, commit_end_sample=16000))

    assert session._committed_through_samples == 16000
    assert session._chunk_transcripts == []
    assert "chunk.whisper empty" in caplog.text


def test_rejected_speech_chunk_does_not_advance_committed(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Afgekeurd spraaksegment (bijv. compression-loop) houdt committed vast voor retry."""

    class _CompressionDroppedModel:
        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
            seg = SimpleNamespace(text="lus lus lus", compression_ratio=4.0, end=0.5)
            return [seg], MagicMock()

    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=_CompressionDroppedModel(),  # type: ignore[arg-type]
        incremental=True,
    )
    session._session_id = "test-sid"
    session._recording = True
    session._pending_commit_samples = 16000

    with caplog.at_level(logging.INFO, logger="dicteercyclus.incremental"):
        session._process_chunk_job(_chunk_job(session, commit_end_sample=16000))

    assert session._committed_through_samples == 0
    assert session._pending_commit_samples == 0
    assert session._chunk_transcripts == []
    assert "rejected_speech=True" in caplog.text


def test_queued_chunks_do_not_grow_quadratically_when_whisper_lags(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Bij trage Whisper snijdt chunk 2 vanaf pending commit i.p.v. opnieuw vanaf 0."""

    started_first = threading.Event()
    release_first = threading.Event()

    class _SlowFirstModel:
        def __init__(self) -> None:
            self.calls = 0
            self.lock = threading.Lock()

        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
            with self.lock:
                self.calls += 1
                n = self.calls
            if n == 1:
                started_first.set()
                release_first.wait(timeout=5.0)
            seg = SimpleNamespace(text=f"deel{n}", end=0.5, words=None)
            return [seg], MagicMock()

    model = _SlowFirstModel()
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,  # type: ignore[arg-type]
        incremental=True,
        chunk_seconds=20.0,
    )
    seen_sizes: list[int] = []
    original = session.create_temporary_wav

    def spy(chunks: list[Any]) -> Path:
        seen_sizes.append(sum(int(c.shape[0]) for c in chunks))
        return original(chunks)

    session.create_temporary_wav = spy  # type: ignore[method-assign]
    session.start()
    try:
        _feed_audio(session, seconds=20.0)
        assert started_first.wait(timeout=5.0)
        # Terwijl chunk 1 nog in Whisper hangt, komt er nog 40s binnen (2 extra cuts).
        _feed_audio(session, seconds=20.0)
        _wait_until(
            lambda: session._transcribed_through_samples >= int(session.sample_rate * 40),
            timeout=5.0,
        )
        _feed_audio(session, seconds=20.0)
        _wait_until(
            lambda: session._transcribed_through_samples >= int(session.sample_rate * 60),
            timeout=5.0,
        )
        release_first.set()
        _wait_until(lambda: len(seen_sizes) >= 3, timeout=5.0)

        # Zonder pending_commit_samples waren dit [14s, 34s, 54s]; met fix [14s, 21.5s, 21.5s].
        assert seen_sizes[0] == int(session.sample_rate * 14.0)
        assert seen_sizes[1] == int(session.sample_rate * 21.5)
        assert seen_sizes[2] == int(session.sample_rate * 21.5)
    finally:
        release_first.set()
        session.cancel()


def test_stop_skips_overlap_only_tail_when_uncommitted_audio_tiny(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Geen extra Whisper bij stop als vrijwel alle audio al gecommit is."""

    model = SequenceModel(["eerste blok", "onnodige staart"])
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,
        incremental=True,
        chunk_seconds=2.0,
        min_seconds=1.5,
    )
    session.minimum_recording_seconds = 0.0
    session.start()
    # 2.0s < HOLD_BACK_SECONDS (6.0s) -> commit_window committ meteen tot 2.0s.
    _feed_audio(session, seconds=2.05)
    _wait_until(lambda: session._committed_through_samples >= int(session.sample_rate * 2.0))
    calls_before_stop = len(model.calls)

    session.stop_and_transcribe()
    _wait_until(lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events))

    assert len(model.calls) == calls_before_stop
    assert saves[0].read_text(encoding="utf-8") == "eerste blok"


def test_slice_recorded_audio_exact_across_uneven_chunks(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=SequenceModel(["ok"]),
        incremental=True,
    )
    session.start()
    try:
        full = np.arange(500, dtype=np.float32)
        offsets = [0, 73, 73, 200, 399, 500]
        with session._lock:
            session._audio_chunks.clear()
            session._audio_chunk_ends.clear()
        for a, b in zip(offsets[:-1], offsets[1:], strict=True):
            block = full[a:b].reshape(-1, 1)
            session.audio_callback(block, int(block.shape[0]), None, None)

        for start in (0, 1, 73, 74, 200, 398, 399, 500):
            for end in (start, start + 1, 200, 400, 500):
                if end < start or end > 500:
                    continue
                sliced, total = session._slice_recorded_audio(start, end)
                assert total == 500
                np.testing.assert_array_equal(sliced, full[start:end])
    finally:
        session.cancel()


def test_chunk_whisper_iterates_lazy_segments_inside_locked_model(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    lock_held_on_yield: list[bool] = []
    session_ref: list[Opnamesessie] = []

    class _LazyGeneratorModel:
        def transcribe(self, _path: str, **_kwargs: Any):
            def _gen():
                lock_held_on_yield.append(session_ref[0]._whisper._lock.locked())
                yield SimpleNamespace(text="veilig onder lock", end=0.5, words=None)

            return _gen(), MagicMock()

    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=_LazyGeneratorModel(),  # type: ignore[arg-type]
        incremental=True,
    )
    session_ref.append(session)
    piece = np.zeros((1600, 1), dtype=np.float32)
    assert session._transcribe_chunks_to_text([piece]) == "veilig onder lock"
    assert lock_held_on_yield == [True]


def test_incremental_speaker_labels_dedupe_chunk_and_tail_overlaps(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    class _SegModel:
        def __init__(self) -> None:
            self.calls = 0

        def transcribe(self, _path: str, **_kwargs: Any):
            self.calls += 1
            if self.calls == 1:
                segs = [SimpleNamespace(text="alfa bravo", start=0.0, end=2.0, words=None)]
            else:
                segs = [
                    SimpleNamespace(text="alfa bravo", start=0.0, end=1.5, words=None),
                    SimpleNamespace(text="charlie delta", start=2.0, end=4.0, words=None),
                ]
            return segs, MagicMock()

    class _FakeSpeakerProvider:
        def start_session(self, _sid: str) -> None:
            pass

        def set_labeling_mode(self, _sid: str, _mode: Any) -> None:
            pass

        def observe_pcm(self, *_args: Any) -> None:
            pass

        def assign_speaker(self, segment: Any) -> Any:
            speaker = "spk_1" if (segment.start_ms or 0) < 10_000 else "spk_2"
            return SimpleNamespace(speaker_id=speaker)

    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=_SegModel(),  # type: ignore[arg-type]
        incremental=True,
        chunk_seconds=20.0,
    )
    session.set_speaker_provider(lambda: _FakeSpeakerProvider())
    session.start()
    _feed_audio(session, seconds=20.0)
    _wait_until(lambda: any(e.type == CycleEventType.TRANSCRIPT_PARTIAL for e in events))
    session.stop_and_transcribe()
    _wait_until(
        lambda: any(e.type == CycleEventType.TRANSCRIPT_SAVED for e in events), timeout=10.0
    )

    assert saves[0].read_text(encoding="utf-8") == "[spk_1] alfa bravo\n[spk_2] charlie delta"


def test_failed_chunk_next_window_covers_uncommitted_gap(
    tmp_path: Path,
    events: list[CycleEvent],
    saves: list[Path],
) -> None:
    """Na fail blijft committed; volgende cut fluistert vanaf oude committed − overlap."""

    class _FlakyModel:
        def __init__(self) -> None:
            self.calls = 0
            self.lock = threading.Lock()

        def transcribe(self, path: str, **kwargs: Any) -> tuple[list[Any], Any]:
            with self.lock:
                self.calls += 1
                n = self.calls
            if n == 2:
                raise RuntimeError("whisper fail")
            segment = MagicMock()
            segment.text = f"chunk{n}"
            segment.end = 0.5
            segment.words = None
            return [segment], MagicMock()

    model = _FlakyModel()
    session = _make_session(
        tmp_path=tmp_path,
        events=events,
        saves=saves,
        model=model,  # type: ignore[arg-type]
        incremental=True,
        chunk_seconds=20.0,
    )
    seen_sizes: list[int] = []
    original = session.create_temporary_wav

    def spy(chunks: list[Any]) -> Path:
        seen_sizes.append(sum(int(c.shape[0]) for c in chunks))
        return original(chunks)

    session.create_temporary_wav = spy  # type: ignore[method-assign]
    session.start()
    _feed_audio(session, seconds=20.0)
    _wait_until(lambda: model.calls >= 1 and session._committed_through_samples > 0, timeout=5.0)
    assert seen_sizes[0] == int(session.sample_rate * 14)

    _feed_audio(session, seconds=20.0)
    _wait_until(lambda: model.calls >= 2, timeout=5.0)
    _wait_until(
        lambda: session._transcribed_through_samples >= int(session.sample_rate * 40),
        timeout=5.0,
    )
    assert session._committed_through_samples == int(session.sample_rate * 14)

    _feed_audio(session, seconds=20.0)
    _wait_until(lambda: model.calls >= 3, timeout=5.0)
    _wait_until(lambda: len(seen_sizes) >= 3, timeout=5.0)

    assert seen_sizes[2] == int(session.sample_rate * 41.5)
    session.cancel()


def test_queue_meter_reflects_real_chunk_job_queue(tmp_path: Path) -> None:
    from dicteercyclus.incremental import CHUNK_QUEUE_CAPACITY
    from indicator import clear_queue_meter, queue_meter_snapshot

    sess = _make_session(
        tmp_path=tmp_path,
        events=[],
        saves=[],
        model=SequenceModel(),
        incremental=True,
    )
    clear_queue_meter()
    try:
        assert queue_meter_snapshot() == (False, 0, 0)
        sess._publish_queue_depth()
        assert queue_meter_snapshot() == (True, 0, CHUNK_QUEUE_CAPACITY)
        sess._chunk_jobs.put(object())
        sess._chunk_jobs.put(object())
        sess._publish_queue_depth()
        assert queue_meter_snapshot() == (True, 2, CHUNK_QUEUE_CAPACITY)
    finally:
        clear_queue_meter()
