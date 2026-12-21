---
type: object
cluster: detection
universe: live
status: verified
entity: src/corespread/detector.py
---

# Erkennung (detector.py + steam.py)

Findet laufende Spiele (Prozess-Erkennung) und installierte Spiele in der Steam-Bibliothek (read-only).

## Why this shape

Zwei Kanäle, weil ein Spiel mal als Prozess läuft (detector) und mal nur installiert ist (steam). Beide case-insensitive; Steam-Daten werden strikt read-only gelesen — die einzige Schreibziel ist die corespread-Config (mit Backup).

## Shape

- `detector.py`: `GameProcess`, `iter_processes`, `matches`, `find` — Prozess-Erkennung über zwei case-insensitive Kanäle: `patterns` (Globs gegen `/proc/<pid>/comm`, Kernelschnitt bei 15 Zeichen) und `exe_contains` (Substrings gegen das aufgelöste `/proc/<pid>/exe`-Ziel, verlässlicher für Steam/Proton).
- `steam.py`: `InstalledApp`, `ExeHit`, `DiscoveredGame`, `parse_vdf`, `iter_libraries`, `discover`, `render_rule_block`, `append_rules` — parst `libraryfolders.vdf` + `appmanifest_*.acf` (Valve KeyValues), lokalisiert die Haupt-Exe per Größe/Form-Heuristik (Unreal `*-Win64-Shipping.exe` outrankt reine Dateigröße; Launcher/Redist/Anti-Cheat werden erkannt und bekommen keine Auto-Regel).

Citations: `src/corespread/detector.py:1-13`, `src/corespread/steam.py:1-21`

## Connected to

- **owns:** –
- **owned-by:** –
- **joins:** `decision/` (gefundenes Spiel → Regel), `surface/` (CLI `status`, `scan`, `watch`; UI `_running_pids`)
- **looks-like-but-is-not:** `analyze.py` (MangoHud-CSV, nicht Prozess-Erkennung)

## If you change this

- **Hits:** `policy.py` (optimize nutzt gefundenes Spiel), `cli.py` (status/scan/watch), `ui.py` (_running_pids), `tests/test_detector.py`, `tests/test_steam.py`
- **Does not hit:** `topology.py`, `telemetry.py`, `affinity.py` (Hardware-Ebene)

## Surfaces

| Surface | Role |
|---|---|
| `cli.py` | ruft Erkennung auf |
| `ui.py` | `_running_pids` |
| Tests | prüfen Pattern-Matching |

## See

- Source: `src/corespread/detector.py`, `src/corespread/steam.py`
