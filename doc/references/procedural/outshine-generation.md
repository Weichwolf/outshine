# Outshine generation methods

Generate a plausible, connected world from sparse map, elevation and weather
data. Research determines geometry, recipes and context. Established methods
handle presentation, spatial storage, navigation and simulation.

The [Python reference package](../../../lib/) is the generator research and
Phase 1 image reference. Its fixtures and independent holdouts support visual
comparison and choices about topology, contacts, work and memory. Portable
recipes and tested alternatives can inform application work. [Previous native code and experiments](https://github.com/Weichwolf/outshine/tree/0932b78323ebf23016f723fdfb3fa31da2e28337)
provide historical comparisons.

| Area | Reference | Next research |
|---|---|---|
| [Transport #1964](https://github.com/Weichwolf/outshine/issues/1964) | [Canonical ports](../../../lib/outshine/transport/canonical_ports/), [height fitting](../../../lib/outshine/transport/port_heights/), [junction pads](../../../lib/outshine/transport/junction_pads.py), [fixtures](../../../lib/tests/fixtures/) | Generalised and clipped ways, grade-separated continuity, bounded recipe choice, bridge and tunnel transitions, connected terrain and building contacts |
| [Buildings #1963](https://github.com/Weichwolf/outshine/issues/1963) | [Roof and facade recipes](../../../lib/outshine/buildings/), [interiors](../../../lib/outshine/buildings/interiors/) | Incomplete classes and heights, regional variation, difficult footprints, industrial types and reliable placement |
| [Vegetation #1961](https://github.com/Weichwolf/outshine/issues/1961) | [Habitats and plant reference](../../../lib/outshine/vegetation/), [species recipes](../../../data/world/species/) | Site and season-dependent populations, ground contact, forest edges, understory and near/mid/far appearance |
| [Ground #1980](https://github.com/Weichwolf/outshine/issues/1980) | [Material composition](../../../lib/outshine/materials/), [ground recipes](../../../data/world/ground-materials.json) | Terrain-relative material distribution, drainage, erosion and coherent surface variation |
| [Water #1966](https://github.com/Weichwolf/outshine/issues/1966) | [Water profiles](../../../lib/outshine/water/) | Shorelines, crossings, plausible connected levels and constraints shared with transport and terrain |

Primary methods include [procedural roads and interactive street modelling](../transport/README.md),
[procedural building modelling](../buildings/siggraph/2006-procedural-modeling-of-buildings.pdf),
[plant ecosystems](../vegetation/siggraph/1998-plant-ecosystems.pdf), and
[parameterised trees](../vegetation/siggraph/1995-creation-and-rendering-of-realistic-trees.pdf).

## Surface and vegetation layers

Use the same generation methods worldwide. Each stage adds information or
visible detail to the supports produced by the previous stages.

| Stage | Inputs and result |
|---|---|
| Base terrain and water | Derive continuous ground, banks, beds and natural drainage from elevation and mapped water. Publish a common height and water reference for infrastructure fitting. |
| Infrastructure and final terrain contacts | Fit roads, bridges, structures, foundations and walkable levels to the base inputs. Apply cut, fill, approaches and bank or foundation contacts back to the local terrain. Resolve walkable and wetted layers and publish their clearances before placing loose rock or vegetation. Add rock shelves, hollows and drainage detail where they preserve those resolved contacts. |
| Rock and sediment | Place discrete boulders against solved support, then derive smaller stones and sediment from lithology, weathering, slope and transport. Blend gravel, sand and soil across depositional edges. Publish exposed rock faces for later attachment. |
| Lichens and mosses | Use the same colonization rules on exposed bedrock, boulders, masonry, concrete and other suitable materials. Lichen crust changes colour, roughness and fine relief. Moss forms mats and cushions with geometry where it contributes visible silhouette or shadow. |
| Low vegetation | Root herbs, grasses and ferns in soil, stable sediment or sufficiently deep and moist crevices. Use the solved bed and wet geometry for aquatic roots, holdfasts and floating cover. |
| Shrubs and trees | Establish coarse stands and canopy shade before resolving understory and litter. Refine the individual plants and canopy after the shared habitat and support are available. |

The first terrain pass establishes the natural setting. The contact pass uses
the solved infrastructure to finish local terrain. A bridge retains a separate
deck and the ground or stream below it. An embankment changes its adjacent
ground and a culvert preserves the connected watercourse. Later layers attach
to the resulting supports and respect their protected geometry and usage.

The surface query in [#2228](https://github.com/Weichwolf/outshine/issues/2228)
returns three-dimensional position and normal, a stable support identity,
substrate properties and use constraints. Supply the local inputs for moisture
and drainage, light and exposure, porosity, crevices and rooting material where
supported. Return distinct eligible supports when a roof, pier, deck and ground
overlap in plan. Terrain and infrastructure provide solved supports and
clearances. The atlas provides environmental evidence. Materials compose thin
cover and placement handles growth that needs geometry. Wet surfaces add water
level, depth, light, flow and salinity where applicable. Preserve the visibility
and access rules for active paths, doors and drainage.

Evaluate exposed surfaces automatically for colonization. The infrastructure
handoff needs a susceptibility value for each material or surface region.
Derive a material default from finish and allow local adjustments for
weathering, open joints and accumulated soil. Combine it with the site's
habitat, moisture and attachment constraints. Keep traffic, maintenance and
protected clearances as independent constraints. This lets a shaded bridge
abutment carry growth while its maintained deck and drainage remain usable.
Structural condition remains a separate input. The proposed field is
`colonization_susceptibility` in the range 0–1. Coordinate its representation
and granularity with the infrastructure package through the shared PR workflow.
[Interface proposal in #2090](https://github.com/Weichwolf/outshine/issues/2090#issuecomment-7291438764)

Derive conservative default coverage, size and seasonal ranges from climate,
elevation and water regime. Refine them with regional ecoregions, geology and
floras, then with local surveys, mapped land use and terrain or structure
conditions. Record the provenance and scale of each refinement. Use growth
forms where the evidence supports only a habitat and named taxa when supported.
Blend environmental gradients at their physical scale. Preserve real
construction, erosion and water boundaries where the source supports them.

Anchor patches and individuals to stable world or surface coordinates. Reuse
the same coverage and physical scale when detail changes between material
response, relief and geometry. Check close views, motion and tile overlap in
both EEVEE and GLSL. Start with Silfra basalt, a damp retaining wall next to a
used route and a dry rock control. Pin dated references and leave the final
holdouts independent.

[Worldwide environment #2225](https://github.com/Weichwolf/outshine/issues/2225)
· [Shared coordination #2090](https://github.com/Weichwolf/outshine/issues/2090)
· [Surface generation references](../README.md#oberflächenabfrage-und-bewuchs)
