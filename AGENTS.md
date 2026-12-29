# Outshine

## Goal

I design an explorable world for any location on Earth. Elevation, OSM and
weather provide geographic context. OSM suggests uses, connections and forms.
I choose which functions the site needs, then design their layout with shared
procedural rules. I can omit, combine, relocate or add built features. I accept
the resulting places for plausible use, working connections and visual coherence.
I build a solarpunk setting with thriving nature and functional
Bauhaus-inspired architecture. Procedural recipes make terrain, transport,
buildings and flora coherent for the setting and season. I check architectural
use, clearances, connections and grades. Physically based rendering sets the look at eye
level, in motion and across long views. I use dated habitat photos to assess
plant form, size and stand structure.

I work in complete scenes. Pick a use such as reaching an entrance from a
station or following a river under a bridge. Identify the missing function
or most visible defect, isolate it in the smallest useful window, then
replay the complete scene and an independent site. A local fix is evidence
for that case. The pinned corpus measures transfer across regions.
I inspect the rendered result of every visible change. I fix visible defects
and recheck the scene. Record any unresolved defect before moving on.

I keep Python generators for buildings and transport under
`lib/outshine/architecture/`. They share construction types, materials and
physical contacts. Use applicable OSM attributes for features selected by the
plan. [Construction classification](doc/references/procedural/outshine-generation.md#construction-classification)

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
world generation. Use OSM for buildings, infrastructure, water bodies,
waterways and coastlines. Exclude OSM land-cover and general land-use
classifications from natural ground and vegetation generation. Infer nature
from climate, terrain, water and fitted supports. Use dense cover where
suitable and preserve naturally open habitats. Use photos, imagery, surveys
and other datasets during development to calibrate recipes, distributions
and materials and to assess renders. Apply the same source boundary to offline preparation,
precomputed data, the Python reference and the future native application.

Generate every procedural object's position from globally applicable
probabilities and deterministic local patterns. Never hand-place an object,
use an observation or inventory coordinate as an instance position, or tune
a seed or rule to place an object at a specific site. Improvements must
transfer wherever the same input conditions occur. Specialize global rules
through local climate, season and weather. Let terrain, materials, drainage
and shelter explain variation within a site.
[World input and placement rules](doc/references/procedural/outshine-generation.md#world-inputs-and-development-references)

## Current development

The Python reference under `lib/outshine/` develops the target look with
physically based rendering. Cycles is the image reference for GLSL. The
reference supports one PNG per geodetic camera. Develop continuous motion
through the same GLSL path. Use tests and fixtures in `lib/tests/`.
[Python module and interface contract](lib/ARCHITECTURE.md)

Prioritize usable infrastructure, buildings and vegetation in complete
scenes. Improve the generators and [reuse their products](lib/ARCHITECTURE.md#realtime-reuse)
in Python. Address measured limits as scene quality grows.

For major decisions I compare the strongest applicable methods in the
reference library and current primary sources. I vary scale, density and
motion, measure time and peak memory, and inspect the result. I revisit
the choice when the workload or evidence changes.

Maintain the [#3491](https://github.com/Weichwolf/outshine/issues/3491)
budget. Each Vienna benchmark must take less than 60 seconds from process
launch with local sources to a complete 1280 × 720 GLSL PNG. Check fresh
build, camera step and return separately. Match camera, settings and source
data. Inspect the images and reject visual regressions.

Track [#3999](https://github.com/Weichwolf/outshine/issues/3999) alongside
generator work. Time completed frames with the world and GPU resources
resident. Separate startup and PNG capture. Reach sub-second movement, then
sustain 30 FPS at 1280 × 720 through turns and travel. Preserve access, reach
and stable coverage. Report the worst visible change with each gain.
Start C++ after Python acceptance.

## Visual acceptance

- **Shape and function.** Accept readable terrain and building silhouettes,
  grounded rocks and plants, usable routes and entrances, and coherent bank,
  bed and foundation contacts before fine detail.
- **Materials and transitions.** Show physical detail at the scales the view
  resolves. Check rock, soil, sand, roads, asphalt and building finishes for
  realistic roughness, surface scale, wet response and varied patterns.
  Use parameterized material families with thousands of reproducible
  appearances. Vary aggregate, finish, stains and wear by setting and use.
  Keep variation continuous across tiles and consistent in Cycles and GLSL.
  Keep Bauhaus forms legible through material detail, joints and reveals.
  Check how glazing reflects the surroundings and reveals the space behind it
  as the view angle and the light on either side change. Inspect soft shoulders
  and wet-to-dry transitions and preserve real joints.
- **Cover and depth.** Compare habitat, species, density and season against
  dated references. Check stable support, roots, growing-season light and
  coverage across overlapping views. Preserve naturally open habitats.
  In closed meadows, grass and herbs hide bare soil. In woodland, canopy gaps,
  shade and rooting conditions shape the understory, litter and moss.
  Check colonization on built and natural surfaces against access and drainage.
  Compare geometry and filtered cover at matched camera, scale and light.
  Preserve geographic patterns, apparent cover, colour, texture and shading
  in motion. [Layer contract](doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)
- **Light and colour.** Check that direct light, diffuse sky, indirect light,
  shadow and reflections agree across buildings, vegetation, terrain and water.
  Review atmosphere, exposure and colour under matched conditions in Cycles
  and GLSL. For changes to glazing or scene lighting, repeat a mixed built
  and planted view under sun and overcast. Use a dry/wet pair and seasonal
  comparisons where they expose a relevant change.
- I inspect affected Places against earlier renders and dated references.
  Include pedestrian and vehicle views where relevant. For landscape, cover
  and major material changes, include an eye-level view, a low oblique flight
  and a higher aerial view of the same area. Inspect movement for abrupt loss
  of cover, visible seams and unstable anchors. Include buildings and
  infrastructure where they meet natural surfaces. Verify shared improvements
  at a second site under comparable conditions.
- I keep the latest 3D GLSL progress renders per view in `build/shots/places/`.
  I keep selected Cycles renders in `build/shots/showcase/` and diagnostic plots in
  `build/shots/experiments/`. I publish images on request. Retain validated
  recipes, pinned inputs and useful counterexamples. Record visible defects
  and findings in the issues.

## Work and acceptance

- I follow the [roadmap](https://github.com/Weichwolf/outshine/issues/1972)
  toward the [product goal](https://github.com/Weichwolf/outshine/issues/1974).
  I keep one issue per outcome and put experiments in its comments or PRs.
- I write repository content and issues in English.
- I keep one active implementation package and one branch per host, named
  `hostname/issueid_issuename`. I commit and push small complete changes and
  review and merge my own PRs into `master`. For large issues I merge verified
  increments and keep the issue open until its acceptance criteria are met.
- I record the evidence and scope of major solver changes in commit bodies.
  I track comparable corpus outcomes in [#2208](https://github.com/Weichwolf/outshine/issues/2208).
- I review the other host's PRs and coordinate changes to shared interfaces
  in the PR and [#2090](https://github.com/Weichwolf/outshine/issues/2090).
- I keep the application independent of specific places and verify changes
  through the normal entry point. I run relevant tests and lint. Python,
  Blender, builds and lint run with `nice -n 10`. I measure without competing load.
- I keep documentation and code concise. Builds and images go under `build/`.
  Keep logs and experiments in the system temporary directory. Remove them
  after recording the results. Keep at least 25% of the SSD free.
- I file papers by topic under `doc/references/` and link to the primary source.
  The [reference index](doc/references/README.md) records relevance, use and
  limits. I keep issue bodies to the outcome, dependencies and acceptance.
  Put measurements and reproduction details in the PR or a linked comment.
  Distinguish verified, failed and untested cases. Keep holdouts separate.
