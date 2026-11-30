"""Tests for recent-transcript listing used by the tray cascade."""

from __future__ import annotations

import os
import time
from datetime import datetime
from pathlib import Path

import destinations
import i18n
import recovery
from app.recent_transcripts import (
    active_destination_search_dirs,
    recent_transcript_menu_entries,
)


def test_parse_transcript_stem_basic() -> None:
    parsed = recovery.parse_transcript_stem("2026-08-10_143005")
    assert parsed is not None
    recorded_at, collision = parsed
    assert recorded_at == datetime(2026, 8, 10, 14, 30, 5)
    assert collision is None


def test_parse_transcript_stem_collision() -> None:
    parsed = recovery.parse_transcript_stem("2026-08-10_143005_2")
    assert parsed is not None
    _, collision = parsed
    assert collision == 2


def test_parse_transcript_stem_rejects_other_names() -> None:
    assert recovery.parse_transcript_stem("notes") is None
    assert recovery.parse_transcript_stem("2026-08-10") is None
    assert recovery.parse_transcript_stem("meeting-buddy-log") is None


def test_list_recent_transcripts_orders_and_limits(tmp_path: Path) -> None:
    default = tmp_path / "transcripts"
    custom = tmp_path / "project"
    default.mkdir()
    custom.mkdir()
    older = default / "2026-08-01_100000.txt"
    newer = custom / "2026-08-10_120000.txt"
    mid = default / "2026-08-05_090000.txt"
    older.write_text("oud", encoding="utf-8")
    mid.write_text("midden", encoding="utf-8")
    newer.write_text("nieuw", encoding="utf-8")
    now = time.time()
    os.utime(older, (now - 30, now - 30))
    os.utime(mid, (now - 20, now - 20))
    os.utime(newer, (now - 10, now - 10))

    items = recovery.list_recent_transcripts([default, custom], limit=2)
    assert [item.path for item in items] == [newer, mid]


def test_list_recent_skips_non_matching_and_missing_dirs(tmp_path: Path) -> None:
    directory = tmp_path / "transcripts"
    directory.mkdir()
    (directory / "2026-08-10_111111.txt").write_text("ok", encoding="utf-8")
    (directory / "readme.txt").write_text("skip", encoding="utf-8")
    missing = tmp_path / "gone"
    items = recovery.list_recent_transcripts([directory, missing], limit=5)
    assert len(items) == 1
    assert items[0].path.name == "2026-08-10_111111.txt"


def test_format_recent_transcript_label_locales() -> None:
    item = recovery.RecentTranscript(
        path=Path("2026-08-10_143005_3.txt"),
        recorded_at=datetime(2026, 8, 10, 14, 30, 5),
        collision_index=3,
        mtime=1.0,
    )
    assert recovery.format_recent_transcript_label(item, "nl") == "10-08-2026 14:30:05 (#3)"
    assert recovery.format_recent_transcript_label(item, "de") == "10.08.2026 14:30:05 (#3)"
    assert recovery.format_recent_transcript_label(item, "en") == "2026-08-10 14:30:05 (#3)"


def test_read_transcript_text(tmp_path: Path) -> None:
    path = tmp_path / "2026-08-10_120000.txt"
    path.write_text("hallo wereld", encoding="utf-8")
    assert recovery.read_transcript_text(path) == "hallo wereld"


def test_directory_save_paths_skips_append(tmp_path: Path) -> None:
    new_dir = tmp_path / "new"
    append_dir = tmp_path / "append"
    items = [
        {
            "name": "Project",
            "path": str(new_dir),
            "file_mode": destinations.FILE_MODE_NEW,
            "append_file": "",
            "auto_paste": False,
        },
        {
            "name": "Log",
            "path": str(append_dir),
            "file_mode": destinations.FILE_MODE_APPEND,
            "append_file": str(append_dir / "log.txt"),
            "auto_paste": False,
        },
        {
            "name": "Project kopie",
            "path": str(new_dir),
            "file_mode": destinations.FILE_MODE_NEW,
            "append_file": "",
            "auto_paste": False,
        },
    ]
    paths = destinations.directory_save_paths(items)
    assert paths == [new_dir]


NEW_DIR = Path("praatmaar-test-project")
DESTS = [
    {
        "name": "Project",
        "path": str(NEW_DIR),
        "file_mode": destinations.FILE_MODE_NEW,
        "append_file": "",
        "auto_paste": False,
    },
    {
        "name": "Log",
        "path": "praatmaar-test-log",
        "file_mode": destinations.FILE_MODE_APPEND,
        "append_file": "praatmaar-test-log/log.txt",
        "auto_paste": False,
    },
]


def test_active_search_dirs_default_without_destination(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    assert active_destination_search_dirs(None, DESTS) == [tmp_path / "transcripts"]


def test_active_search_dirs_directory_destination() -> None:
    assert active_destination_search_dirs("Project", DESTS) == [NEW_DIR]


def test_active_search_dirs_append_destination_is_empty() -> None:
    assert active_destination_search_dirs("Log", DESTS) == []


def test_active_search_dirs_unknown_name_falls_back_to_default(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    assert active_destination_search_dirs("Weg", DESTS) == [tmp_path / "transcripts"]


def _menu_destinations(project_dir: Path, append_dir: Path) -> list[dict]:
    return [
        {
            "name": "Project",
            "path": str(project_dir),
            "file_mode": destinations.FILE_MODE_NEW,
            "append_file": "",
            "auto_paste": False,
        },
        {
            "name": "Log",
            "path": str(append_dir),
            "file_mode": destinations.FILE_MODE_APPEND,
            "append_file": str(append_dir / "log.txt"),
            "auto_paste": False,
        },
    ]


def _run_menu(destinations_list, active_destination):
    return recent_transcript_menu_entries(
        destinations_list,
        active_destination=active_destination,
        pyperclip_mod=None,
        ui_dispatch=lambda f: f(),
    )


def test_menu_entries_start_with_destination_label_default(monkeypatch, tmp_path) -> None:
    i18n.set_ui_language("nl")
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    entries = _run_menu([], None)
    assert entries[0] == ("disabled", "Bestemming: Standaard")
    assert entries[1] == ("disabled", "Geen recente transcripts")


def test_menu_entries_filter_to_active_destination(monkeypatch, tmp_path) -> None:
    i18n.set_ui_language("nl")
    default = tmp_path / "transcripts"
    project = tmp_path / "project"
    default.mkdir()
    project.mkdir()
    (default / "2026-08-01_100000.txt").write_text("standaard", encoding="utf-8")
    (project / "2026-08-10_120000.txt").write_text("project", encoding="utf-8")
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: default)
    dests = _menu_destinations(project, tmp_path / "append")

    entries = _run_menu(dests, "Project")

    assert len(entries) == 2
    assert entries[0] == ("disabled", "Bestemming: Project")
    assert entries[1][0] == "item"
    assert "10-08-2026" in entries[1][1]


def test_menu_entries_append_destination_shows_label_and_empty(monkeypatch, tmp_path) -> None:
    i18n.set_ui_language("nl")
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    dests = _menu_destinations(tmp_path / "project", tmp_path / "append")

    entries = _run_menu(dests, "Log")

    assert entries == [
        ("disabled", "Bestemming: Log"),
        ("disabled", "Geen recente transcripts"),
    ]


def test_menu_entries_unknown_destination_uses_default_label(monkeypatch, tmp_path) -> None:
    i18n.set_ui_language("nl")
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    dests = _menu_destinations(tmp_path / "project", tmp_path / "append")

    entries = _run_menu(dests, "Weg")

    assert entries[0] == ("disabled", "Bestemming: Standaard")


def test_menu_entries_label_keeps_braces_in_name(monkeypatch, tmp_path) -> None:
    i18n.set_ui_language("nl")
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    project = tmp_path / "brace"
    dests = [
        {
            "name": "P{0}",
            "path": str(project),
            "file_mode": destinations.FILE_MODE_NEW,
            "append_file": "",
            "auto_paste": False,
        }
    ]

    entries = _run_menu(dests, "P{0}")

    assert entries[0][1].endswith("P{0}")
