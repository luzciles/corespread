---
type: process
status: verified
consumes:
  - ../objects/decision/decision.md
produces:
  - ../objects/decision/decision.md
---

# MangoHud-Auswertung

MangoHud-CSV-Logs lesen und pro Spiel auswerten (Stats + Klassifikation).

## Input → Movement → Output

Eingabe: MangoHud-CSV (`autostart_log` / `log_interval`). Bewegung: Sessions entdecken, Samples parsen, Stats berechnen, klassifizieren. Ausgabe: `GameReport`.

## Why this shape

Historische Telemetry (MangoHud) getrennt von Live-Telemetry (`/proc/stat`): Auswertung ist offline und nachträglich, Live-Messung ist Echtzeit.

## Steps

1. `analyze.discover_sessions()` findet Sessions.
2. `analyze.parse_session_file()` parst Samples.
3. `analyze.stats_for()` + `analyze.classify()` erzeugen den `GameReport`.

## If you change this

- **Hits:** `analyze.py`, `tests/test_analyze.py`
- **Does not hit:** `telemetry.py` (Live-Messung)

## Surfaces

| Surface | Role |
|---|---|
| CLI `bench` | löst aus |

## See

- Objects: `../objects/decision/decision.md`
- Source: `src/corespread/analyze.py`
