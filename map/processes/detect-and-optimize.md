---
type: process
status: verified
consumes:
  - ../objects/detection/detection.md
  - ../objects/decision/decision.md
  - ../objects/hardware/hardware.md
produces:
  - ../objects/decision/decision.md
---

# Erkennen → Optimieren

Ein laufendes Spiel erkennen, die passende Regel anwenden und die CPU-Affinität setzen.

## Input → Movement → Output

Eingabe: laufender Prozess + `corespread.toml` + Topologie. Bewegung: Spiel erkennen, NUMA-Knoten auflösen, Affinität setzen. Ausgabe: `OptimizeResult` (was geändert wurde).

## Why this shape

Erkennung, Entscheidung und Eingriff getrennt: eine falsche Erkennung darf nicht direkt Affinität setzen — die Entscheidung (policy) liegt dazwischen.

## Steps

1. `detector.find()` erkennt das Spiel über Name/Exe-Pattern.
2. `config.load()` lädt die Regel für das Spiel.
3. `policy.optimize()` löst den NUMA-Knoten auf und setzt per `affinity.set_affinity()` die Affinität.

## If you change this

- **Hits:** `policy.py`, `affinity.py`, `cli.py`, Tests
- **Does not hit:** `analyze.py`, `steam.py` (nur Entdeckung)

## Surfaces

| Surface | Role |
|---|---|
| Watch-Daemon / CLI | löst aus |

## See

- Objects: `../objects/detection/detection.md`, `../objects/decision/decision.md`, `../objects/hardware/hardware.md`
- Source: `src/corespread/policy.py`
