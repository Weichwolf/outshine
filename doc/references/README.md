# Outshine research references

Start with a decision in a scene. Keep a source when it supplies a method,
a measurable comparison or a failure worth avoiding. Record what can transfer
and where the evidence ends. Keep setup instructions with the current code
and measurements in the relevant issue.

## Starting points

- **Routes and entrances.** [Transport methods and design references](transport/README.md)
  cover junctions, grades and clearances. Check the emitted route against the
  [infrastructure cases](../../lib/tests/fixtures/infrastructure/README.md).
- **Buildings.** Compare [room layouts](buildings/siggraph/2010-computer-generated-residential-building-layouts.pdf)
  and [roof geometry](buildings/geometry/2016-weighted-skeleton-roofs-and-terrains.pdf)
  with the [construction types](procedural/outshine-generation.md#construction-classification).
- **Scaling.** Compare [visible detail and residency](engine/visibility-driven-demand.md#aggregation-under-a-memory-budget)
  and [local light selection](lighting/established-lighting.md) across moving views.
- **Field comparisons.** Find observations by [terrain](field-observations.md#terrain-and-substrates),
  [vegetation](field-observations.md#vegetation), [water](field-observations.md#water-and-shores)
  and [weather](field-observations.md#weather-and-season).
- **Research.** The [annotated papers](papers.md) explain applications and
  limitations, including [surface sampling and growth](papers.md#surface-sampling-and-growth).
  See [project goals](../../AGENTS.md) and the [roadmap](https://github.com/Weichwolf/outshine/issues/1972) for priorities.

The only external sources for world generation are elevation data,
OpenStreetMap and weather. OSM supplies buildings, infrastructure and
hydrography including coastlines. Generate natural cover procedurally from
terrain, weather and resolved contacts. Use the research below during development to
calibrate procedural recipes, distributions and materials and to evaluate
renders. Extract transferable statistics and parameters. Keep reference
imagery, survey coordinates and geographic overlays in the development and
validation workflow. Entries describing their direct use in an existing
replay or experiment document legacy behavior.
[World input and placement rules](procedural/outshine-generation.md#world-inputs-and-development-references)

| Area | Methods and primary sources |
|---|---|
| Goal and roadmap #1974 / #1972 | [Outshine generation methods and Python reference](procedural/outshine-generation.md) |
| Demand and assets #1958 / #1968 / #1977 | [Cesium and MapLibre selection](engine/visibility-driven-demand.md), [DDC, Zen, R*Tree and WAL](engine/asset-database.md) |
| Group impostors and panorama #1975 / #1976 | [Hierarchical Image Caching, LDI and Impostor Baker](geometry/image-based-distance.md) |
| Terrain #1957, Python relief #2699 | [Geometry Clipmaps 2004](terrain/siggraph/2004-geometry-clipmaps.pdf), [terrain contacts and height reconstruction](procedural/outshine-generation.md#ground-and-material-detail) |
| Materials and lighting #2209 / #2372 | [Frostbite PBR](lighting/siggraph/2014-frostbite-pbr-course-notes.pdf), [Surface Gradients](materials/jcgt/2020-surface-gradient-bump-mapping.pdf), [Clustered Shading](lighting/hpg/2012-clustered-shading.pdf), [sun and contact shadows](lighting/established-lighting.md) |
| Architecture and vegetation #2210 / #1964 / #1963 / #1961 | [Generator methods and research gaps](procedural/outshine-generation.md), [transport references](transport/README.md) |
| Terrain, substrate and growth #2225 / #2227 / #2228 / #2229 | [Outshine layers and interfaces](procedural/outshine-generation.md#surface-and-vegetation-layers), [surface sampling and growth](papers.md#surface-sampling-and-growth) |
| Water and weather #1966 / #1967 / #2358 | [Waves and water optics](water/game-water-rendering.md), [atmosphere](atmosphere/egsr/2020-production-ready-atmosphere.pdf), [clouds](clouds/siggraph/2015-horizon-volumetric-cloudscapes.pdf) |
| Measurement #1956 / #1960 | [GPU timestamps and Python/GLSL comparisons](engine/profiling.md) |
| Sandbox and NPCs #1969 / #1978 | [Navigation, steering and physics](animation/autonomous-actors.md), [spatial audio](audio/bounded-spatial-audio.md) |
| Coordination #1971 | [Shared project and reference rules](../../AGENTS.md) |

World selection first reads small metadata for surrounding coverage. View,
movement and gameplay requirements determine which independently readable
products are needed. Parents remain until children cover the same region.
Track render, functional and simulation demand separately, including occluded
content that influences visible shadows or play.
[#10](https://github.com/Weichwolf/outshine/issues/10) · [#12](https://github.com/Weichwolf/outshine/issues/12) · [#915](https://github.com/Weichwolf/outshine/issues/915) · [#2](https://github.com/Weichwolf/outshine/issues/2)

Measure IO latency and batching, decoding, copies, shared bandwidth, physical
residency and GPU update work. Count shared pages once. Measure copy behavior
and peak memory directly. Account for compressed and unpacked data,
transitions, render targets and scratch storage. Budget demand before load
and decode. Prepared LODs then bound detail work while preserving coverage,
average light response and contacts. Record the execution configuration with
benchmark results.

## Core engine references

| Stage | Established method | Application and limits |
|---|---|---|
| Prepared spatial assets | [Unreal DDC, World Partition and HLOD](engine/unreal/prepared-assets.md) | Regenerable products, cells and prepared proxies. Persist accepted recipes and world decisions separately. |
| Demand before content IO | [Cesium Native Selection](engine/visibility-driven-demand.md#cesium-native-selection) | Hierarchy, screen-space error and parent coverage. Track material, interaction and simulation criteria separately. |
| Distant presentation | [Hierarchical Image Caching, LDI and Impostor Baker](geometry/image-based-distance.md) | Group images, valid view ranges, reuse and depth reprojection. Choose resolution, layers and refresh from visual impact and total cost. |
| Selection of resident draws | [GPU-Driven Rendering Pipelines 2015](geometry/siggraph/2015-gpu-driven-rendering-pipelines.pdf) | Instance and cluster selection, compaction and indirect submission on Metal and Vulkan. Measure earlier IO, decode and upload separately. |
| Moving heightfield and regional terrain joins | [Geometry Clipmaps 2004](terrain/siggraph/2004-geometry-clipmaps.pdf) | Nested grids inform shared sampling at regional tile edges. Toroidal reuse, bounded edge updates and coarse fallback apply to the native moving heightfield. |
| Terrain tessellation and LOD | [ROAM 1997](https://doi.org/10.1109/VISUAL.1997.663860) ([PDF](terrain/visualization/1997-roaming-terrain.pdf)), [Terragen subdivision](https://docs.planetside.co.uk/wiki/Render_Subdiv_Settings), [Shewchuk 1996](https://www.cs.cmu.edu/~quake/tripaper/triangle0.html) ([PDF](terrain/1996-shewchuk-triangle.pdf)) | ROAM motivates compact triangles and testing error at finer scales before keeping a coarse mesh. Outshine's regional probes cover candidate edges. Terragen motivates adapting subdivision to displaced surfaces and matching shared edges. Shewchuk describes planar quality refinement and the limits imposed by acute input corners. Outshine also checks angles after displacement in 3D. |
| Drainage and slope relief | [Cordonnier et al. 2016](https://inria.hal.science/hal-01262376) ([PDF](terrain/2016-cordonnier-fluvial-erosion.pdf)), [Zhangye geological description](https://whc.unesco.org/en/tentativelists/6841/) | The stream graph motivates deriving nested runoff features from contributing area and slope. Outshine uses the fitted elevation as the starting surface and applies bounded incision. The Zhangye description supports contrasting rounded interfluves and incised gullies in soft sedimentary strata. |
| Slope substrate | [Roering et al. 1999](terrain/1999-roering-hillslope-transport.md) | Nonlinear sediment transport motivates gradual changes in substrate mix with slope and landform. Use a neutral mineral default and share the inferred rock and fragments with rooting and distant materials. The study concerns soil-mantled hillslopes. Local rock identity and mineral fractions remain inferred. |
| Exposed rock and fractures #2229 | [Eppes et al. 2024](https://doi.org/10.5194/esurf-12-35-2024) ([PDF, CC BY 4.0](terrain/2024-eppes-fracture-field-methods.pdf)) | Compare joint spacing, persistence, connectivity and weathering within coherent outcrop faces. Use the measurement categories to assess the neutral rock recipe. The field methods supply no universal dimensions or locations for procedural fractures. |
| Bedrock landform #2699 | [DiBiase, Rossi and Neely 2018](terrain/2018-dibiase-bedrock-relief.md) | Check relief on exposed faces at multiple scales and keep soil-mantled slopes as a control. The two study landscapes do not establish the fracture positions or relief amplitudes used by a worldwide procedural default. |
| Loose hillside debris #2357 | [Draebing et al. 2026](terrain/2026-draebing-alpine-talus.md) · [Giupponi et al. 2023](terrain/2023-giupponi-alpine-limestone-scree.pdf) | Use a broad size distribution and patchy exposure. The studies relate rockwall fractures to clast sizes and contrast active scree with stabilized, vegetated patches. Global defaults infer the exposed fraction from terrain. Local fracture spacing and transport history remain uncertain. |
| Physical appearance | [Frostbite PBR, Revision 3](lighting/siggraph/2014-frostbite-pbr-course-notes.pdf) | Material, lighting and camera units with reference comparisons. Remeasure pass and buffer costs. |
| Submerged sediment relief #2229 | [Sigg and Hadwiger, Fast Third-Order Texture Filtering](https://developer.nvidia.com/gpugems/gpugems2/part-iii-high-quality-rendering/chapter-20-fast-third-order-texture-filtering) | Reconstruct magnified texture heights with a cubic B-spline for continuous slopes. Blend back to mipmapped heights as the projected grain loses resolution. The filter addresses sampling artifacts. Grain scale and pigment still depend on field evidence. |

The sources establish methods. Reference acceptance uses current Python/GLSL
scenes and visual comparisons. Simulation, audio, scripting and persistence follow
their roadmap packages. [Source and figure review #1225](https://github.com/Weichwolf/outshine/issues/1225#issuecomment-6410933180)

## Methods for specific checks

| Decision | Primary source | What to verify |
|---|---|---|
| Narrowing collision candidates | [Gottschalk et al., OBBTree](https://gamma.cs.unc.edu/SSV/obb.pdf) ([PDF](buildings/siggraph/1996-obbtree-hierarchical-interference-detection.pdf)) | Cull separated mesh groups. Test surviving triangles against the full swept passage. |
| Texture filtering | [Heckbert, Survey of Texture Mapping](materials/ieee/1986-survey-texture-mapping.pdf) | Compare a surface at oblique angles and across mip levels. Measure seams in the actual atlas. |
| Leaf transmission | [Féret et al., PROSPECT](https://doi.org/10.21105/joss.06027) ([PDF](vegetation/joss/2024-prospect-leaf-optics.pdf)) | Compare reflectance and transmission together. A leaf spectrum alone cannot predict canopy shading. |
| Spatial variation | [Rahimi and Recht, Random Features](vegetation/nips/2007-random-fourier-features.pdf) | Compare approximate spatial correlations across tile boundaries. Validate the correlation length separately. |
| Sampling with bounds | [Maddison et al., A* Sampling](vegetation/nips/2014-a-star-sampling.pdf) | Consider for continuous placement densities with valid upper bounds. Check cost and repeatability before adoption. |
| Colour differences | [Ottosson, Oklab](https://bottosson.github.io/posts/oklab/) | Compare displayed colours perceptually. Compute lighting in linear RGB. |

## Further primary sources and technical notes

- **Reproducibility.** The [plant random stream comparison](procedural/pcg-compatibility.md)
  records which NumPy outputs a future port can check exactly.
- **Rendering cost.** [SoftGL measurements](geometry/softgl-local-review.md)
  show cases where culling more vertices failed to save time. Repeat on
  the target renderer before adopting an optimization.

- **High · Distant imagery.** Method comparison using Epic Impostor Baker
  documentation and NVIDIA *True Impostors*. See the [paper catalogue](papers.md).
  [Method comparison](geometry/image-based-distance.md)
- **High · Asset database.** Epic and SQLite documentation for DDC, Zen,
  spatial indexing, WAL and physical page reclamation.
  [Asset database](engine/asset-database.md)
- **High · Light and shadows.** PBR, clustered shading, PSSM and shadow cache
  invalidation. [Lighting methods](lighting/established-lighting.md)
- **High · Measurement.** Official API references for Vulkan and Metal
  timestamps and Python/GLSL comparisons. [Profiling](engine/profiling.md)
- **High · Generation.** Transport, building, vegetation and water methods
  linked to current code and open generation gaps.
  [Outshine generation](procedural/outshine-generation.md)
- **Medium · Water presentation.** Analytic and Gerstner waves as a baseline.
  World generation supplies level and geometry. Connected sea-level cells
  in the terrain tiles support an open-ocean continuation from mapped water.
  Preisendorfer describes the underwater viewing window and total internal
  reflection, which guide the submerged surface pass.
  [Water rendering methods](water/game-water-rendering.md) ·
  [Hydrologic Optics, excerpt](water/1976-preisendorfer-water-surface-excerpt.pdf) ·
  [Mapterhorn elevation format](https://mapterhorn.com/data-access/)
- **Future · NPCs.** Reynolds, GDC 1999. Goal selection, steering and
  locomotion complement navigation and physics.
  [Steering Behaviors for Autonomous Characters](animation/gdc/1999-steering-autonomous-characters.pdf) ·
  [Navigation and physics](animation/autonomous-actors.md) · [Author](https://www.red3d.com/cwr/steer/gdc99/)

### Assets and view demand

Separate SSD validity from system and GPU residency and bounded runtime
detail. Epic sources are documentation and the clipmaps paper is available
locally under Terrain/SIGGRAPH. Review the actual MapLibre and CesiumJS
paths and the Cesium Native fallback and loading rules.
[#10](https://github.com/Weichwolf/outshine/issues/10) ·
[#12](https://github.com/Weichwolf/outshine/issues/12) ·
[Prepared assets and residency](engine/unreal/prepared-assets.md) ·
[Hierarchical demand](engine/visibility-driven-demand.md)

### Building inputs

The sampled OSM inventory distinguishes coverage gaps from recipe and
integration gaps. [#8](https://github.com/Weichwolf/outshine/issues/8) ·
[#17](https://github.com/Weichwolf/outshine/issues/17) · [OSM inventory](data/osm/inventory.md)

### Audio

Reuse native queries, a coarse shared environment and bounded individual voices
and reverb buses. Measure the effect of cubemaps and GPU processing at different
source counts. [#2](https://github.com/Weichwolf/outshine/issues/2) ·
[Reviewed Steam Audio and Resonance Audio paths](audio/bounded-spatial-audio.md)

### Sources by subsystem

| Area | Source | Application |
|---|---|---|
| Materials, transforms and animation [#9](https://github.com/Weichwolf/outshine/issues/9) / [#6](https://github.com/Weichwolf/outshine/issues/6) / [#2](https://github.com/Weichwolf/outshine/issues/2) | [Khronos glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html) | Material and transform conventions as references. |
| Navigation [#2](https://github.com/Weichwolf/outshine/issues/2) | [Recast/Detour](https://recastnav.com/md_Docs_2__1__Introduction.html) | Walkable surfaces and local path corridors. Use road graphs for traffic and dedicated flight and water models. |
| Astronomy [#7](https://github.com/Weichwolf/outshine/issues/7) | [IAU SOFA](https://www.iausofa.org/cookbooks) | Check time and coordinate conventions and observer corrections. Derive astronomy from UTC and location. |
