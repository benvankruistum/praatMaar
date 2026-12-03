"""Zet Whisper-segmenten om in regels met een anoniem sprekerlabel."""

from __future__ import annotations

from typing import Any

from chunk_transcription import dedupe_overlap_text
from modules.capabilities.speaker_detection import (
    AudioSource,
    TranscriptSegment,
)
from whisper_segments import collapse_repeated_phrases


def append_deduped_speaker_notes(
    existing: list[dict[str, Any]],
    new_notes: list[dict[str, Any]],
) -> None:
    """Voegt nieuwe chunk-segmenten toe zonder de overlap-woorden te herhalen."""

    kept_new = [
        dict(note) for note in new_notes if note.get("kept") and str(note.get("text") or "").strip()
    ]
    if not kept_new:
        return

    prev_text = " ".join(
        str(note.get("text") or "").strip()
        for note in existing
        if note.get("kept") and str(note.get("text") or "").strip()
    ).strip()
    if not prev_text:
        existing.extend(kept_new)
        return

    raw_new = " ".join(str(note.get("text") or "").strip() for note in kept_new).strip()
    deduped = dedupe_overlap_text(prev_text, raw_new)
    if not deduped:
        return

    raw_tokens = raw_new.split()
    deduped_tokens = deduped.split()
    drop_count = max(0, len(raw_tokens) - len(deduped_tokens))

    for note in kept_new:
        note_tokens = str(note.get("text") or "").split()
        if drop_count >= len(note_tokens):
            drop_count -= len(note_tokens)
            continue
        if drop_count > 0:
            total_n = len(note_tokens)
            updated = dict(note)
            updated["text"] = " ".join(note_tokens[drop_count:])
            start_s = note.get("start_s")
            end_s = note.get("end_s")
            if (
                isinstance(start_s, (int, float))
                and not isinstance(start_s, bool)
                and isinstance(end_s, (int, float))
                and not isinstance(end_s, bool)
            ):
                s0 = float(start_s)
                e0 = float(end_s)
                if e0 > s0 and total_n > 0:
                    updated["start_s"] = round(s0 + (e0 - s0) * (drop_count / total_n), 3)
            existing.append(updated)
            drop_count = 0
        else:
            existing.append(note)


def format_transcript_with_speakers(
    provider: Any,
    session_id: str,
    notes: list[dict[str, Any]],
) -> str | None:
    """Labelt gehouden segmenten. ``None`` als er niets te labelen valt."""

    kept = [note for note in notes if note.get("kept") and str(note.get("text") or "").strip()]
    if not kept:
        return None

    lines: list[str] = []
    current: str | None = None
    bucket: list[str] = []

    def flush() -> None:
        nonlocal current, bucket
        if not bucket:
            return
        body = collapse_repeated_phrases(" ".join(bucket))
        bucket = []
        if not body:
            return
        if current:
            lines.append(f"[{current}] {body}")
        else:
            lines.append(body)

    for note in kept:
        text = str(note.get("text") or "").strip()
        label = _speaker_id(provider, session_id, note)
        if bucket and label != current:
            flush()
        current = label
        bucket.append(text)
    flush()
    return "\n".join(lines) if lines else None


def _speaker_id(provider: Any, session_id: str, note: dict[str, Any]) -> str | None:
    start_ms = _ms(note.get("start_s"))
    end_ms = _ms(note.get("end_s"))
    try:
        assignment = provider.assign_speaker(
            TranscriptSegment(
                text=str(note.get("text") or ""),
                session_id=session_id,
                source=AudioSource.MICROPHONE,
                start_ms=start_ms,
                end_ms=end_ms,
            )
        )
    except Exception:
        return None
    speaker = str(getattr(assignment, "speaker_id", "") or "").strip()
    if not speaker or speaker == "unknown":
        return None
    return speaker


def _ms(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(float(value) * 1000)
