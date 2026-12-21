---
type: object
cluster: surface
universe: live
status: verified
entity: src/corespread/cli.py
---

# Oberfläche (cli.py + ui.py)

CLI mit Subcommands (u. a. `topology`, `status`) und Web-Dashboard (`corespread ui`, stdlib http.server).

## Why this shape

Einziger Kontakt zum Nutzer. Die CLI macht Entscheidungen sichtbar; das Dashboard zeigt Regeln + Watch-Daemon-Telemetry ohne Fremd-Frameworks (nur stdlib).

## Shape

- `cli.py`: Subcommands (`topology`, `status`, …), Ausgabe-Formatierung.
- `ui.py`: `UiContext`, `RuleBlock`, `_Server`, `_Handler` — Web-Dashboard, liest Config-Regeln + Telemetry.
- Einstieg: `__main__.py` (`python -m corespread`).

Citations: `src/corespread/cli.py`, `src/corespread/ui.py`, `src/corespread/__main__.py`

## Connected to

- **owns:** –
- **owned-by:** –
- **joins:** `detection/`, `hardware/`, `decision/` (liest aus allen)
- **looks-like-but-is-not:** `packaging/` (systemd-Services, nicht Oberfläche)

## If you change this

- **Hits:** `tests/test_cli.py`, `tests/test_ui.py`
- **Does not hit:** Hardware-/Entscheidungs-Logik (nur Anzeige)

## Surfaces

| Surface | Role |
|---|---|
| Nutzer | führt CLI/Dashboard aus |

## See

- Source: `src/corespread/cli.py`, `src/corespread/ui.py`
