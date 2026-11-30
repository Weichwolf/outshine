# OSM-Lieferumfang und Rezeptplan

Der aktuelle [Rezeptplan #2210](https://github.com/Weichwolf/outshine/issues/2210)
enthält Reihenfolge, Abhängigkeiten und Abnahme. [#2211](https://github.com/Weichwolf/outshine/issues/2211)
ordnet gelieferte Layer, Klassen und Attribute den Rezepten und Metadaten zu.
Der [fixierte Infrastrukturkorpus](../../../../lib/tests/fixtures/infrastructure/README.md)
erfasst 16 Layer aus 474 Vektorkacheln.

## Stichprobe vom Oktober

Stand: 2026-10-09. Anbieter: OpenFreeMap. Runtime bleibt auf
`20260927_080001_pt`; Inventur nutzt denselben Endpunkt. Aktuelles
[TileJSON](https://tiles.openfreemap.org/planet) nennt `20261004_113936_pt`.
Das aktualisiert weder Runtime noch bestehende Caches automatisch.

## Befund und Grenzen

32 gezielte Standorte, je eine Kachel auf z10/z12 und 3×3 auf z14:
32 × (1 + 1 + 9) = 352 Kacheln. 352 erfolgreiche HTTP-Antworten, null Fehler.
69.298.575 Payload-Bytes / 1.048.576 = 66,09 MiB. Vier parallele Transfers.
Städte, Altstädte, Häfen, Kraftwerke, Wind-/Solarparks, Flughäfen und Alpen;
Europa, Asien, Afrika, Nord-/Südamerika und Ozeanien. Kein Beweis globaler Vollständigkeit.

[Messdaten samt Koordinaten, URLs und Hashes](openfreemap-inventory-20261009.json),
[alle beobachteten Klassen und Schlüssel](openfreemap-classes-20261009.md),
[geliefertes TileJSON](openfreemap-tilejson-20261009.json).
Featurezahlen enthalten Zoom- und Kachelpuffer-Duplikate, sind keine Objektzahlen.
Die Standortnamen benennen Untersuchungsgebiete, keine bewiesenen Einzelobjekte.

**Gebäude liefern ausschließlich `render_height`, `render_min_height`, `colour`, `hide_3d`.**
Die Stichprobe bestätigt das veröffentlichte Feldschema. Nutzung, Dachform, Material,
Baujahr, Geschosse und Schornstein-/Kühlturmklasse fehlen. Der
[OpenMapTiles-Gebäudelayer](https://github.com/openmaptiles/openmaptiles/blob/master/layers/building/building.yaml)
importiert OSM-Gebäude intern, exportiert aber nur diese vier Eigenschaften.
Mehr OSM-Tags beim Import bedeutet deshalb keine vollständigen Tags im gelieferten MVT.

POI: 137 Klassen und 476 Unterklassen beobachtet, überwiegend Einrichtungen/Nutzungen.
Kein beobachteter Eintrag bezeichnet Schornstein, Kühlturm, Windgenerator oder Solarpark;
ihre Quellschlüssel fehlen auch im veröffentlichten TileJSON. Diese speziellen Klassen fehlen in der Stichprobe.
Generische Industrieflächen beweisen keine bestimmte Anlage. Nicht beobachtet heißt
bei anderen Klassen nicht weltweit ausgeschlossen. Upstream-Schemata sind Referenzen;
das tatsächliche Anbieter-TileJSON und Payload entscheiden.

**Innenkorridore in Chicago Union Station.** Eine OpenFreeMap-ID bezeichnet hier
70 kanonische Fragmente ohne Geschoss. Im Vergleich mit dem Original-OSM
liegen für 50 Fragmente räumliche Kandidaten vor, verteilt auf 50 Ways. Diese
enthalten unterschiedliche Geschosse, Treppenkontakte und offene Angaben.
Der Outshine-Graph behandelt `corridor` als Innenroute und hält Fragmente ohne
Geschoss vom Routing und der Geländeprojektion fern. Für den Ausbau der
Stationsgeometrie dient die [fixierte Stichprobe](../../../../lib/tests/fixtures/infrastructure/chicago-union-levels.json)
mit originalen Knotenverbindungen und Way-Versionen.

## Rezeptwahl

Gemeinsame Primitive und Parameterrezepte statt eines Generators je Tagwert. Grenzen,
Ortsnamen und mehrsprachige Namen bleiben Metadaten; nicht jedes Attribut erzeugt Geometrie.
Nutzung ist keine Bauform: Ein Restaurant-POI kann nur ein Geschoss eines Gebäudes belegen.
POI-Zuordnung braucht räumliche und fachliche Eindeutigkeit; kein pauschales Nearest-Neighbor.
Fehlende Sonderklassendaten lassen sich durch einen besseren Shader nicht wiederherstellen.
Der vorhandene Lieferumfang ist unmittelbar nutzbar. Fehlende Klassen dürfen aus Form, Höhe,
Lage und Umfeld heuristisch ergänzt werden; Rendervergleiche verbessern allgemeine Regeln.
Herkunft und Unsicherheit bleiben prüfbar. Evidenz und Lücken erfasst
[#2211](https://github.com/Weichwolf/outshine/issues/2211).

## Optische Abnahme

Wähle kleine Ausschnitte mit tatsächlich gelieferten Merkmalen. Prüfe die Bildwirkung
runder und konkaver Formen, von Gebäudeteilen, Höhenintervallen und Übergängen.
Dokumentiere Herkunft, sichtbare Abdeckung und plausible Ergänzungen. Größere Szenen
zeigen Zusammenspiel, Bewegung und Ressourcenbedarf.
Diese Inventur enthält keine neuen gerenderten Sonderbau-Abnahmen.

Schema-Snapshots in diesem Ordner sind Forschungsreferenzen aus
`https://raw.githubusercontent.com/openmaptiles/openmaptiles/master/layers/<layer>/<layer>.yaml`,
abgerufen am 2026-10-09; keine eingebundene Bibliothek oder Laufzeitabhängigkeit.
