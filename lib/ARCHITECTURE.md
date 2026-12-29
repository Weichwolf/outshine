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

Use one design vocabulary worldwide. Only climate zone and elevation may
select geographic variations in design. Generators and runtime code must
never select a recipe by place name, jurisdiction, coordinate range or
individual source identifier. Keep named sites and fixed review cameras in
test fixtures. Solve physical constraints from the generated geometry.

## Dependencies and ownership

Target data flow. The current entry points are listed in the
[execution path](#reference-execution-path). Migrate ownership as a
complete scene exercises each boundary.

```mermaid
flowchart TD
    Sources[Elevation, OSM, weather] --> Region[Regional observations]
    Region --> Base[Terrain and connected water]
    Region --> Plan[Site plan]
    Base --> Plan
    Plan --> Built[Buildings, routes and hydraulic structures]
    Base --> Support[Finished surfaces and clearances]
    Built --> Support
    Support --> Habitat[Geology, soil and habitat]
    Habitat --> Plants[Vegetation]
    Region --> Climate[Weather and illumination]
    Climate --> Habitat
    Support --> Finish[Materials and exposure]
    Built --> Finish
    Plants --> Finish
    Climate --> Finish
    Finish --> View[Prepared view]
    Built --> View
    Support --> View
    Plants --> View
    Climate --> View
    Camera --> View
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

### Projecting clipped surfaces

`geometry.triangle_projection` interpolates on the supplied faces. Supply
one planar cell per source triangle in the same order. Cells may contain
holes, disconnected islands and non-area contacts. Only polygonal parts
produce faces. Every output corner inherits height and additional affine
fields from its own source triangle, even where different floors coincide
in plan. Snap to a parent corner only when its match is unique.

The caller supplies a frame with a nondegenerate XY projection, chooses
the clipping domain and owns any minimum area policy. Station wall signs
use distance and elevation as the two planar coordinates and restore the
wall normal on export. Pavement markings and wet surfaces use horizontal
coordinates. Preserve the returned counterclockwise winding or reverse it
for a back face.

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

See [feasibility and minimum simplification](../doc/references/transport/site-feasibility.md)
for the proof obligations and the scope of the stair allocation result.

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

Plan the connected use before meshing. Preserve required water continuity,
through routes and destination access. Adjust optional alignments, plots
and connections together. Resolve traffic levels from local conflicts.
Stage coupled edits to profiles, cut, fill and reservations together.
Validate the emitted surfaces for the complete use, including swept width,
longitudinal and transverse grades, drainage and overhead clearance.
Recheck affected neighbours before publishing. Report any unmet obligation.

Before the bank is fitted, `architecture/transport/promenade_grades.py`
checks isolated crests on paved footways along permanent still water.
Both approaches must exceed the walking grade in opposite directions and
have lower ties within one continuous dry reach. Keep the original
profile at fixed contacts, cliffs, narrow inlets and vector tile edges.
`RoadTerrain` shares the fitted profile with regional terrain. Extend
the profile across every terrain triangle supporting the paved width,
then blend into the dry verge. Include departing footways in the fit
and return them to their existing height before a protected contact.
Query the expanded road envelopes for each run and each departure.
Buffer each candidate road as a whole so that its junctions retain their shape.
An inherited grade can remain steep where the available run is short.
Check grades on the finished pavement.

For paved banks in local and detailed regional terrain, `water/shore_grade.py` compares the dry run to the
fitted rise at permanent lakes, ponds, reservoirs and bridge approaches.
Select eligible shore sections before combining nearby paving. Views
can share that footprint while the route geometry and selected sections
agree. Recheck the rise against the current terrain and water level.
At uncontrolled permanent still water, preserve a steep bank if both
halves of the dry run climb at least 1:1 over a total run of 2.5 m or more.
This samples the terrain profile and cannot identify the underlying rock.
Where a natural grade cannot fit, the wall tapers along its own shoreline.
Only retained edges receive a facing from `architecture/transport/bank_walls.py`.
Low pond walls use timber, moderate still-water walls use sandstone and
channel walls use steel. Reservoirs, control structures and high lake
walls use concrete. The continuous backing owns the water contact.
Masonry and concrete sit on a jointed splash course. Its vertical
columns sample film, mineral deposits and moss against the same water
level as the backing. Cut each course under the coping where the crest
falls, preserving level joints across terrain subdivisions. The coping
sheds water toward its bevel. Its block joints belong to the mesh.
Use the separate lichen and moss fields on the facing so that freshwater
splash, shelter, aspect and climate can vary growth along one course.
`water/shore_mesh.py` supplies the actual crest and water elevations to
`architecture/transport/walk_wall_guards.py`. It checks the exposed drop
beside a walk, leaves bridge entries open and mounts guards on the water
side. The walk shoulder starts at 2.5 m and widens where the exposed
drop would consume more dry ground at the natural bank grade. Limit it to
the shore reach and exclude connections across water.

The local shore plan owns retained contacts across the 3 m transition at
the window boundary. The regional fit continues from those contacts.
Before partitioning the terrain, `TerrainSeam` eases any base elevation
difference over the next 14 m near retained banks. The wall crest, verge
and walking surface therefore share one height correction. Adjacent
tiles inside the transition use the same local profile.

For a stopped rail car, ask `LocalGeometry.boarding_bridge(stop, door_index)`
for the temporary walking surface and platform endpoint. Use a stop from
the same scene. A missing fit leaves the connection unresolved. Keep
the running envelope clear between stops.
[Boarding bridge checks](../doc/references/transport/site-feasibility.md#temporary-boarding-bridge)

A building entrance and its approach share a threshold, landing and support.
Fit neighbouring entrances together because they compete for space and may
share one paved court. Reuse this plan across cameras while the buildings,
observed uses, barriers and fitted support surfaces agree. Select facade
detail and draw connections for the current view.
For ground stairs, distinguish a continuous handrail from infill protecting
an open edge. Check the adjoining surface independently on both sides of
each tread. A long climb can follow a bank and a short flight can border
a drop. Preserve edge protection wherever support is unknown.
For a tight turn, preserve explicit widths. If the inferred path is too
wide, try a 1.20 m stair with a 0.50 m setback beyond each inside corner
on both legs. Keep the turn level and check both sides for usable rest
depth. Remove the original sloping strip only after accepting a narrower
flight. These dimensions are shared design choices.
Where an adjoining walk has no fitted landing, join the full stair edge.
Prefer a shared endpoint. Require pavement under the entire apron before
using a crossing without a shared node. Keep a side turn level and blend
along the exit. On steep terrain, fit the end tread to the ground at that
exit. Check continuing grades separately from contact at the edge.
Where a steep public pedestrian approach reaches gentler ground, fit
additional flights with level landings. Keep side paths open onto the
landing. Preserve routes designated for wheelchair or bicycle access
and avoid unrelated crossings. Verify the entire stair and its exits.
Use the same fitted ground stairs for building frontages and paving.
Reserve headroom at each tread so a higher floor can span the downhill
end. Limit cuts to shallow conflicts along public, uncovered stairs.
Leave interior crossings and deck access to their own planners.
The room, glazing, shelter and lights consume the same fitted openings.
A bridge and the route below it have distinct support and clearance records.
Terrain applies accepted edits before rock, soil, ground cover and plants.

### Regional queries

Index products by spatial extent and stable identity. Scope queries to the
affected neighbourhood, including dependencies beyond the view edge.
Use bounding boxes to find candidates and exact predicates for the final
decision. A point exclusion can query individual reservations. A distance
to the outer boundary of their union requires the actual combined boundary.
Keep height and support identity for overlapping uses.

The camera requests coverage and detail. A new crop must preserve the plan
in shared, fully supported regions. Reuse requires matching input revisions,
recipe versions, seed and resolution. Measure preparation time and peak
memory together with output equivalence on complete views.

### Shared habitat and cover

Habitat reads the finished support, substrate and recurring climate. Canopy
planning supplies growing-season light, litter and gaps for the understory.
Vegetation keeps geographic anchors stable. Seasonal state changes visible
foliage, snow and wetness. View preparation represents the same stand with
instances, simplified geometry or filtered material cover. It preserves
joint foliage and substrate visibility when filtering the layers.

For growing-season light, each stand supplies finite float64 positions
in local XY or Earth-centred XYZ metres. Receivers use the same frame.
Each crown has a height of at least 0.5 m and nonnegative overhead optical
depth. The kernel sums contributions within three crown heights and returns
one float64 optical depth per receiver in input order. Apply exponential
attenuation once after accumulating all stands. The GLSL path retains
the spatial index and crown data across batches in one view. It packs
XYZ and height in four doubles, padding local Z with zero. Cache identity
includes the ordered inputs and kernel revision because reduction order
affects rounding. [Replay tests](tests/reference/test_canopy_compute.py)
cover both frames, grid boundaries and the CPU fallback.

For diffuse crown lighting, each tile supplies float32 heights in metres,
including the outer rows and columns needed by all eight sky rays. The
compute shader retains the ray offsets and interpolation weights for a
view. It returns one visibility value per interior receiver, in row order.
The CPU handles small tiles and contexts without compute support. Separate
cache revisions allow for driver rounding. Direct sunlight still uses
the current beam and the same height field.

Open-ground rosettes reserve the outline of the detailed plant at every
distance. Both leaf resolutions share the same petiole roots and tips.
Flowering stems add to the basal leaves. The filtered layer uses the
projected silhouettes of the same short and tall forms.
Sedges and reeds use the nearest solved freshwater level, the climate prior
and exposed soil clear of routes and revetments. Only still water supports
the tall reed patches. `vegetation/bank_vegetation.py` selects each form
at its geographic root. `vegetation/bank_graminoids.py` supplies meshes in
root-local metres and a clearance radius covering both detail levels. A
change in detail keeps the reed roots, blade attachments and tips fixed.
Local woody batches respect the clearance above emitted bridge pavement.
They keep their world anchors and retain geometry below or beside the traffic volume.
[Surface and vegetation methods](../doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

### Recipes and prepared products

Recipes compose reusable kernels with stable identities and versioned data.
Each construction element has one global finish. An explicit material
observation applies only to that element. Climate and elevation can
influence design without country or region selectors. The
construction catalog is compiled to an indexed SQLite database, and the
library decodes the records a query selects.

Prepared products depend on geographic scope, input and recipe revisions,
seed and product resolution. Caches belong to the stages that own those
products. View-dependent resources have their own lifetime.

### Realtime reuse

The target GLSL session owns the prepared world and GPU resources across
frames. A single-image request opens a session, renders, exports and closes.
An interactive client updates the camera and displays successive frames
without rebuilding unchanged products. Release resources on eviction or
session close. The current call path is documented
[below](#reference-execution-path).

```mermaid
flowchart TD
    inputs[Elevation, OSM, weather] --> sources[Spatial source index]
    sources --> prep[Incremental world preparation]
    demand[Camera and pass requirements] --> prep
    prep -->|Missing or changed products| plan[CPU site planning and recipes]
    plan -->|Parallel batches| kernels[GPU compute or CPU reference]
    plan -->|Topology and contacts| products[Prepared world products]
    kernels --> products
    prep -->|Reuse| products
    products --> select[View-dependent selection]
    demand --> select
    select --> geometry[Geometry]
    select --> impostors[Clusters and impostors]
    select --> horizon[Filtered horizon and panorama]
    geometry --> render[Physical rendering]
    impostors --> render
    horizon --> render
    render --> cycles[Cycles reference]
    render --> glsl[GLSL preview]
```

Decide what to prepare from bounds and available detail before constructing
meshes. Select resident representations again at draw time. A camera turn
can change submissions without changing a single fitted site.

For travel, pass an absolute local east/north offset in metres to
`resident_scene`'s draw function. It fits the eye to the prepared surfaces.
Omit the offset to turn at the current position. Coverage, detail levels and
weather stay anchored to the initial scene. This does not stream new terrain,
check collisions or cross into a submerged view. Use `measure_turn --travel
EAST NORTH` for an out-and-back displacement. Add `--rotate` for a simultaneous
turn or `--geometry` for the direct control. For continuous movement,
`draw.sequence(poses)` consumes (look, offset) pairs. Each of two slots
owns its display colour and GPU queries. Read the older display before
advancing, then reuse its slot. The last frame drains outstanding work.
Frame timings include GPU completion and exclude initialization and PNG
readback.

For turns in a static scene, `StationPanorama` captures the primary HDR
radiance and reciprocal depth of overlapping perspective views through the
same geometry, shadows, indirect light and water passes. They share one
eye, light state and world revision. All directions are sampled in world
space before the common display transform. Returning to the anchor restores
the original directional field. Snowfall, underwater scenes, high magnification and limited texture
sizes use geometry. Use `panorama=False` for direct comparisons. The
panorama belongs to this session and must expire with its lighting and
geometry. [Image-based rendering](../doc/references/geometry/image-based-distance.md)

During local translation, `Travel` draws nearby surfaces with live depth and
normals. `NearGeometry` selects resident index and placement ranges from
the visible meshes by frustum and distance. Keep simplified light probes
out of the camera path. Ground instances follow a Hilbert curve so neighbouring
cells can share a draw. Test the original faces of large fixed blocks before
admitting terrain rings whose bounds surround the whole capture.
Intact blades in dense crowns share spatially ordered
vertex buffers. Projected blade length selects folds or a second index
stream along each outline. Repeated shoots share fitted placements across
detailed meshes, reduced templates and directional impostors. Fern strips
preserve the leaflet ends and compensate for lost blade area at the margins.
The image level fits the projected plant in one tile.
Its coverage, depth and normals participate in live visibility and shading.
An approaching eye also requests grass cells where a magnified capture loses
fine cover. That distance ratio defines a sphere ahead of the eye.

Surfaces reuse radiance only from texels whose depth agrees with the
receiver. Ground detail fades into a height-checked plan view as the
baseline grows relative to the viewing distance. Newly exposed points
sample direct shadows, sky visibility and diffuse ground return.
Where resident lamp shadows fit, newly visible receivers also use the
world-space spotlight lists. Only the live fraction needs a new light
evaluation. Ground and panorama samples already contain lamp light.
The receiver ID selects lens and sign emission from the material palette.
After a full geometry excursion, restore the station's shadow windows
before shading the first translated view or refilling its ground pages.
The outer local shadow tile covers the walk and its fine ground pages in
every direction. The inner tile keeps dense contact shadows near the anchor.
The light field bounds camera travel. The allowed enlargement of distant
samples then determines how far the live meshes must extend. Trunks and
facades keep the original surface detail. The geometric plane receives
the shadow while material relief changes the shading normal.

An opaque facade window reflects the surroundings over its base colour.
In a furnished opening, `TravelPanes` shares the opaque depth and lit colour
attachments. Direct and moving views tint the room and add reflected light
at the nearest exposed pane. During travel, downward reflections sample the
ground light field where its fitted height agrees with the reflected ray.
The distant capture supplies the rest.

`GroundIndex` retains the fitted triangle indices and their material order.
A filtered plan view covers the foreground. `GroundPages` moves a finer
window with the eye. A worker selects triangles for missing pages while
the render thread shades one dirty rectangle at a time. It binds only the
local footprint of each world map, preserving its source coordinates and
mip scale. Fill the centre first. Clip the fine window at missing edges
so an unfinished strip cannot hide the entire foreground. Use the
filtered view for grazing rays and areas still waiting for detail.

A second capture sees past the foreground. `DepthTiles` reads one reciprocal
depth bound per tile at capture. Cull overlapping panels and offscreen ray
bundles, then stream the visible tile list. `DepthReprojection` projects
finite surfaces at display resolution with a local inverse-depth plane,
accumulates weighted colour and filters gaps along the epipolar line.
Clear sky is sampled by direction. Newly exposed sky uses the scene's
sky radiance above the horizon and local silhouette coverage at edges.
The foreground samples the result on its finer grid. The distant depth
controls where the live shoreline, water and routes meet the background.
Use outer walls, glazing and roofs to fill facades exposed around corners.
Retire ground with its lit overlap to keep unshaded soil out of distant gaps.
Water uses the same wave and Fresnel functions as the full geometry pass.
Beyond the overlap, the geometry renderer takes over. Physical ground and
route queries always use the fitted surfaces.

Resident frames resolve a 1920 × 1080 linear image to 1280 × 720. Each
output pixel integrates the exact covered area of four neighbouring texels
before exposure and tone mapping. Single-image exports keep the 2560 × 1440
source and equal weights. Both paths use the same camera and world geometry.

After submitting the first resident display pass, resolve the remaining
surface variants against the CPU material cache before waiting for the GPU.
This can overlap tile generation with outstanding draws. Keep texture
uploads and uniform buffers demand driven. The first frame includes this
preparation even when it exceeds the available GPU time. `new_details` counts
texture uploads, including those backed by previously baked pixels.
Single-image exports skip this preparation.

Single-image GLSL exports print `host_stages` in the render log. Each interval
reports elapsed seconds and `thread_cpu_s` or, where the Python build has
no thread clock, `process_cpu_s`. Resident draws use the same clock in
milliseconds. Compare CPU times only within the same scope. The intervals
run from context setup through image metadata, with no extra GPU waits.
The `surface_meshes` interval ends when the complete draw queue and crown
sites are ready. `surface_upload` covers packing and submitting those meshes,
releasing consumed arrays as it goes. Sum the two intervals to compare with
older logs reporting `surface_meshes_and_upload`.
Asynchronous work can finish in a later interval. Use the enclosing process
timer in `measure_frames` for the complete startup and export budget.
After each timed export, `derived_bytes` reports total file sizes by cache
directory. The counts exclude source tiles and include retained entries
from earlier frames.

Use `measure_frames --runs 3` with the same two PNGs and source cache to
repeat the walk. Each run starts with an empty derived cache. The summary
shows minimum, median and maximum seconds per phase. A single late frame
or unmatched image fails the whole check. On Linux and macOS the child
also reports process CPU time and peak resident bytes by output path.
GPU memory is separate.

Keep every 1280 × 720 GLSL export under 60 seconds from process launch
through PNG output as visual quality improves. Start with local source
tiles and an empty derived cache, then measure a camera step and return
separately. For performance changes, compare pixels against the same
camera, settings and source receipts. If source tiles change, capture a
new baseline with the previous code before judging a regression. For
intentional visual changes, inspect the new views before adopting them
as references and repeat the same timing checks.

| Owner | Reusable result | What changes on a camera step |
|---|---|---|
| Domain generators | Indexed regional data, fitted contacts and stable instance identities | Prepare missing coverage or detail. Rebuild dependents of changed inputs. |
| World assembly | Spatial bounds and available levels of detail | Combine demand from visible surfaces, shadows, reflections, transmission and filter footprints before decoding or constructing detail. Retain valid coarse coverage. |
| Rendering | Resident buffers and textures keyed by product revision | Update changed ranges, select visible batches and refresh view-dependent lighting and history. |

Keep world identities independent of camera origin and graphics API.
Express batch inputs, outputs, units and dependencies as data. A native
worker or GPU pass must be able to consume the same spatial partition and
selection rules without recreating a Python object graph. Keep physical
contacts available independently of visual detail.

For each migrated stage, replay a representative batch from plain inputs
without the rest of the scene. Specify element types, layout, coordinate
frame, valid ranges and revision keys. Compare CPU and compute outputs on
the same inputs, including boundary cases. Keep backend-specific allocation,
dispatch and synchronization outside recipes. Reuse these examples for
native conformance under [#1968](https://github.com/Weichwolf/outshine/issues/1968).

Choose representation before mesh construction. Use projected size, silhouette
error and parallax to choose detailed geometry, clusters, impostors or filtered
coverage. Keep the highest detail where the viewer can resolve it. Track
generated, uploaded and submitted triangles and bytes by layer and pass.
Compare the cost with visible coverage and indirect contributions. Inspect
transitions during movement. Compare images using the same source revisions
for each pair. Use pixel differences to locate changes. Judge approximations
by their visible impact in motion and measured frame cost. For example,
softer shadows may justify a large speedup. Inspect newly revealed surfaces
and return views for ghosting, flicker, holes and stale lighting. Keep exact
checks for invariants such as physical connections and valid buffer bounds.

Eliminate redundant work before accelerating a kernel. Compare bounded CPU
batches with compute shaders for dense parallel stages such as cover fields,
mip generation and instance compaction. Keep GPU results resident for later
passes where possible. Retain a CPU reference for validation and unsupported
backends. Measure preparation, transfers, barriers, readback and drawing
together. Profile completed frames in a persistent session under
[#3999](https://github.com/Weichwolf/outshine/issues/3999). Check fresh,
repeated and moved process-to-PNG costs separately under
[#3491](https://github.com/Weichwolf/outshine/issues/3491).

## Reference execution path

Today `world/scene.py` also evaluates habitat, exclusion and material rules.
`world/ground_contacts.py` participates in fitting. Move those decisions
to the owning domains behind the queries above as each consumer migrates.
Keep orchestration and view selection in `world/`.

`rendering.image.render_scene()` calls `world.scene.prepare_view()`.
`world.region_preparation.prepare_region()` acquires source coverage and
prepares the local frame. `world.ground_contacts.fit_ground_contacts()`
coordinates terrain, water and architectural contacts. `world.mesh.assemble()`
emits geometry with the fitted architecture and support records. The world
composer combines these products with materials, vegetation and weather in
`SceneView`.

### Covered routes and building openings

`architecture.covered_access.PassagePlan` owns the revision of building
forms, covered walks, bridge walks and concourses during contact fitting.
It derives occupied space from each form and retains tower volumes separately.
Equal geometry can belong to different owners.

1. `architecture.building_sites` supplies candidate forms and passages.
   `world.mesh` passes one plan to ground fitting.
2. After stair and landing selection, `fit_halls` checks the paired flights
   and reservations. A rejected hall leaves the previous revision intact.
   A rejected side link can still leave a usable hall. The resulting floor
   and tread edges feed the terrain partition.
3. Once bank sections exist, `seat_bridges` revises the bridge floor,
   affected openings, slab height and occupancy together. Assembly retains
   the revision until the station pavement has been processed. Later
   foundation fitting works on a separate sequence of forms.

`architecture.station_access.StationAccess` retains this passage revision
while fitting platforms, rail formations, station decks and aprons. All use the
local ground frame and the extent and reservations of the current site.
The first pass reserves each walk before fitting concourses and footbridges.
The second fits approaches against the intervening earthworks and returns
stair replacements and consumed aprons to assembly. Boarding walks require
the final clipped pavement. Only the exact platform that supplied it can
receive the revision.

`architecture.site_plan.AccessPlan` publishes the walks, halls, platforms
and descents together. Platform passages and lower galleries each produce
a new revision. The six read-only selectors on `ArchitecturePlan` retain
the lighting, routing and vegetation interfaces. Each side link must occur
among the walks and each branch must reference its exact platform revision.

### Ground hall acceptance

For a covered walk with two stair branches, ground assembly stages the
mesh buffers, terrain heights and shed clearances. Platform approaches
and bank stairs may change the flights after the first hall fit. Before
committing the ground revision, `StationAccess.check_halls` passes the
final flights and each hall's own paving triangles to
`buildings.station_contacts`. The checker requires level coverage of the
floor including its side corridor, both complete lower stair edges and
every tread at its own height. It uses the edge normal and the adjacent
flight section to distinguish the two sides of a turn.

A failed check discards that ground trial. `PassagePlan.reject_hall`
records the walk index, source way, rejected corridor if present and
reason. The next trial starts with the original forms, terrain and
reservations. Try the other eligible side corridors first, then the main
floor alone. If that also fails, keep the original covered walk and its
openings. The published `AccessPlan.hall_rejections` preserves this history.

For fixed finite inputs let Cᵢ be the set of distinct corridor strips the
mapped path pairs can produce for paired walk i. Each replay removes a
previously untried strip or closes that walk to further extensions. There
are at most 1 + Σᵢ (|Cᵢ| + 1) ground trials, assuming each fit terminates.
This bound applies to the retained candidates in input order. It proves
neither global infeasibility nor a minimum over different floor geometries,
platform grades or combinations of neighbouring openings.

### Lower station galleries

`buildings.station_branches` fits at most one lower gallery along a unique
public tunnel continuation. Each eligible island has at most 41 lateral
positions, two directions and 13 trial lengths. The first fitted shaft
reserves its space in the paving. Construct walls, openings and stairs
in separate packed buffers. `buildings.station_contacts` checks the
emitted tread areas at their planned heights and checks both sides of
each port across its full width. Project the wall triangles along both
sides of each branch from the through gallery to the stair. Require full
coverage from floor to ceiling at both jambs. On failure discard the candidate,
including its paving and terrain openings. This check does not establish
headroom or a complete route. The station replay checks those separately.

For new passages, omit the wall panels whose entire boundary segments
lie on a planned opening. Keep the adjoining returns up to the shared
corners. Use a swept cut where the gallery meets a pre-existing panel.
Both the gallery and paired platform underpass use these boundary openings.
Their retaining walls meet each tread at its actual height. The continuous
profile between adjacent treads only drives guard placement.

Light each stair approach separately from the through gallery.
`transport.tunnel_lighting.stair_approach_luminaires` uses the approach
direction towards the foot of the stair. Place the final centre 0.40 m
before the portal to keep the 0.48 m fixture on the ceiling. Distribute
the other centres at equal pitch with half a pitch at entry. For length
L and setback s, the least count under this layout with pitch at most
4 m is ceil((L − s) / 4 m + 1/2). As for other tunnel lights, skip runs
shorter than two fixture lengths. The private hall uses the same layout
only on the clipped segment ending at the stair. Illuminance requires a
separate check. The geometry and spotlights share the same seats.

`transport.station_lighting` rates the ceiling fixtures for bus and rail
platforms, underpasses, galleries and connecting passages. The nominal
direct contribution beneath one fixture is 60 lux before attenuation,
shadowing and contributions from neighbours. Cap the intensity at 3600 cd.
Use the vertical distance from the emitter to the selected floor. For a
sloping passage or stair, sample the highest tread or floor triangle below
the emitter. A missing sample retains the pedestrian lamp rating. World
assembly converts these local lights to geodetic spotlights.

On the open flights from a paired underpass or a fitted gallery, collect
the compact guard posts while drawing the stair. Mount inward-facing
lights on one guarded side. For these flights use a maximum pitch of
0.95 m and a 55 cd beam aimed 43 degrees below horizontal. Check the
visible riser faces as well as the treads. Publish those fixtures with the
accepted passage so the renderer never reconstructs post spacing.
A rejected gallery discards its lights together with the candidate mesh.

At material export, `buildings.station_wayfinding` reads the selected
gallery branches and paired platform stairs. Measure each turn from its
lower port towards the junction. Orient the arrow and rising steps along
the ascent, independently of the viewer. A short return takes a vertical
stripe with a chevron. Add the full stair panel only if the inward-facing
wall covers it. Split the original triangles between wall, enamel and
backlit symbol so both renderers see the same flush surface. Keep the
packed mesh unchanged for clearance and journey checks. A stair symbol
says nothing about platform numbering or step-free routes.

On the remaining inward-facing longitudinal walls, `buildings.station_lining`
fits both sides to one grid measured along the passage. Clip each finish
to the existing faces so openings interrupt the pattern without resetting
it. Measure the plinth and lower panels from the passage floor. Share
the panel grid across both courses, with a separate joint finish for each.
The plinth and cap strip run continuously between openings.

These are shallow immutable revisions. They share geometry and referenced
arrays, which consumers must treat as read-only. Stair selection, the later
platform fit and final bank foundations still run in separate stages.
A local failure says nothing about feasibility across all layouts.
The infrastructure replays check swept paths on emitted triangles.

### Hall to platform alternatives

`architecture.station_access.prepare_station_access` takes the fitted forms,
access revision, transport observations, surface rail index and local ENU
extent after the hillside fit and before frontage selection. It returns a
short-lived `StationTrials` snapshot. Like the access plan, it shares the
underlying arrays and tags with their owners. Treat these as read-only.

`finish_station_access` fits the lower gallery after mesh packing. A gallery
revision invalidates the proposed routes and regenerates them against the
revised platforms. Otherwise the exact proposals survive. The final
`AccessPlan.hall_searches` keeps each floor, target platform, axis and
stair option alongside the evidence for the continuous strip. Geometry
consumers use the published platforms. The isolated stair fits remain
alternatives even when their contacts pass.

`transport.walk_graph` supplies the same local graph and shortest paths to
bridge and station planners. Each hall layer uses public walks and corridors
clipped to the site. The limit of 256 distinct source vertices applies before
snapping and noding. A projected intersection is a design hypothesis.
`buildings.hall_routes` follows one shortest path tree per linked hall,
examines the reachable directed edges for each platform and retains at most
one shortest simple entry axis per platform. Missing junctions, omitted
alternatives and exhausted graph budgets cannot establish infeasibility.

#### Alternative with a level passage and stairs

`buildings.hall_transfers` follows the final bearing past the proposed lip.
It tries an upper landing every 0.5 m from zero to one 9.5 m flight length
inside the island. Each axis has at most 20 trials per planning pass.
Reserve a 1.8 m wide level extension, a straight stair with rests and
1.5 m at each end. Check the site extent, projected surface rail corridors,
platform continuity, boarding edges, pads, existing landings and the top
tread's side supports. Keep each rejection reason. Stop at the first
plan that passes these checks. A failed contact later leaves the stair
unverified. The search does not exhaust other placements or bearings.

Before drawing frontages, pass the retained ground walks with the fitted
forms. For a straight ascent with one intermediate rest,
`transport.stair_rests` clips the walk triangles to the stair. Let
[a, b] be the original rest and [p, q] the projected walk interval along
the ascent in metres. Keep both ports, riser counts and internal goings.
With contact margin t, a shared rest must extend downhill by at least
max(0, a − p + t) and uphill by at least max(0, q − b + t). The two
ceilings in millimetres give the componentwise minimum for these fixed
runs. Preserve 0.28 m at each outer tread. This bound concerns the input
projections before rounding the new geometry.

For walk elevations from L to H, a level finish must lie in [H, L + 0.010].
Intersect that interval with 0.10–0.20 m per rise on each run and choose
the level nearest the original. Repeat the site and opening checks.
On failure keep the original proposal and report the failed constraint.
During replay, `station_contacts` independently overlays the emitted
horizontal faces and retained ground walks. Check the finish at every
intersection corner, where the linear height difference takes its extrema.
A local contact says nothing about usable width on the rest of the walk.

For every intersected building, reserve its share of the floor, treads
and landing together. Allow 2.5 m above the highest intersected panel
and 0.4 m of roof depth. Keep existing openings and deeper foundations.
A foundation proposal can lower the sole to 0.3 m below the lowest panel.
The same pier check applies to hall formation, branch openings and these
extensions. One failed block discards the entire set of proposed edits.
For an isolated site replay, use `world.mesh.rehearse_hall` with a selector
that returns one route from the current plans. Run the pinned check with
`python -m lib.tests.fixtures.infrastructure.pedestrian_crossing_review --case sydney-central-service-walks --rehearse-hall`.
Use `--offset-m 4 3` to replay the shifted window. Live assembly and
private replay share the initial platform fallback. Only live assembly
continues to gallery replacement and road repairs.

The private path calls `StationTrials.draft(route)` before
drawing frontages. The route and every opening must belong to that exact
revision. Draw the private scene with `draft.forms` to update passages,
piers, soffits and foundation soles. After packing and before any gallery
replacement, call `draft.rehearse(meshes, ground_pavement_faces)`.
The result is a diagnostic mesh with private face indices. Discard the
whole replay on failure. Never install its buffers on the live support plan.

`station_earthworks` records ordered triangle coordinates when ground
assembly emits soil and station rims. The replay can clip only unchanged,
unambiguous matches on ordinary soil and the selected hall and platform
rims. It preserves other decks, channel banks, public walks and blended
surfaces. Ground paving cannot supply a platform landing. The new floor
stops at the existing hall footprint to avoid coincident paving.

`station_contacts.transfer_obstructions` checks 2.5 m of headroom over
the emitted extension, individual treads and clipped upper landing against
retained geometry. The station clearance experiment uses the same sweep.
The private enclosure is part of that sweep. A hit describes only this
replay. An empty list still leaves the complete journey, adjoining walks,
loads, drainage and lighting to be verified before publication.

`buildings.hall_enclosure` caps the new passage and closes changes in
ceiling height above the hall and stair mouths. Clip each tread side to
the original island and recover the revised paving profile along the cut.
Missing lip coverage rejects the replay. Retain the exposed height between
each tread and the profile. Use the shared drop rule to select guard spans.
A rail end may overhang a skew rim if each post base is supported across
its entire square. Treat the new faces as private until review.

`buildings.enclosure_contacts` has no dependency on the enclosure planner.
Recess pedestrian fixtures along the new floor at a nominal maximum
spacing of 4 m. The private result carries local lights for inspection.
Check that emitted lenses sit flush at 2.5 m and complete the ceiling
without overlapping its lining. Then project the wall and iron triangles
on each side into distance along the flight and elevation. Require a wall
across every retained span and uninterrupted handrail coverage above every
qualifying drop, including partial intervals on sloping panels. Sweep the
existing ground walks back against the new enclosure as well. These checks
do not establish structural capacity or prove lateral access.

The gallery and hall share `station_flights` and `station_landings`.
`buildings.hall_approaches` assembles a temporary floor and stair against a
local copy of the platform's own paving. `station_contacts` checks full
tread coverage and both sides of both ports. Only then does the approach
retain a proposed `seated_platform`. The infrastructure fixture checks
the pier partition, slab allowance and upper contact separately. Neither
this local test nor a grade contradiction for a different continuous strip
settles clearance through the unchanged scene.

#### Continuous strip

For a continuous strip with longitudinal grade at most g and crossfall at
most c, the gradient norm is at most √(g² + c²). Follow the axis from the
fixed hall end to a transverse section and then follow that section to a
fixed paving vertex. For this path of length L, the elevation difference
cannot exceed L √(g² + c²). The platform edge may enter the strip long
before the axis reaches the platform.

`transport.grade_bounds` checks membership in the straight strip panels
by exact projection of the supplied coordinates. It rounds each run up
to millimetres, allows the contact tolerance at both ends and rounds the
required rise down. A positive `deficit_mm` excludes only that strip with
those fixed levels and continuous contact. Other layouts, stairs, different
grades and separated storeys remain open. The replay checks the emitted
vertex, elevation and distance independently.

#### Clearance at both ends

`transport.walk_clearance` checks each axis from both the fixed hall floor
and the proposed platform lip. For a point reached over length L from
level z, set d = L √(g² + c²) plus the contact tolerance. Every admissible
floor there lies in [z − d, z + d]. A retained face point strictly between
z + d + finish and z − d + headroom obstructs every such floor. The shared
walk limits allow 10 mm for surface finishes and require 2.10 m headroom.
The common interval vanishes by L = (headroom − finish) / (2 √(g² + c²)).
One bounding box per distinct start therefore suffices for this test.

The mesh supplies candidate triangles, including vertical faces. Clipping
against the sloping bounds proposes barycentric weights. Exact arithmetic
then recovers the point on the triangle, checks the transverse reach inside
the strip and rounds the guaranteed vertical margin down to millimetres.
A flush side wall leaves the width available. The search records at most
one witness per material and end. Material names locate faces in the mesh
and convey no permission to remove or alter a structure.

The replay locates the face again, checks the proposed platform level on
emitted paving and recomputes the distance and margin independently.
These contradictions assume the endpoint levels and obstructing faces
stay fixed. Refit the openings, foundations and supports together before
rechecking a changed layout. Missing witnesses leave the result unresolved.
A working route still needs support, swept clearance through the turns and
a check against moving vehicles along its entire length.

### Dependency audit

Run `python -m lib.tests.test_architecture_dependencies` with `lib` on
`PYTHONPATH` to list strongly connected groups. The audit follows explicit
absolute and relative imports, including local and type-only references.
The test rejects every cycle between distinct modules in this graph.
Dynamic loading and implicit package initialization are outside its scope.
The tests protect the site planning boundary and shared contracts. The
generation domains cannot import world assembly or rendering. An isolated
interpreter also checks the imports used to prepare regional terrain.
The render entry point still invokes world preparation.

The cycle checks also cover two decisions that used to point back into
their consumers. A bank cycleway supplies the reserved strip and available
shoulder width to the drain fitter. `GrowthSpine` decodes complete recipes
using both force and turning fields. The elementary fields have no need
to know which other field families the recipe supports.

### Routes and road surfaces

`geometry.route_sections` samples a centreline in local metres. It returns
stations, paired section edges, cells and their footprint. Water channels,
walks, rail beds and roads use the same winding and overlap checks. A
rejected strip describes that sampling of that axis. Each planner owns
its alternatives and the choice of width, knots and station spacing.
Geometry can depend on shared contracts and other geometry modules.

Within `architecture.transport`, `route_records` defines attributed paths,
nodes, contacts and frontiers in tile coordinates. Portal and ramp recovery
consume these records before `route_graph` publishes the joined network.

`road_surface_constraints` builds a height problem over a metric mesh and
its fixed contacts. It owns the grade, clearance and curvature equations.
Bridge network assembly, stacked roads and recessed walks can use those
equations without importing each other's planners. A candidate passing the
matrix checks still needs independent surface and seam measurements on the
emitted triangles. A solver timeout provides no infeasibility certificate.

The `rail_formation` module publishes the fitted bed, open ends and
running axes. Switches and approach fitting consume the same record.
`rail_parameters` owns rail and tram dimensions and grade limits.
`deck_clearance` supplies structural depth and lower-route clearance
to bridge and tram planning. `road_connection` owns the section budget
for connecting axes. None of these inputs requires a completed bridge
or a buried road. The import audit rejects cycles involving transport,
geometry or water modules, including type-only dependencies.

### Facade layout and construction

`buildings.facade_layout` selects window families and publishes storey and
opening axes in metres. `facade_coverage` owns the repeat and its analytic
area filter. `facade_geometry` constructs panels and members in local wall
coordinates. `facade_openings` shares sills, reveals, door leaves and
hardware across street fronts, upper storeys, balconies and gables.
`facade` composes the elevation and selects detail for the view.

The envelope supplies flat roof depth to the roof, canopy and stair fits.
`materials.glazing` owns the window surface name, index of refraction,
roughness and transmission used by geometry, Cycles and GLSL. Building
an opening requires neither the full material palette nor room assembly.

### Building shape operations

Use the public types from `architecture.buildings.modelling`. A `Shape`
adds operations to the immutable geometry, placement and metadata in
`ShapeData`. Geometry uses local east, up and south axes in metres.
Face and wire compilers return mesh and topology. Operations construct
results through the source shape so that subsequent operations keep the
same interface. Face and wire selection share read-only surface queries.
File loading returns geometry, provenance and resources to `Asset.from_file`,
which applies the requested up axis before placement.

### Hip roof planning

The public modelling interface exports plan records and preparation limits
from `hip_plan`. The original footprint defines a local metric plane and
source edges. `skeleton_plan` selects the rectangle, contour or skeleton
solver. `hip_fit` bounds metric corrections before publishing immutable
arrays. `hip_validation` checks edge ownership, support planes, manifold
ridges and footprint coverage without importing a solver or changing the
candidate. A rejected candidate establishes no general impossibility.

### Habitat inputs and plant geometry

Terrain, vegetation and offline preparation share the angular grid in
`sources.habitat_grid`. Reading cell addresses requires no vegetation atlas.
The red spruce recipe supplies its branching plan and materials. The stand
generator `vegetation.wind_spruce` builds woodland meshes and derives crown
reservations from those same templates. The import audit rejects cycles
involving sources, terrain or vegetation.

### Regional terrain inputs

`sources.vector_geometry` maps vector tile coordinates to the local metric
frame. Tile corners use the longitude wrap nearest the source origin.
`terrain.horizon` supplies the view sector for selecting coverage.
`terrain.regional_cover` owns regional class codes and the allocation of
available area by cover priority. Assembly passes in the domain, permitted
features and inferred woodland. The same partition serves the transition
between local and distant terrain. Terrain, leaf optics and sky lighting
share the scene-linear luminance weights in `outshine.colour`.

Water profiles and bed contacts use `geometry.geodesy.local_metric` and
`local_geography` for local windows spanning less than half the globe
from their origin. Measure eastward distances on the nearest longitude
branch. Return to bounded WGS84 longitudes before evaluating points in
the physical frame. Keep the elevation datum separate from the projection.

### Rendering and surface roles

The renderers consume the same material definitions and geographic light
state. They evaluate their own lighting and visibility passes and share the
sky and display contracts. The PNG records the resolved camera, source
receipts and render metadata.

The daylight display response in `rendering/display.py` follows reconstruction
and atmospheric composition. It uses camera-compensated Rec. 709 luminance
to scale RGB together before AgX. Its strength varies smoothly with solar
elevation from zero at the horizon to full strength at twelve degrees.
The response is independent of frame statistics so that moving the camera
does not change the tone of a stationary surface. Linear exports retain the
original radiance and record the upward component of the sun direction for
display replay. Older exports without this value keep their original look.

Resident GLSL frames split the twelve diffuse directions between the
four samples of each 2 × 2 display footprint. Together they cover all
twelve strata. Each sample traces three directions per bounce with full
radial reach and its own depth, normal and material. The first bounce
reads two successive depths together, then integrates them in radial
order. Stop at the first sample outside the available views. Record both
ends of each contributing interval so the second bounce can revisit
only those steps, including unlit surfaces that raise the horizon.
Repeat the four rotation and jitter seeds within a 4 × 8 sample tile
to improve texture locality. Filtering and display reconstruction
combine the samples without borrowing prior frames. Isolated silhouettes
can have higher variance. Single-image exports trace all twelve directions
per sample.

In resident diffuse light captures, clustered oak and beech trees can
borrow coarser geometry already present for the same form, season and
material. Use the original placements and refit culling bounds. Keep
ground-fitted stems and individually pruned meshes separate. The camera,
reflections and shadow passes keep their own geometry.

Keep rear diffuse light and normals anchored to their capture position
through resident steps within 8 cm in 3D. Require unchanged orientation,
projection, support and shadow maps. Refresh on return to the starting eye
if the capture came from another position. Skipping the rear pass, using
a portal or enabling spotlights invalidates this history. The forward
light capture and the primary camera follow every step.

For resident colour passes, keep template instances and bounding spheres
on the GPU when compute, multi-draw indirect and base instances are
available. Each view tests the four side planes of its own projection.
Compact consecutive groups of 128 placements into disjoint ranges and
submit them in source order to preserve depth ties. Reuse one output
stream across views. Report this allocation in `view_storage_bytes`
separately from per-frame `view_instance_bytes` uploads. The CPU selects
overflow batches and handles contexts without these features.

For a flat water interface, resident GLSL frames can keep an unblended
textured bed in a fixed local frame. Refine the source triangles once
with a two-metre travel margin. Keep the template normals and material
coordinates stable. Trace refraction, attenuation and the coverage fade
from the current eye in the same vertex shader code as submerged plants.
The first receiver must establish that a transmission map is needed.
An in-frame bed corner suffices. If the sample is inconclusive, test the
faces on the CPU. Use the existing CPU projection outside the margin,
for mapped lagoons and for beds with material seams.

During resident GLSL motion, anchor the 32 skylight sampling windows to the
initial horizontal camera position and capture height. Advance in eight-texel
steps. Centre street maps on the eye. For woodland, hold the horizontal
centre at the eye for offsets up to 10% of the map width, then increase
the fraction of the offset linearly to full tracking at 20%. Nearby turns
can reuse every direction while distant views follow the visible ground.
Keep the coverage fade at the continuous position.

In the padded atlas, move each 512 × 512 window within a 576 × 576 depth
map. Group five eight-texel steps per axis into one capture cell. A window
can move at most 16 texels per axis from its capture centre. Even after
rotation and rounding, the shift fits inside the 32-texel border. Keep
the depth plane fixed within the cell and preserve the world grid for
leaf transmission. Redraw on a change of capture cell or span, or after
losing coverage. The compact atlas captures each window directly.

The four direct-light tiles share the depth texture with the sky maps.
For resident motion, pad the regional, mid and local maps on each side
by their forward reach plus a rounding cell. Centre their captures on
the eye in light space and advance by 1/64 of the original span. During
a turn, move the original sampling windows within those maps in whole
texels. Preserve the original texel pitch and blend boundaries. Keep
single-texel motion on the near map for ground contacts. Move its 2048 × 2048
window inside a 4096 × 4096 capture anchored in 2.25 m cells in light space.
Each window shares its capture’s depth plane along the light ray. Clear and
redraw only changed captures for fixed lighting and casters.

The padded atlas uses 11264 × 9344 depth texels. Use the compact
8192 × 6144 layout and view-dependent captures for single images and
devices whose texture size limit excludes the padded layout.

The GLSL spotlight atlas uses the shared vertex transform with a depth-only
fragment shader. The pass borrows position, index and instance buffers from
the colour draws. Its temporary vertex arrays and filtered instance lists
are local to the atlas. Skylight transmission stays in the skylight pass.
The spotlight heading fixes the horizontal image axis even at vertical pitch.
Camera, probe and reflection views share a local 3D light grid in the same
texture as the light records. Cells list intersecting light spheres in
atlas order. The shader tests range, beam and shadow exactly for those
candidates. Coarsen sparse grids or use the full list when storage runs
out. Selection leaves shadow resolution and allocation independent.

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
