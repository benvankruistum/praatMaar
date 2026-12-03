"""Chunk-worker en incrementele transcriptie-pad."""

from __future__ import annotations

import bisect
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any

from chunk_transcription import (
    OVERLAP_SECONDS,
    commit_window,
    decide_chunk_cut,
    dedupe_overlap_text,
    trailing_silence_seconds,
)
from indicator import set_chunk_leds_enabled, set_queue_meter, signal_chunk_trigger
from modules._contract import CycleEvent, CycleEventType
from whisper_segments import collapse_repeated_phrases, decide_segment

from .speaker_labels import append_deduped_speaker_notes

# RMS onder deze drempel telt als stilte voor chunk-VAD (v1, eenvoudig).
_CHUNK_SILENCE_RMS = 0.01
_CHUNK_FRAME_SECONDS = 0.05
_CHUNK_POLL_SECONDS = 0.25
# Zachte capaciteit van de Whisper-wachtrij, alleen voor de pill-meter: de
# queue zelf is onbegrensd. Elke job is tot ``incremental_chunk_seconds`` audio,
# dus bij 4 wachtende jobs loopt de live-tekst al minuten achter.
CHUNK_QUEUE_CAPACITY = 4

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class _ChunkWhisperJob:
    """Audio-knip klaar voor Whisper; knip/LED gebeuren vóór deze job.

    Transcript-state zit niet op de job: merge leest ``_chunk_transcripts``
    pas bij commit. Audio-overlap zit al in ``audio_1d``.
    """

    session_id: str
    audio_1d: Any
    overlap_seconds: float
    reason: str
    live_generation: int
    commit_end_sample: int


class IncrementalMixin:
    def _stop_incremental_worker(self, *, wait: bool = True) -> None:
        stop = self._incremental_stop
        decision = self._incremental_thread
        whisper_thread = self._chunk_whisper_thread
        if stop is not None:
            stop.set()
        if (
            wait
            and decision is not None
            and decision.is_alive()
            and decision is not threading.current_thread()
        ):
            # recording=False (before this join) ends decide within one poll;
            # 5s was too long and inflated stop_join under CI load.
            decision.join(timeout=1.0)
        if not wait:
            # Mark this worker replaced before the sentinel so an idle orphan
            # can Empty+stop-exit even if start() drains the sentinel next.
            self._incremental_thread = None
            self._chunk_whisper_thread = None
        # Sentinel zodat de Whisper-worker leegloopt i.p.v. forever te blocken.
        try:
            self._chunk_jobs.put_nowait(None)
        except Exception:
            pass
        if (
            wait
            and whisper_thread is not None
            and whisper_thread.is_alive()
            and whisper_thread is not threading.current_thread()
        ):
            # Medium-model chunks kunnen tientallen seconden duren; 5s was te kort
            # waardoor finalize een enorme staart opnieuw ging Whisperen.
            whisper_thread.join(timeout=180.0)
            if whisper_thread.is_alive():
                _log.warning("chunk.whisper stop_join_timeout alive=True")
        self._incremental_thread = None
        self._chunk_whisper_thread = None
        self._incremental_stop = None
        if wait:
            set_chunk_leds_enabled(False)
            drained = 0
            while True:
                try:
                    pending = self._chunk_jobs.get_nowait()
                    if pending is not None:
                        drained += 1
                except queue.Empty:
                    break
            if drained > 0:
                _log.warning("chunk.whisper drained_unprocessed count=%d", drained)

    def _start_incremental_worker(self) -> None:
        if not self.incremental_transcription:
            set_chunk_leds_enabled(False)
            return

        # Oude worker alleen seinen, niet joinen — anders blokkeert start de UI.
        self._stop_incremental_worker(wait=False)
        while True:
            try:
                self._chunk_jobs.get_nowait()
            except queue.Empty:
                break
        set_chunk_leds_enabled(True)
        self._publish_queue_depth()
        self._incremental_stop = threading.Event()
        self._incremental_thread = threading.Thread(
            target=self._incremental_loop,
            daemon=True,
            name="praatmaar-chunk-decide",
        )
        self._chunk_whisper_thread = threading.Thread(
            target=self._chunk_whisper_loop,
            daemon=True,
            name="praatmaar-chunk-whisper",
        )
        self._incremental_thread.start()
        self._chunk_whisper_thread.start()

    def _publish_queue_depth(self) -> None:
        """Toont het aantal wachtende chunk-jobs (echte queue-diepte) op de pill."""

        set_queue_meter(self._chunk_jobs.qsize(), CHUNK_QUEUE_CAPACITY)

    def _concat_audio(self, chunks: list[Any]) -> Any:
        np, _, _ = self._require_audio()
        if not chunks:
            return np.zeros((0,), dtype=np.float32)
        return np.concatenate(chunks, axis=0).reshape(-1)

    def _sync_chunk_ends_locked(self) -> list[int]:
        ends = self._audio_chunk_ends
        chunks = self._audio_chunks
        if len(ends) != len(chunks):
            ends.clear()
            running = 0
            for chunk in chunks:
                running += int(chunk.shape[0])
                ends.append(running)
        return ends

    def _sample_count_locked(self) -> int:
        ends = self._sync_chunk_ends_locked()
        return ends[-1] if ends else 0

    def _slice_chunks_1d(
        self,
        chunks: list[Any],
        start_sample: int,
        end_sample: int | None = None,
    ) -> Any:
        np, _, _ = self._require_audio()
        if not chunks:
            return np.zeros((0,), dtype=np.float32)
        ends: list[int] = []
        running = 0
        for chunk in chunks:
            running += int(chunk.shape[0])
            ends.append(running)
        total = running
        s = max(0, min(int(start_sample), total))
        e = total if end_sample is None else max(s, min(int(end_sample), total))
        if e <= s:
            return np.zeros((0,), dtype=np.float32)
        first_idx = bisect.bisect_right(ends, s)
        last_idx = bisect.bisect_left(ends, e)
        base_sample = ends[first_idx - 1] if first_idx > 0 else 0
        joined = self._concat_audio(chunks[first_idx : last_idx + 1])
        rel_start = s - base_sample
        return joined[rel_start : rel_start + (e - s)]

    def _slice_recorded_audio(
        self,
        start_sample: int,
        end_sample: int | None = None,
    ) -> tuple[Any, int]:
        """Haalt alleen [start_sample, end_sample) op met O(log N) lock-werk."""

        np, _, _ = self._require_audio()
        with self._lock:
            ends = self._sync_chunk_ends_locked()
            total = ends[-1] if ends else 0
            s = max(0, min(int(start_sample), total))
            e = total if end_sample is None else max(s, min(int(end_sample), total))
            if e <= s:
                return np.zeros((0,), dtype=np.float32), total
            first_idx = bisect.bisect_right(ends, s)
            last_idx = bisect.bisect_left(ends, e)
            base_sample = ends[first_idx - 1] if first_idx > 0 else 0
            sub_chunks = self._audio_chunks[first_idx : last_idx + 1]
        joined = self._concat_audio(sub_chunks)
        rel_start = s - base_sample
        return joined[rel_start : rel_start + (e - s)], total

    def _rms_frames(self, audio: Any) -> list[float]:
        np, _, _ = self._require_audio()
        if audio.size == 0:
            return []
        frame = max(1, int(self.sample_rate * _CHUNK_FRAME_SECONDS))
        levels: list[float] = []
        for start in range(0, int(audio.shape[0]), frame):
            piece = audio[start : start + frame]
            levels.append(float(np.sqrt(np.mean(np.square(piece)))))
        return levels

    def _emit_partial(self, transcript: str, session_id: str) -> None:
        with self._lock:
            self._last_partial_transcript = transcript
        if self._emit_event is not None:
            self._emit_event(
                CycleEvent(
                    type=CycleEventType.TRANSCRIPT_PARTIAL,
                    session_id=session_id,
                    transcript=transcript,
                    language=self.language,
                    mode=self.mode,
                )
            )

    def _try_commit_chunk(self, reason: str) -> None:
        with self._lock:
            if not self._recording:
                return
            session_id = self._session_id
            through = self._transcribed_through_samples
            committed = max(self._committed_through_samples, self._pending_commit_samples)
            live_generation = self._live_paste_generation

        if session_id is None:
            return

        open_audio, total = self._slice_recorded_audio(through)
        if total <= through or open_audio.size == 0:
            return

        silence_s = trailing_silence_seconds(
            self._rms_frames(open_audio),
            frame_seconds=_CHUNK_FRAME_SECONDS,
            silence_rms=_CHUNK_SILENCE_RMS,
        )
        silence_samples = int(silence_s * self.sample_rate)

        if reason == "vad":
            cut_end = total - silence_samples
            if cut_end <= through:
                # Open chunk is (bijna) alleen stilte. Hard cap forceert alsnog
                # een fixed-knip zodat de cursor niet vastloopt (LED + live-plak).
                open_seconds = (total - through) / float(self.sample_rate)
                if open_seconds < float(self._incremental_chunk_seconds):
                    return
                reason = "fixed"
                cut_end = min(
                    total,
                    through + int(self._incremental_chunk_seconds * self.sample_rate),
                )
        else:
            cut_end = min(
                total,
                through + int(self._incremental_chunk_seconds * self.sample_rate),
            )

        if cut_end <= through:
            return

        # LED meteen bij knipbesluit — niet pas ná trage Whisper.
        signal_chunk_trigger(reason)

        window = commit_window(
            committed=committed,
            cut_end=cut_end,
            sample_rate=self.sample_rate,
        )
        if window.commit_end <= window.slice_start:
            return
        piece, _ = self._slice_recorded_audio(window.slice_start, window.commit_end)
        if piece.size == 0:
            return
        overlap_seconds = (
            (committed - window.slice_start) / float(self.sample_rate) if committed > 0 else 0.0
        )

        with self._lock:
            if self._session_id != session_id or not self._recording:
                return
            # Cut-cursor opschuiven vóór Whisper; committed pas na succes.
            self._transcribed_through_samples = cut_end
            self._pending_commit_samples = max(self._pending_commit_samples, window.commit_end)

        self._chunk_jobs.put(
            _ChunkWhisperJob(
                session_id=session_id,
                audio_1d=piece.copy(),
                overlap_seconds=overlap_seconds,
                reason=reason,
                live_generation=live_generation,
                commit_end_sample=window.commit_end,
            )
        )
        self._publish_queue_depth()

    def _chunk_whisper_loop(self) -> None:
        """Verwerkt knip-jobs in volgorde: Whisper -> partial -> live-plak.

        Stop normally only on the ``None`` sentinel — not on an empty queue
        while ``stop`` is already set. Otherwise decide may enqueue a job
        after ``stop.set()`` (before the sentinel) that is then drained and
        lost; finalize sees empty ``_chunk_transcripts`` and re-Whispers the
        full buffer.

        Exception: a *replaced* worker (``wait=False`` restart) must still
        exit on Empty+stop, or that daemon steals the next stop sentinel and
        the new join hangs.
        """

        stop = self._incremental_stop
        while True:
            try:
                job = self._chunk_jobs.get(timeout=0.25)
            except queue.Empty:
                if (
                    stop is not None
                    and stop.is_set()
                    and self._chunk_whisper_thread is not threading.current_thread()
                ):
                    return
                continue
            if job is None:
                return
            self._publish_queue_depth()
            try:
                self._process_chunk_job(job)
            except Exception as exc:
                _log.warning("chunk.whisper loop_error error=%s", type(exc).__name__)
                continue

    def _process_chunk_job(self, job: _ChunkWhisperJob) -> None:
        audio_1d = job.audio_1d
        sample_count = int(getattr(audio_1d, "shape", [0])[0])
        slice_start = int(job.commit_end_sample) - sample_count
        assumed_committed = max(
            0,
            slice_start + int(round(float(job.overlap_seconds) * self.sample_rate)),
        )
        with self._lock:
            if self._session_id != job.session_id or not (self._recording or self._processing):
                return
            actual_committed = self._committed_through_samples
            still_recording = self._recording

        if assumed_committed > actual_committed and still_recording:
            overlap = int(self.sample_rate * OVERLAP_SECONDS)
            repaired_start = max(0, actual_committed - overlap) if actual_committed > 0 else 0
            repaired, _ = self._slice_recorded_audio(repaired_start, int(job.commit_end_sample))
            if repaired.size > 0:
                audio_1d = repaired
                sample_count = int(audio_1d.shape[0])
                slice_start = repaired_start

        window_s = float(sample_count) / float(max(1, self.sample_rate))
        whisper_started = time.perf_counter()
        try:
            origin_s = max(0.0, slice_start / float(self.sample_rate))
            raw, kept_notes, had_rejected_speech = self._transcribe_chunks_details(
                [audio_1d.reshape(-1, 1)],
                origin_s=origin_s,
                commit_speaker_notes=False,
            )
        except Exception as exc:
            with self._lock:
                if self._session_id == job.session_id:
                    self._pending_commit_samples = self._committed_through_samples
            _log.warning(
                "chunk.whisper failed window=%.3fs error=%s",
                window_s,
                type(exc).__name__,
            )
            return
        whisper_s = time.perf_counter() - whisper_started
        ratio = (whisper_s / window_s) if window_s > 0 else 0.0
        _log.info(
            "chunk.whisper window=%.3fs whisper=%.3fs ratio=%.3f",
            window_s,
            whisper_s,
            ratio,
        )
        if not raw:
            with self._lock:
                if self._session_id == job.session_id and (self._recording or self._processing):
                    if had_rejected_speech:
                        self._pending_commit_samples = self._committed_through_samples
                    else:
                        self._committed_through_samples = max(
                            self._committed_through_samples,
                            int(job.commit_end_sample),
                        )
            _log.info(
                "chunk.whisper empty window=%.3fs rejected_speech=%s",
                window_s,
                had_rejected_speech,
            )
            return

        with self._lock:
            if self._session_id != job.session_id:
                return
            if not (self._recording or self._processing):
                return
            current = " ".join(self._chunk_transcripts).strip()
            piece_text = dedupe_overlap_text(current, raw) or ""
            if piece_text:
                self._chunk_transcripts.append(piece_text)
            append_deduped_speaker_notes(self._speaker_notes, kept_notes)
            self._committed_through_samples = max(
                self._committed_through_samples,
                int(job.commit_end_sample),
            )
            combined = collapse_repeated_phrases(" ".join(self._chunk_transcripts).strip())

        if combined:
            self._emit_partial(combined, job.session_id)
        if piece_text and self._live_paste_enabled():
            self._paste_delta(piece_text, generation=job.live_generation)

    def _incremental_loop(self) -> None:
        stop = self._incremental_stop
        if stop is None:
            return

        while not stop.wait(self._chunk_poll_seconds):
            with self._lock:
                if not self._recording:
                    return
                through = self._transcribed_through_samples

            open_audio, total = self._slice_recorded_audio(through)
            if total <= through or open_audio.size == 0:
                continue

            open_seconds = (total - through) / float(self.sample_rate)
            silence_s = trailing_silence_seconds(
                self._rms_frames(open_audio),
                frame_seconds=_CHUNK_FRAME_SECONDS,
                silence_rms=_CHUNK_SILENCE_RMS,
            )
            reason = decide_chunk_cut(
                mode=self.incremental_chunk_mode,
                open_seconds=open_seconds,
                trailing_silence_seconds=silence_s,
                chunk_seconds=self._incremental_chunk_seconds,
                vad_ms=self.incremental_vad_ms,
                min_seconds=self._incremental_min_seconds,
            )
            if reason is None:
                continue
            try:
                self._try_commit_chunk(reason)
            except Exception as exc:
                _log.warning("chunk.decide commit_error error=%s", type(exc).__name__)
                continue

    def _transcribe_chunks_details(
        self,
        chunks: list[Any],
        *,
        origin_s: float = 0.0,
        commit_speaker_notes: bool = True,
    ) -> tuple[str, list[dict[str, object]], bool]:
        """Transcribeert audioblokken en geeft (tekst, speaker_notes, rejected_speech)."""

        temporary_path = self.create_temporary_wav(chunks)
        try:
            parts: list[str] = []
            kept_notes: list[dict[str, object]] = []
            had_rejected_speech = False
            no_speech_max = float(self.whisper_no_speech_threshold)
            with self._whisper.locked_model() as model:
                segments, _info = model.transcribe(
                    str(temporary_path),
                    **self.transcribe_kwargs(),
                )
                for segment in segments:
                    decision = decide_segment(segment, no_speech_max=no_speech_max)
                    note = self._note_analysis_segment(
                        decision,
                        segment,
                        origin_s=origin_s,
                        record_speaker=commit_speaker_notes,
                    )
                    if decision.kept and decision.text:
                        parts.append(decision.text)
                        if note is not None:
                            kept_notes.append(note)
                    elif decision.reason in {"temperature", "compression"}:
                        had_rejected_speech = True
            return collapse_repeated_phrases(" ".join(parts)), kept_notes, had_rejected_speech
        finally:
            if self.delete_temp_audio and temporary_path.exists():
                try:
                    os.remove(temporary_path)
                except OSError:
                    pass

    def _transcribe_chunks_to_text(self, chunks: list[Any], *, origin_s: float = 0.0) -> str:
        """Transcribeert audioblokken naar tekst (incrementeel + finaal)."""

        text, _notes, _rejected = self._transcribe_chunks_details(
            chunks,
            origin_s=origin_s,
            commit_speaker_notes=True,
        )
        return text
