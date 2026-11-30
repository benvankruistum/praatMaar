"""Recente-transcripts tray/pill-menu helpers."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import destinations
import i18n
import recovery
from app.clipboard import copy_to_clipboard


def active_destination_search_dirs(
    active_destination: str | None, destinations_list: list[dict[str, Any]]
) -> list[Path]:
    """Zoekmappen voor recente transcripts van de actieve bestemming.

    Append-bestemmingen schrijven naar één bestand en hebben dus geen
    timestamp-transcripts: dan `[]`. Directory-bestemmingen geven hun eigen map.
    Zonder actieve of onbekende bestemming geldt de standaardmap.
    """

    destination = destinations.find_destination(active_destination, destinations_list)
    if destinations.resolve_file_mode(destination) == destinations.FILE_MODE_APPEND:
        return []
    if destination is None:
        return [recovery.transcripts_dir()]
    return [Path(str(destination["path"]))]


def copy_recent_transcript_to_clipboard(
    path: Path,
    *,
    pyperclip_mod: Any | None,
    ui_dispatch: Callable,
) -> None:
    """Zet een bewaard transcript opnieuw op het klembord (geen plakken)."""

    try:
        text = recovery.read_transcript_text(path)
    except OSError as exc:
        print(i18n.t("rec.clipboard_warn", error=exc))
        return
    try:
        copy_to_clipboard(text, pyperclip_mod=pyperclip_mod, ui_dispatch=ui_dispatch)
        print(i18n.t("rec.clipboard"))
    except Exception as exc:
        print(i18n.t("rec.clipboard_warn", error=exc))


def recent_transcript_menu_entries(
    destinations_list: list[dict[str, Any]],
    *,
    pyperclip_mod: Any | None,
    ui_dispatch: Callable,
) -> list[tuple]:
    """Tray/pill-submenu: max. 5 recente timestamp-transcripts of empty state."""

    items = recovery.list_recent_transcripts(
        active_destination_search_dirs(None, destinations_list)
    )
    if not items:
        return [("disabled", i18n.t("tray.recent_transcripts.empty"))]
    entries: list[tuple] = []
    language = i18n.ui_language()
    for item in items:
        label = recovery.format_recent_transcript_label(item, language)
        path = item.path
        entries.append(
            (
                "item",
                label,
                lambda p=path: copy_recent_transcript_to_clipboard(
                    p, pyperclip_mod=pyperclip_mod, ui_dispatch=ui_dispatch
                ),
            )
        )
    return entries
