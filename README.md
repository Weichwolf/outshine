# Outshine

Outshine is a worldwide open-world sandbox. It generates a plausible,
functional and visually engaging world to explore, using physically based
rendering for materials, lighting and atmosphere.
The setting is solarpunk with Bauhaus-inspired buildings and infrastructure
set in thriving, predominantly intact nature. The same world includes dense
vegetation, naturally open habitats and usable routes and buildings.

The only external inputs to world generation are elevation data,
OpenStreetMap (OSM) and weather. OSM suggests building uses, infrastructure
and layouts, and informs the shape and connectivity of water. Outshine selects
and designs the resulting places with shared procedural rules. It infers
natural cover from terrain, weather and the fitted water and built contacts.
Photos, imagery and other datasets are development references for recipes,
distributions, materials and visual comparisons.

[World input and placement rules](doc/references/procedural/outshine-generation.md#world-inputs-and-development-references)

The first milestone is a world that works at walking and driving height.
A route should lead across a junction to a usable entrance, with coherent
terrain, vegetation, light and materials along the way. Compare overlapping
views and repeat the journey in a different region.

Current development focuses on the [Python/GLSL reference library](lib/).
The C++ implementation will follow once the Python reference is complete.
The [architecture](lib/ARCHITECTURE.md) separates target responsibilities
from the current execution path.
The library renders scenes through GLSL and uses Blender Cycles as
the visual reference. The [roadmap](https://github.com/Weichwolf/outshine/issues/1972)
tracks generator coverage, functional checks and visual acceptance.
[Literature](doc/references/) and [concept examples](doc/images/concept/)
inform implementation choices.

## Earlier native renders

![Wien rendered in Outshine](doc/images/wien.png)

![Outshine rendering](doc/images/jura.png)

![Outshine rendering](doc/images/feldkirch.png)
