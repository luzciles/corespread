---
type: object
cluster: surface
universe: live
status: verified
entity: src/corespread/cli.py
---

# Oberfläche (cli.py + ui.py)

CLI mit 9 Subcommands und Web-Dashboard (`corespread ui`, stdlib http.server).

## Why this shape

Einziger Kontakt zum Nutzer. Die CLI macht Entscheidungen sichtbar; das Dashboard zeigt Regeln + Watch-Daemon-Telemetry ohne Fremd-Frameworks (nur stdlib). Schreibzugriffe im Dashboard sind bewusst konservativ (Backup → Schreiben → Reload-Validierung → automatischer Rollback).

## Shape

- `cli.py`: Subcommands `topology`, `status`, `repair`, `pin`, `bench`, `watch`, `scan`, `analyze`, `ui`. Nutzt alle Module: `detector.find`, `steam.discover/append_rules`, `topology.load`, `telemetry.sample`, `affinity`, `config.load_first_existing`, `policy.optimize`, `analyze.*`, `ui.serve`.
- `ui.py`: `UiContext`, `RuleBlock`, `_Server` (ThreadingHTTPServer), `_Handler` (BaseHTTPRequestHandler) — Web-Dashboard. Importiert `__version__`, `analyze`, `config`, `detector`, `topology` (Telemetry wird aus State-Dateien gelesen, `policy` wird nicht importiert).
- Einstieg: `__main__.py` (`python -m corespread` → `corespread.cli.main`).
- Sicherheitsmodell (UI): **keine Authentifizierung by design** — Standard-Bind 127.0.0.1; der gepackete User-Service bindet 0.0.0.0 für ein vertrauenswürdiges Heim-LAN. Schreibzugriffe berühren nur die corespread-Config und die MangoHud-`blacklist=`-Zeile.

Citations: `src/corespread/cli.py:1-13`, `src/corespread/ui.py:1-17`, `src/corespread/__main__.py:1-6`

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
