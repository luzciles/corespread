# corespread — System Map, wie man liest

Die Karte beschreibt den Baum, sie ersetzt ihn nicht. Quelle der Wahrheit: der Quellcode in `src/corespread/`.

## Universen

- **live**: In Kraft. Implementierung und Zitate dagegen.
- **leftover**: Noch vorhanden, aber nicht mehr der Hauptpfad.
- **ghost**: Benannt/ablagiert, aber nicht verdrahtet. Nicht dagegen implementieren.

## Knotentypen

Siehe `_meta/schema.md`: `object` (Substantiv) und `process` (Verb).

## Status

Karten mit `status: verified` tragen Datum + Quell-Zitate. `status: stub` = noch nicht ausgefüllt.

## Walk-Test

`python -I _tools/links.py .` aus `map/` heraus — 0 kaputt.
