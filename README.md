# Outshine

Outshine is a worldwide open-world sandbox. It generates a plausible,
functional and visually engaging world to explore, using physically based
rendering for materials, lighting and atmosphere.
The only external inputs to world generation are elevation data,
OpenStreetMap (OSM) and weather. Shared procedural rules generate the detail
and distribute individual objects worldwide. Photos, imagery and other
datasets are development references for recipes, distributions, materials
and visual comparisons. The quality target accounts for the A18 Pro's
rendering budget and 8 GB of shared memory.

[World input and placement rules](doc/references/procedural/outshine-generation.md#world-inputs-and-development-references)

Phase 1 develops the image with the Python single-image renderer in Blender and
GLSL. Plausible OSM infrastructure and varied vegetation are the main work. The
[roadmap](https://github.com/Weichwolf/outshine/issues/1972) tracks observable
results. The [Python generator references](lib/) preserve the research and
recipes. [Literature](doc/references/) and [concept examples](doc/images/concept/)
inform implementation choices.

![Wien rendered in Outshine](doc/images/wien.png)

![Outshine rendering](doc/images/jura.png)

![Outshine rendering](doc/images/feldkirch.png)
