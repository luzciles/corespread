---
type: process
status: verified
consumes:
  - ../objects/decision/decision.md
produces:
  - ../objects/decision/decision.md
---

# MangoHud-Auswertung

MangoHud-CSV-Logs lesen und pro Spiel auswerten (Stats + Klassifikation CPU- vs GPU-bound).

## Input → Movement → Output

Eingabe: MangoHud-CSV (`autostart_log` / `log_interval`). Bewegung: Sessions entdecken, Sessions parsen, Stats berechnen, klassifizieren. Ausgabe: `GameReport` (inkl. ehrlicher Affinitäts-Empfehlung).

## Why this shape

Historische Telemetry (MangoHud) getrennt von Live-Telemetry (`/proc/stat`): Auswertung ist offline und nachträglich, Live-Messung ist Echtzeit. Vorsicht: `cpu_load` ist System-Gesamtlast, nicht Spiele-Anteil — die Klassifikation rechnet das ein.

## Steps

1. `analyze.discover_sessions(directory)` findet Sessions.
2. `analyze.parse_session_file(path)` parst eine Session.
3. `analyze.stats_for()` + `analyze.classify()` erzeugen per Session einen `GameReport` (`analyze_sessions` orchestriert).

## If you change this

- **Hits:** `analyze.py`, `tests/test_analyze.py`
- **Does not hit:** `telemetry.py` (Live-Messung)

## Surfaces

| Surface | Role |
|---|---|
| CLI `analyze` / `ui` | löst aus |

## See

- Objects: `../objects/decision/decision.md`
- Source: `src/corespread/analyze.py`
