# Outshine Python library architecture

`outshine.render_png()` and the CLI share one path from a geodetic camera to
a PNG with render metadata. World preparation creates the geometry and
materials. Blender and GLSL consume the prepared view. Cycles provides the
image reference for GLSL. See the [library README](README.md) for usage.

## World inputs

The source adapters normalize elevation, OpenStreetMap and weather into
georeferenced observations with coverage and provenance. Scenario time, a
world seed and procedural recipes complete the generation inputs. Photos and
surveys inform the recipes and reference comparisons. Production generation
depends on the observations and reusable recipes.

OSM supplies evidence for buildings, routes and hydrography. The site planner
derives a functional layout and records selections, adjustments and
omissions. Natural substrate and vegetation use elevation, weather and the
finished surfaces. The same generated state supplies all levels of visual
detail.

## Dependencies and ownership

```mermaid
flowchart LR
    Request[Camera and scenario] --> World[World composition]
    Sources[Elevation, OSM and weather] --> World
    World --> Base[Base terrain and water]
    Base --> Built[Buildings and transport]
    Base --> Support[Finished support]
    Built --> Support
    Support --> Habitat[Substrate and habitat]
    Habitat --> Plants[Canopy and ground cover]
    Support --> View[Prepared view]
    Built --> View
    Plants --> View
    World --> Light[Weather and illumination]
    Light --> View
    View --> Blender
    View --> GLSL
```

Arrows show data flow. The world composer calls the domain stages. Domains
exchange published products using shared contracts and geometry kernels.

| Module | Responsibility |
| --- | --- |
| `sources/` | Owns source I/O, decoding, caching and receipts. Publishes observations with their frame, revision and coverage. |
| `contracts.py`, `geometry/` | Own boundary types, mesh operations and spatial queries. |
| `terrain/`, `water/` | Derive base support and hydrography. Refine banks, beds and relief against the published site contacts. |
| `architecture/` | Plans and fits routes, buildings and their shared site. Publishes ports, use clearances, support profiles and terrain edits. |
| `vegetation/` | Derives habitat, plans stands and publishes stable plant anchors, forms and coverage. |
| `materials/` | Resolves shared physical surface parameters, procedural texture inputs and material blends. |
| `weather/` | Derives atmospheric and illumination state from time, place and weather observations. |
| `world/` | Orchestrates source coverage, site fitting and assembly. Composes a view of the prepared region. |
| `rendering/` | Turns a prepared view into an image. Owns backend state, GPU resources, rendering and output. |

## Interface contract

- **Spatial identity.** Regional products declare the frame, datum and
  coverage. Fitting uses local east, north and up metres. Feature identities
  and boundary contacts survive clipping. Ports identify their mode, level and
  position.
- **Evidence.** Observations stay immutable. Derived values carry their
  provenance. Incomplete coverage stays distinguishable from absent features.
- **Supports and contacts.** A support query addresses a surface and height,
  including stacked surfaces. A contact identifies its owners, geometry and
  permitted adjustment. A reservation describes the space a use needs.
- **Generation and view.** Equal normalized inputs, recipes and seed produce
  the same plan. A view selects visible geometry, materials and representation
  from the prepared state. Camera changes preserve physical contacts and
  geographic anchors within shared coverage.
- **Bounded fitting.** Each stage owns its output and checks the attachment
  before committing a site edit. A failed local fit carries a reason and
  leaves independent products usable.

### Civil site planning

Transport resolves connected routes and their relative levels. Architecture
uses base ground and hydrography to fit route profiles, crossings, building
envelopes and foundations. It checks connections, grades, clearance, support
and water continuity as part of the fit. Buildings and transport share the
site plan where their occupied volumes or access overlap.

Keep directed route connections independent of their plan geometry. Fit the
reference axis, elevation profile and crossfall to explicit junction contacts.
Use the physical support surface assigned to each contact when routes overlap.
[HERE road topology](https://docs.here.com/intro-to-mapping-concepts/docs/topology) ·
[ASAM OpenDRIVE road model](https://www.asam.net/standards/detail/opendrive/)

Fit dependent road surfaces together using shared pavement seams and
clearance openings. Stage their cuts and any viaduct profile changes as
one site edit. Accept the complete edit against the assembled surfaces
before reserving the individual route sections.
Check a walking trace on the emitted pavement and use the carriageway
only at planned crossings. When a crossfall limit is supplied, project
each face gradient onto the travel axes across the swept width.
At a marked local crossing, fit a shared correction to the road and
adjoining walks. Taper it to the unchanged ground on a common surface,
check the vehicle profile and recheck the built crossing contacts before
updating the pavement and markings.
When a crossing shares a junction with other local roads, solve on a
common height grid. Check each overlap against the original surface and
hold reservations and unsupported ground edges fixed. Use one cut boundary
for the rebuilt road, walks and terrain.
For a replacement overpass, fit against retained ground pavement and check
the full retained width against the emitted soffit. Keep the source way and
its clearance requirement in the accepted plan.
A fitted rail deck owns observed bridge outline components carrying its
tracks at the same level. The rail surface and lower pavement keep their
own material and height.
Grade covered footways on the retained pavement and adjacent soil with
fixed outer contacts. Publish an edit after checking swept walking width,
soffit clearance, drainage and adjacent reservations.

The site plan returns geometry, contacts and reservations. Terrain applies
the resulting cuts and fills before natural relief and surface detail are
added. Geometry and later placement query the same fitted surfaces.
The building entrance plan binds a facade opening to its approach and floor.
The same record supplies pavement, limited cuts in building soil and the
recessed threshold for meshing.
Ground-floor points of interest can identify public use within an unambiguous
building footprint. A fitted entrance can share a daylit room with adjacent
windows when the room fits behind its threshold.
A public entrance room can mount a luminaire at the fitted ceiling.
Its lens and photometric source share the same accepted placement.
Fit cantilevered entrance covers to the paved landing, available wall and
reserved space above the approach before adding the cover to the geometry.

### Shared habitat and cover

Habitat reads the finished support, substrate and recurring climate. Canopy
planning supplies growing-season light, litter and gaps for the understory.
Vegetation keeps geographic anchors stable. Seasonal state changes visible
foliage, snow and wetness. View preparation represents the same stand with
instances, simplified geometry or filtered material cover. It preserves
joint foliage and substrate visibility when filtering the layers.
Local woody batches respect the clearance above emitted bridge pavement.
They keep their world anchors and retain geometry below or beside the traffic volume.
[Surface and vegetation methods](../doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

### Recipes and prepared products

Recipes compose reusable kernels with stable identities and versioned data.
Catalogs select applicable records by observed role and context, with
regional and period variants resolved before family defaults. The
construction catalog is compiled to an indexed SQLite database, and the
library decodes the records a query selects.

Prepared products depend on geographic scope, input and recipe revisions,
seed and product resolution. Caches belong to the stages that own those
products. View-dependent resources have their own lifetime.

## Reference execution path

`rendering.image.render_scene()` calls `world.scene.prepare_view()`.
`world.region_preparation.prepare_region()` acquires source coverage and
prepares the local frame. `world.ground_contacts.fit_ground_contacts()`
coordinates terrain, water and architectural contacts. `world.mesh.assemble()`
emits geometry with the fitted architecture and support records. The world
composer combines these products with materials, vegetation and weather in
`SceneView`.

The renderers consume the same material definitions and geographic light
state. They evaluate their own lighting and visibility passes and share the
sky and display contracts. The PNG records the resolved camera, source
receipts and render metadata.

Surface roles select reusable material families. Each family defines default
reflectance, roughness, relief and detail scales in metres. Mapped finish
colours override base reflectance. Compatible finishes reuse the same opaque
shading path and packed detail. Foliage, glazing and water retain their own
optical responses.

Persistent variation follows geography for continuous surfaces and stable
component identity where construction changes at a joint. The mineral families
share a bounded geographic field that adjusts tone, aggregate colour and
roughness alongside the local packed detail. Cycles and GLSL share gradients,
phases and family gains. The regional phase survives a change of tile origin
and wraps at the antimeridian. Component finish can carry construction type,
mapped attributes and use. Paired surfaces can share a finish at a continuous
contact. Keep changing exposure separate from the persistent finish. Pavement
rain uses family darkening and roughness with shelter from fitted overhead
geometry. Cut faces interpolate the contacts and normals of their source faces.
Variation reuses the same shading paths and packed detail textures.

`pipeline.prepare()` composes typed inputs and footprint adjustments in
memory. It exercises the shared contracts independently of source I/O and
image rendering.
