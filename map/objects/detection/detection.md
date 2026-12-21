---
type: object
cluster: detection
universe: live
status: verified
entity: src/corespread/detector.py
---

# Erkennung (detector.py + steam.py)

Findet laufende Spiele (Prozess-Erkennung nach Name/Exe) und installierte Spiele in der Steam-Bibliothek (read-only).

## Why this shape

Zwei Kanäle, weil ein Spiel mal als Prozess läuft (detector) und mal nur installiert ist (steam). Beide case-insensitive; Steam-Daten werden strikt read-only gelesen.

## Shape

- `detector.py`: `GameProcess`, `iter_processes`, `matches`, `find` — Prozess-Erkennung über Name/Exe-Pattern.
- `steam.py`: `InstalledApp`, `ExeHit`, `DiscoveredGame`, `parse_vdf`, `iter_libraries` — Steam-Bibliothek lesen, Regeln ableiten.

Citations: `src/corespread/detector.py`, `src/corespread/steam.py`

## Connected to

- **owns:** –
- **owned-by:** –
- **joins:** `decision/` (gefundenes Spiel → Regel), `surface/` (CLI `status`)
- **looks-like-but-is-not:** `analyze.py` (MangoHud-CSV, nicht Prozess-Erkennung)

## If you change this

- **Hits:** `policy.py` (optimize nutzt gefundenes Spiel), `cli.py` (status), `tests/test_detector.py`, `tests/test_steam.py`
- **Does not hit:** `topology.py`, `telemetry.py`, `affinity.py` (Hardware-Ebene)

## Surfaces

| Surface | Role |
|---|---|
| `cli.py` | ruft Erkennung auf |
| Tests | prüfen Pattern-Matching |

## See

- Source: `src/corespread/detector.py`, `src/corespread/steam.py`
