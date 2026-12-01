# Prepared assets, spatial packages and residency

Reviewed on 2026-10-26. Sources are Epic documentation and a SIGGRAPH
paper. Implementation is tracked in [#1968](https://github.com/Weichwolf/outshine/issues/1968).
The 2026-11-19 addition covers [SQLite, R*Tree, WAL and asset database patterns](../asset-database.md).
Runtime cache misses use established storage and loading methods and invoke
Outshine's procedural generation.

## References and limits

| Source | Established method | Application and limits |
|---|---|---|
| [Unreal Derived Data Cache](https://dev.epicgames.com/documentation/en-us/unreal-engine/using-derived-data-cache-in-unreal-engine) | Hierarchical lookup. A miss creates derived data and saves it asynchronously. | Unreal uses DDC during asset builds. Cooked games can run without it. Outshine applies the pattern to runtime misses. |
| [World Partition](https://dev.epicgames.com/documentation/en-us/unreal-engine/world-partition-in-unreal-engine) | Spatial cells selected by streaming sources and their ranges. | Measure Outshine's database, spatial queries and load time independently. |
| [World Partition HLOD](https://dev.epicgames.com/documentation/en-us/unreal-engine/world-partition---hierarchical-level-of-detail-in-unreal-engine) | Prepared simplified group meshes and materials present distant cells. | Proxies need to preserve dynamic lighting and image stability. Choose representation by content. |
| [Zen Loader](https://dev.epicgames.com/documentation/unreal-engine/zen-loader-in-unreal-engine) | Runtime IO addresses chunks. Prepared package and object dependencies reduce setup work. | Staging builds the graph and container. Dynamic assets use their own contract and frequently reused bulk data stays independently readable. |
| [Texture Streaming Overview](https://dev.epicgames.com/documentation/en-us/unreal-engine/texture-streaming-overview-for-unreal-engine) | Visibility demand, memory budget, retention priority and recent use select resident mips. | Texture residency informs the policy. Measure any time-based retention of geometry LODs separately. |
| [Geometry Clipmaps, Losasso and Hoppe, SIGGRAPH 2004](https://hhoppe.com/geomclipmap.pdf) · [Local PDF](../../terrain/siggraph/2004-geometry-clipmaps.pdf) | Compressed terrain base, nested camera-centered grids, incremental updates and synthesized fine detail. | Applies to heightfields. Buildings, vegetation and general object LOD need suitable representations. |

## Outshine design

Resolve demand through a spatial asset index. Load prepared products on a
hit. On a miss generate, enrich and publish atomically in a background job.
Coalesce equivalent misses. Spatial packages group multiple products.

Prepared products hold enriched plans, seeds, dependencies and native base
and distant assets. Generate near detail within budget. Lighting, weather,
wind and dynamic poses stay live. On a hit, read the prepared product
directly.

Persist accepted recipes and world decisions independently so their derived
products can be regenerated after eviction. See product goal #1974 and
sandbox #1969. DDC and Zen Storage address derived data storage, while Zen
Loader addresses runtime loading. Outshine uses its own format and service.

| Layer | Validity and release |
|---|---|
| Source cache | Retain fetched inputs until explicit eviction or clearing. |
| SSD asset cache | Input, generator and format versions govern validity. Evict unused reproducible products under the size budget. |
| RAM and GPU | Demand, replacement cost, recent use and budget govern residency. Retain needed products. Release GPU resources after their last use. |
| Runtime near detail | Generate from prepared products and reuse while demand holds. Release unused detail before coarse coverage. |

Use a measured retention delay only to avoid thrashing. Keep valid coarse
parents while finer products are missing. Reuse the existing world across
frustum changes.

Measure combined loading, memory and image quality on changing native
scenes and geographic counterexamples. HLOD merging can close openings or
alter location-dependent materials. Image proxies, functional geometry and
conservative occlusion each have their own contract.
[Source and image review #1225](https://github.com/Weichwolf/outshine/issues/1225#issuecomment-6410933180)
