# corespread — System Map

Die Karte des corespread-Baums: was die Nomen sind, wie sie sich bewegen, was bricht, wenn du etwas änderst. Der Code selbst bleibt die Wahrheit — die Karte zitiert ihn.

## Wo was liegt

| Pfad | Inhalt |
|---|---|
| `AGENTS.md` (diese Datei) | Einstieg + Routing |
| `CONTEXT.md` | Wie man die Karte liest; Universen; Namens-Kollisionen |
| `_meta/schema.md` | Geschlossene Knotentypen |
| `objects/` | Object-Karten (Substantive), je Cluster ein `_index.md` |
| `processes/` | Process-Karten (Verben) |
| `effects/CONTEXT.md` | Änderungs-Auswirkungs-Index |
| `_tools/` | `index.py`, `links.py` |

## Routing

| Wenn | Geh zu | Stoppe bei |
|---|---|---|
| Verstehen, was X ist | `objects/<cluster>/` | Karte gelesen |
| Ablauf / Bewegung | `processes/` | Karte gelesen |
| Vor einer Änderung | `effects/CONTEXT.md` | betroffene Karten geöffnet |
| Karte pflegen | `CONTEXT.md` | – |

## Die eine Regel

Karte und Code widersprechen sich? Der Code gewinnt — Karte korrigieren, nicht umgekehrt.
