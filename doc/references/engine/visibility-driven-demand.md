# Hierarchical demand before downloads and geometry

Current work covers
[presentation #2049](https://github.com/Weichwolf/outshine/issues/2049),
[assets #1968](https://github.com/Weichwolf/outshine/issues/1968) and
[resident movement #3999](https://github.com/Weichwolf/outshine/issues/3999).
The review used MapLibre and CesiumJS source and Cesium Native documentation
as of 2026-10-26. Local runtime performance needs separate measurements.

## Reviewed methods

| Reference | Method | Application and limits |
|---|---|---|
| MapLibre GL JS | Hierarchical tile selection, frustum and height bounds, distance-dependent zoom and nearest-first results | Determine MVT demand before requests. Terrain and building occlusion before source IO requires separate verification. |
| MapLibre TileManager | Request desired tiles, retain loaded descendants or ancestors for coverage and cancel unnecessary work | Retain valid parent coverage until children are ready. |
| CesiumJS Quadtree | Test visibility before refinement, prioritize load queues by screen-space error and fall back to available levels | Share demand for coarse parents and selected children. Check interaction separately. |
| CesiumJS Globe | Reject tiles by frustum and ellipsoid horizon | Account for Earth curvature and test mountain occlusion separately. |
| GigaVoxels | Rays through resident hierarchy request missing nodes using compacted feedback and coarser fallback | Use iterative visibility and LOD feedback. Group requests at tile granularity. |

MapLibre commit `537c4b145e71925121404a208164e685d792cae1` includes
`isTileVisible`, stack refinement and `distanceSq` sorting in
[covering_tiles.ts](https://github.com/maplibre/maplibre-gl-js/blob/537c4b145e71925121404a208164e685d792cae1/src/geo/projection/covering_tiles.ts),
and `update`, `_updateRetainedTiles` and `_removeTile` in
[tile_manager.ts](https://github.com/maplibre/maplibre-gl-js/blob/537c4b145e71925121404a208164e685d792cae1/src/tile/tile_manager.ts).

CesiumJS commit `a3aea90b28d913faa3dd41454c5ab40f7e912459` includes
`visitTile`, `visitIfVisible` and `screenSpaceError` in
[QuadtreePrimitive.js](https://github.com/CesiumGS/cesium/blob/a3aea90b28d913faa3dd41454c5ab40f7e912459/packages/engine/Source/Scene/QuadtreePrimitive.js)
and `computeTileVisibility` in
[GlobeSurfaceTileProvider.js](https://github.com/CesiumGS/cesium/blob/a3aea90b28d913faa3dd41454c5ab40f7e912459/packages/engine/Source/Scene/GlobeSurfaceTileProvider.js).
SSE is geometric error × image height / (distance × projection factor).
The load path also identifies occluded tiles required for camera elevation
or reference position.

**GigaVoxels: Ray-Guided Streaming for Efficient and Detailed Voxel Rendering**,
Crassin / Neyret / Lefebvre / Eisemann, I3D 2009. It bounds refinement
requests per ray. New data can occlude and stop traversal on the next frame.
OSM source startup needs its own measurement.
[Author PDF](https://www-sop.inria.fr/reves/Basilic/2009/CNLE09/CNLE09.pdf) ·
[Local PDF](../geometry/i3d/2009-gigavoxels-ray-guided-streaming.pdf)

## Cesium Native Selection

BVH and SSE traversal select before content IO. `AncestorMeetsSSE` retains
already rendered children while the parent replacement is absent.
`Kicking` retains coverage during refinement. Selection can traverse with
partial child readiness. The reviewed GIFs show loss of detail on zoom-out
without the first rule and retained coverage with it.
[Documentation 0.65.0](https://cesium.com/learn/cesium-native/ref-doc/selection-algorithm-details.html) ·
[Pinned documentation](https://github.com/CesiumGS/cesium-native/blob/1bca8021711294cc83a5a032599ac72d9b3166c9/doc/topics/selection-algorithm-details.md) ·
[Review #1225](https://github.com/Weichwolf/outshine/issues/1225#issuecomment-6410933180)

Default selection may leave newly revealed areas blank. `forbidHoles` loads
extra content to maintain coverage. Reaching the target quality everywhere
is a separate condition. Track material and shadow errors and functional
demand separately from geometric SSE. Logical load jobs combine IO and
decode. Keep CPU scheduling independent. Use the selection method with
Outshine's own data formats.

## Aggregation under a memory budget

[Makeev, SLIM, SIGGRAPH 2026](https://advances.realtimerendering.com/s2026/content/SMAK_SIG26_SLIM-Scaling_User-Generated_3D_Worlds_on_Roblox_8_Aug_2026.pdf)
groups static objects and chooses representations by projected error and
resource cost. Test a station as a distant unit while keeping its walkable
passages available for local simulation. Split sparse groups that hide
useful culling boundaries. Measure replacement overlap and churn when a
traveller reverses direction. Frequent edits reduce reuse.

## Outshine design

1. Load stable native parents, bounds and quality from the spatial asset
   index. On a miss, fetch coarse sources first. Use those inputs for
   contacts, building heights and classification.
2. Traverse surrounding coverage from near to far on one worker. Track
   unknown elevations and coverage explicitly. Coarse MVT may omit buildings.
3. Request children that may contribute. Coalesce equivalent requests,
   bound parallel IO and retain parents. Add demand from movement, shadows,
   reflections and active interaction.
4. Compare CPU horizon and quadtree selection with low-resolution depth or
   cubemap selection. Use native building coverage and retain gaps between
   buildings within cluster bounds. Consume GPU feedback asynchronously.
5. Decode or generate selected products. Leave inaccessible fine sources
   unfetched and occluded prepared assets on SSD. MVT tile granularity
   sets the lower bound on source bytes.

Reuse demand and fallback methods with the existing provider and renderer.
Check matching silhouettes all around the camera, movement with continuous
coverage, and fewer source and asset bytes and less CPU geometry. Count
requests before IO. Measure avoided downloads separately from GPU culling.
