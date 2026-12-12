# Recente transcripts per bestemming — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Het tray/pill-submenu "Recente transcripts" toont alleen de opnames van de actieve bestemming, met daarboven een labelregel die die bestemming noemt.

**Architecture:** De menu-opbouw in `app/recent_transcripts.py` krijgt de actieve bestemming als parameter; het zoekpad wordt één map (standaardmap, of de map van de actieve directory-bestemming; leeg bij append). Een "disabled" menuregel bovenaan toont het bestemmingslabel. Call sites (`app/run.py`, `dictation.py`) geven de actieve bestemming door; het menu wordt al per `aboutToShow` vers opgebouwd.

**Tech Stack:** Python 3.10+ stdlib, bestaande i18n-laag (`i18n.t`), pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-11-29-recent-transcripts-per-destination-design.md`

## Global Constraints

- Geen commits op `main`; werk op feature-branch `feature/recent-transcripts-per-destination` (vanaf huidige worktree-branch, gelijk aan `origin/main`).
- `ruff check` en `ruff format` schoon vóór elke commit (CI enforced).
- i18n: elke nieuwe string in `locales/nl.json`, `locales/en.json`, `locales/de.json`.
- Labelteksten (exact):
  - nl: `"tray.recent_transcripts.destination": "Bestemming: {name}"`, `"tray.recent_transcripts.default_name": "Standaard"`
  - en: `"tray.recent_transcripts.destination": "Destination: {name}"`, `"tray.recent_transcripts.default_name": "Default"`
  - de: `"tray.recent_transcripts.destination": "Ziel: {name}"`, `"tray.recent_transcripts.default_name": "Standard"`
- Privacy: labels tonen bestemmingsnaam en datum/tijd, nooit transcripttekst.

## Review Focus

Elk punt heeft zijn test in de genoemde taak:

1. Actieve naam staat niet (meer) in de bestemmingenlijst → gedraagt zich als standaard (map + label "Standaard"), geen crash. (Taak 1 en 2)
2. Append-bestemming actief → label + empty-state, geen items van andere mappen. (Taak 1 en 2)
3. Map van actieve bestemming bestaat niet/onleesbaar → empty-state, geen crash (gedrag van `recovery.list_recent_transcripts`, al getest in `test_list_recent_skips_non_matching_and_missing_dirs`).
4. Bestemmingsnaam met accolades (`{x}`) → label toont de naam letterlijk; `i18n.t` formatteert alleen de template, nooit de waarde. (Taak 2)
5. Bestemmingswissel zonder herstart → lijst en label wisselen mee, want call sites lezen de actieve naam per menu-opening. (Taak 3, stap 1-instructie plus handmatige verificatie in stap 5)

---

### Task 0: Feature-branch

- [ ] **Step 1: Branch aanmaken**

```bash
git checkout -b feature/recent-transcripts-per-destination
```

### Task 1: Zoekpad volgt actieve bestemming

**Files:**
- Modify: `app/recent_transcripts.py` (vervang `recent_transcript_search_dirs`)
- Test: `tests/test_recent_transcripts.py`

**Interfaces:**
- Consumes: `destinations.find_destination`, `destinations.resolve_file_mode`, `destinations.FILE_MODE_APPEND`, `recovery.transcripts_dir`.
- Produces: `active_destination_search_dirs(active_destination: str | None, destinations_list: list[dict[str, Any]]) -> list[Path]` — `[]` bij append-bestemming; anders precies één map: de map van de actieve directory-bestemming, of de standaardmap (geen actieve/onbekende naam). `recent_transcript_search_dirs` verdwijnt.

- [ ] **Step 1: Schrijf failing tests** in `tests/test_recent_transcripts.py` (import `from app.recent_transcripts import active_destination_search_dirs`; herbruik het `items`-fixturepatroon van `test_directory_save_paths_skips_append`):

```python
def test_active_search_dirs_default_without_destination(monkeypatch, tmp_path):
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    assert active_destination_search_dirs(None, DESTS) == [tmp_path / "transcripts"]


def test_active_search_dirs_directory_destination():
    # DESTS bevat "Project" (file_mode=new, path=new_dir)
    assert active_destination_search_dirs("Project", DESTS) == [new_dir]


def test_active_search_dirs_append_destination_is_empty():
    assert active_destination_search_dirs("Log", DESTS) == []


def test_active_search_dirs_unknown_name_falls_back_to_default(monkeypatch, tmp_path):
    monkeypatch.setattr(recovery, "transcripts_dir", lambda: tmp_path / "transcripts")
    assert active_destination_search_dirs("Weg", DESTS) == [tmp_path / "transcripts"]
```

- [ ] **Step 2: Run tests, verwacht FAIL** — `python -m pytest tests/test_recent_transcripts.py -v` → `ImportError`/`NameError` op `active_destination_search_dirs`.

- [ ] **Step 3: Implementeer `active_destination_search_dirs` in `app/recent_transcripts.py`** ter vervanging van `recent_transcript_search_dirs`. Let op: `monkeypatch.setattr(recovery, ...)` werkt alleen als de functie `recovery.transcripts_dir()` via de module aanroept (doet de huidige code al).

- [ ] **Step 4: Run tests, verwacht PASS** — zelfde commando.

- [ ] **Step 5: Commit**

```bash
git add app/recent_transcripts.py tests/test_recent_transcripts.py
git commit -m "feat: resolve recent-transcript dirs from the active destination"
```

### Task 2: Bestemmingslabel + gefilterde items in het menu

**Files:**
- Modify: `app/recent_transcripts.py` (`recent_transcript_menu_entries`)
- Modify: `locales/nl.json`, `locales/en.json`, `locales/de.json` (keys uit Global Constraints, naast de bestaande `tray.recent_transcripts.*`-keys op regel 4–5)
- Test: `tests/test_recent_transcripts.py`

**Interfaces:**
- Consumes: Task 1 `active_destination_search_dirs`.
- Produces: `recent_transcript_menu_entries(destinations_list, *, active_destination: str | None, pyperclip_mod, ui_dispatch) -> list[tuple]` — eerste element altijd `("disabled", <label>)`; label = `i18n.t("tray.recent_transcripts.destination", name=<bestemmingsnaam of default_name>)`; onbekende actieve naam → default-label; daarna de items of de bestaande empty-regel.

- [ ] **Step 1: Schrijf failing tests** (i18n op "nl" via bestaand patroon in de testsuite; mappen via `monkeypatch.setattr(recovery, "transcripts_dir", ...)`):

```python
def test_menu_entries_start_with_destination_label_default(...):
    entries = recent_transcript_menu_entries([], active_destination=None, pyperclip_mod=None, ui_dispatch=lambda f: f())
    assert entries[0] == ("disabled", "Bestemming: Standaard")

def test_menu_entries_filter_to_active_destination(...):
    # bestand in destination-map én in standaardmap; actieve bestemming "Project"
    # → alleen het destination-item na het label "Bestemming: Project"

def test_menu_entries_append_destination_shows_label_and_empty(...):
    # actieve append-bestemming → [("disabled", "Bestemming: Log"), ("disabled", <empty-tekst>)]

def test_menu_entries_label_keeps_braces_in_name(...):
    # bestemming met naam "P{0}" → label eindigt letterlijk op "P{0}"
```

- [ ] **Step 2: Run tests, verwacht FAIL** (TypeError: unexpected keyword `active_destination`).

- [ ] **Step 3: Implementeer** de parameter, het label (eerste entry) en de locale-keys in de drie JSON-bestanden.

- [ ] **Step 4: Run tests, verwacht PASS** — `python -m pytest tests/test_recent_transcripts.py -v`.

- [ ] **Step 5: Commit**

```bash
git add app/recent_transcripts.py locales/nl.json locales/en.json locales/de.json tests/test_recent_transcripts.py
git commit -m "feat: show active destination label above recent transcripts"
```

### Task 3: Call sites, opschonen dode code, eindcontrole

**Files:**
- Modify: `app/run.py:237-241` (lambda: `active_destination=d.ACTIVE_DESTINATION` meegeven)
- Modify: `dictation.py:532-537` (`_recent_transcript_menu_entries`: `active_destination=ACTIVE_DESTINATION`)
- Modify: `destinations.py` (verwijder `directory_save_paths`, laatste afnemer weg)
- Modify: `tests/test_recent_transcripts.py` (verwijder `test_directory_save_paths_skips_append`)

**Interfaces:**
- Consumes: Task 2-signature. Beide call sites lezen de actieve naam per aanroep (menu-opbouw per `aboutToShow`), dus géén waarde vastklikken buiten de lambda/functie-body.

- [ ] **Step 1: Pas beide call sites aan** en verwijder `directory_save_paths` + bijbehorende test.

- [ ] **Step 2: Grep-check** — `grep -rn "directory_save_paths\|recent_transcript_search_dirs" --include=*.py .` → geen hits.

- [ ] **Step 3: Volledige suite + lint** — `python -m pytest -q` → alles groen (bekend: ±5 opnamesessie-tests zijn flaky met 30s-hang; één re-run is acceptabel). Daarna `ruff check` en `ruff format` → schoon.

- [ ] **Step 4: Commit**

```bash
git add app/run.py dictation.py destinations.py tests/test_recent_transcripts.py
git commit -m "feat: pass active destination to recent-transcripts menu and drop dead helper"
```

- [ ] **Step 5: Handmatige verificatie in de app** — start de app vanuit de branch, open het tray-menu: label "Bestemming: Vergaderen" + alleen notes-items; wissel naar standaard → label en lijst wisselen mee.
