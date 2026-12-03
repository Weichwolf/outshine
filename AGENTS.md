# Outshine

## Goal

I build a plausible world that can be explored anywhere on Earth using elevation,
OSM and weather data. Camera, scenario time and generative recipes complete
these inputs. Terrain, buildings, transport, plants and weather reflect
credible regional relationships. I aim for photorealism at eye level, in
motion and across long views. Recipes fill gaps in the available observations.

I generate architecturally plausible, functional 3D geometry from OSM. I check
connections, grades, clearances and other conditions required for use. I open
and inspect the resulting renders and record unresolved cases in their issues.

I generate locally typical flora for the site, elevation, climate and season.
Plant form, size and stand structure are plausible for each species and age. I
inspect individual plants and stands in renders against dated habitat photos.

I solve base terrain and natural watercourses first. Architecture then fits
routes, buildings and facilities to those inputs, and feeds cut, fill and joins
back into the terrain. I place rock, sediment and growth on the finished
supports. Lichens, mosses and low plants query the same 3D surfaces on natural
and built features. Forest shade and litter inform understory early. Methods
apply worldwide with climate defaults and evidenced regional refinements.
[Layers and interfaces](doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

I keep Python generators for buildings and transport under
`lib/outshine/architecture/`. They share construction types, materials and
physical contacts. Source evidence takes precedence over regional or period
recipes and global defaults. [Construction classification](doc/references/procedural/outshine-generation.md#construction-classification)

Species recipes live at
`lib/outshine/vegetation/plants/<genus>/<specific_epithet>.py` or in a package
at the same import path. Package and module names follow the lowercase
accepted name in the versioned WCVP catalog.
Marine algae use the accepted WoRMS name. Convert hyphens in epithets to
underscores. Subspecies and varieties belong in the species module and retain
their own taxon ID. Synonyms live in the catalog. Habitat rules and generic
growth forms live outside species modules. Habitat code imports the taxon ID
from its species module. `lib/tests/test_species_catalog.py` checks recipe paths
and taxon IDs.

I keep species-specific appearance in the species module's `MATERIALS` records.
For species with separate material logic I use a species package and put
the records and detail recipes in its `materials.py`. A genuinely shared
genus recipe may live in a private module in that genus.
Register records in `vegetation/plant_materials.py` and keep surface IDs
stable. The shared `materials/` package owns the common description, detail
generation and rendering inputs. Generic litter, moss cover and substrate
blends belong to the habitat and ground recipes.

I use physically based rendering. The A18 Pro with 8 GB of unified memory is
the development and acceptance device. I allocate its budget to image quality,
smooth motion and complete scenes. I compare profiles on the same device under
comparable conditions. Existing captures use 720p as a comparison profile.

## Phase 1

I develop the target look in the Python reference under `lib/outshine/`.
Blender or GLSL renders one PNG per geodetic camera. The Python tests and
Place fixtures live under `lib/tests/`. The realtime C++ application lives
under `src/` and its tests under `test/`.

I focus on plausible OSM architecture and vegetation. Reviewed views guide
the application. I choose the smallest representative scene for each change.
Individual source tiles suit generator work. Larger areas show composition,
movement and distant appearance.
[Python module and interface contract](lib/ARCHITECTURE.md)

## Visual acceptance

- I render affected Places, open the images and compare them with the previous
  version and dated photos of the location or weather. I vary viewpoints,
  including pedestrian and vehicle views.
- I use Blender Cycles as the image-quality reference for Python and Outshine
  GLSL. I aim for Cycles image quality in GLSL at EEVEE-class realtime speed.
  I use EEVEE for later performance comparisons on comparable scene workloads
  and hardware.
- I keep the latest reviewed PNG for each Place in `build/shots/places/`.
  Issues record visible defects and verifiable goals. I publish images on request.
- I retain validated Python generator recipes, real inputs and useful counterexamples.
  I use them to develop and compare the application.
- I choose methods that serve the image and device budget. I can retain,
  improve or replace existing methods. Papers, experiments and architectural
  sketches record findings and alternatives.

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
  Logs and temporary experiments go in the system temporary directory. I
  regularly remove my temporary files and logs from finished runs after
  recording the results. I keep about 30% of the SSD free.
- I file papers by topic under `doc/references/` and link to the primary source.
  The [reference index](doc/references/README.md) records relevance, use and
  limits. I record experiments and measurements in their GitHub issues.
