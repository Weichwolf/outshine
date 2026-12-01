# OSM coverage and recipe plan

The [recipe plan #2210](https://github.com/Weichwolf/outshine/issues/2210)
defines order, dependencies and acceptance. [#2211](https://github.com/Weichwolf/outshine/issues/2211)
maps delivered layers, classes and attributes to recipes and metadata.
The [pinned infrastructure corpus](../../../../lib/tests/fixtures/infrastructure/README.md)
covers 16 layers across 474 vector tiles.

## October sample

Date 2026-10-09. Provider OpenFreeMap. The runtime and this inventory
use `20260927_080001_pt`. The current
[TileJSON](https://tiles.openfreemap.org/planet) listed `20261004_113936_pt`
at the time. Changing the published snapshot leaves runtime and cache pins intact.

## Findings and limits

The sample contains 32 targeted locations with one tile each at z10 and z12
and a 3×3 area at z14. 32 × (1 + 1 + 9) = 352 tiles, all served successfully.
69,298,575 payload bytes / 1,048,576 = 66.09 MiB. Four concurrent transfers.
Sites cover cities, old towns, ports, power plants, wind and solar farms,
airports and the Alps across Europe, Asia, Africa, North and South America,
and Oceania. The findings describe this sample.

[Measurements with coordinates, URLs and hashes](openfreemap-inventory-20261009.json) ·
[Observed classes and keys](openfreemap-classes-20261009.md) ·
[Delivered TileJSON](openfreemap-tilejson-20261009.json)

Feature counts include zoom and tile-buffer duplicates. Location names
identify areas sampled. Identifying individual objects needs further evidence.

**The building layer delivers four keys: `render_height`, `render_min_height`,
`colour` and `hide_3d`.** The sample matches the published schema.
Use, roof form, material, construction year, storeys and chimney and cooling
tower classifications are absent from those payloads. The
[OpenMapTiles building layer](https://github.com/openmaptiles/openmaptiles/blob/master/layers/building/building.yaml)
ingests more OSM data internally and exports these four properties.

POIs include 137 classes and 476 subclasses, mostly facilities and uses.
Chimneys, cooling towers, wind turbines and solar farms were absent as
explicit POI classes in the sample. Their source keys are also absent from
the published TileJSON. Treat generic industrial areas as context and
qualify coverage against the actual provider TileJSON and payload.

**Indoor corridors at Chicago Union Station.** One OpenFreeMap ID groups
70 canonical fragments with no floor labels. The original OSM records
provide spatial candidates for 50 fragments across 50 ways, including
multiple levels, stair contacts and open questions. The Outshine graph
treats `corridor` as an indoor route and excludes fragments without levels
from routing and ground projection. The
[pinned station sample](../../../../lib/tests/fixtures/infrastructure/chicago-union-levels.json)
includes original node connections and way revisions.

## Recipe selection

Share primitives and parameterized recipes. Boundaries, place names and
multilingual labels remain metadata. Handle use and construction form
independently. A restaurant POI might occupy one floor. Qualify POI
association by space and function. Missing specialist classes require
source evidence or inferences based on shape, height, location and
context. Use render comparisons to refine the general rules. Record
provenance, uncertainty and gaps in [#2211](https://github.com/Weichwolf/outshine/issues/2211).

## Visual acceptance

Choose small crops with delivered features. Inspect round and concave
shapes, building parts, height intervals and transitions. Record
provenance, visible coverage and plausible additions. Use larger scenes
to assess composition, movement and resource use. The inventory is
input evidence for later specialist structure renders.

The schema snapshots in this directory are research references fetched
from `https://raw.githubusercontent.com/openmaptiles/openmaptiles/master/layers/<layer>/<layer>.yaml`
on 2026-10-09.
