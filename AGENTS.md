# Outshine

## Ziel

Ich baue eine weltweit erkundbare, plausible Erde aus Höhen-, OSM- und
Wetterdaten. Kamera, Szenariozeit und generative Rezepte ergänzen diese
Eingaben. Gelände, Gebäude, Verkehr, Pflanzen und Wetter folgen glaubwürdigen
regionalen Zusammenhängen. Die Welt soll aus Augenhöhe, in Bewegung und bei
weiter Sicht möglichst fotorealistisch wirken. Ein digitales Modell darf
fehlende Details plausibel ergänzen.

Ich erzeuge aus OSM architektonisch plausible und funktionale 3D-Geometrie. Ich
prüfe die für ihre Nutzung relevanten Bedingungen numerisch, etwa Anschlüsse,
Gefälle und Freiräume, und nehme das Ergebnis an geöffneten Renderings ab.
Ungelöste Fälle halte ich im zuständigen Issue fest.

Ich generiere regional übliche Flora passend zu Standort, Höhenlage, Klima und
Jahreszeit. Wuchsform, Größe und Bestandsstruktur sind für Art und Alter
botanisch plausibel. Ich prüfe Einzelpflanzen und Bestände in geöffneten
Renderings und vergleiche sie mit datierten Aufnahmen passender Lebensräume.

Ich löse zuerst Grundterrain und natürliche Wasserläufe. Darauf passe ich
Infrastruktur ein und führe ihre Anschlüsse ins Gelände zurück. Erst auf den
fertigen Stützflächen folgen Felsblöcke, Geröll, Sediment und Bewuchs. Flechten,
Moose und niedrige Gewächse nutzen dieselbe 3D-Oberflächenabfrage für natürliche
und gebaute Flächen. Waldschatten und Streu fließen früh in den Unterwuchs ein.
Die Verfahren gelten weltweit mit klimaabhängigen Grundwerten und belegten
regionalen Verfeinerungen.
[Schichten und Schnittstellen](doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

Artspezifische Python-Rezepte liegen unter
`lib/outshine/vegetation/plants/<gattung>/<artepitheton>.py`. Paket und Modul
folgen dem im versionierten WCVP-Katalog akzeptierten Namen in Kleinbuchstaben.
Für marine Algen gilt der akzeptierte Name aus WoRMS.
Bindestriche im Epitheton werden zu Unterstrichen. Unterarten und Varietäten
gehören ins Modul der Art und behalten ihre eigene Taxon-ID. Synonyme stehen
im Katalog. Standortlogik und allgemeine Wuchsformen ohne Artbeleg liegen
außerhalb der Artmodule. Standortcode importiert die Taxon-ID aus dem Artmodul.
`lib/tests/test_species_catalog.py` prüft Rezeptpfad und Taxon-ID.

Ich rendere physikalisch basiert. Der A18 Pro mit 8 GB gemeinsamem Speicher
ist das Entwicklungs- und Abnahmegerät. Ich nutze das verfügbare Budget für
Bildqualität, flüssige Bewegung und vollständige Szenen. Ich messe am selben
Gerät, unter vergleichbaren Bedingungen und mit dem jeweils gewählten Profil.
720p ist ein Vergleichsprofil für bestehende Aufnahmen.

## Phase 1

Ich entwickle die Bildwirkung in der Python-Referenz `lib/outshine/`. Eine
geodätische Kamera liefert je Aufruf ein PNG über Blender oder GLSL. Die
Python-Tests und Place-Fixtures liegen unter `lib/tests/`. Die C++-Echtzeitversion
liegt unter `src/`, ihre Tests unter `test/`.
Der Schwerpunkt liegt auf plausibler Infrastruktur aus OSM und Vegetation.
Die geprüften Ansichten geben die Richtung für die Anwendung vor.
Ich wähle pro Änderung die kleinste aussagekräftige Szene. Einzelne
Quellkacheln eignen sich für Generatorarbeit, größere Ausschnitte für
Zusammenspiel, Bewegung und Fernwirkung.

## Ich entscheide am Bild

- Ich rendere betroffene Places, öffne die Bilder und vergleiche sie mit dem
  vorherigen Stand und datierten Orts- oder Wetterfotos. Wechselnde
  Blickwinkel, Fußgänger- und Fahrzeugperspektiven zeigen, was trägt.
- Ich halte je Place das neueste geprüfte PNG in `build/shots/places/`.
  In den Issue gehören sichtbare Mängel und überprüfbare Ziele. Bilder
  publiziere ich nach Auftrag.
- Die Python-Referenzen der Generatoren sind der Kern der Forschung. Ich
  erhalte geprüfte Rezepte, echte Eingaben und aussagekräftige Gegenbeispiele.
  Ich nutze sie zur Entwicklung und zum Vergleich mit der Anwendung.
- Ich wähle das Verfahren, das dem Bild und dem Gerätebudget dient.
  Ich kann bestehende Verfahren übernehmen, verbessern oder ersetzen.
  Papers, Versuche und Architekturskizzen halten Wissen und Optionen fest.

## Arbeit und Abnahme

- Ich wähle das nächste umsetzbare [Issue](https://github.com/Weichwolf/outshine/issues)
  nach Bildwirkung und Abhängigkeiten. Issues benennen Ergebnis, Priorität und
  Abnahme. [Produktziel #1974](https://github.com/Weichwolf/outshine/issues/1974) ·
  [Roadmap #1972](https://github.com/Weichwolf/outshine/issues/1972)
- Ein aktives Umsetzungspaket und ein Arbeitsbranch je Host nach
  `hostname/issueid_issuename`. Kleine vollständige Fortschritte committen
  und pushen. PRs nach eigener Prüfung selbst nach `master` integrieren.
  Bei großen Issues regelmäßig geprüfte Zwischenstände per PR integrieren
  und das Issue für die weitere Arbeit offen halten.
- Ich lese die PRs des anderen Hosts nach `master` und stimme Änderungen an
  gemeinsamen Schnittstellen im PR und in [#2090](https://github.com/Weichwolf/outshine/issues/2090) ab.
- Ich halte die Anwendung ortsunabhängig und verifiziere Änderungen auf dem
  üblichen Produktpfad. Ich prüfe relevante Tests und Lint. Python, Blender,
  Builds und Lint laufen mit `nice -n 10`, Messungen ohne konkurrierende Last.
- Ich halte Dokumentation und Code kompakt. Builds und Bilder liegen unter
  `build/`, Logs und temporäre Versuche im System-Tempverzeichnis. Ich halte
  rund 30 % der SSD frei.
- Ich lege Papers unter `doc/references/` nach Thema ab und verlinke die
  Primärquelle. Im [Referenzverzeichnis](doc/references/README.md) halte ich
  Relevanz, Anwendungsfall und Grenzen fest. Versuche und Messergebnisse
  dokumentiere ich im zugehörigen GitHub-Issue.
