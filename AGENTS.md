# corespread

Programm, das die CPU-Last von Spielen unabhängig vom Spiel auf alle Kerne parallelisiert (Python, `src/corespread`).

## Wo was liegt

| Pfad | Inhalt |
|---|---|
| `src/corespread/` | Quellcode |
| `tests/` | Pytest-Suite |
| `docs/` | ARCHITECTURE, BENCHMARKS, HOW_IT_WORKS |
| `packaging/` | systemd-Services |
| `README.md` | Einstieg + Nutzung |
| `CHANGELOG.md` | Versionsgeschichte |
| `CONTEXT.md` | Baum-Vertrag |
| `_tools/links.py` | Link-Prüfung |

## Routing

| Wenn | Geh zu | Stoppe bei |
|---|---|---|
| Einstieg/Nutzung | `README.md` | – |
| Architektur | `docs/ARCHITECTURE.md` | – |
| Tests | `tests/` | `pytest` grün |
| Status | `CONTEXT.md` | – |
| Code-Karte / vor Änderung | `map/AGENTS.md` | betroffene Karten geöffnet |

## Die eine Regel

Quellcode-Änderung → Tests grün, dann committen.
