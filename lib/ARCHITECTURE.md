# Python reference architecture

The Python/GLSL reference library is the current development focus. It
renders one camera at any supported location and defines the geometry,
materials and appearance for later realtime work. Use Blender Cycles as
the visual reference. Develop through `outshine.render_png()` and keep the
CLI on the same path. This document specifies the target module and data
boundaries for `lib/`.

## World inputs and development evidence

`RegionalInputs` contains external world data from exactly three source
classes: elevation data, OpenStreetMap and weather. The boundary applies
to the Python and native pipelines and to any generated cache, atlas or
precomputed asset they consume. Scenario parameters and authored procedural
recipes are part of the generation contract.

Use OSM as a design input for buildings, infrastructure and hydrography.
Derive a functional layout before building geometry. Recipes may simplify,
combine, relocate, omit or add features to fit the terrain, preserve necessary
connections and produce a coherent place. Publish the resulting supports and
reservations for placement and use.
Derive natural substrate, habitat, stand density and openings procedurally
from elevation, weather and fitted contacts. OSM land cover and general
land use are outside this generation interface. The same generated fields
drive instances, simplified crowns and filtered material cover.

Photos, imagery, inventories and other surveys may inform development and
acceptance. Use them to calibrate reusable distributions, material parameters
and geometry recipes. Keep the geographic observations in reference fixtures
and experiments. Production generation must run without those assets or
location-specific data derived from them. Generate individual positions with
world-space seeds and shared probabilities evaluated on solved supports.
Keep new rules applicable anywhere the same conditions occur.

[Generation and calibration rules](../doc/references/procedural/outshine-generation.md#world-inputs-and-development-references)

### Shared habitat and cover

Treat a generated place as a geographic state sampled by views. Use this
order for each prepared window:

1. Solve continuous terrain and hydrography, then fit built surfaces and
   apply their cut, fill and contact profiles. Refine natural relief and
   sediment around the solved contacts. Resolve each terrain, rock, bed or
   built surface by identity and height, including stacked supports. Share
   heights at tile boundaries. Choose mesh detail from projected error.
2. Infer substrate, rooting or attachment capacity, drainage and water
   availability on those supports. Evaluate persistent climate and the
   regional applicability of recipes. These inputs determine the potential
   community and the limits on growth. Preserve use clearances and mobile or
   submerged surfaces as support properties.
3. Generate the canopy and its gaps, then use growing-season light and
   litter to establish lower cover. Apply the same grass, forb, fern, moss
   and lichen responses across open ground, woodland and built margins.
   Derive seasonal leaf state, snow and material wetness from scenario
   conditions. Keep the underlying support and perennial anchors stable.
4. Select the view representation of the generated state. Keep geometry
   where it resolves silhouettes, contacts or shadows. Transfer remaining
   cover to filtered directional material response. Estimate the error of
   coarser samples within the same footprint. Camera distance and backend
   select a representation of the state.

Use one preparation path for all habitats. A regional recipe contributes
applicability, growth-form and species weights, and trait ranges to that
path. A shore, rock crevice or sheltered masonry joint supplies its own
support conditions. A fitted trail supplies its use reservation. Their
position and shape come from the solved support or the procedural plan.
Select a growth-form default wherever the applicable recipe data are sparse.

Resolve a geographic sample on its finished support. Elevation, landform,
drainage, water regime, rooting material, exposure and disturbance describe
the local site. Weather normals supply the growing-season heat and moisture
budget. Fitted water and protected use volumes constrain eligible supports.
Carry elevation validity and contact coverage independently of habitat
suitability. Use fitted hydrography for the land-to-water decision. A valid
flat site at sea level can support plants, and an unknown site needs an
explicit fallback. Resolve support properties by surface as well as position
so a rock crevice, sheltered wall and protected tread can differ at the same
horizontal coordinates.

Sample natural terrain in geographic coordinates with east and north probes
specified in metres at the sample latitude. Use the same elevation source
for woody and low cover and choose the probe scale for the process. A grass
root responds to a local face and a stand responds to a broader landform.
Keep grade, relative height, exposure and elevation validity available to
both layers. Fit contacts separately and honour their support and clearance
when placing plants. Seed unexplained patch variation in Earth-centred metres
so it crosses the date line and retains its scale towards the poles.

Infer continuous exposed-bedrock and loose-fragment fractions from metric
slope, convex faces and broader depositional landforms. Use neutral rock
and scree families where mineral identity is unresolved. The residual
fraction is the local soil or forest floor. Reuse the mineral fractions
as rooting constraints and as the blend of material detail on the final
mesh. At each sample, multiply substrate optics by the fraction of rays
passing the low vegetation before footprint filtering. Use the resulting
conditional substrate in regional woodland floors and horizon gaps.
[Slope materials](../doc/references/procedural/outshine-generation.md#inferred-hillslope-substrate)

Derive heat and water inputs once per support before applying growth-form
tolerances. Adjust monthly support temperature and evaporative demand using
the elevation difference between the support and the MERRA-2 reference grid.
Use estimated growing-season length and warmth to
distinguish a short warm spell from a long growing season. Feed available
rain and thaw into the same monthly water balance for each rooting depth
class. Substrate and rooting depth set the store capacity. Drainage and
contacts affect supply, and exposure affects demand. Keep unmet demand and
stored water separately. Use the recurring balance for establishment and
recent conditions for leaf state, snow exposure and material wetness.
The default ground and woodland paths share the water balance. Use inferred
substrate and slope to estimate storage, and exposure to moderate demand.
Treat bank seepage as an inferred input beside inland water.
Permit deep-rooted woodland where growing-season water uptake can sustain
trees through recurring drought. Limit closure according to the available
share of demand. Use metric landform probes to infer the water supply of
concave ground and the anchorage of exposed crests. Apply stronger limits
where a convex form persists across both probe scales and the inferred
surface is stony. Keep fracture-accessible water available where this
combination is weak. Use the resulting suitability and climate-based
broadleaf and needleleaf mix for near stems, regional crowns and the horizon.
[Global treeline model](../doc/references/vegetation/forests/2014-paulsen-korner-treeline.pdf) ·
[Climatic water deficit](https://pubs.usgs.gov/publication/1007897)

Use the same suitability functions for each growth form worldwide. Resolve
potential from site conditions, then use competition, stand structure and
plausible disturbance to model gaps at their own scales. Bound random
variation on favourable supports. Regional recipes can refine trait ranges,
species mixtures and response parameters within their evidenced conditions.
Blend applicable recipes by suitability and use a growth-form default when
none applies. An inference carries its confidence. For example, a rocky
support of unknown lithology uses a neutral family with plausible joint
spacing, weathering and crevice retention. Its physical field informs
mesh relief, material detail and recruitment. Put detail that changes
contacts, silhouettes or resolved shadows on the support. Represent
unresolved grain and relief in the material.

Publish the support, persistent habitat and stand plan in geographically
anchored windows before selecting a view. A cache key includes the world
seed, input revisions, recipe revision, window identity and sample scale.
Include a halo for spacing, drainage and crown influence. A camera can
select which windows to fetch. Within the shared valid area, changing its
pose, field of view, resolution or backend must preserve the generated
support, anchors and habitat. Coarse windows aggregate the same plan. Where
explicit aggregation is impractical, estimate the same joint cover, gap
and height statistics from the shared rules and verify agreement on
overlapping footprints. Scenario time can change visible leaves, snow
and wetness while surviving plants keep their anchors.

Prepare ordinary woodland from complete vector tiles. Request nearby
tiles for ground cover and its crown-light halo in every direction.
Use those tiles for contact context and as the bounds of the stand
plan. Compare mature root spacing and crown attenuation in Earth-centred
metres. Switch to estimated transmission near gaps in the source
coverage, with the full crown influence required for exact queries.

Plan the potential woody canopy on fitted support before solving the
forest floor. Derive growing-season light, litter and gap statistics from
the same canopy realization as the stable stems and their traits. A
coarser query aggregates this field over a specified geographic footprint.
It must preserve its mean and the association of gaps with the floor
below them. Grass and herbs can fill light, moist and rootable margins or
gaps. Ferns, moss and litter respond to the same site conditions. Water
depth, exposure and available light limit submerged growth.

Keep establishment, community composition and plant form as separate inputs
to cover. Estimate the amount of foliage a support can carry from habitat and
disturbance. Let each community assign shares of that foliage to compatible
forms, including a growth-form fallback. Measure projected footprint and
reflectance from the selected forms. For independently scattered plants,
allocate each form's target optical depth `tau_i` at a root intensity of
`tau_i / mean_projected_area_i`. For clustered or spaced plants, estimate
gaps from the generated layout. Apply biological spacing limits and
reservations to the realizable cover shared by placement and materials.
Measure abundance, visible cover, heights and gap sizes separately in
development. A species substitution can change the density required for the
same cover and a habitat refinement can change the cover itself.

Mix taller bunchgrasses into open ground where recurring growing-season
warmth, water uptake, rooting and canopy light support them. Use the same
field and plant marks at all detail levels, with seasonal curing applied
to their appearance. Account for the distinct leaf silhouette and target
optical depth of these tufts when transferring grass cover to the material.

Store substrate response independently of plant colour. For each sample
and view direction, evaluate a layer's visible fraction as its conditional
projected cover times the fraction of rays that reached the layer. The final
gap exposes the substrate. Keep foliage above its support when its elevation
affects the visible edge, parallax or shadows on other surfaces. Select
geometry or a proxy by projected error in these cues, using the pixel
footprint and local terrain orientation. Use distance limits for residency.
Estimate growing-season light separately from view coverage and rendered
illumination.

For ordered layers, let `p_i` be the projected hit rate among rays that
reach layer `i`. Starting with `T_0 = 1`, the visible weights are
`w_i = T_(i-1) * p_i` and `T_i = T_(i-1) * (1 - p_i)`. The remaining
`T_n` is the exposed substrate weight. Check conservation at matched
projection. Sample the coverage of retained geometry and the full layer
stack along the same rays. For each ordered layer, accumulate the visible
class weights and responses of the omitted detail on rays that reach it.
Measure residual transmission on the rays still open after retained
geometry. With `F` and `G` the open-ray indicators for the full stack and
retained geometry at a given depth, the residual transmission is
`mean(F * G) / mean(G)` where `mean(G) > 0`. This reduces to `T_full / T_retained`
when every ray open in the full stack is also open after retained geometry.
Measure `mean(F * (1 - G))` separately to detect where a proxy blocks a
target gap even if its total projected area agrees. Keep missing foliage
at its correct depth when it must occlude a retained layer. Partition
optical depth when overlap is approximately independent and use joint
samples for clustered cover. Keep sun and viewing transmittance separate.

Estimate the portion carried by resolved grasses and forbs from the
projected silhouettes of their current mesh forms. Average over their yaw
and scale distributions and subtract that optical depth at the sampled
view angle. Carry the remaining grass and forb proportions, colour and
shadowing in the material response. This keeps short blades viewed from
above from taking the same share as a larger tuft viewed obliquely.

Filter layer coverage and area-weighted scene-linear response together over
the projected footprint. Compose correlated layers at the subpixel sample
before filtering so a small opening and its understory stay associated. For
example, the visible grass fraction is the footprint average of
`canopy_transmittance * conditional_grass_cover`. Average that product on
coincident samples. A pixel split equally between dense grass in the open
and an opaque crown over a grass-free floor has 50% visible grass. Averaging
the transmittance and grass cover independently gives 25%. Apply the same
joint filtering to litter and mineral substrate seen through the remaining
gaps, using footprint weights appropriate to the projection. Preserve the
joint weights in coarser cached levels.
Keep the directional response of the relevant plant and substrate mixture
through the transfer. Compare simplified crowns and material against
resolved geometry in Cycles with the same camera and light. Compare GLSL
against that result. [Bruneton and Neyret on forest rendering](https://doi.org/10.1111/j.1467-8659.2012.03016.x)

Verify the shared model through the normal camera entry point.

1. **World invariance.** Query the same surface at the same geographic
   samples under overlapping window origins, view extents and detail
   levels. Require matching support roles and anchor identities. Compare
   heights, mineral fractions, growing-season light, litter and cover at
   equal geographic scale to the numerical precision of those queries.
   Repeat at high latitude and across the date line. Adding calibration
   imagery or surveys to the comparison run must leave the world product
   identical.
2. **Response to conditions.** At fixed seed, vary one input at a time.
   Use an open meadow, its woodland margin and a closed stand to check
   ground-layer response to light and litter. Include naturally open dry
   or exposed ground, wet and dry banks, and an equivalent natural and
   built support where low colonizers can grow. Observe species mix,
   cover, stature and gap sizes as separate quantities.
3. **Representation handoff.** Render one fixed footprint with resolved
   geometry, simplified geometry and material only through the same camera
   path. Hold support, plant anchors, projection, season and lighting
   constant. Compare visible layer area and gap size distribution before
   comparing scene-linear colour and the spatial structure of shadows,
   including shadows on exposed ground. Use Cycles to diagnose differences
   before adjusting GLSL. Then inspect eye-level, low oblique and high aerial
   views and the transition in motion, including changes in window residency.
4. **Transfer.** Set tolerances using independent source quality and
   repeatability on development cases before opening holdouts. Match
   environmental conditions across regions and include contrasting
   controls. Calibrate on dated habitat and appearance evidence for each
   class and scale. First verify a meadow-to-woodland transect and a
   naturally open control through the normal render path. Report support
   continuity, plant cover and representation error separately. Repeat
   with the same rules in a different climate and on a comparable unseen
   footprint after fixing the recipe. Extend the checks to a wet shore and
   a built surface with protected access. A footprint used to tune the
   recipe becomes a development case. Acceptance covers the common method
   and the rendered Place.

**Migration order.** Prepare the terrain, reservations, canopy and floor
for the same meadow-to-woodland transect through `outshine.render_png()`.
Then switch the represented detail while holding its prepared footprint
fixed. Use the following checks to identify the first stage to fix.

| Check | Failure to resolve before proceeding |
| --- | --- |
| Allowed inputs and support | Changing reference imagery or a legacy atlas changes the generated world. The same geographic samples get different support IDs, reservations or heights when a window moves. |
| Ecological state | Canopy anchors, growing-season light, litter or low-cover suitability change with camera or source residency. The coarse light estimate loses its association with gaps on overlapping support. |
| Representation | Retained geometry and omitted cover leave the wrong visible area, gaps or support shadows at fixed projection. |
| Materials and lighting | Matched visible areas give different directional reflectance or scene-linear radiance. Check optics in Cycles and then compare GLSL with the same illumination. |

Keep historical atlas-fed renders as explicitly labelled comparisons while
migrating their recipes. `OpenGroundHabitat` already feeds ordinary low
plant placement and several material levels. Complete its link to the
prepared canopy and floor first. Move regional overrides into reusable
recipe inputs and replace independent floor priors with aggregated cover
of the same growth forms. Verify on one moist transect, a genuinely sparse
control and an independent transect with the recipe frozen before extending
this slice to shores and built supports.

[Habitat atlas #2227](https://github.com/Weichwolf/outshine/issues/2227) ·
[Placement and cover #2228](https://github.com/Weichwolf/outshine/issues/2228) ·
[Mixture materials #2229](https://github.com/Weichwolf/outshine/issues/2229)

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
    Support --> SubstratePrior[Inferred physical substrate]
    Snapshot --> SubstratePrior
    Support --> Relief[Natural terrain and bed refinement]
    SubstratePrior --> Relief
    Relief --> Rocks[Discrete rock placement]
    SubstratePrior --> Rocks
    Rocks --> Substrate[Natural material assignment]
    Substrate --> Plants[Vegetation placement]
    Snapshot --> Habitat[Procedural habitat]
    Substrate --> Habitat
    Habitat --> Canopy[Coarse canopy, shade and litter]
    Habitat --> Plants
    Canopy --> Plants
    Built --> Plants
    Built --> Scene[Prepared scene]
    Relief --> Scene
    Rocks --> Scene
    Substrate --> Scene
    Plants --> Scene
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
| `outshine/sources/` | Geographic coverage, elevation, OSM and weather snapshots, cache policy | Tile and raster adapters plus a source coverage manifest. Receipts record source identity, payload revision and missing coverage. Regional source selection uses these adapters. |
| `outshine/geometry/` and `contracts.py` | Numeric arrays, shapes and declared coordinate frames | Shared mesh and shape operations, spatial queries and boundary types. |
| `outshine/terrain/` and `outshine/water/` | Elevation, OSM hydrography and coastlines, weather, substrate recipes and fitted site contacts | Base height, banks, beds and levels. Refine natural terrain and bed within the fitted contacts, then publish stable sample and boundary queries. |
| `outshine/architecture/` | OSM observations, base support queries and construction recipes | Coordinated routes, structures, ports, swept clearances and terrain edits. Transport fits networks. Buildings fit envelopes, foundations and access. Shared site composition owns their joins. |
| `outshine/vegetation/` | Finished support, habitat derived from permitted inputs, plant recipes, building occupancy and use clearances | Taxon-qualified stands, instances, canopy and litter coverage and growth geometry. |
| `outshine/materials/` | Surface roles, ground and water attributes, construction finishes and vegetation coverage | Material IDs and physical parameters, procedural texture inputs and blend masks. Both renderers use the same material meaning. |
| `outshine/weather/` | Dated weather observations, geodetic location and scenario time | Weather and illumination inputs in physical units. Derive celestial positions from location and time. |
| `outshine/world/` | Camera coverage, normalized inputs and stage products | A prepared region and a view of it. Owns sequencing, cross-domain surface contacts, shared render batches and result coverage. |
| `outshine/rendering/` | Prepared geometry or instances, materials, camera, weather and light state | Blender or GLSL PNG and render telemetry. Owns backend state and GPU resource lifetimes. |
| `experiments/` | A stated question, real inputs or analytic controls | Comparable measurements and images. Product modules and regression tests run independently of exploratory programs. |
| `tests/` | Checked-in cases, pinned source manifests and product entry points | Geometry, interface and image regressions. Tests own camera presets and Place names. |

Keep the import direction towards contracts and geometry. Source adapters own
HTTP, file formats, cache access and normalization. The composer is the caller
of domain stages. A domain reads published inputs and owns its output. A
renderer reads the prepared view and owns presentation. Move Place drivers
to tests and put reusable camera math next to the view contract.

Architecture sets road grades and deck clearance. Terrain fits the ground to
the published profiles and refines natural relief. Discrete rocks attach to
that surface. Natural substrate materials use the resulting topography and
rock cover. Vegetation reads the finished support, materials and reserved
volumes. Coarse stand shade and litter guide low growth before larger plants
are instantiated. Both renderers read the prepared scene.

Existing comparison fixtures use `still_water_levels` for fixed lake, pond,
reservoir and ocean comparisons. Match by water class and source ID. Supply `level_m`
in the elevation input's vertical frame and retain the observation, datum
conversion and uncertainty in the fixture. This stage feeds open-inlet
fitting, banks, beds and crossings from the same level before rendering.
Coarse inferred beds and their coastal survey overlays share a geographic
lattice. A crop clips the resolved depth planes, preserving the bed support
on both sides of a view boundary.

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

Species under `outshine/vegetation/plants/<genus>/<specific_epithet>` own
their `MATERIALS` maps. A record binds an existing surface ID to linear
reflectance, roughness, optional transmission and backface reflectance, and
the metric detail recipe. A single-file species defines its records in the
species module. When a species needs separate material logic, use a species
package and keep its records and detail recipes in `materials.py` inside it.
Expose `MATERIALS` from the species package and register each producer in
`vegetation/plant_materials.py`.
Both backends still resolve the same IDs through the shared palette and detail
tables. Common procedural detail, habitat-level litter and substrate mixtures
are shared independently of botanical identity.

Natural substrate recipes live under `outshine/terrain/substrates/` by
family and type. Each entry has a stable identifier in `substrates/catalog.py`.
Use geological lithology for bedrock, grain-size classes for loose sediment
and observable horizons or properties for soil. Use a WRB class where the
source identifies it. Record weathering, erosion, moisture and immersion
as properties of the local support. A sedimentary section references a
sequence of substrate IDs and may override reflectance where the site
evidence supports it. It shares the mixture weights between the colour and
roughness fields. The terrain stage uses the metric recession profile while
preserving fitted route, foundation and water contacts.

The following fixture paths describe existing comparison behavior. Source-specific
geographic overlays belong to reference experiments under the world input contract.

The vegetation atlas stores evidence for rounded gravel beaches as geographic
interior points with source records. Each point selects its enclosing mapped
beach. The fitted ground and water still determine its contacts and the
support for individual stones. At an adjoining natural shore the rounded
gravel recipe continues across the solved waterline and fades with distance
and depth. Surveyed bed materials take precedence. Both sides of the water
surface sample the same fitted bed and material field.

Sparse `bed_soundings` can constrain the bed locally with `point_support_m`
and a fixed `reference_water_level_m` in geodetic model coordinates. Convert
each depth to a bed elevation using that stage. Document an assumed stage
and support radius when a survey provides only relative depths. Apply the
correction inside the fitted water, taper it near banks and keep it on the
same side of intervening land. Meshes and support queries share this field.
For a view close to a shallow bed, a Place can set `clip_near_m` so both
renderers retain nearby geometry. The PNG metadata records the resolved clip.

Point observations in `benthic_covers` identify a material by water body
and geographic station. Document the source and any inferred radius and
depth range. The appearance tapers on the fitted wet bed and stops at
intervening land. Direct underwater and refracted views use the same
material and blend weights. Surveyed coastal substrate takes precedence.

The stage sequence is explicit. These names describe the target boundaries.

```text
read_sources(coverage, snapshot)  → RegionalInputs, SourceCoverage
prepare_base(RegionalInputs)     → GroundSupport, WaterSupport
select_site_uses(RegionalInputs, GroundSupport, WaterSupport) → SitePlans, Decisions
fit_architecture(SitePlans, base) → BuiltPlan, Contacts, Reservations
fit_surfaces(base, Contacts)      → FittedSupport
infer_substrate(RegionalInputs, FittedSupport, Recipes) → SubstratePrior
refine_natural_terrain(FittedSupport, SubstratePrior, Reservations) → RefinedSupport
place_rocks(RefinedSupport, SubstratePrior, Reservations) → RockGeometry
assign_ground_materials(RefinedSupport, RockGeometry, SubstratePrior) → SurfaceMaterials
resolve_habitat(RegionalInputs, RefinedSupport, SurfaceMaterials, Reservations) → Habitat
plan_canopy(Habitat, RefinedSupport) → CanopyPlan, Shade, Litter
place_vegetation(Habitat, RefinedSupport, RockGeometry, CanopyPlan, Shade, Litter) → StandPlan
prepare_region(stage products)   → PreparedRegion
select_view(region, camera, time) → SceneView
render(SceneView)                 → PNG, RenderMetrics
```

### Civil site planning

Use OSM observations as design suggestions. Outshine defines the site's uses,
destinations and required connections before fitting. Omit optional branches,
consolidate redundant ramps, relocate crossings and reshape buildings. When a
mapped access layout conflicts with a required route, fit an access layout
that serves the generated site and keeps the route usable. Keep watercourses,
wet connections and evidenced hydraulic barriers. Validate the resulting
plan and retain source references and reasons for layout decisions.
A low anonymous footprint with a broad shared wall may use the same envelope
and foundation as one dominant same-source building. Keep the original covered
area and check the common pad against both original seat heights. Keep
an independent form where a route, water or a distinct building use intervenes.
An anonymous driveway bypass can give way to its continuous through street
when it adds no access to a building, a destination or another route.
A one-way bus approach can share an equivalent public street between the
same terminals. Preserve boarding access at the receiving curb and keep
the original approach when the boarding area or another connection conflicts.
At a branching road bridge, an independently supported two-way crossing may
use uniquely aligned ground approaches. Competing approaches stay unresolved
until they have an unambiguous fit. Accept the crossing only after the roadway
contacts and lower-route clearances pass the usual bridge checks.
A street tram can share that carriageway when its mapped bridge course
continues into both ground approaches. Fit the deck around the complete
track beds and constrain tram grade and crosslevel on the road surface.
Retain a through street that crosses a carried ground approach as one
junction with two ports. Both ports must connect at grade or have fitted
terrain transitions. Fit apron grades along shallow bends and across an
unambiguous continuation with the same width and traffic rules. Keep clearance
reservations for independent tracks.
A road approach can meet an ordinary transverse sidewalk at grade. Preserve
the sidewalk's existing surface throughout the crossing while fitting the
carriageway and its slopes around it. Keep other reservations in force.
If those heights prevent a fit, solve the bridge and apron together. Keep the
outer terrain contacts and enforce the walking grade across the full crossing.
A necessary raised side road can span an ordinary sidewalk and land farther
along its course. Use the sidewalk height and road grade to select a landing
within the approach search. Fit the deck and ground contacts together and
keep the full sidewalk at its native grade below the new span.
An alley can end before the sidewalk when its frontage and connected links
remain reachable from a nearby two-way street. Keep the sidewalk continuous
and close the bridge edge where the optional vehicle mouth was removed.
If fixed walk contacts prevent a through crossing from fitting, allow one
mixed-level alternative. Retain a walk below the deck where its full pavement
clears the soffit and its nearby approaches meet the walking grade limit.
Verify shared contacts and lower clearance together in the final fit.
Where two nearby footway crossings conflict with an approach, share one
crossing when continuous sidewalks serve both banks. Keep all attached
paths and record the superseded crossing segment. Check walking grades
and limit the extra walk to 50 seconds at 1.2 metres per second.
An ordinary crosswalk can move to a nearby strip under the deck when the
sidewalks on both banks still reach it. Fit and reserve the full tread below
the soffit. Keep its approaches clear of vehicle lanes and supports.
Where steep ground prevents an ordinary crossing under a deck, connect both
sidewalks with short flights and a level floor. Check the full clear width
under the soffit and keep marked step-free connections free of steps.
Keep separate lower routes and join rail heads and flangeways at the two ties.
If a fixed tram tie cannot reach a railway clearance at the allowed grade,
sample farther ties on the connected ground approach. Check terrain breaks
along the tram course where it overlays railway clearance. Try the shortest
surviving pairs within the recipe budget before fitting the full deck.
Use source-alignment probes to locate cases for review. Accept a redesigned
route by the destinations and connections it serves, its grades, clearances
and supports, and how it looks in the fitted scene.

In ground siding yards, closely converging approaches may share a stem
between two turnouts. Preserve the outer approaches and confirmed contacts.
Choose the new fork where the leads have room for separate track beds.
An unprotected terminal siding can give way to the selected connection.
Adopt the changed layout where the in-crop turnouts fit their rail hardware
and ballast.

Before fitting foundations, recover overlapping building fragments with the
same source ID and attributes from the loaded vector tiles. Use one envelope
per connected overlap and retain the input outlines as provenance. Keep
courtyards and separate parts where the observations leave the space open.
Reserve solid occupancy and depth from fitted volumes. Where an ordinary
building stands alongside a ground railway, fit its edge outside the
rail clearance and retain the source outline with the adjustment.

Recover closed platform boundaries as areas before fitting boarding edges.
A roof may span adjoining platform observations. Measure their combined
coverage and verify the surrounding rail level before fitting open supports.
A platform perimeter reserves its interior. Ordinary path strips along the
outline would reserve space on the rail side of the boarding edge.
Omit recognized platform roofs in the simplified layout. Keep their boarding
surfaces and rail reservations, and keep adjacent station buildings.
Set back a provisional platform edge beside a track if a continuous walking
core still fits. Fit the final boarding surface against the constructed bed.
A platform with a positive source layer and no explicit structure can join
the surface rail level when the fitted boarding edge meets the running rail
and no elevated rail or reserved structure competes for the space. Keep the
original way and layer on the fitted platform.

Resolve local storeys and indoor routes through their own support and access
fits. Keep them out of the surface route reservations and terrain caps so an
underground flight cannot interrupt surface traffic.
When compact access footprints conflict with running lines, trial a shared
passage between clear boarding areas. Replace the footprints only after the
rail beds, stair contacts and covered walking space fit together.

An authored motorway ramp can merge into an existing bridge before crossing
water. Fit the full carriageway from its ground contact to the actual deck
edge. Use the emitted route surfaces below and slab soffits above to reserve
clearance. Excavate the fitted ground section and open the receiving guard
at the merge. Record unfitted source caps where their display geometry
would cover the verified pavement. Preserve measured lower-route surfaces.
After a shared crossing, a branch may connect two existing carriageway decks
on the same level. Fit the whole exposed span to both cross-sections and check
lower-route clearance. Join pavement and open the guards at both contacts
only when the complete span and its supporting decks are present.
Where a selected connection can use ground at both ends, fit one carriageway
to both cross-sections. Reserve the channel independently of traffic levels.
Keep earthworks and piers out of the reserved channel. A fitted span may
claim an obsolete deck outline if the selected plan already serves its users.
For shifted multi-port alignments, clamp the spline to the chosen approach
directions. Check the radius at polynomial extrema before sampling the curve.

Allow two traffic levels in a local conflict area. Rank the levels from the
actual road, rail and path conflicts, with OSM layer tags as evidence. Combine
compatible uses on one level and consider nearby placements for an independent
crossing. The terrain and water surface do not consume a traffic level unless
they carry a route. Partition work at explicit ports and check the retained
connections, grades, clearances and supports for each candidate recipe. Measure
input size and work per recipe. Refine terrain and architectural expression
after accepting the functional layout.

The transport source window selects parking branches before building the route
graph and ground products. It peels redundant terminal aisles while preserving
through routes and approaches to buildings and distinct structures. For an
isolated or single-entry parking stack, compare the nominal swept plan areas
with and without the structure. Omit the optional stack when this resolves a
three-level overlap within the tile. An isolated or single-port plain siding
can yield where removing its fragments reduces a three-level overlap. Keep
platform approaches, boundary fragments and through connections. Record the
source fragments and the overlap removed. Resolve conflicts among required
routes in layout selection before fitting their profiles.

An unfitted terminal service ramp can yield to a bay on the same building.
Select a two-way ground feeder reachable in both directions from the original
approach. Fit the new driveway to the emitted street edge and check grade and
the compact delivery vehicle's swept footprint and level parking position.
Keep nearby footways, platforms and track surfaces. Cut the bay and driveway
from the terrain and building after the replacement passes. Keep both source
references.

One bridge outline can carry complementary one-way lanes under different
source layers. A shared deck requires a common longitudinal span and enough
width for each lane, the retained walkways and the track beds. Keep each lane's
source layer and travel direction for joining its approaches. Count the fitted
deck once where it provides the shared support.

Closely overlapping subway alignments can share a depth while running in
separate bores. Fit a common horizontal spine and retain each approach's
source interval and direction. Extend each track along its own supported
continuation, either along the source path or through a shared terminal.
Require unambiguous approaches with compatible gauge, direction and heading.
Derive the common depth from coarse support and foundation reservations
over the whole alignment, including the approaches. Confirm cover, bore
separation and rail support against the fitted site before emitting the pair.
Defer conflicts with water, foundations and other structures.
Station layouts and branching junctions require separate fits.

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

## Reference execution path

`render_png()` and the CLI resolve the same request through
`rendering.image.render_scene()` and `world.scene.prepare_view()`. The latter
selects the camera projection and prepares regional inputs before composing
`SceneView`. Blender prepares the view inside its subprocess. GLSL reuses
the prepared view for an automatic sky capture and the image.

| Stage | Entry and result |
|---|---|
| Select source coverage | `world.region_preparation.prepare_region()` fetches through `sources/`. It publishes the requested region, local metric frame, water observations, source receipts and transport context. |
| Fit the built site | `architecture.building_sites.fit_building_sites()` publishes envelopes, stamped foundations, shared passage openings and station contacts. `architecture.transport.water_crossing_sites` publishes fitted crossings, bridgeheads, fords and bank patches. |
| Fit surfaces | `world.ground_contacts.fit_ground_contacts()` coordinates the bounded fits of terrain, water and transport. Its result owns the fitted architecture and support records. |
| Assemble local geometry | `world.mesh.assemble()` emits the fitted products into `LocalGeometry`, which carries separate geometry, architecture and support. |
| Refine terrestrial support | `terrain.natural_relief` samples the world-anchored beach and woodland height fields on the fitted geometry. Both rock and vegetation placement sample the resulting local surfaces. |
| Place sparse crowns | Plan argan and Jeffrey pine from seeded Earth coordinates, climate, elevation, slope and fitted use reservations. The local and regional draw paths consume the same roots, forms and crown sizes. Fit height against the terrain triangles at each scale. Use the canopy-height fixtures to compare distributions of height, crown size, spacing and gaps. |
| Prepare the view | `world.view` resolves the camera against finished support. `weather.view` publishes weather optics. `water.scene_detail` resolves the aquatic geometry and materials used by the view. |
| Present | Both renderers receive the geographic frame and the same material-resolved surface draws. They select GPU resources, lighting passes and PNG output. |

Use the shared sky archive for cloud transmission of direct sunlight.
Sample the map along the solar beam at each receiver. GLSL evaluates the
field at the shaded point. Cycles uses transparent shadow surfaces, with a
single band applied below its top and stacked bands split into slices of
equal optical depth. At grazing solar angles, use the image compositor
for the same clamped projection as GLSL. The diffuse sky remains a separate
light input.

Export an atmospheric airlight lookup for the Blender surface compositor.
Use the same sky-side LUT coordinates as GLSL so the planet limb in the
visible sky cannot project onto distant terrain. For older sky archives,
estimate the below-horizon airlight from a filtered strip on the sky side.

Separate seasonal light for plant establishment from the sky visibility of
the current render. GLSL samples the sky in eight directions and estimates
diffuse visibility from the prepared shadow casters. Each sample is weighted
by sky radiance and the cosine of its incidence on the receiver. In this pass,
sample foliage visibility with the luminance of its diffuse transmittance.
Independent depth samples estimate the product through overlapping foliage.
Filter neighbouring depth comparisons on the snapped light grid. Weight the
same visibility samples around the reflected direction for rough sky
reflections. The lobe widens with material roughness. Near
forest cover, size this pass for the ground in view below a low flight as
well as a walking camera. Blend to the unoccluded sky at the volume edge.
Compare with the same sky, camera and materials in Cycles. The local estimate
covers diffuse and reflected sky. Indirect bounce, resolved mirror visibility
and distant canopy shading require their own estimates.

The SDR display uses AgX Medium High Contrast with a shared +1 EV offset
after camera compensation. Python GLSL applies the versioned lookup to the
finished scene-linear Rec. 709 frame after supersampling. Native Metal and
Vulkan apply the same lookup after scene composition and temporal resolve.
Blender comparisons use the corresponding OCIO look and preserve
scene-linear arrays for lighting measurements.
The lookup is generated from Blender 5.3.1 RC's OCIO configuration. Its AgX
formation is credited to Troy Sobotka, Zijun Eary Zhou, Mark Faderbauer and
Sakari Kapanen.
[Blender OCIO source](https://github.com/blender/blender/tree/33688328bb23/release/datafiles/colormanagement) ·
[LUT bake](../test/scripts/bake_agx_display.py) · [Display calibration #2909](https://github.com/Weichwolf/outshine/issues/2909)

`pipeline.py` is an in-memory harness for experiments with typed footprint
adjustments and reservations. Those contracts can be tested without loading
tiles or starting a renderer. Camera requests use the composition above.

The local metric frame carries WGS84 coordinates and the numerical elevation
at its origin. The origin elevation is an offset. A surveyed raster declares
its own vertical datum in its observation record.

Check mixed and natural pinned cameras when changing shared contacts or view
products. Keep fixture data in `tests/fixtures/` and exploratory programs in
`experiments/`. Record the result in the relevant issue.
[Architecture and contacts #2297](https://github.com/Weichwolf/outshine/issues/2297) ·
[OSM recipes #2210](https://github.com/Weichwolf/outshine/issues/2210)
