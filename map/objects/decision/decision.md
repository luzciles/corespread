---
type: object
cluster: decision
universe: live
status: verified
entity: src/corespread/policy.py
---

# Entscheidung (config.py + policy.py + analyze.py)

Hält Spiel-Regeln (TOML), trifft Optimierungs-Entscheidungen (NUMA/Affinität) und wertet MangoHud-CSV aus.

## Why this shape

Hier liegt der ehrliche Geltungsbereich von corespread: jede Aktion ist hier benannt und prüfbar. Config, Entscheidung und Auswertung getrennt, damit eine Regeländerung nicht die Hardware-Ebene berührt.

## Shape

- `config.py`: `Config`, `GameRule`, `load()` — TOML-Config (stdlib tomllib), Suchreihenfolge für die Config-Datei.
- `policy.py`: `OptimizeResult`, `optimize()`, `resolve_numa_node()` — Entscheidung + Anwendung.
- `analyze.py`: `Sample`, `Session`, `Stats`, `GameReport`, `stats_for()`, `classify()` — MangoHud-CSV (`autostart_log` / `log_interval`) auswerten.

Citations: `src/corespread/config.py`, `src/corespread/policy.py`, `src/corespread/analyze.py`

## Connected to

- **owns:** `corespread.toml` (Config-Datei)
- **owned-by:** –
- **joins:** `hardware/` (policy nutzt Topologie), `detection/` (Regel pro Spiel), `surface/` (CLI/UI)
- **looks-like-but-is-not:** `telemetry.py` (Live-/proc/stat, nicht MangoHud-Historie)

## If you change this

- **Hits:** `cli.py`, `ui.py`, `tests/test_config.py`, `tests/test_policy.py`, `tests/test_analyze.py`
- **Does not hit:** `detector.py`, `steam.py`

## Surfaces

| Surface | Role |
|---|---|
| Nutzer | pflegt `corespread.toml` |
| `cli.py` / `ui.py` | lesen/werten aus |

## See

- Source: `src/corespread/policy.py`, `src/corespread/config.py`, `src/corespread/analyze.py`
