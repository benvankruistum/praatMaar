# praatMaar — Hilfe

## Erste Schritte

1. Starten Sie praatMaar (Infobereich-Symbol erscheint nach dem Modell-Laden).
2. Setzen Sie den Cursor in ein Textfeld.
3. Start/Stop Diktat per Hotkey (Standard `Ctrl+Shift+Alt+Leertaste`; siehe
   Einstellungen).
4. Text wird lokal transkribiert und — je nach Einstellung — eingefügt oder
   nur gespeichert.

**Windows-Installer** sind nicht digital signiert. Bei „Windows hat Ihren PC
geschützt“: **Weitere Informationen** → **Trotzdem ausführen**.

**macOS (Apple Silicon):** GitHub Releases enthalten eine unsignierte
`praatMaar-*-macos-arm64.zip`. Bei Gatekeeper: Rechtsklick → **Öffnen**, oder
`xattr -cr praatMaar.app`.

**Datenschutz (kurz):** Spracherkennung läuft lokal. Sensible Dateien liegen
unter `%APPDATA%\praatMaar\` (Transkripte, Recovery, Inbox, Logs). Siehe auch
Privacy in der README.

**Status & Fehler:** nach dem Laden erscheint kurz eine Bereit-Pille mit Hotkey.
Mikrofonfehler öffnen keinen blockierenden Dialog: Status-Pille und Tray zeigen
das Problem; die Checkliste steht in den Einstellungen.

**Mikrofon wechseln:** praatMaar bindet das Eingabegerät beim **Start eines
Diktierzyklus** neu und wenn Sie in den Einstellungen ein anderes Mikrofon
speichern (hilfreich nach Bluetooth-Headset). Kein automatischer Wechsel im
Leerlauf — Diktat starten oder Einstellungen speichern.

**Whisper:** unter Einstellungen → **Whisper** können Sie Qualität (Beam),
Stillefilter (VAD), Prompt/Hotwords und Schwellen anpassen. Unter **Erweitert**
setzen die Vorgaben Schnell / Ausgewogen / Genau Modell plus grundlegende
Whisper-Optionen. Das Whisper-**Modell** (base/small/medium) braucht einen
Neustart.

## Was sind Ziele?

Ein **Ziel** ist ein Name, der mit einem Ordner auf Ihrem Computer verknüpft ist. Beim
Diktieren wird das Transkript im Ordner des aktiven Ziels gespeichert.

**Sticky:** das aktive Ziel bleibt gesetzt, bis Sie wechseln oder auf Standard
zurücksetzen. Sie müssen den Namen nicht jedes Mal erneut sagen.

**Automatisches Einfügen:** pro Ziel können Sie Zwischenablage + Einfügen erlauben.
Standard ist **aus** (nur im Ordner speichern). Ohne aktives Ziel gilt die globale
Einstellung.

**Pill:** die kleine Bildschirm-Anzeige zeigt den Namen des aktiven Ziels (sichtbar
auch ohne laufende Aufnahme). Kein Label bedeutet: Standardordner.

## Wechseln per Sprache

Nehmen Sie eine kurze Aufnahme auf, in der Sie **nur** den exakten Zielnamen sagen —
keine zusätzlichen Wörter davor oder danach. praatMaar vergleicht die gesamte Aufnahme
mit Ihren gespeicherten Namen (exakte Übereinstimmung nach Normalisierung).

- **Treffer:** das Ziel wird aktiv, die Pill wird aktualisiert. Es wird nichts
  eingefügt und der Name selbst wird nicht als Transkript gespeichert.
- **Kein Treffer:** normaler Diktierablauf — Text einfügen und im aktuellen Ordner
  speichern.

**Zurück auf Standard:** sagen Sie nur **Standard**, **default** oder **standaard**
(eine Aufnahme, exakt). Das aktive Ziel wird gelöscht. Alle drei Wörter funktionieren,
unabhängig von Sprach- oder Oberflächensprache.

## Wo landen Ihre Dateien?

| Situation | Ordner |
|-----------|--------|
| Kein aktives Ziel (Standard) | `%APPDATA%\praatMaar\transcripts\` |
| Aktives Ziel | Der Ordner, den Sie mit diesem Namen verknüpft haben |

Im Standardordner behält praatMaar automatisch nur die neuesten Transkripte (Retention).
Zielordner werden nicht bereinigt.

Recovery-Audiodateien (bei fehlgeschlagenen Aufnahmen) bleiben immer in
`%APPDATA%\praatMaar\recovery\`, unabhängig vom aktiven Ziel. Unter
**Einstellungen** → **Wiederherstellungs-Audio** können Sie diese Dateien
auflisten, löschen oder erneut transkribieren lassen.

## Verwaltung über das Infobereich-Symbol

Rechtsklick auf das praatMaar-Symbol im Infobereich:

- **Einstellungen** — Mikrofon, Hotkey, Sprachen, Wiederherstellungs-Audio
- **Ziele** — Dialog zum Hinzufügen, Ändern oder Entfernen von Namen und Ordnern sowie
  zum Setzen oder Löschen des aktiven Ziels. In diesem Dialog finden Sie auch
  Schaltflächen zum Öffnen des Transkriptordners oder des aktiven Ordners.
- **Letzte Transkripte** — die letzten fünf erfolgreichen Diktat-Transkripte des
  aktiven Ziels, benannt im Label über der Liste (Datum/Uhrzeit); Klick kopiert den
  Text erneut in die Zwischenablage (kein Einfügen). Bei einem Ziel, das an eine
  einzelne Datei anhängt, bleibt die Liste leer.
- **Module** — Erweiterungen ein-/ausschalten und inkrementelle Transkription
- **Hilfe** — diese Benutzeranleitung
- **Beenden**

## Module und externe Tools

Unter **Module** im Infobereich schalten Sie Erweiterungen ein oder aus und
aktivieren optional **inkrementelle Transkription**. Whisper läuft während der
Aufnahme über **neue Audioabschnitte** (feste Zeit, Stille/VAD oder hybrid) und
hält die letzten ~6 s bis zum nächsten Schnitt oder Stopp zurück — ohne die
gesamte Aufnahme erneut zu transkribieren. Der Live-Text kann 4–8 s hinterherhinken.

An **Chunk-Nähten** können Wörter noch selten doppelt erscheinen; abgeschnittene
Wörter (`brandende… torts`) werden durch diese unverarbeitete Audio-Schwanz
zurückgehalten. Arbeitspunkt: Schnittmodus **feste Zeit**, Chunk **20 s**,
„Condition on previous text“ aus. Auf der Status-Pill zeigen zwei LEDs, ob ein
Schnitt durch Stille oder durch das Zeitfenster kam. Daneben zeigt eine Warteschlangen-Anzeige (`2/4`), wie viele
Chunks noch auf Whisper warten; bei fast voll oder voll wird sie gelb-orange und
zeigt ein Warndreieck — der Live-Text hinkt dann hinterher.

**Event-Journal:** jeder Diktierzyklus wird als JSON-Zeilen nach
`%APPDATA%\praatMaar\events\events.jsonl` geschrieben (macOS: Application Support).
Externe Programme können diese Datei beobachten, ohne praatMaar anzupassen. Jedes
Event hat `session_id`, `type` (z. B. `transcript.saved`) und Metadaten. Der
**vollständige Transkripttext steht nicht** im Journal — u. a. nur die Länge
(`transcript_chars`). Transkriptdateien selbst liegen unter `transcripts\` oder
im Zielordner.

**Inbox-Spiegel** (standardmäßig an): kopiert jedes gespeicherte Transkript nach
`%APPDATA%\praatMaar\inbox\` — fester Ablageort für Skripte.

**Dateitranskription** (experimentell, standardmäßig aus): über **Module** können
Sie lokale **WAV**-Dateien wählen. praatMaar transkribiert sie lokal in das aktive
Ziel als `file_*.txt` (nicht neben der Quelldatei, kein automatisches Einfügen).
Fehlgeschlagene Diktataufnahmen bleiben unter Einstellungen →
**Wiederherstellungsaudio**. Ist Inbox-Spiegel an, wird diese `.txt` auch nach
`inbox/` kopiert.

Wiederherstellungs-Transkription (Einstellungen → Wiederherstellungs-Audio)
sendet dieselben Event-Typen mit `source: "recovery"`. Dateitranskription nutzt
`source: "file"`.

## Risiken und Tipps

**Whisper versteht den Namen falsch**
Stimmt das Transkript nicht exakt mit einem Zielnamen überein, passiert nichts
Zusätzliches: Sie bleiben beim aktuellen Ziel und der Text wird normal verarbeitet.
Sicher, aber Sie wechseln nicht.

**Kurze oder generische Namen**
Namen wie „Notizen“ oder „Arbeit“ kommen leichter versehentlich in normaler Diktat
vor. Wählen Sie kurze, aber eindeutige Namen, z. B. „einkaufsliste“ oder
„projekt-alpha“.

**Unverschlüsselte Dateien**
Transkripte werden als Klartextdateien auf der Festplatte gespeichert, ohne
Verschlüsselung. Verwenden Sie keine Ziele in freigegebenen oder unsicheren Ordnern,
wenn Sie vertrauliche Inhalte diktieren.

## Meeting Buddy und Microsoft Teams (Windows)

Aktivieren Sie **Meeting Buddy** über Tray → **Module**. Nach **Speichern** bleibt
das Fenster offen und zeigt Schaltflächen für Start, Schnellstart, Stopp, Agenda
und Eigenschaften. Im Tray gibt es außerdem **Meeting Buddy ▸** mit denselben
Aktionen.

- **Besprechung starten…** öffnet die Agenda (Bibliothek mit Zuletzt + alle `.md`-Agenden).
- **Besprechung starten (schnell)** startet mit der aktuellen Agenda ohne Dialog.
- **Agenda bearbeiten** zum Speichern/Laden ohne Start.
- **Eigenschaften** für Meeting-Audio (Windows-Loopback), Ausgabegerät und
  optional einen anderen Transkriptordner.

**Beenden:** nur über das Overlay (Quadrat) oder Infobereich → Meeting Buddy →
Besprechung beenden. Die Diktier-Pill und der Diktiertastenkürzel beenden die
Besprechung **nicht**. Nach dem Stopp erscheint eine kurze Übersicht (Agenda,
eventuelle Zusammenfassung, Transkriptpfad), ohne die Meeting-App in den
Vordergrund zu zwingen.

Während eines Meetings wächst das Transkript als `.md` unter
`%APPDATA%\praatMaar\meeting-buddy\transcripts\` (nur finale Texte; änderbar
unter Eigenschaften). Beim Stoppen erscheint eine Meldung mit dem Pfad; der
letzte Audiopuffer und offene Transkriptions-Chunks werden zuerst noch
verarbeitet.

### Local LLM, Live-Zusammenfassung und Agenda-Review

Optional (standardmäßig aus): aktivieren Sie **Local LLM** unter **Module**.
Das Modul nutzt [Ollama](https://ollama.com/). Unter **Eigenschaften** wählen Sie:

- **Standard (lokales Ollama):** `http://127.0.0.1:11434` + Modell `qwen2.5:7b`
- **Eigener Ollama-Server:** dieselbe Ollama-API, andere Basis-URL (Host + Port)
  und Modellname — z. B. für ein schwereres Modell auf diesem Rechner oder im LAN

Über Modulaktionen prüfen Sie den Status, öffnen Installationshilfe und laden
das Modell herunter (lokales `ollama pull`). Ohne bereites Local LLM bleibt
Meeting Buddy bei heuristischen Hinweisen.

Mit bereitem Local LLM schalten Sie Live-Zusammenfassung und Agenda-Review unter
Meeting-Buddy-**Eigenschaften** ein (standardmäßig aus):

- **Live-Zusammenfassung** im Overlay (Schwellen für Zeit/neuen Text).
- **Agenda-Review**: Statusleiter pro Agendapunkt und „Fragen von anderen“
  (experimentell; hängt von Sprechererkennung ab).

Aktivieren Sie die Modul **Speaker Detection** (Module) für Gruppengespräche mit
**einem Mikrofon**: praatMaar kennzeichnet lokal anonyme Sprecher (`spk_1`,
`spk_2`, …), ohne zu bestimmen, wer Sie sind.

Unter Windows kann Meeting Buddy neben dem Mikrofon optional **Meeting-Audio** vom
gewählten Windows-Ausgabegerät per **WASAPI-Loopback** aufnehmen (nicht Stereo Mix).
Wählen Sie dasselbe Gerät, über das Teams/Zoom abspielt. Bluetooth hat oft keinen
Loopback-Endpunkt — bevorzugen Sie Lautsprecher oder HDMI/Monitor-Ausgang.

Für Teams-Anrufe:

1. Stellen Sie die Windows-**Soundausgabe** auf das Gerät, über das Teams abspielt (oft Ihr Headset).
2. Stellen Sie den Teams-**Lautsprecher** auf dasselbe Gerät.
3. Verwenden Sie ein **Headset**, um Echo zu reduzieren (Ihr Mikrofon soll die Lautsprecher nicht mitaufnehmen).

Das Meeting-Buddy-Overlay zeigt, ob Meeting-Audio aktiv ist. Ist Loopback nicht
verfügbar, wird nur das Mikrofon aufgenommen und das Overlay warnt Sie.
