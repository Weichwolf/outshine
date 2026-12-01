# Python reference architecture

The Python reference renders one camera at any supported location. It defines
the geometry, materials and appearance that the realtime application can
reproduce. Develop through `outshine.render_png()` and keep the CLI on the
same path. This document specifies the target module and data boundaries for
`lib/`. The migration identifies the changes needed from the current tree.

## Dependencies and ownership

```mermaid
flowchart LR
    Request[Camera and scenario] --> World[World composition]
    World --> Sources[Source readers]
    Sources --> Snapshot[Normalized regional inputs]
    Snapshot --> Base[Base terrain and water]
    Snapshot --> Built[Architecture]
    Base --> Built
    Base --> Support[Finished support surfaces]
    Built --> Support
    Support --> Plants[Vegetation placement]
    Built --> Plants
    Support --> Materials[Material assignment]
    Plants --> Materials
    Built --> Scene[Prepared scene]
    Support --> Scene
    Plants --> Scene
    Materials --> Scene
    Scene --> View[Camera and light state]
    Snapshot --> View
    View --> Blender
    View --> GLSL
```

Arrows show data flow. The world composer calls the stages and owns sequencing.
Generators depend on shared contracts and geometry kernels and exchange results
through the boundaries below. Renderers read prepared products and a view.

| Owner under `lib/` | Consumes | Publishes |
|---|---|---|
| `outshine/sources/` | Geographic coverage, source snapshot and cache policy | Typed DEM, OSM and weather observations with source identity, resolution, provenance and missing coverage. Low-level tile and raster readers live here. Regional context preparation still lives in `world/sources.py`. |
| `outshine/geometry/` and `contracts.py` | Numeric arrays, shapes and declared coordinate frames | Shared mesh and shape operations, spatial queries and boundary types. |
| `outshine/terrain/` and `outshine/water/` | Elevation, land and water observations, then fitted site contacts | Base height, banks, beds and levels. After fitting, publish finished terrain and water surfaces with stable sample and boundary queries. |
| `outshine/architecture/` | OSM observations, base support queries and construction recipes | Coordinated routes, structures, ports, swept clearances and terrain edits. Transport fits networks. Buildings fit envelopes, foundations and access. Shared site composition owns their joins. |
| `outshine/vegetation/` | Finished support, climate and habitat evidence, building occupancy and use clearances | Taxon-qualified stands, instances, canopy and litter coverage and growth geometry. |
| `outshine/materials/` | Surface roles, ground and water attributes, construction finishes and vegetation coverage | Material IDs and physical parameters, procedural texture inputs and blend masks. Both renderers use the same material meaning. |
| `outshine/weather/` | Dated weather observations, geodetic location and scenario time | Weather and illumination inputs in physical units. Derive celestial positions from location and time. |
| `outshine/world/` | Camera coverage, normalized inputs and stage products | A prepared region and a view of it. Owns sequencing, spatial queries across products and result coverage. |
| `outshine/rendering/` | Prepared geometry or instances, materials, camera, weather and light state | Blender or GLSL PNG and render telemetry. Owns backend state and GPU resource lifetimes. |
| `experiments/` | A stated question, real inputs or analytic controls | Comparable measurements and images. Product modules and regression tests run independently of exploratory programs. |
| `tests/` | Checked-in cases, pinned source manifests and product entry points | Geometry, interface and image regressions. Tests own camera presets and Place names. |

Keep the import direction towards contracts and geometry. Source adapters own
HTTP, file formats, cache access and normalization. The composer is the caller
of domain stages. A domain reads published inputs and owns its output. A
renderer reads the prepared view and owns presentation. Move Place drivers
to tests and put reusable camera math next to the view contract.

Architecture sets road grades and deck clearance. Terrain fits the ground to
the published profiles. Vegetation reads the finished support and reserved
volumes. Materials select finishes. The world composer carries the results
between these stages.

## Interface contract

- **Spatial identity.** Every regional product names its frame, horizontal
  and vertical datum, coverage and required boundary data. Use finite local
  east, north and up metres for fitting. Keep XY geometry and height bands
  explicit. Transform at the boundary and retain source and part IDs across
  clipping. Match ports by identity, mode, level and position.
- **Evidence.** Keep observations immutable and distinguish observed,
  inferred, unresolved and absent values. Store source snapshot identity
  and feature revision where available. A stage reports incomplete coverage
  with a reason and the responsible source or generator.
- **Supports and contacts.** A support query samples a named surface and
  height band. A contact carries owner, counterpart or match key, footprint
  or port profile, interval and permitted operation. Reuse `LocalFrame`,
  `HeightInterval`, `Reservation`, `FootprintAdjustment` and `Mesh` where
  they express the contract. Add fields for real consumers.
- **Cross-stage ownership.** Plans publish intent, reservations and support
  profiles first. The owner fits and commits geometry after validating the
  attachment. Handle mutual adjustments inside the owner of the connected
  site with bounded local work. Each committed interface has one owner.
- **Geometry and view.** A geometry product carries indexed geometry or
  instances, material identifiers, bounds and surface roles. Share read-only
  buffers across views. Form a separate view product for camera-dependent
  coverage, lighting and representation. Physical contacts and simulation
  retain their underlying resolution.
- **Determinism and cost.** Equal normalized inputs, recipe revision,
  parameters and seed produce the same plan. Use stable ordering and seeded
  variation. Bound fitting, IO and spatial queries by region and work
  performed. Keep valid neighboring products usable when a fit fails.

The renderer receives the geometry and material definitions used by its view.
A material describes base color, roughness, metalness and normal detail plus
transmission or emission as needed. World products can refer to prepared
textures or materials by identity. Put shared formulas in one shader source
used by the applicable backends.

The stage sequence is explicit. These names describe the target boundaries.

```text
read_sources(coverage, snapshot)  → RegionalInputs, SourceCoverage
prepare_base(RegionalInputs)     → GroundSupport, WaterSupport
fit_architecture(inputs, base)   → BuiltPlan, Contacts, Reservations
fit_surfaces(base, Contacts)      → FinishedSupport
place_vegetation(habitat, support, Reservations) → StandPlan
assign_materials(support, BuiltPlan, StandPlan)  → MaterialBindings
prepare_region(stage products)   → PreparedRegion
select_view(region, camera, time) → SceneView
render(SceneView)                 → PNG, RenderMetrics
```

## Recipes at scale

Scale to tens or hundreds of thousands of **data records** with reusable
kernels. Each recipe has a stable ID, schema and revision, kernel key,
parameters, component references, selection constraints and source notes.
It composes kernels and other recipe records. Validate references, units,
parameter ranges and acyclic composition when preparing the catalog. Extend
Python when a new geometric operation earns a consumer.

Keep a compact search index over identifiers, type, use and context. Use
known source roles and capabilities to shortlist before loading selected
records. Apply explicit element evidence first, then a documented region
and phase variant, then the family default. Different components can use
different construction phases. Retain distinct species and construction
vocabularies. Share indexing mechanics when both need them.

Measure catalog startup, lookup and peak memory over 10,000 and 100,000
records. Lookup reads the relevant families and bounded candidates. Test
deterministic tie-breaking and verify that unrelated recipes remain unloaded.

Cache decoded recipes separately from prepared products. Key prepared
products by geographic scope, normalized input revisions, resolved recipe
versions, seed and requested product resolution. Include local support and
clearance inputs where they change geometry. Generate an asset on a miss.
Load a hit as the prepared product. Camera-driven detail is a separate,
disposable view product.

Construction generators request a known type and component from
`architecture/construction.py`. The runtime looks up the type and selected
finish by primary key in a read-only SQLite catalog. The bounded decoded
record cache holds records used by recent queries. Specificity ranks
geographic and dated constraints, then narrower geography. Authored order
breaks remaining ties. Rebuild the runtime catalog from editable recipes
with `python -m outshine.architecture.compile_recipes SOURCE OUTPUT`.
The scale experiment is `experiments/transport/recipe_catalog_scale.py`.

## Migration through the normal camera path

The current `ReferenceScene` prepares `LocalScene` sources and calls
`world.mesh.assemble()`. In `world/mesh.py`, `ground_surfaces()` fits both
infrastructure and terrain. Local assembly now publishes geometry,
architecture plans and fitted support separately. Complete the separation
in this order.

1. **Separate the outputs.** Move the geometry accumulator to a reusable
   geometry module. Keep planning state in an explicit assembly-local record.
   Name the published surfaces, ports and clearances before migrating consumers.
2. **Give architecture its fitted site.** Move `BuildingForm`, envelope drawing
   and passage finishing to building modules. Extract transport plans by
   corridor system. Put shared station, bridgehead and entrance fits in
   architecture's site composition. Replace readers of provisional mesh
   heights with the relevant support query.
3. **Separate ground fitting by input and result.** Terrain and water own
   base surfaces. Architecture produces attachments, cuts and grade profiles.
   Terrain and water apply them. Ground cover and vegetation run on settled
   supports. Name the owner of each join as it leaves `ground_surfaces()`.
4. **Consolidate scene preparation.** Move source access out of
   `ReferenceScene` and shrink it to a prepared-region and view adapter.
   Bring reusable contracts from `pipeline.py` into the production composer
   as its harness and callers migrate. Keep one composition sequence.
5. **Scale recipe data on demand.** Expand the versioned construction catalog
   with the next generator family. Add the index when measured lookup and
   loading costs call for it. Carry the existing IDs and schema.

At each step use the normal camera path and pinned OSM cases. Check shared
portals, grade, clearance, terrain and material contacts. Reopen a mixed
transport and building site and a natural site when a support contract
changes. Keep fixture data in `tests/fixtures/`, exploratory programs in
`experiments/` and evidence in the relevant issue.
[Architecture and contacts #2297](https://github.com/Weichwolf/outshine/issues/2297) ·
[OSM recipes #2210](https://github.com/Weichwolf/outshine/issues/2210)
