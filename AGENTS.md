# Outshine

## Goal

I build a world that can be explored anywhere on Earth using elevation,
OSM and weather. I aim for plausible realism at eye level, in motion and
across long views. Scenario time and procedural recipes fill gaps in the
observations. Terrain, transport, buildings, flora and weather reflect the
region, elevation and season. I check architectural use and clearances and
verify connections and grades. I compare plant form, size and stand
structure with dated habitat photos for the species and age.

I solve terrain and natural watercourses first. Architecture fits routes
and buildings, then returns cut, fill and contacts. Rock, sediment and
growth use the finished supports. Lichens, mosses and low plants query the
same natural and built surfaces. Shade and litter inform the understory.
Shared rules apply worldwide and adapt to local conditions.
[Layers and interfaces](doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

I keep Python generators for buildings and transport under
`lib/outshine/architecture/`. They share construction types, materials and
physical contacts. Use applicable OSM attributes before shared contextual
rules and defaults. [Construction classification](doc/references/procedural/outshine-generation.md#construction-classification)

Species recipes use `lib/outshine/vegetation/plants/<genus>/<specific_epithet>.py`
or an equivalent package. Use lowercase accepted names from the versioned
WCVP catalog, or WoRMS for marine algae, with underscores for hyphens.
Synonyms stay in the catalog. Subspecies and varieties stay in the species
module with their own taxon IDs. Habitat rules and generic growth forms
stay outside species modules and import taxon IDs from them.
`lib/tests/test_species_catalog.py` checks paths and taxon IDs.

Keep species materials in `MATERIALS` in the species module or its
`materials.py`. Shared genus detail belongs in a private genus module.
Register stable surface IDs in `vegetation/plant_materials.py`. The common
`materials/` package supplies shared detail and rendering inputs. Habitat
and ground recipes own generic litter, moss cover and substrate blends.

## World inputs and procedural placement

Use only elevation data, OpenStreetMap and weather as external sources for
world generation. Use photos, imagery, surveys and other datasets during
development to calibrate reusable recipes, distributions and materials and
to assess renders. Apply the same source boundary to offline preparation,
precomputed data, the Python reference and the native application.

Generate every procedural object's position from globally applicable
probabilities and deterministic local patterns. Never hand-place an object,
use an observation or inventory coordinate as an instance position, or tune
a seed or rule to place an object at a specific site. Improvements must
transfer wherever the same input conditions occur.
[World input and placement rules](doc/references/procedural/outshine-generation.md#world-inputs-and-development-references)

## Phase 1

The Python reference under `lib/outshine/` develops the target look with
physically based rendering. Cycles is the image reference for GLSL. The
references render one PNG per geodetic camera and use tests and fixtures
in `lib/tests/`. Choose the smallest scene that exposes the change.
[Python module and interface contract](lib/ARCHITECTURE.md)

The C++ application in `src/`, with tests in `test/`, uses accepted views
as its quality target. Prioritize silhouettes, coverage, colour and stable
motion within the A18 Pro's time and 8 GB memory budget. Compare native
profiles under matched conditions. Existing captures use 720p. Use EEVEE
later as a realtime performance baseline on matched workloads and hardware.

## Visual acceptance

- I inspect affected Places against earlier renders and dated references.
  Include pedestrian and vehicle views, movement and long views where relevant.
- I keep reviewed PNGs in `build/shots/places/` and publish images on request.
  Retain validated recipes, pinned inputs and useful counterexamples. Record
  visible defects and findings in the issues.

## Work and acceptance

- I choose the next [issue](https://github.com/Weichwolf/outshine/issues) by
  visual impact and dependencies. Issues state the outcome, priority and
  acceptance criteria. [Product goal #1974](https://github.com/Weichwolf/outshine/issues/1974) ·
  [Roadmap #1972](https://github.com/Weichwolf/outshine/issues/1972)
- I write repository content and issues in English.
- I keep one active implementation package and one branch per host, named
  `hostname/issueid_issuename`. I commit and push small complete changes and
  review and merge my own PRs into `master`. For large issues I merge verified
  increments and keep the issue open until its acceptance criteria are met.
- I review the other host's PRs and coordinate changes to shared interfaces
  in the PR and [#2090](https://github.com/Weichwolf/outshine/issues/2090).
- I keep the application independent of specific places and verify changes
  through the normal entry point. I run relevant tests and lint. Python,
  Blender, builds and lint run with `nice -n 10`. I measure without competing load.
- I keep documentation and code concise. Builds and images go under `build/`.
  Keep logs and experiments in the system temporary directory. Remove them
  after recording the results. Keep about 30% of the SSD free.
- I file papers by topic under `doc/references/` and link to the primary source.
  The [reference index](doc/references/README.md) records relevance, use and
  limits. I record experiments and measurements in their GitHub issues.
