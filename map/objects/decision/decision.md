---
type: object
cluster: decision
universe: live
status: verified
entity: src/corespread/policy.py
---

# Entscheidung (config.py + policy.py + analyze.py)

Hält Spiel-Regeln (TOML), trifft Optimierungs-Entscheidungen (repair/pin) und wertet MangoHud-CSV aus.

## Why this shape

Hier liegt der ehrliche Geltungsbereich von corespread: jede Aktion ist hier benannt und prüfbar. Config, Entscheidung und Auswertung getrennt, damit eine Regeländerung nicht die Hardware-Ebene berührt.

## Shape

- `config.py`: `Config`, `GameRule`, `load()` — TOML-Config (stdlib tomllib, Python ≥ 3.11). Suchreihenfolge: `--config`-Flag → `$XDG_CONFIG_HOME/corespread/config.toml` → `./corespread.toml`.
- `policy.py`: `OptimizeResult`, `optimize()`, `resolve_numa_node()` — zwei Aktionen: `repair` (vollständige Online-Maske auf jedem Thread, Affinität-Bug-Fix) und `pin` (alle Threads auf die logischen CPUs eines NUMA-Knotens, optional einer pro physischem Kern). Importiert `affinity`, `topology`, `config.GameRule`.
- `analyze.py`: `Sample`, `Session`, `Stats`, `GameReport`, `stats_for()`, `classify()`, `analyze_sessions()` — MangoHud-CSV (`autostart_log` / `log_interval`) auswerten und CPU- vs GPU-bound klassifizieren. `cpu_load` ist System-Gesamtlast (nicht Spiele-Anteil), Frametime-p99 wird neben dem Mittelwert berichtet.

Citations: `src/corespread/config.py:1-9`, `src/corespread/policy.py:1-20`, `src/corespread/analyze.py:1-21`

## Connected to

- **owns:** `corespread.toml` (Config-Datei)
- **owned-by:** –
- **joins:** `hardware/` (policy nutzt Topologie + `set_all_threads`), `detection/` (Regel pro Spiel), `surface/` (CLI/UI)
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
