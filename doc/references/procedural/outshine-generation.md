# Outshine generation methods

Generate a plausible, functional and visually engaging world from elevation,
OSM and weather. Use shared procedural rules to make the terrain, routes,
buildings and habitats coherent at each location. Check that travel links,
crossings and entrances work and that supports and clearances fit. Evaluate
materials, light, atmosphere and composition with physically based rendering.
Use real-world references to judge whether the generated result is plausible.
Develop the Python/GLSL reference library. Compare GLSL with Cycles in pinned
scenes and independent holdouts. Accepted views guide later realtime work.
[Python reference](../../../lib/) · [Previous native experiments](https://github.com/Weichwolf/outshine/tree/0932b78323ebf23016f723fdfb3fa31da2e28337)

| Area | Reference | Next research |
|---|---|---|
| [OSM architecture #2210](https://github.com/Weichwolf/outshine/issues/2210) | [Transport networks](../../../lib/outshine/architecture/transport/), [building envelopes](../../../lib/outshine/architecture/buildings/), [construction types](../../../lib/outshine/architecture/data/construction-1.json), [fixtures](../../../lib/tests/fixtures/infrastructure/) | Grade-separated continuity, building access, difficult footprints, specialist facilities, coordinated ground and water contacts |
| [Vegetation #1961](https://github.com/Weichwolf/outshine/issues/1961) | [Habitats and plant reference](../../../lib/outshine/vegetation/), [species recipes](../../../lib/outshine/vegetation/plants/) | Site and season-dependent populations, ground contact, forest edges, understory and near/mid/far appearance |
| [Ground #1980](https://github.com/Weichwolf/outshine/issues/1980) | [Material composition](../../../lib/outshine/materials/), [ground recipes](../../../lib/outshine/materials/ground_detail.py) | Terrain-relative material distribution, drainage, erosion and coherent surface variation |
| [Water #1966](https://github.com/Weichwolf/outshine/issues/1966) | [Water profiles](../../../lib/outshine/water/) | Shorelines, crossings, plausible connected levels and constraints shared with transport and terrain |

Primary methods include [procedural roads and interactive street modelling](../transport/README.md),
[procedural building modelling](../buildings/siggraph/2006-procedural-modeling-of-buildings.pdf),
[plant ecosystems](../vegetation/siggraph/1998-plant-ecosystems.pdf), and
[parameterised trees](../vegetation/siggraph/1995-creation-and-rendering-of-realistic-trees.pdf).

## World inputs and development references

Outshine's only external sources for generating its world are elevation
data, OpenStreetMap and weather. Elevation supplies ground and bed height.
OSM provides observations of buildings, infrastructure and hydrography.
Outshine selects uses and designs layouts, with freedom to omit, consolidate,
move and add built features. Preserve water connectivity and the required
functions of the resulting plan. Weather supplies atmospheric and seasonal
conditions.

Treat mapped footway axes as evidence of connections. Read access, surface,
width, incline and crossing tags before choosing an alignment and edge
treatment. At public forks, fit the turn within the available approach
length. Preserve clear walking width and physical contacts. An unspecified
surface alone establishes neither a paved promenade nor a beach.

Regularly compare generated layouts with aerial views across climates and
continents. Include a contrasting example where the proposed rule should
stay inactive. Record the source and acquisition date when available.
Check path widths, turns, setbacks and transitions against the visible use.
Use ground views to resolve uncertain grades and materials. Keep imagery
and locations in development evidence only.

Exclude OSM land-cover and general land-use classes from natural substrate,
vegetation and habitat generation. Use the geometry, finish and use of fitted
built and water features where they alter support or clearances. Apply the
same source boundary in Python, native code, offline preparation and runtime.
Cached or precomputed assets inherit the source boundary.

Use other sources during development to calibrate and evaluate procedural
recipes, distributions and materials. Measure ranges and statistics such as
cover fraction, spacing, height, patch size and reflectance. Retain source
locations in reference and validation records. Generate each procedural
instance position from global probabilities and deterministic local patterns.
Copied coordinates, fixed inventory anchors and site-tuned seeds are outside
the placement contract. Improvements must apply wherever comparable input
conditions occur. Existing source-driven replay experiments document prior
behavior and require migration before use in world generation. Place-specific
recipes below that use land-class rasters, survey polygons, inventories or
object coordinates describe development replays under this rule.

## Solarpunk world design

Generate thriving, predominantly intact nature through shared ecological
rules. Climate and elevation set potential growth and seasonal ranges.
Infer drainage, exposure, shade and rooting suitability from terrain,
weather, water and the fitted supports. Derive density and species composition
separately. Use the fuller plausible cover on suitable surfaces. Keep naturally
open dunes, exposed rock, grasslands and wetlands legible. Vary the proportions
of common and less frequent taxa with local conditions. Use the same
procedural distribution from a single plant to the landscape.

Interpret OSM buildings and infrastructure with Bauhaus-inspired forms,
clear proportions, legible entrances and functional construction. Derive
solar shading, water collection and roof or wall planting from locally
suitable supports and use. Preserve access, visibility and drainage. Let
the same growth rules occupy sheltered masonry and exposed rock wherever
moisture and weathering permit.

Simple Bauhaus forms frame varied plant communities. Give concrete, plaster,
metal, wood and other finishes physical reflectance, roughness and detail at
the scale of the actual surface. Resolve glazing with angle-dependent reflection
and transmission through the modeled opening, including plausible depth and
lighting in the visible space. Use a
coherent light environment for the façade, plants and ground. Compare the same
composition under sun and overcast in Cycles and GLSL when evaluating glazing
or shared scene lighting.

## Construction classification

[`outshine.architecture`](../../../lib/outshine/architecture/) owns the built
environment. `transport` fits networks and crossings. `buildings` fits
envelopes, foundations and building access. A station or covered bridge can use
both. Share construction types, physical materials and the contracts for ports,
support surfaces and swept clearances across the two packages. Terrain and
water supply base levels and take back the fitted contacts. Vegetation uses
the resulting surfaces and reserved volumes.

[Mounted indoor routes](../../../lib/outshine/architecture/mounted_indoor_routes.py)
show the shared boundary. They fit a building entrance to a usable outdoor
walking surface, check road and rail clearance and return the resulting apron
and passage geometry to the scene assembler.

Use stable Outshine identifiers for construction systems and their elements.
Keep use, construction system, element and construction phase independent. A
pedestrian route can cross the same masonry arch that supports a road, and
repair work can replace a single element without changing the arch type.

Use [ISO 12006-2](https://www.iso.org/standard/61753.html) for the classification
framework, [Uniclass](https://uniclass.thenbs.com/Download) for construction
terminology and [IFC 4.3 bridge and part types](https://ifc43-docs.standards.buildingsmart.org/IFC/RELEASE/IFC4x3/HTML/lexical/IfcBridgePartTypeEnum.htm)
for exchange names. Apply the [design profiles](../transport/README.md#design-references)
separately when inferring missing dimensions.

The [versioned catalog](../../../lib/outshine/architecture/data/construction-1.json)
separates physical materials from renderer surface names. The current recipes
cover reinforced-concrete slab decks, steel trusses, masonry vaults and
mineral-rendered façades. These are the types that the geometry recipes already
build. A type describes the fit selected by the generator. A finish describes
an element, and the carried route or building use stays in the original plan.
The generic rendered façade defines a finish even when the wall structure is unknown.

Use the mapped finish and colour when supplied for an element. Otherwise
start from its global construction type. Modern slab and truss systems use
concrete and steel respectively. A masonry arch retains masonry defaults.
Climate and elevation may influence the design. Keep historical region and
year comparisons in development fixtures.

The [Glade Arch fixture](../../../lib/tests/fixtures/infrastructure/central-park-glade-arch.json)
records sandstone portals and a brick vault from site evidence. The documented
1981 cast-stone baluster replacements apply to identified components. Use these
details only to evaluate the fixture.
Use numerical geometry checks and opened views to accept additional recipes.
[Restoration record](https://www.echonyc.com/~parks/books/bridges21.html)

## Surface and vegetation layers

Use the same generation methods worldwide. Each stage adds information or
visible detail to the supports produced by the previous stages.

Use one set of world defaults for support geometry, materials and plant
placement. Climate, elevation, slope, drainage and persistent moisture select
from those defaults. Use development evidence to improve the shared rules
and their response to local conditions. Keep unknown and explicitly excluded
cover distinct.

On the ordinary path, infer woodland from recurring growing-season water
deficit, warmth, local elevation, relief and slope. From the monthly weather
normals, carry snowfall into thaw and liquid supply through the same
bounded root-zone model used for low vegetation. Estimate effective mild days
and their mean temperature from the elevation-corrected monthly normals.
Weight unmet woodland demand and uptake by monthly growth activity.
Support seasonal woodland when winter recharge and deep rooting provide
sufficient growing-season uptake, while a high unmet share limits stocking.
Slope affects the assumed plant-available reserve, local hollows modify
supply, and solar exposure modifies demand. Compare relative terrain
heights on 140 m and 380 m probes. Consistent convexity marks exposed crests
where anchorage and soil storage can be shallow, especially on stony
supports. Concave ground can concentrate recharge and retain stands above
or beside open slopes. The rule estimates rooting from landform and
substrate. It carries no local geology, vegetation masks or disturbance
history into generation.
A world-space Earth-centred seed field varies canopy establishment
at landscape and patch scales. Strong heat, water and rooting support set a
smooth lower bound on stand density. Random variation can shape marginal
woodland and thin supported stands. Individual crown spacing and overlap
shape gaps within those stands. Trace the resulting threshold on a
geographic grid for rooted trees and fitted woodland supports. Within the
potential stand, Earth-centred fields with 82 m and 210 m cell spacing vary
the density of mature cohorts. At the same opening strength, the broadleaf
default retains more stems than the needleleaf default. This is a
representative pattern for unobserved stand history.
Increase mature stem density smoothly above the suitability threshold and
thin the spaced stand with stable ranks using the local stocking probability
`p`. A stand with full-density crown gap fraction `T` has an estimated
gap fraction `T**p` after thinning. Use that probability at each eligible
subpixel before filtering crown area into the regional and horizon material.
Weight the forest floor by visibility through the same gaps. For the shared
stand plan, derive growing-season light and litter from the planned crowns
and aggregate them over geographic footprints. Growing-season light
stays fixed as the renderer changes the representation of crowns.
Use one climate response for the broadleaf and needleleaf mixture at all
distances.
Favor needles in cool summers and in cool-to-mild dry temperate forests. Fitted water,
building and transport contacts still reserve their supports. Historical mask
and inventory replays use an explicitly selected development atlas.
[Paulsen and Körner on climatic treelines](../vegetation/forests/2014-paulsen-korner-treeline.pdf) ·
[Hubbert et al. on deep water access](../vegetation/forests/2001-hubbert-bedrock-water.pdf) ·
[Mapaure on forest–savanna topography and soils](https://doi.org/10.5897/IJBC12.071) ·
[Lydersen et al. on groups and openings](../vegetation/forests/2013-lydersen-tree-groups-and-gaps.pdf) ·
[Stephenson on climatic water deficit](https://doi.org/10.1046/j.1365-2699.1998.00233.x)

OSM describes mapped routes, buildings, infrastructure and hydrography. An OSM
`surface` tag can distinguish materials such as gravel, compacted soil or
paving stones. Vector tiles may only preserve paved versus unpaved. Use the
most specific supported tag where it applies to the generated feature and fit
the selected contacts. Use soil and geology surveys to test the substrate
recipes and botanical records to calibrate
plant recipes. Use textured neutral grey for exposed bedrock
and scree of unknown lithology. Give mineral soil and organic litter their
own response to composition, moisture and shade. With only an unpaved route
class, use local ground as the starting point for compacted tread and
shoulders. Keep pedestrian, structure and water reservations independent of
surface colour and plant suitability.

[OSM surface tags](https://wiki.openstreetmap.org/wiki/Key:surface) ·
[OpenMapTiles schema](https://openmaptiles.org/docs/schema/)

| Stage | Inputs and result |
|---|---|
| Base terrain and water | Derive continuous ground, banks, beds and natural drainage from elevation and mapped water. Publish a common height and water reference for infrastructure fitting. |
| Infrastructure and fitted contacts | Fit roads, bridges, structures, foundations and walkable levels to the base inputs. Apply cut, fill, approaches, banks and foundation contacts to the local terrain. Publish the solved walkable and wetted layers and their reservations. |
| Natural terrain refinement | Refine the continuous natural surface and bed within the fitted contacts. Use source evidence for contours and use the substrate, slope and drainage for shelves, hollows and sediment relief. Publish the refined ground and bed before placing discrete rocks. |
| Detached rocks and stones | Fit boulders, stones and scree to the refined support using lithology, weathering, slope and transport. Publish exposed faces and clearances for the next layers. |
| Natural materials | Resolve exposed bedrock and coarse debris, then the gravel, sand and fine mineral matrix. Add organic soil and litter where they can accumulate. Blend deposition, compaction, moisture and wet-to-dry boundaries. |
| Lichens and mosses | Use the same colonization rules on exposed bedrock, boulders, masonry, concrete and other suitable materials. Lichen crust changes colour, roughness and fine relief. Moss forms mats and cushions with geometry where it contributes visible silhouette or shadow. |
| Low vegetation | Add low rooted plants and ferns where rooting depth, shade and moisture allow. Add grasses and sedges, then taller herbaceous perennials. Attach submerged roots and holdfasts to the refined bed. Place free-floating cover on the fitted water surface. |
| Shrubs and trees | Place the larger growth forms on the final support. Establish coarse stand distribution, shade and litter before resolving the smaller forms. |

The first terrain pass establishes the natural setting. The contact pass uses
the solved infrastructure to finish local terrain. A bridge retains a separate
deck and the ground or stream below it. An embankment changes its adjacent
ground and a culvert preserves the connected watercourse. Later layers attach
to the resulting supports and respect their protected geometry and usage.

Recover terrain residuals from a finer elevation raster before placing
detached rocks and plants. Where raster cells are at most half the fitted
sample spacing, use up to 30 percent of that spacing for the residual, capped
at 2.5 m by default. Use the dataset's relief limit when it supplies one.
The same fitted contact fade protects roads, foundations and wetted edges.
Use curvature in both principal directions to weight shallow creases and
recesses on broken, sloping ground. Keep their positions world-anchored.

For thin detached slabs, sample tile-stable candidate positions and weight them
by local breaks in the elevation gradient and larger surrounding relief.
Smooth slopes have low suitability. Fit each slab below the solved ground at
its base and reserve the full footprint from routes, buildings and water.
Use the shared neutral rock finish where lithology is unknown. The Bear Rocks
survey serves as development evidence for slab proportions.

For free-floating freshwater plants, select growth forms from climate and
the inferred sheltered-water habitat inside the fitted still-water footprint.
Leave open water between patches and
subtract the shared infrastructure reservations. Place leaves and hanging roots
at the same tile-stable waterline anchors in both views. Use dated imagery
or surveys to calibrate typical floating-mat coverage in development.

For emergent stands, infer the community envelope from the solved shore,
depth, drainage and weather. The understory shares that envelope and uses its own root
constraints. Sample the fitted exposed bank and the shallow bed for species
that tolerate standing water. Reserve routes and other civil uses. Instance
exposed plant templates on the bank and split each submerged shoot at the
fitted water level for above- and below-water views.
As shoot geometry fades in the distance, carry the mixtures of live and
standing dry material into the projected bank cover using the same procedural
envelope and patch field. Dense mats contribute reflected colour at the
support while their leaves are still visible as geometry.
Continue this reflectance field through the fitted natural footpath
shoulder. Use the same shoulder weight as the mineral surface blend to
fade it toward the worn tread. Retain civil reservations for geometry and
for the surfaces that receive the finish.

Linux owns natural terrain and bed refinement in Python under
[#2699](https://github.com/Weichwolf/outshine/issues/2699). The Mac OSM
package publishes engineered supports, wetted contacts and reservations.
The world composer passes the refined surface to rock placement, material
assignment and vegetation. Substrate evidence informs the shape from the
start, and coarse canopy information informs the smaller plants. All 300
sites receive an individual acceptance verdict. The corpus includes 240
development sites and 60 independent holdouts. La Digue and the steep Kakum
Forest Trail are initial development cases.

Where a registered photograph resolves a natural waterline more closely
than the mapped contour, fit the traced segment into the same coastal
footprint before assembling the bank and bed. Join it to the mapped ends
gradually. A coastal survey view may select a trace with a level in the
survey datum. Keep civil reservations and allow an observed retreat to
expose unpaved walking surfaces. Carry the sand
classification across areas that meet the previous sand edge and derive
wetness from the resulting contact. Preserve source registration and tide
uncertainty with the trace.

Where a bare-earth survey covers a mapped tidal envelope, contour the
survey at the fitted stage in the shared vertical datum. Expose surveyed
ground above the stage within that envelope. Interpolate across valid
survey cells and retain mapped coverage at survey gaps and beyond the
window. Apply coarse bay elevations and any finer window to the shared
terrain sampler. Ground cover and vegetation consult the solved water
plan before using their habitat priors on exposed support.

Where an ordinary footway crosses mapped sand without a specified surface,
the sand remains the walking support. Fit explicit paving, sidewalks and
crossings using their route evidence.

At La Digue, the public Seychelles DTM cache supplies the relative shape
of the low coastal shelf where the coarse DEM spreads inland heights across
the beach. Decode the pinned grayscale window, smooth the quantized values
and apply an explicit elevation calibration. Extend only the low shelf into
the short gap between the survey mask and the fitted shoreline. Feather the
edge of the rectangular window into the coarse terrain separately. Feed this
height estimate into the common terrain source so paths, rocks and vegetation
fit the same surface. Continue to use the original level and bed inputs.

Register aerial photographs with shoreline landmarks to measure typical
block sizes, spacing, orientation and exposed height. Use those statistics
to calibrate the shared coastal block distribution. Fit procedurally sampled
blocks to the solved land or bed and protect mapped routes. Use the fitted
water surface for the wave-washed material band. Record registration
uncertainty and separate visible dimensions from inferred burial and shape.

Select a beach sediment recipe where the mapping and photographs establish
the exposed material. Use placed grain and microrelief for loose and
compacted sand. Grade into adjacent soil at the landward margin with a
width that varies over the beach. Derive the wet sand band from the fitted
water contact and reserve engineered surfaces. Keep the band visible in
aerial comparisons by covering a larger area as the view rises.

On a surveyed sandy restinga lagoon margin, place native creepers and
rhizomatous sedges in patchy cover above the highest fitted runup. Follow
the solved support along the full length of each runner. Keep exposed
sand between patches and reduce the density landward of the shore.
Use botanical records for eligible species and the dated shore photograph
for visible scale and cover.

Use photo-constrained coastal growth bands to refine the coarse woodland
edge when beach vegetation occupies narrow pockets between rock and sand.
Trace shrub and palm rooting areas separately. Fit roots to dry solved
ground after removing the water, active path and rock footprints. Short
crowns must clear the path. An elevated palm crown can extend beyond its
rooting patch where its stipe and low fronds clear travel. Retain the
regional woodland outside the observed fringe.

Use shared habitat rules to resolve the woodland prior on coastal
scrub, heath and open shores. Place low crowns on the solved near and regional
ground with the same deterministic sites. Reserve the fitted beach, water and
route contacts and filter the same patch field into distant terrain reflectance.
Blend fine near-ground sampling into the regional field and retain bare shore
and rock contacts. Use inventories and dated ground and aerial photographs to
calibrate the shared recipes for habitat suitability, stature and cover.

Use quality-screened fractional cover to calibrate patch density in development.
Weight green and bare estimates by observation confidence and compare the
fractions across habitat types. Evaluate the same procedural world-space field
for rooted plants and filtered reflectance. Preserve solved water, beaches and
route reservations. Interpret the bare fraction as the exposure of the local
substrate.

Use lithology and mapped rocky shore to bound inferred granite blocks.
Keep their sites in world coordinates and assign each site to one solved
near or regional support. Fit the base to the ground and to the same
shallow bed used by the water surface where the block spans the shoreline.
Preserve travel and deeper water reservations. Resolve rounded sheets,
fractures and rock roughness at their visible scales. Use tidal height and
exposure to place orange crust above the wash zone where local evidence
supports it.

Carry the parent granite across the mapped rock platform on the fitted
terrain. Feather its contribution into adjoining natural soil. Keep
mapped sand and fitted paths on their own material supports. Apply
tidally constrained lichen to the granite contribution inside the blend,
so it recedes with the exposed rock.

Where surveys document jointed coastal granite, vary the fitted bedrock
with intermittent sheet recesses and intersecting fracture sets. Sample
the same geographic field on the local and regional mesh before rocks
and roots attach. Preserve the elevation of the fitted shoreline and
fade the recesses into sand, travel surfaces and terrain joins.

For mapped low coastal woodland, use the community's overstory stature
and cover to thin and scale the same mature cohort in near and far views.
Root the shrub layer on the finished woodland surface and extend its
filtered appearance between the retained tree crowns. Compare the exposed
silhouette from a matched shore-level camera. Use separate field evidence
for named species and individual trees.

Infer tidal woodland from climate, exposure, inundation and the fitted
coastal water and creek geometry. Use mangrove inventories during development
to check the resulting distribution and patch sizes. Keep the mapped channels
open and use solved ground and bed query positions for the root contacts.
[Global Mangrove Watch 2020 v4.0.19](https://doi.org/10.5281/zenodo.12756047)

At each planting anchor, select a native species form where the atlas supports an
installed recipe. Use generic stilt-rooted or aerating-root forms where
the regional recipe is missing. Ground the trunk and individual root
feet on solved sediment. Reserve routes, structures and mapped open
water with clearance for both roots and crowns. Share anchors across
local meshes and regional crowns. Adjacent coherent tree cover can
fill gaps in the mapped coastal woodland.

In coherent mapped mangrove stands with native loop-root mangroves and
no native `Rhizophora apiculata`, add a denser recruitment cohort. Use
independent species and spacing ranks inside that footprint. Fit both
the primary stilt-root feet and the secondary forks to solved sediment.
These defaults estimate stand structure from mapped cover and native
ranges. Plot observations refine the mixture where available.

Use a higher establishment rate and closer stem spacing inside coherent
stilt-rooted thickets. The denser cohort shares the same positions and
species across camera scales. Root and crown clearance reserve fitted
water, the visible footprint of pinned open-water observations and a
narrow margin around mapped open channel axes. The observations supply
horizontal plant exclusion. The water fit supplies the levels and
surface geometry. Use three-dimensional observer distance when choosing
local crown and root detail, including for overhead imagery.

Blend dark organic sediment and leaf fragments into fitted natural
ground under mapped mangroves. Use a signed metric distance to the
mapped margin and world-anchored variation inside it. Preserve the
underlying material through the transition and keep fitted channel
banks, beds and infrastructure in their own surface recipes. The
mangrove footprint supplies a damp-floor prior. The shared water fit
supplies inundation and shoreline contacts.

Infer herbaceous wetlands from drainage, water level, inundation and climate.
Fitted water, roads, buildings and wooded cover reserve their own surfaces.
Sample seeded patches of short sward and taller graminoids. Use the same
geographic field for plant density and unresolved reflectance. Fit roots and
crown clearance to the solved ground and vary stature and dead foliage by
season and local conditions.

Use coherent tree-cover patches as independent woodland evidence in the
Pantanal and Humid Chaco floodplain profiles. Broad wetland and swamp
polygons can contain these patches. Reserve explicit open marsh, fitted
water, structures and low-crown clearance along roads. Vary tree stature
and packing within the supported patches. Reuse the same mature anchors
and crown plans at ground level and in regional views, and check extent
and stature against dated aerial data.

Resolve exposed ground to the same physical soil recipe on local and
regional meshes. Keep geological and engineered surface assignments in
the support pass. For the open floodplain, filter dry grass, shrub and
marsh reflectance in one geographic field over the common sediment.
Filter woodland litter in the same field. Blend aggregate canopy
reflectance into the mapped tree cover as projected crowns become too
small to resolve groups of leaves. Sample the field on both meshes and
preserve the fitted road and water contacts.

Infer coherent grass and shrub openings from drainage, exposure, available
rooting material and seeded stand dynamics. Share the same openings across
local and regional canopy, recruitment, exposed ground and low vegetation.
Place grasses and low shrubs on solved soil and keep their full footprints
clear of routes, structures and water.

Apply mapped dominant tree groups to the shared anchors where compatible
forms exist. Keep the procedural stature distribution when the source has
no height measurements. Use independently dated, sustained canopy loss
to open both local and regional woodland after the detection month while
protecting independently inventoried stands. Treat the early-regrowth
window as a procedural prior and keep it distinct from the composition map.

Where regional succession evidence supports young conifers above scrub,
use reliable canopy returns to constrain both cohorts on the same site
grid. Increase the conifer share smoothly over the locally selected
height interval. Keep one spacing and clearance pass for both cohorts.
Record the conifer taxon as a representative recipe and the individual
form assignments as inferred.

Use disturbance evidence for concentrations of deadwood. Date the
disturbance and bound its footprint, then fit old root collars to the
solved soil. Reserve fitted routes, water and structures. Keep exposed
weathered fibres, remaining bark and fractured faces distinct. A field
photograph can constrain form and condition while leaving individual
locations and density inferred.

Use documented blowdown directions to constrain trunk bearings within
each disturbed reach. Fit the tapered underside to the sampled slope
with a straight axis and reject placements with large unsupported gaps.
Check the full trunk footprint against the fitted paths and other
reserved supports. Compare overlapping camera stations to check that
the same supported trunks carry through the scene.

Combine optically visible ground with geometrically aligned canopy
height evidence to bound low-cover openings. Retain the unassessed
shadow and taller-canopy areas and protect field inventories. Use the
assessed fractions for a mix of grasses and low broadleaf herbs on solved
ground. Carry that same mixture into filtered reflectance and reserve
paths, buildings and water. Exact species and the location of individual
plants remain inferred.

For both mapped and inferred woodland, exclude stem anchors from the
full at-grade road and path footprints plus a 0.6 m root-collar margin.
Use the route width resolver shared with the terrain. Keep the woodland
floor up to the tread and apply the same stem rule to local trees and
regional crowns.

Use the Hawaiʻi wet-cliff surveys to calibrate exposed shrub stature and
fern-mat cover for the shared wet-cliff recipes. Infer eligible soil pockets
and canopy openings from the local terrain, moisture and exposure. Use
arching, repeatedly forked fronds for ʻuluhe and low, spreading forms for
ʻōhiʻa where their recipe conditions apply. Share branch scaffolds across
detail levels. Vary the mixture in world-space patches and clear fitted
paths with the full foliage footprint.

For open dry ground, interpolate relief strength over geographic atlas
cells. Desert and xeric shrubland retain the full strength. Dry open
grasslands and the Eurasian steppe use two thirds. Use the same height
field and tessellation lattice across adjoining ground, sand and grass
roles. Add metre-scale sediment hummocks and align shallow runoff hollows
with the local fall line. Fade the displacement into steep faces and
fitted route, water and foundation contacts. The shoulder fade width
varies with a world-anchored field. Existing erosion scarps, dry pans and
specialized coastal relief retain their own geometry. Reserve the observed
wet sand apron where a coastal sediment profile defines it. Dated views of the
Wadi Rum tracks and the Saikhan approach constrain the shape and scale of
the shoulders qualitatively. [Wadi Rum field photograph](https://commons.wikimedia.org/wiki/File:Wadi_Rum_BW_10.JPG) · [Saikhan field photograph](https://commons.wikimedia.org/wiki/File:Dirt_Road_in_Mongolia.JPG)

Use paired wear on source-derived earth tracks where the mapped width
supports two wheel lanes. Keep explicit gravel and constructed finishes.
Sample the same world-space pressure, shoulder and regrowth fields on local
and regional fitted planes. Material boundaries subdivide those planes
without displacing them. Grass returns through the material on the margins
and unworn centre while placement keeps the traversable surface clear.
The near and regional cover maps both respect the wheel-wear mask.

Estimate the slope from one-sided height differences at 0.8 m along both
horizontal axes. Taper each sample's weight over 0.35 m from the support
boundary and normalize by the available weight. A sample entering a gap
reaches zero smoothly while the remaining supported side supplies the
grade. This keeps the runoff pattern continuous at the fitted shoulder.

Keep a coarse dry relief surface across the loaded terrain support. Classify
contact faces before assigning heights. Bisect long faces that straddle a
reservation on their fitted plane, then displace eligible child faces.
Test unreserved edge midpoints and face centres against the same height
field. Use up to two passes with a 22 mm error threshold. A face with an
edge already marked for subdivision defers its centre test. Reuse vertex
heights and inherit contact classifications where the parent face is
wholly covered or disjoint. The cuts and atlas weights follow the world
support.

Start the finer dry relief with a 2.44 m geographic lattice. Compare the correction
at the edge midpoints, cell centre and four quadrant centres with the
linear surface from the cell corners. Evaluate both diagonal orientations
for interior probes. The quadrant centres detect narrow hollows between
the edge midpoints and cell centre. Split in both axes when the residual
exceeds `max(0.009 m, 0.75 * h / (2 * f))`, where `h` is the camera height
above the support and `f` is the focal length in pixels. At walking height
this gives overlapping full-strength cells the same refinement threshold.
Bound the fine correction to 16 mm from the coarse surface and include its
outer fade when measuring the residual. Reuse the probes on the finest
lattice and limit subdivision to four halvings. Node the cuts against the
fitted terrain and its material boundaries. Omit this stage when the entire
16 mm bound projects below 0.75 px in the altitude estimate. Measure the
resulting error in the camera frustum and in moving views.

Build one contact footprint, fitted-height sampler and cut lattice for
the adjoining dry-ground material meshes on the same support. Beach
ground and sand also share their fitted support, so the contact fade
follows the surveyed habitat and protected shore edges across both
materials. Keep the existing material boundaries when applying the cuts.

The terrain reservation uses suspended walking deck faces identified by
the contact pass. Remove an identified cap from the terrain reservation
when the fitted ground triangles plus the recipe's maximum rise fit below
its soffit. Retain the lower route and bearings as ground contacts. This
allows independent ground relief under the span and preserves the fitted
approaches and deck geometry.

Use a shared ground and forest-floor surface for conifer relief. Use
the inferred canopy field to supply the forest-floor weight and interpolate
across canopy boundaries. Share the
same adaptive subdivision across the ground materials. Keep the fitted
shore and route contacts and the separately resolved substrates in the
ground reservation.

Forest floors choose subdivisions from the sampled height error on the
geographic lattice. At walking height the target residual is 6 mm.
Measure it on the underlying field before applying the outer coverage
fade. Independently framed cameras can then use the same subdivisions
and heights in the full-strength portions of their overlapping windows.
The outer ring fades the difference between the fine and coarse relief.

Mapped weathered slab lava takes precedence over general woodland relief
on the same support. A world-anchored lobe field raises broad shelves.
Selected portions of the lobe margins cut narrow hollows. The same field
locates the exposed basalt blend. The flow boundary gates both coarse and
fine displacement. Route, building and water contacts still use their
fitted elevations.
[Aokigahara morphology and map scale](../terrain/2004-takahashi-aokigahara-lava.md)

On exposed blocky lava, use the mapped flow and open cover to fit broken
lobes and narrow hollows into the shared terrain. Fade this relief into
fitted contacts and neighbouring cover. Fit loose fragments and plants
afterwards so they inherit the same support.
[Bonito flow morphology](https://www.nps.gov/articles/nps-geodiversity-atlas-sunset-crater-volcano-national-monument-arizona.htm)

On wooded slab lava, nest the thin moss layer inside the basalt fraction.
Weight colony patches by persistent moisture, the fitted surface normal
and shelter inside woodland. Use the fitted tread boundary to fade nearby
cover before the tread. The same position-dependent weights and material
apply to both reference renderers.
[Aokigahara forest floor evidence](../vegetation/botany/1965-tohyama-fuji-lava-forest.md)
The coarse field is sampled on the fitted triangles across the loaded
woodland support. Check the interpolated height at edge midpoints and
face centres. In one pass, bisect eligible edges with a residual above
28 mm. For a face centre above the same tolerance, bisect its longest
eligible edge. Share each midpoint across material seams.
Canonicalize near-coincident projected vertices on a micrometre grid in
XYZ before bisection so independently evaluated cuts share the same edge.
Keep the fitted vertices of any parent face that crosses a reservation.
A 10 µm tolerance accounts for geometric rounding when classifying the
faces. The height field measures the true clearance to the reservation.
At each cut, interpolate the two height fields through the same parent
before blending them. Aerial views may use a larger fine-scale error
allowance from projection.

Along unpaved paths through broadleaf woodland, sample crossfall on each
forest shoulder from the fitted parent surface. Shape shallow eroded
pockets on the rising side and low deposits on suitable falling slopes.
Use the along-trail grade as a runoff proxy on both sides of steep treads.
Anchor their variation to the mapped trail edge and use the litter field
to vary deposition. Fade the relief into the fitted tread and other
protected contacts. Plant placement consumes the refined soil surface.

Add centimetre-scale, world-anchored height variation where the local
terrain data lack fine detail. Subdivide shared edges by height error and
fade the inferred relief into native surveyed surfaces and reservations.
When a native residual is enabled, the spacing of the measured raster
determines the available refinement between fitted lattice vertices.
Use the measured relief to replace inferred lava lobes where fine native
coverage supplies their scale.
Use registered waterline observations where available. By default, sample
long natural shoreline segments every 1.5 m near the loaded terrain.
Estimate bank grade `s` from the landward elevation. With world-anchored
height variation `h`, offset the waterline along the bank normal by
`-D * m * tanh(h / (s * D))`, where `D` is 1.2 m and `m`
eases to zero at mapped vertices, civil contacts and the refinement boundary.
Keep fitted levels and connections between water bodies. Use the same
contour for land, bed, water, dampness and wave runup.

On surveyed shallow banks, sample the terrain elevation at the mapped
rim and compare it with the fitted water level. Scale the landward
correction reach with that offset and the natural bank grade. This keeps
the measured shelves and incisions outside the contact strip. Fade in the
survey response with coverage at both the bank and rim and hand steep
survey profiles back to the cliff treatment. Retain the existing
submerged-bank lift and the fitted controls.

For a mapped intermittent channel with only an estimated flat stage,
check the bank against the terrain elevations. If the mapped envelope
would pull the terrain down farther than the natural bank grade over the
14 m grading strip, intersect the envelope with the terrain contour at
the estimated stage plus 1 m of DEM tolerance. Keep unmapped elevations
and fitted flow profiles out of this inference.

For a dated dry observation on a mapped intermittent channel, apply
`dry_channel_footprints` to the fitted water plan. Scope each observation
to the source ID, water class and geographic area supported by the
evidence. Retain the fitted level and flow profile on each remaining
wetted part. Ground, shore optics and aquatic placement consume this
wet extent for the scenario.

Where mapped beach sand approaches a natural waterline across a low bank,
join short gaps before fitting materials and placing vegetation. Trace the
connection across the bank. Limit the inference to 6 m and require a
gentle grade and a surface within 1 m of the fitted water level. Keep
mapped rock, wetland, surveyed cover and civil contacts on their own
supports. Wet sand then varies in reflectance and roughness across one
substrate from the dry beach to the waterline.

Along an ordinary natural bank, use the distance to the fitted waterline
and the ground height above the local water level to fade dampness into
the surrounding soil, gravel, sand and exposed rock. Scale the existing
reflectance and roughness through the same mask in GLSL and Blender so local
material detail remains visible. Run this default on all fitted natural banks
independently of authored sand and mineral profiles. Apply those profiles
over the damp substrate where their mapped weights are present. Limit the
default to supported ground and respect protected civil contacts.
[Soil moisture and reflectance](https://doi.org/10.2136/sssaj2002.7220)

Refine shallow soft beds before evaluating their optical depth and rock or
plant attachment. Use mapped sand on reef flats and a smaller sediment
prior for inferred beds of still lakes and ponds. Infer low rolls from a
world-anchored field warped along the fitted coast. Fade the displacement
into the shoreline, deeper bed and protected contacts. Surveyed beds,
charted channels and separately modelled rocky beds retain their own depth
procedures. Split neighboring triangles at shared edges on a world-aligned
lattice. Both renderers and plant placement use the resulting triangles.
Coastal block contacts and the shallow transmission proxy evaluate the
same continuous depth field. [Field observations of coastal sediment](../water/2007-usgs-sax04-bedforms-excerpt.pdf)

For a still-water bed without a mapped depth profile, select its two
additional subdivisions using diffuse attenuation. For each candidate face,
bound the smallest depth from the centroid's shore distance minus the face
radius, then allow for the maximum sediment uplift. If the least attenuated
RGB channel passes less than 8% of the surface irradiance at that depth,
retain the base triangles. The finer subdivision needs 27%. This fixed
world-space rule gives overlapping views the same topology and leaves the
continuous contact field and coarse bed coverage intact. Mapped lagoons
use their own depth evidence. Retain both subdivisions across the mapped
sand and its softly weighted margins to resolve the change in bed slope.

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
[Interface review #2580](https://github.com/Weichwolf/outshine/pull/2580)

Fit moss on a standing tree to the emitted triangles of the lower bole
and root collar. Set its height range from the local soil contact. Embed
each patch rim and leave irregular spaces of exposed bark. Use the same
moss detail on nearby forest floor supports and preserve the walked tread.

Derive default coverage, size and seasonal ranges from climate, elevation
and the fitted water regime. Adjust them for drainage, slope, exposure, shade
and rooting suitability. Use growth forms where the shared recipes support
only a habitat, and select named taxa where their recipe conditions apply.
Blend environmental gradients at their physical scale. Preserve fitted
construction and water boundaries and procedural erosion contacts.

Use the common meadow generator on suitable open ground. Vary the share of
grasses, sedges, herbs, seed heads and litter with climate, exposure and
season. Mix common species with less frequent associates in patches that respond
to moisture, light and rooting conditions. Check that species richness and relative
abundance are plausible at the sampling scale of the reference. Preserve the
patch structure, characteristic colour and openings as individual plants
become unresolved. Favor fuller cover where growth is plausible. Use sparse
tufts on dry, mobile or shallow support as conditions warrant. Use a woodland
moss default where a regional mat profile is absent. Use the same lichen and
bryophyte suitability rules on exposed bedrock, fixed blocks, masonry and
structural concrete. Keep crustose lichen and attached moss as separate
surface weights. Start from recurring biome moisture and concentrate moss
in woodland shelter, near fitted inland water and beside the soil contact
of detached blocks. Modulate coverage by orientation, susceptibility and
trail clearance. Use the solved water level to fade terrestrial bryophytes.
Anchor both patterns in world coordinates, including elevation on vertical
supports. Known bare or mobile substrate, fitted waters and
active travel surfaces constrain the relevant growth forms even when
regional data is missing. Check these defaults at the same camera positions
with and without regional inputs.

Use one procedural field for the default open grass and herb layer. A
latitude-based climate prior and lapse rate give a first estimate of growing
conditions. Refine it with elevation, slope, hollows and the fitted water
margin. Season shifts the amount of standing straw at the same roots. The near
layer places grasses, seed heads and broadleaf herbs within the fitted road,
water and building constraints. Use the same field for the unresolved
fraction of vegetation. For expected root density λ, projected
plant area A and geometric share g, blend the weighted foliage colour
with opacity `1 - exp(-λ · A · (1 - g))`. Compute the geometry share from
the height and distance of the view.

On nearby detached blocks, use dense moss cover to raise shallow lobes
along the shared vertex normals. Fade toward the soil contact, sparse
colonies and the material-only distance range. Use closest approach along
the pinned walk so relief stays fixed between its camera stations. Carry
the lichen and moss weights on the same closed triangle topology.

On fitted retaining walls, sample the face more closely near the solved
waterline while preserving the crest and face plane. Keep the thin contact
film, pale deposits and suitable splash-zone moss independent. Measure
vertical runoff from the crest of the same connected column. Use the
retaining face's own water contact so elevated masonry stays outside the
waterline bands.

Fit thicker bryophyte cushions to dry, stable ledges on humid inland rock
banks. Use the same geographic patch field on the soil and nearby block
tops. Sample each mat on its own emitted support and let its irregular rim
sink into it. Reserve the full plan footprint outside fitted water, paths
and structures. Use mapped basalt banks to select the first regional
profile and leave the positions and species inferred.

On mapped basalt banks, keep the surveyed bank profile as the coarse
support. Redistribute its steep sections into warped lava ledges and
risers at a finer scale. Use absolute elevation and geographic variation
to place the ledges. Fade the relief at the shoreline and infrastructure
contacts. Keep each modified dry point above the fitted water level. Subdivide
the common support where interpolation misses the ledge shape. Fit
blocks and vegetation after this stage. Let a new shelf inherit exposed
basalt where the parent bank is steep, even if the shelf itself is flat.

Use sheltered, exposed mats as a rooting proxy for small rock ferns.
Cast toward the emitted support from outside the stone and project the
individual stalks onto the nearby faces. Keep the whole frond clear of
the host rock, nearby blocks, ground and protected routes. Seed each
colony from the support identity so camera movement preserves the roots.
Use named taxa when the local evidence supports an identification.

On mapped open grass, sample a common world-space field for grass coverage
and the fraction of standing dry blades. Use the same fractions for near
geometry and the filtered mixture of soil and grass reflectance. Phase the
temperate default by hemisphere and use regional green-up and curing when
supported. Where no regional landscape recipe applies, use classified grass
cover with climate-based density and curing, and retain the fitted substrate
in the uncovered share. A registered vegetation fraction can refine local
placement and material coverage, including openings within coarse built-up
cells. Reserve fitted travel surfaces and buildings. Rain, grazing and
disturbance can shift actual timing and coverage.
[Seasonal open grass references](../field-observations.md#vegetation)

Seat the outer vertices of a moss mat below the sampled support. Vary both
the shape of the colony and the width of its living fringe. Use the same
fringe to taper thickness and expose the litter or bark below. Bound the
whole template by its reserved radius and preserve the seed across views.

Infer woodland from the shared habitat field with engineered clearances and
water reservations. Sample coherent stand patches and vary their stature,
density and openings. Keep low coastal scrub where exposure and rooting
conditions favor it. Use tree-cover and botanical records to calibrate
stand statistics and plant mixtures during development.

In suitable cool conifer habitats, select Scots pine, Norway spruce or
another available form using the authored recipe limits. Use the same
candidate positions and species selection for trunks and regional crowns.
The Scots pine recipe uses paired needles and a more open mature crown
above a longer clear stem. Use narrow, tapered needle silhouettes around
successive growth windows on the twigs and retain physical needle pairs
where their length resolves. Select the view detail from the projected needle
length at the nearest crown extent. Preserve crown openings in the coarse stand.
The bark transitions from deep basal fissures and weathered plates to
thinner, warmer upper flakes. Compute the blend from each bole's own height
and carry it through rooted, instanced and regional meshes for both renderers.
[Scots pine morphology](https://forest.jrc.ec.europa.eu/en/european-atlas/qr-trees/scots-pine/)
· [Scots pine needle dimensions](https://doi.org/10.3390/f12040396)
· [Oulanka forest types](https://julkaisut.metsa.fi/wp-content/uploads/sites/2/2021/06/land-of-nps-by-photos.pdf)

Jeffrey pine uses the same shoot representation with longer needles in
fascicles of three. At intermediate scales, group the needles into short,
tapered silhouettes around each twig. Choose detail by the maximum apparent
needle length along the camera path, using the height, width and nearest
extent of the crown. Apply the same rule in local and regional geometry.
Compare visible leaf area across consecutive representations in side,
oblique and overhead projections.
[Jeffrey pine needles and fascicles](https://worldfloraonline.org/taxon/wfo-0000481099)

Norway spruce uses short, four-sided needles inserted singly around the shoot.
Share the tapered shoot representation with Scots pine and keep spruce's own
needle dimensions, branch habit, and coverage across view distances.
Young spruce carries foliage low around the stem. Mature templates keep an open
lower bole, drooping lower limbs, and ascending upper limbs.
[Norway spruce morphology](https://forest.jrc.ec.europa.eu/media/atlas/Picea_abies.pdf)
· [Norway spruce shoot](https://commons.wikimedia.org/wiki/File:Picea_abies_shoot_with_buds,_Sogndal,_Norway.jpg)

For wind-shaped red spruce, sample climate at each candidate's elevation.
Give full weight to warmest-month means of 12–18 °C and taper to zero at
8 and 23 °C. Ramp moisture weight from zero at an annual water balance
of 0.4 to full weight at 0.7. These are design assumptions for selecting
a growth form, not measured range limits. Favor ridges with local relief
and low upwind shelter. Use a long-term westerly default with world-space
variation in lee direction. Fit roots to the solved ground and reserve the
full crown around routes, water and buildings. Reuse the same placement,
stature and heading as foliage detail changes.
[US Forest Service red spruce silvics](https://www.srs.fs.usda.gov/pubs/misc/ag_654/volume_1/picea/rubens.htm) ·
[NOAA prevailing winds](https://oceanservice.noaa.gov/education/tutorial_currents/04currents2.html)

Within supported boreal forest, estimate shelter from nearby canopy anchors.
Combine it with stable metre-scale patches to retain drier openings among
larger moss colonies and dwarf shrubs. Atlas native ranges constrain bilberry
and lingonberry selection. Root the shrubs on the fitted forest floor with
clearance for their full spread from protected surfaces. Reduce their density
along the tread and retain generic understory where the native records do not
support the regional recipes. Modulate the continuous moss and litter response
with the same shelter field and fade the moss at the fitted trail edge.
[Oulanka boreal field plots](../vegetation/ecography/2021-vaisanen-oulanka-boreal-floor.pdf)

In moist Guinean forest, add a patchy layer of young broadleaf stems between
the low ground layer and the mature canopy. Use mapped forest cover and the
ecoregion to limit the profile. The Kakum plots constrain candidate abundance
and size classes. Terrain support, adult stem clearance and reservations
determine which candidates can root. Keep the entire juvenile crown clear
of the route and reuse the same stem positions as leaf detail changes.
[Kakum stand inventory](https://ir.ucc.edu.gh/xmlui/bitstream/handle/123456789/5237/composition%20and%20stand%20structure%20of%20a%20tropical%20moist.pdf?sequence=1)

In supported Guinean woodland, use native-range evidence for the strap-frond
epiphyte *Asplenium africanum*. Distribute tufted fronds on selected mature
boles. Fit petioles to the emitted bark triangles and check the full frond
envelope against bark, terrain and route reservations. The Kakum inventory
supports epiphytic ferns at park scale. Use the flora for frond morphology
and the dated bole photo for scale and relationships among the host and its
attached plants. [Kakum inventory](https://reddsis.fcghana.org/admin/controller/consultations/2019%20-%20Kakum%20HIA%20-%20Implementation%20and%20Monitoring%20report.pdf#page=43)
· [Kew flora](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:17038780-1/general-information)

Where wetland inventories distinguish open fens and wooded swamps, preserve
both classes. Combine them with the native range of black spruce and leatherleaf.
Keep fens sparse in trees, use more and taller spruce in suitable swamp
patches, and alternate low evergreen shrubs with graminoid and peat cover.
Sample the same world-anchored moisture patches for ground colour and plant
density. Root plants on the fitted surfaces and reserve the path and water.
Documented hydrographic polygons can fill gaps in mapped water. Pass the
supplement through the common water solver before terrain and crossing contacts.
Each `water_inventory_footprints` record carries a geographic Polygon or
MultiPolygon, a stable source ID, a water class and source provenance. Fit the
level from the complete regional footprint where DEM coverage permits.
[Ontario wetland inventory](https://data.ontario.ca/en/dataset/wetlands)
· [Ontario Hydro Network](https://data.ontario.ca/en/dataset/ontario-hydro-network-waterbody)
· [Black spruce silvics](https://research.fs.usda.gov/silvics/black-spruce)
· [Leatherleaf flora](https://efloras.org/florataxon.aspx?flora_id=1&taxon_id=220002665)

Where aligned surface and bare-earth surveys cover woodland, derive the
height above ground in their shared vertical datum. Aggregate returns at
stand scale and apply the observed height and cover to the appropriate
growth forms. Keep the tall-canopy returns and clearings identifiable. Fit
the generated roots to the final terrain and its use reservations.

For generic woodland stems and saplings, use native terrain surveys with
cell spacing up to 1.5 m to distinguish rock faces from ledges. On a 1.75 m
ring, find the 90° sector with the smallest maximum rise or drop from the
stem. Thin candidates before spacing as the rise or drop across that
sector exceeds the root-zone allowance. Weight the decision by survey
coverage and seed it in geographic coordinates. Use the same eligible
mature sites near the camera and farther away.

A pinned raster of heights above ground can supply the same stand inputs on
its native grid. Apply the selected height band within the observation
footprint and respect the exposed rock, shore and route reserves. Keep
the source and acquisition date distinct from inferred stems and species.

For a captured walk, `vegetation_detail_path_m` records the solved camera
stations in the source frame's east, north and datum-relative up metres.
Use the complete sequence at every replay station. Saplings use the closest
three-dimensional approach along the path for individual leaf detail and
the outer vegetation fade. This keeps plant poses and geometry groups
stable during a replay and retains detailed leaves beside later stations.

Where the survey supplies point returns, verify the vertical datum against
ground-classified points before subtracting the bare-earth surface at each
return. Limit the inference to stable grades and a supported height band.
Aggregate elevated first returns by local density, their share of first
returns and their mean height. This constrains patch placement and stature.
An independently corroborated footprint can add that finer evidence to a
regional canopy grid. Feather its contribution at the boundary. Species
and exact stem positions remain inferred.

### Surface handoff

- **Identity and contact.** Identify each solved support by its stable
  semantic surface ID and return contact position in metres, outward normal
  and substrate recipe ID. Preserve the identity and local coordinates across
  camera origins, overlapping tiles and retessellation. A wall, a bridge
  underside and the ground below are distinct supports. Attach patches or
  individuals to the declared support and resolve the contact on its solved
  geometry. Use the producer's contact tolerance and record it in the case.
- **Suitability and restrictions.** Resolve a local susceptibility override
  first, then a versioned material default, then a conservative habitat
  fallback when the exposed support and its use are known. Zero means
  explicitly unsuitable. Missing values remain identifiable as inferred.
  Preserve reserved pedestrian, vehicle, opening and drainage volumes as hard
  constraints. Ordinary traffic and maintenance can also limit density
  outside those reserves. Rooted growth requires rooting material or a
  suitable crevice. The fallback for unknown finish permits sparse thin cover
  where use and exposure allow it. Where clearance is unknown, retain the
  clearway for growth that would obstruct it.
- **Site conditions and weather.** Build persistent coverage from recurring
  moisture, drainage, shade, season and disturbance. Resolve current surface
  wetness from the scenario and apply it to reflectance, roughness and water
  response. Use the same placements and coverage identities when changing
  weather at a fixed site and season. Both renderers consume the same
  surface response and scene-linear lighting inputs with declared exposure.

### Composition acceptance

Compare Silfra basalt, a damp retaining wall beside a used route and a dry
rock control. Pin reference date, sources, recipes, seed, camera, weather
and exposure. Record what the photos constrain. Check silhouette, slopes,
contacts and access before visible material and plant details. Keep cases
open when a dominant form or contact misses the evidence.

For landscape, vegetation and major material changes, review the same area
at eye level, during a low oblique flight (typically 30–80 m above ground),
and from a higher aerial view (typically 150–400 m). Adapt the camera to
the scale and relief of the scene. Include built features and their natural
contacts where present. Compare geographic cover fractions, patch sizes and
openings from the air. Use a continuous camera move to check for bare bands,
popping, sliding, repeated motifs and lost canopy silhouettes. Check that
material grain, wet boundaries and growth on built surfaces hold up at
walking height. Repeat major improvements at independent sites with similar
conditions.

### Multiscale aerial comparison

Pin a dated, georeferenced aerial or satellite image and at least two
overlapping camera footprints where coverage permits. Use the smaller
footprint for small patches and contact edges and the wider footprint for
stand continuity, exposed substrate and shoreline layout. Record the
image digest, capture date or date range, CRS, bounds, native ground
sample distance, camera, datum and observable class limits. Keep the
original imagery in the reference cache and the recipe and receipt in the
fixture. Use an independent holdout for evaluation of fitted parameters.

Keep the registered image and its spatial measurements in the comparison
workflow. Use aggregate statistics to calibrate shared recipes. Keep the
render's world generation independent of the comparison imagery.

**Registration.** Pick a common metric east/north grid. Sample the
orthophoto by its geotransform. Project the same world point
`X = (east, north, height)` into the render by
`(u, v) = perspective(K R (X - C))`, using camera centre `C`, rotation
`R` and intrinsics `K`. The Mungo pilot uses a near-nadir perspective
and a fitted road-plane height. For a nearly flat site, the vertical span
is `2 (C_z - height) tan(vertical_fov / 2)`, and the horizontal span
scales by the image aspect ratio. On uneven ground, use a DEM or the
matching visible surface wherever its height changes registration by more
than one comparison pixel. Record alignment residuals at independent
road, rock or shoreline controls. Score only their common, observable
footprint. Coarsen the grid or mask areas whose registration or surface
height is uncertain. Use a grid at least as coarse as both images'
effective ground resolution.

For the Jalapão dry-season comparison, the Sentinel-2 true-colour
windows define a native 10 m grid in EPSG:32723. For each grid cell, sample
the fitted ground at a 4 × 4 array of subpixel positions and project into
an overscanned render. Average the display-linear RGB samples in the cell.
Compare the same render with flat-plane registration and report the
horizontal displacement percentiles in metres. Window sizes smaller than
the common pixel spacing are omitted. Terrain registration uses the local
support and leaves canopy parallax and differences in image colour response
as limits on the comparison.

**Colour and coverage.** Convert display images to CIELAB with a D65
white point. Compare
lightness separately from the joint chroma histogram. For normalized
histograms `p, q`, agreement is
`S(p, q) = sum_i min(p_i, q_i) = 1 - sum_i abs(p_i - q_i)/2`.
Report the full-footprint score as a composition diagnostic and the
area-weighted score in fixed 8, 32 and 64 m windows. Stable landmarks constrain
registration, and known shadow, glare, water level and seasonal changes
limit colour use. Where the aerial image supports labels, apply the same
histogram comparison to class area fractions in each window and report
intersection-over-union for visible classes. For reliably traced contacts,
also report the 95th percentile of nearest-boundary distances in both
directions, in metres. Inspect against the image and registration error.

Base colour calibration on paired patches at the same site, with the same
cover class and comparable season, illumination and exposure. Compare the
10th, 50th and 90th percentiles of `L*`, `a*` and `b*` and the joint chroma
overlap where a common class mask is reliable. Use a known, comparably lit
neutral surface to assess white balance.
Use separate samples for live or cured plants, litter, mineral ground,
bare rock, snow and ice where observable. Keep the illumination, exposure
and display transform fixed between Cycles and GLSL and through the
distance sweep. Use Cycles as the quality reference for material colour
and illumination. Record date, lighting and white-balance uncertainty in
the source.
Check class coverage and contacts independently of colour. Use the monthly
NASA Blue Marble composites for broad land-cover plausibility checks at
continental scale. Their RGB values describe a composite appearance and
carry no weight in local colour fits.
[NASA Blue Marble Next Generation](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/)

**Spatial frequency.** Remove the weighted mean lightness, apply a 2D Hann
window, take the two-dimensional FFT and sum squared magnitudes by
wavelength `lambda = 1 / sqrt(k_east^2 + k_north^2)` in metres. Normalize
the band powers and compare them with `S`. Use the bands that both
sources resolve between twice the common pixel size and half the shorter
footprint dimension. Clip the endpoint bands at these bounds and report a
spectral agreement only when at least two bands are available. Report
lightness contrast separately. Match low
frequency power to patch spacing and high frequency power to smaller
visible detail. Inspect directional peaks for regular stripes or tile
repetition. Use window scores and mapped classes to check location because
power spectra discard phase.

For a linear corridor, also measure the declared off-road strip. Report
the 10th, 50th and 90th percentiles of each Lab channel. To measure patch
contrast, smooth lightness at metric scales using
`L_sigma = G_sigma * (M L) / (G_sigma * M)`, where `M` is the shared
off-road mask and `G_sigma` is a Gaussian with standard deviation in
metres. Within the mask, report the standard deviation of each difference
`L_sigma1 - L_sigma2` between adjacent scales, starting from unsmoothed
lightness. This keeps the bright carriageway out of the contrast estimate.
The strip can include exposed soil, vegetation and shadows.

**Calibration.** Fit candidate cover fractions, patch sizes, spacing and
material mixtures using the measured discrepancies at both scales. Hold
camera, illumination, region and seed fixed between candidates. Declare
weights for the observable terms before fitting and keep geometric
contact and class placement as separate checks. If a baseline loss
`J_0` and reviewed acceptance target `J_target < J_0` exist, track the
automated fraction of the gap closed as
`(J_0 - J_auto) / (J_0 - J_target)`. Aim to close 60–80% of that gap in
the automated pass where the evidence supports it. Review the result
against the imagery, including class identity, surface structure,
silhouette and material transitions at eye level, then evaluate on
holdouts. Track each score and its evidence limits separately.

### Ground and material detail

Fit the large-scale shape and natural edge from elevation and local evidence
before adding detail. Evaluate a world-anchored metric height function
`h = h_fitted + m * delta_h`. Fade relief at protected contacts with
`m = smoothstep(clamp(d / r, 0, 1))`, where `d` is distance to the protection
region on that support and `r` is the transition width. Use the same sampled
surface for Blender, GLSL and attachment queries.

Use the same terrain refinement rules throughout Outshine, including dry
land, shores and submerged beds. Climate, substrate, slope and drainage
shape the global defaults. Regional observations can refine the amplitude,
scale and orientation. Build shelves, ribs, channels and sediment rolls
into the world-anchored height field where they affect silhouettes, shadows
or contacts. Use the fitted support for physical queries and attachment.
Renderers choose their mesh density from that surface within their budgets.

Evaluate 28 pixels for the longest projected edge and 0.75 pixels for the
projected deviation from the refined surface at 1280 × 720. The first
guides sampling density across distance and the second resolves stronger
local relief. Compare the median and 95th percentile of longest edge and
projected area by depth band on the visible clipped mesh. Oblique views
compress projected areas. Record where source resolution, protected
contacts or the mesh budget limit refinement.

Fit the mapped coastal schist to the solved ground before woodland relief.
Fade organic ground relief at the exposed bedrock boundary. Build both in
world coordinates before material partition and plant attachment. In the
render draws, clip shared interior edges to the sampling frustum and subdivide
spans above the edge target. Interpolate the fitted heights, material weights
and shading normals on the parent triangle. Keep draw boundaries fixed. The PNG
records the local sampling view. `regional_terrain_camera` pins the projected
subdivision for replay.

Prefer compact triangles, using 45°–45°–90° in the horizontal metric for
regular square cells. Check the minimum angle after displacement in metric 3D.
Evaluate 30° as a quality target for unconstrained terrain and record the area
below that target, including at transitions. Protect measured contact vertices
and record acute input corners separately. Share edge subdivisions across
adjacent patches and test transitions in walking and vehicle motion. Use
the same relief, contact and acceptance rules in the Python reference and
the native Metal and Vulkan renderers. Carry the geometry, screen-space
error, triangle size and cost measurements into the
[native terrain package](https://github.com/Weichwolf/outshine/issues/1957).

Balance a short-side split in the coarse local relief by splitting the
longest edge where it is free of fitted contacts. Share the midpoint with
neighbouring faces and propagate the marking inside the allowed ground.
For a completed coarse relief mesh, compare the two diagonals of an
interior convex quad after displacement. Keep the replacement when it
improves the smallest metric angle and reduces or retains the area below
30°. Keep material and fitted contact edges fixed. Bound the height
change at the diagonal crossing on both the fitted and displaced planes.
For a split on two edges, choose the diagonal with the greater minimum
angle in 3D.
Measure the final faces after the fine relief and the fitted contact cuts.

For adaptive detail on this coarse surface, cut the footprint of the
allowed ground once. Refine the resulting triangles across material
seams using edge and interior height-error samples. Split fitted edges
on their existing planes and apply the fine displacement to the allowed
interior. Use the same taper and the same coarse height when the
camera-dependent correction fades.

Keep the regular regional grid beyond the join to the detailed local support.
Insert the local height samples along the shared edge into its incident
triangles. After the final local and regional material cuts, use the union of
their coincident terrain edge stations on both sides of the join. Interpolate
the material and normal fields within each draw. Include land-cover parcels,
fitted roads, paths and paving in this join. Preserve separate fitted levels
and confine new subdivisions to the triangles incident to the join.
Node regional land-cover cuts on fitted banks and adjoining routes together.
Keep each route's material and interpolate heights on its fitted planes.
Preserve the original triangle corners at cut-to-uncut contacts. After
independent cuts on neighboring regional tiles, share compatible stations
along their common rim while retaining each fitted level. Align copies of a
shared corner even when their material partition meets the rim at one vertex.
At the outer rim of the regional tiles, fit the coarse horizon ground to
the regional height profile and share the combined edge stations.
Where different fitted water levels meet directly, close the exposed
bank face from the upper cap edge down to the lower surface. Keep the
stage and footprint of each water body and use the existing control
geometry at surveyed structures.

Use nested grids of 64, 128 or 256 cells per side for regional terrain
worldwide. Adjacent grids differ by at most one level. Determine the shared
edge from the finer grid. Both sides sample the same elevation and Earth
curvature at those stations. Connect the stations around each affected coarse
cell's centre to keep its triangles compact. Additional vertices at local
cuts interpolate the shared edge until the fitted local seam takes over.
Measure heights and triangle angles across the join in the displaced mesh.

The Python reference resamples fitted natural ground worldwide. Apply the
difference between the pinned elevation sampler and its interpolation on the
original support lattice to the fitted heights. Limit this correction to
0.35 m by default. A native raster may specify a larger limit where the
measurements resolve the relief. Blend toward it with the raster coverage
and apply the same 2 m fade at protected contacts. Subdivide shared edges
when the midpoint or face interpolation error exceeds 0.04 m. Use the same
result for three-dimensional support and the two renderers. Regional relief
recipes add their landform detail on this surface. Keep the reconstruction
fixed for the source origin of a walk. Join adjacent native raster windows
on their common sample grid before interpolation. Feather the coverage at
the outer boundary and at gaps in the survey.

On detailed regional ground, the default adds bounded relief on inclined
terrain at multiple geographic scales. Orient the structures along the
local fall line and attenuate scales the grid cannot represent. Settled
water levels, fitted roads, earthworks and foundations keep their fitted
planes. Documented geomorphology can supply additional landform structure
such as drainage-driven incision in exposed sedimentary beds.

Route main gullies, tributaries and finer runoff rills over the same
elevation field. Taper branch heads by catchment area and use the deeper
cross section at confluences. A V-shaped section gives steep inner banks
with a smooth transition into the slope. Use terrain cover, slope and
rock erodibility to scale incision independently of the mineral colour
mixture. For exposed bedded profiles, estimate shallow setbacks on the
softer side of contacts. Feather the setbacks near deep channels, covered
beds and fitted support contacts.

Refine visible regional terrain before material partition and rooting.
Bisect shared longest edges when a fitted triangle exceeds the 28-pixel
edge target or the sampled midpoint differs by more than 0.75 pixels from
its linear interpolation. If another split can follow, also probe the
shorter edges between eligible pairs. This detects narrow relief that
crosses those edges while leaving the first split's midpoint unchanged.
Retain the parent height at a split made for its children and give direct
spacing and height errors first claim on the budget. Sample the shared
elevation and relief functions when inserting a displaced point.
Check the shapes of both child pairs in metric 3D and
leave the tile and local boundaries, reserved supports and wetted banks on
their fitted geometry. Limit refinement to four bisection levels and
48,000 added triangles per tile in the Python reference. Fade the height
correction near the projected thresholds. Use
`regional_terrain_tessellation=false` for a matched control.

Pin `regional_terrain_camera` for a walk or camera move on one source
frame. Use `eye_m` in that frame's datum-relative east, north and up
metres, `heading_deg`, `pitch_deg` and `vertical_fov_deg`. Walk replays
retain these values from the solved origin view. The pinned projection
drives the regional grid density and refinement while the render camera
moves. Its resolved position, viewing direction and focal length are
recorded with the PNG parameters.

Share area-weighted shading normals between coincident vertices of
continuous terrain, including steep exposed rock slopes and regional
ground. A stone colonization material uses its parent support's shading
normals. Near-vertical faces keep their geometric shading. Use identical
normals for the Cycles and GLSL comparison views. Give infrastructure and
water their own support normals.

On detailed regional tiles, keep solved water and route footprints distinct
from the procedurally resolved natural surfaces. Where material cuts require
vertices, interpolate the fitted terrain planes. Filter the same generated
cover field at coarser scales on more distant tiles.

Fit the foot of regional at-grade building walls to the lowest point
where their clipped footprint perimeter crosses the fitted ground or
at-grade routes. Use the terrain triangles to capture dips between
footprint corners. Keep the shell's roof, facade layout and elevated
building parts on their existing height profiles.

Natural materials share geographic transition fields derived from the
procedural habitat and substrate fields. Filter the neighbouring classes at Gaussian scales of
1.5 m locally and 13 m regionally. Mix their linear reflectance according to
the class proportions near each boundary. Use a bounded, world-anchored
offset for variation along the edge and crossfade the two fields around
the local terrain seam. The fields respect fitted water and apply to
eligible ground materials in both renderers before habitat-specific
reflectance layers. Surface meshes and planting footprints keep their
mapped ownership. Use `regional_ground_transitions=false` for a matched
material comparison.

Use graded material transitions as the default at natural surface contacts.
Choose the width and variation from the scale of the materials and the
process that formed the contact. Preserve sharp edges where a fitted
waterline, construction joint, exposed break or other local evidence calls
for one. Surface silhouettes and material transitions are separate checks.

#### Inferred hillslope substrate

On natural ground, use 22 m geographic elevation probes for grade and local
convexity. Use 95 m probes to describe the enclosing landform. Expose more
neutral bedrock on steep, convex faces, and favour a mixture with angular
fragments on moderately steep slopes and below faces. Use metre-scale
seeded variation to break up transitions and retain soil on gentle land.
These fields estimate visible cover, with unresolved lithology and missing
elevation using the corresponding local defaults. Apply the mineral
fractions to the surface detail on the fitted ground and to rooting
tolerances. Strong bedrock exposure adds shallow, metre-scale shelves
and recesses where source elevation leaves the face unresolved. Preserve
the fitted contacts and taper inferred relief into measured fine terrain.
Use a broader recessed profile to break strongly exposed faces into
weathered shoulders at scales of tens of metres. Vary the altitude of
each recess with geographic fields. Local and regional meshes use the
same exposure lattice and recess profile. The fitted road and water
geometry takes precedence, and the correction returns smoothly to the
shared seam profile at the retained mesh boundaries.
[Bedrock fracture density and relief](../terrain/2018-dibiase-bedrock-relief.md)

Use neutral rock reflectance with coherent wear, irregular joints and
finer grain. Retain broad weathering after the smaller features filter out.
Keep fitted uses, water and explicit materials authoritative.
[Field methods for exposed rock and fractures](../terrain/2024-eppes-fracture-field-methods.pdf)

If the low vegetation transmits a fraction `T` of viewing rays to a site
with substrate response `S`, accumulate `T*S` and `T` together over the
footprint. The apparent substrate in the gaps is `mean(T*S) / mean(T)`
where the denominator is positive. Use the resulting response for open
ground and for the forest floor visible between unresolved crowns.
[Slope-dependent sediment transport](../terrain/1999-roering-hillslope-transport.md)

#### Loose scree on fitted ground

Sample the loose-fragment fraction on stable geographic cells. Thin
deterministic proposals by that fraction and a metre-scale patch field.
Use overlapping size ranges for chips, cobbles and occasional blocks,
approximately 5 cm to 1.5 m along the longest axis. The proposal density
decreases with size. This is a shared starting distribution for unresolved
lithology. The fine scree material carries grains below the geometric range.

Derive angular shapes from the block fracture recipe and fit their feet
to the solved slope. Reserve the complete outline around travelled routes,
buildings, fitted shores and water. Resolve competing outlines from coarse
to fine. Keep a halo of candidate rocks around the display window so a
moving view has the same neighbouring rocks to consider. Use projected
size and range to fade the raised part into its support while the scree
material carries the finer response. Keep larger clast clearances for
plant placement independent of that fade.
[Alpine clast shapes and sizes](../terrain/2026-draebing-alpine-talus.md)

#### Vegetation materials across distance

Derive the distant surface from the same geographic cover and seasonal
state that drive placement. Filter the projected visible fractions of
canopy, shrubs, herbs, grasses, thin cover, litter, soil and rock over
each footprint. Estimate overlap and gaps within that footprint so the
visible fractions sum to one. Preserve protected routes, exposed substrate,
water, and inferred clearings. Use the generated atlas for coarse priors
where finer samples are unavailable. Its tiles cache the same habitat and
support queries used for placement.
[Shared habitat and cover](../../../lib/ARCHITECTURE.md#shared-habitat-and-cover)

Reuse the plant recipes' physical reflectance and roughness response in
the filtered mixture. Estimate each layer's contribution at its depth
conditional on rays reaching it through the retained geometry. Accumulate
scene-linear response weighted by visible area and preserve the weights
through filtering. A closed green sward has little exposed soil at any
detail level. Through a dry sward's gaps, the same mineral surface still
shows. At a woodland edge, the crown gaps retain the locally established
grass, litter and other floor cover. Cycles and GLSL use the same physical
inputs and spatial patterns.

Calibrate each vegetation and substrate mixture from the corresponding
plant geometry and ground finish. Parameterize projected leaf area and
height, gaps, seasonal pigment, substrate roughness, and the separate
responses to direct sun and diffuse sky. Use view and light directions for
canopy visibility and shadows. Sample generated patches in Cycles across
representative angles and fit their filtered response for GLSL. Use the
screen-space size of the visible structures to choose the handoff range.
When using optical depth, filter transmittance over the footprint as
`T_F = mean_F(exp(-tau))` and obtain effective depth as `-log(T_F)`.
For independent retained and replaced foliage, partition that depth so
the product of the two transmittances equals `T_F`.

Compare geometry and replacement material over the same projected
footprint at fixed camera, sun, sky and exposure. Compare coverage and
openings, windowed colour and luminance, and texture power at resolved
wavelengths. Repeat under direct and diffuse light. Inspect a continuous
walk or flight for a band, brightness shift or popping at the handoff.
Include a wet, dense sward and a drier, open mix on a different substrate.
[Forest shader maps](../vegetation/eg/2012-real-time-forests.pdf) ·
[Illuminated grass slices](https://doi.org/10.1109/MCG.2009.14) ·
[SAIL canopy reflectance](https://research.utwente.nl/en/publications/light-scattering-by-leaf-layers-with-application-to-canopy-reflec/).

Carry tree crowns through local meshes and regional representations into
the filtered canopy material. Preserve openings, woodland boundaries,
seasonal crown appearance and unresolved crown shading. Use projected crown
width to retain geometric silhouettes along ridges and exposed slopes.
Use the same slant range from the actual eye to the representative crown
centre for the regional geometry and its replacement material. Sample
the regional elevation field for that estimate. Keep the outer coverage
fade in the source frame to match the loaded supports during camera motion.
For ordinary woodland, compare each tree's geometric visibility with a
uniform rank from its geographic root. A visibility of `p` retains an
expected fraction `p` of eligible geometry. The filtered canopy can then
use the complementary share in its transmission model.
In the area covered by the generated stand plan, filter projected crown
area from those roots on a metric lattice. Use the average overhead area
of the ordinary compact crown templates, scaled by the square of each
tree's size. The sum of filtered crown area per unit ground area gives
the optical depth of the crown layer. Apply the seasonal and unresolved
shares to that depth before evaluating transmission through each subpixel.
Feather the depth into the habitat estimate at the boundary of the source
coverage, using the same overlap width as growing-season stand light.
Compute that estimate from the same mean projected crown area and size
distribution, the proposal density after approximate spacing competition,
and the local establishment and stocking. Both sides of the source
boundary then describe the same expected stand.
For beam transmission, use an ellipsoidal projection fitted to the side
and overhead silhouette areas of the same crowns. If their area ratio is
`q`, their interception at zenith cosine `mu` is proportional to
`sqrt(mu^2 + q^2 * (1 - mu^2))`. Use this for the viewing and incident
paths in the shared crown and floor scattering table.
In the ordinary regional and horizon materials, divide the projected
crown area by the projected area of its ground footprint. Estimate that
ground projection from the terrain grade along the line of sight, with
the same grazing limit as crown light transfer. Apply the resulting path
factor to residual optical depth before averaging the subpixels. Retain
the vertical closure for the lighting lookup so the viewing path is
applied only once there.
For ordinary woodland, average the upright crown normals over the
projected area of the compact templates. Tree yaw cancels the lateral
components. Use the remaining mean normal length to broaden the unresolved
GGX lobe with the same Toksvig filter as the reference surface shader.
Filter the crown roughness before mixing it with the visible floor.
Integrate transmission to the floor over cosine-weighted sky directions.
Apply that loss to the floor contribution separately from the local
sky visibility of the crown envelope.
For ordinary broadleaf stands, choose shared leaf groups by projected leaf
size and a stable rank per tree across the fitted ground boundary. Group
leaves with similar orientations in the coarser templates so a cluster still
has projected area under both shallow and overhead views.
Keep the compact crown template assignment in that frame so an approaching
camera can bring crowns into geometry with a stable silhouette.
For unresolved crowns, filter their projected coverage separately from the
ground mixture and retain their separate luminance contributions. Use
coverage to weight relief and visibility from a world-anchored procedural
crown height field. In the available ordinary stand plan, reconstruct
projected area and area-weighted crown height from neighbouring roots
using normalized radial kernels in metres. This keeps the cover and
height query independent of the raster phase and preserves projected
area. Multiply mean crown height by the occupied fraction to filter
small openings. Evaluate direct and sky visibility at four positions per
output texel. Follow the beam at its actual azimuth and average the
weighted visibility and relief over the texel. Include the full shadow
reach outside each processing tile so this filter is consistent across
tile edges. Blend filtered relief and
visibility into the procedural crown texture across the remote edge of
the root plan. Use the unresolved gap fraction to derive layer optical
depth. In the regional transition, use the roots left out of the
rendered crown batches for both material cover and projected shadows.
The local detailed-tree window retains its projected-size estimate.
Estimate crown scattering for the direct beam by conditioning the
extinction integral on the first visible leaf. Project the unresolved
seasonal crown area along the beam onto the estimated slope at its
root. Accumulate its optical depth and filter the transmittance across
each texel. Apply the result to visible ground and understory, including
openings next to a stand, and blend to the statistical floor response
where the stand data lose support. Reserve the resolved share for
geometry and its shadows. Reduce additional beam loss as light and
view paths align. Apply
the crown and floor losses only to their contributions to the mixture.
GLSL shades the beam and sky terms separately. The Blender material combines
them using horizontal incident flux as an approximation.
Inspect the same world footprints across representation changes,
including low vegetation without trees and mixed woodland with openings.
Compare regional cover fractions and colour at matched scales against
dated aerial imagery, with close photographs for material calibration.

For open stands of scattered trees, sample eligible roots in canonical
metre cells and thin neighbouring stems with stable random ranks. Argan
and Jeffrey pine share the sampler and supply their own climatic ranges,
stature and crown proportions. Fade regional crown geometry by its
projected size and at the edge of the root query. Approximate the residual
projected area from the same establishment field, minimum spacing and
size distribution. Filter the fraction with its premultiplied leaf
reflectance and roughness. Retain visible soil through the remaining gaps.
Compare observed height windows with generated patch statistics during
development.

For ordinary oak, beech and chestnut forms in cool northern woodland,
estimate the seasonal leaf area from the date, biome, latitude and
elevation. Share the leaf fraction across local leaves, regional crowns
and material-only woodland. Retain rooted stems and branch structure
through dormancy. Use bark for the remaining projected crown area and
adjust optical closure before splitting it between geometry and material.
For summer closure `c` and seasonal projected crown area ratio `a`, use
`1 - (1 - c)^a` as the effective closure. The ratio includes the retained
evergreen area in mixed stands.
Treat the dates as a climatic prior. Local weather histories, autumn
pigment and other regions' deciduous species require separate evidence.
[Spring and autumn phenology sources](../field-observations.md#vegetation)

On the default open-ground path, the local, regional and horizon materials
sample the same procedural plant field. Estimate slope and local hollows
from east and north probes at 7 m and the enclosing landform from relative
height at 76 m. Stand suitability uses the same terrain sampling at 140 m.
Measure the offsets in metres at the geographic sample. Estimate solar
exposure from aspect and latitude. Equator-facing slopes dry more readily.
Combine this terrain context with seeded soil-retention variation across
38 m patches and 130 m stands in Earth-centred coordinates. Grass curing
and the share of forbs also use fields with metre-scale spacing. Use the
bundled 2001–2020 NASA POWER weather normals for
precipitation, temperature and approximated FAO-56 reference evaporation.
For open ground, use a shallower store and map the recurring fraction of
water demand met to the potential for persistent cover. Monthly input is
interpolated before solving snowmelt, infiltration, storage and deficit.
Local retention and slope affect storage. Aspect changes demand, and fitted
inland banks can add seepage across a short shoulder. Ocean contacts exclude
terrestrial plants and contribute no inland bank supply. The monthly
fraction of demand met and seasonal temperature inform curing and dormancy.
Use the difference from the interpolated MERRA-2 weather reference height to
adjust each month's temperature and the temperature term of evaporative
demand. Interpolate across the dateline and the monthly cycle.
Scale plant projected area by the square of the stature factor used for
geometry.

Keep a short sward beneath the raised leaves and stems where the habitat
supports continuous grass. Bound its density from below where recurring
water supply, rooting, landform and canopy light support a closed sward.
Apply the same bound to rooted tufts and filtered coverage. At the same
roots, use shorter blades as the foliage
cures. Apply their reduced area in the residual optical depth and reserve
the full established footprint at paths and other contacts. Require closed green
meadow interiors to hide the soil in ground-level and aerial views. Keep
variation within the grass and herb canopy and retain exposed ground where
cover is naturally sparse.
Across meadows, forest margins and woodland openings, apply the same
rooting, moisture and seasonal rules. Estimate potential growing-season
sky light from the scene's crown positions and dimensions. Each crown adds
an optical depth weighted by its projected solid angle and the incidence
on the ground. Sum overlapping depths before converting to transmission.
Use separate light responses for taller shoots, short turf and shade-tolerant
broadleaf herbs. Low herbs use moist, rootable soil under partial shelter and
thin in deep shade, open terrain, cold seasons and snow. Preserve variation
between patches. Apply the stand-level gap fraction to the same responses
where crowns are represented statistically.
Within supported regional communities, select low herb forms from a
patch-scale mixture. Blend named forms into the generic layer at the
recipe limits. Express the mixture as shares of the habitat's foliage depth.
Measure the union of projected leaves per template at the recipe's size
distribution. Divide each form's target depth by that area to obtain its
expected root intensity. Smaller leaves can carry the same depth at a higher
root intensity. Use those same depth shares to weight the leaf reflectances
in the filtered material. Leave habitat and season in control of the total.
Place the filtered crown layer above ground vegetation so only visible gaps
show grass and litter. Use these estimates for establishment over a season.
The renderer handles moving sun, cloud and tree shadows independently.
[Canham et al. on understory light](../vegetation/forests/1990-canham-understory-light.pdf)
· [Tinya et al. on shade-tolerant herbs](https://doi.org/10.1007/s11258-008-9566-z)
Within walking distance, root short blades and low herbs on the fitted
surface between taller shoots. Near a support edge, test the convex hull
of each open-ground tuft and its root at the emitted yaw and scale. Keep
the whole footprint clear of paths and other reservations. Reserve short
turf at its established size so seasonal curing preserves the roots.
Subtract the projected area of resolved
plants from the material's optical depth. For short turf, average the union
of blade silhouettes over azimuth and interpolate by viewing angle. Use
the same root density, seasonal area and distance fade as the geometry.
Low herbs use the normal-incidence estimate.
Use the resolved soil finish under meadow, grass and scrub supports in
the procedural path. Visible plant colours enter through cover and
geometry, and gaps retain the same substrate across the horizon blend.
For each layer, subtract resolved optical depth and sum the residual depths
as `tau`. Use `1 - exp(-tau)` as the coverage. Composite upper shoots over
low herbs and short turf through their remaining gaps. Approximate light
loss from the stem depth,
with more light reaching visible upper foliage than the underlying turf.
Use two warped scales of blade-derived detail for pigmentation, roughness
and local normals. Centre pigmentation on the mean of the detail texture
so footprint filtering preserves mean reflectance. Retain the filtered
pigment structure beyond the range of the roughness and normal detail.
Project the coarse grass and short forb geometry along the sun direction
to supply separate small shadow patterns for unresolved shoots. Weight the
two patterns by the local residual root density and fitted reservations.
Apply the additional shading to the estimated visible fraction of turf
and substrate below the shoots. The optical response already includes
self-shading of the upper foliage. Filter the patterns over the view
footprint and retain their mean through the local, patch, and regional
cover grids. GLSL applies the estimated visibility to direct sunlight.
The Blender reference uses the projected direct-to-total irradiance
fraction to approximate the same effect on the mixed surface.
Feather the cover on the natural side of fitted routes and protected supports.
Sample the same optical field on an intermediate grid at about 2.8 m
spacing between the fitted verge grid and the regional surface. This
retains variations in grass cover, curing and forb share after the drawn
stems recede. Blend premultiplied reflectance and coverage smoothly across
the overlapping grids.

In the regional and horizon maps, sample ground cover at the shared cell
corners. Average the visible area and premultiplied reflectance before
resampling the map. A patch crossing part of a cell can contribute even
when it misses the centre. Use a finer regional grass grid than at the
horizon so that larger turf and forb patches remain resolvable from the air.

The regional blend takes over the remaining optical depth between 1.8 and
2.25 km from the anchor, measured
along the greater local horizontal axis. The material-only horizon receives
the full optical depth. Sample the field using the already loaded elevation
tiles and keep mapped water and distinct substrate and stand recipes.
Regional pasture, field and settlement colour polygons yield to the inferred
open cover where that default applies.

Wetlands, shrubland, grasslands, woodland and thin cover
use conditional fractions from the top layer down through the ground.
Combine linear reflectance and filter the fourth power of roughness before
converting to the renderer's roughness input. Preserve mapped water and
woodland openings. The same filtered material blends into regional terrain.
Transfer the inferred foliage fraction over regional surfaces and retain
the exposed mineral substrate in naturally sparse areas.
Ordinary stands blend over projected crown diameters of 1.05 to 2.65 pixels.
For focal length `f` in pixels, crown diameter `w` in metres and distance
`d` in metres, the diameter in pixels is `f * w / d`. Average the complement
of the shared geometry visibility curve over crown sizes weighted by area
to obtain the unresolved share `q` of crown optical depth. For stand closure
`C`, the terrain contributes crown coverage `1 - (1 - C)^q` in the gaps
between the resolved crowns. Under the random-overlap model the combined
closure remains `C` throughout the transition. Obtain closure from the same
procedural stand field at every scale. For heterogeneous stands evaluate
this transfer where each subpixel samples the stocking field. Keep woodland,
open terrain and mapped water disjoint at that scale. Average the resulting
crown areas and condition forest floor response on the rays that reach it.
Use the dominant group's crown width and foliage reflectance where known.
Mix understory and substrate in the uncovered share. Apply the same closure
with `q = 1` at the material-only horizon. Compute each cover class's
residual before filtering mixed texels. Retain the world-anchored crown texture
as the filtered reflectance takes over. Low cover also waits until the horizon
texel footprint can be resolved without a grid near the camera.
Regional habitat materials use the same inferred substrate and habitat as
the near field.

For generated woodland, sample the same ground plants on both sides of the
margin. Use the same growing-season light field for geometry and filtered
cover. Evaluate individual crowns where the full light kernel lies within
the available stand context. Beyond that context, estimate transmission
from the same crown kernel and the expected retained stem density. Smoothly
transfer between the two estimates within their overlap. The coarse
estimate uses the geographic establishment grid behind the stand footprint.
Use the growing-season transmission `L` to estimate retained litter over
soil as `1 - L²`. This is the default deposition prior for the generated
stand. Keep exposed bedrock and mobile fragments independent of that soil
cover. Sample the same litter fraction for the detailed leaf-litter tile
and the filtered substrate. Average the underlying soil and litter response
with the exposed rock and fragments before compositing moss, grass, herbs
and shrubs. Weight the resulting floor by the crown gaps.
Store the resulting floor luminance in the woodland profile so that
rendered sun and sky both use the new material.

Keep the ordinary woodland anchors on the solved forest surface through the
simplified crown range. Use compact crowns where silhouettes still resolve
and trunk detail has dropped below the pixel scale. Thin those instances by
projected size and distance while keeping the underlying woodland material.
For Norway spruce, retain different whorl widths and drooping lower branch
tips after simplification. Keep the projected area of the compact crown
comparable to the detailed crown. Derive the regional Scots pine and Norway
spruce reflectance from their needle materials using shoot-level light
recollision. Use a broad, weak highlight for the unresolved needle angles.
Feed the same shoot reflectance into the terrain mixture with the exposed
understory and substrate. [Hovi et al. 2024](https://doi.org/10.1111/2041-210X.14402)
Prefer the fuller end of plausible cover where woodland is supported and
spacing is uncertain. Documented openings and fitted water constrain placement.
An aligned surface model and bare-earth survey can preserve openings within
mapped woodland. Suppress inferred tall crowns where the local return and
most of its surveyed neighbourhood indicate low or bare ground. Place
regrowth only on positive low-canopy returns. Give it priority over inferred
shrubs and saplings where the same survey resolves the cover. Keep the
woodland prior in missing cells, at low-confidence survey edges and at
measured tall crowns. Select finer shrub foliage where individual blades
resolve under a long lens.

Use dated upper-canopy heights to size mature crowns where a stand composition
map identifies the conifers. Treat the height as a stand observation and vary
individual crowns within it. Use the same fitted size distribution in the
projected-width transition. Blend into the default at the edge of the survey
and in low-confidence cells indicated by sparse canopy cover.
[DLR Forest Structure Germany](https://web.geoservice.dlr.de/web/datasets/forest_structure)

For mapped spruce, compare observed overhead cover with the expected crown
area from the regional mesh and size distribution. Estimate the stem density
using `C = 1 - exp(-density * mean_projected_crown_area)` and account for the
existing minimum-distance thinning. Use bounded supplemental candidates to
fill deficits inside the existing woodland domain. Check the resulting crown
coverage in geodetic windows and use orthophotos to check the arrangement of
stands and clearings.

Use the Canadian SCANFI crown fractions and height window to identify
stands dominated by jack pine and black spruce. Apply the observed height
through the same anchor scale used for resolved crowns and filtered terrain
reflectance. Keep tree placement and exclusions at the scale of the solved
terrain. Use the observed closure to supplement stems where smaller crowns
leave a gap in expected cover. The minimum spacing and candidate budget bound
the increase. Use dated images to judge openings and regrowth.
[SCANFI v2 methodology](../vegetation/forests/2026-guindon-scanfi-v2.pdf)

In Taiwan, use subalpine conifer polygons and local plot evidence to select
the native fir on existing woodland anchors. Keep herbaceous openings where
the formation survey and satellite cover agree. Carry the fir's flattened
needle sprays, regional crown and filtered shoot reflectance across distance.
[Taiwan vegetation map](https://data.gov.tw/en/datasets/9930)

Use dwarf Yushan cane as a regional prior for Taiwan's open montane slopes.
Require native range, suitable elevation and open land cover. Ground the
clustered shoots on solved soil and use their foliage reflectance for unresolved
cover. Forest understory and areas of exposed rock require separate habitat rules.
[Taiwan Forestry species account](https://subjectweb.forest.gov.tw/species/twtrees/book5/206.htm)

For tall snow tussock, use the inventoried grassland mask and native-range
evidence on the solved ground. Sample one geographic stand intensity and
curing field for both crowns and material. Estimate the retained intensity
after spacing. Split the optical depth of the crown layer by the
geometric share. The unresolved opacity is
`1 - exp(-retained_intensity * crown_area * (1 - geometric_share))`.
This preserves expected total crown cover when the two layers overlap.
Blend dry sheaths and gaps underneath the crowns, and keep the road clear.
Use the solved triangles for root heights and the shared support query to
close numerical seams in the projected clearance mask.
The crown area, season and microsite intensities are inferred from field
observations and the dated ground view.

#### Snow and ice on natural surfaces

Keep snow and ice as distinct physical layers over the existing substrate,
including neutral grey default rock and scree. Use elevation relative to
the local seasonal snowline, with temperature, recent and persistent
accumulation, slope, aspect and shelter. Prefer observed snow or ice extent
and matched weather or survey inputs where available. Infer sparse or
absent cover where conditions leave steep or dry rock exposed. Persistent
ice requires its own climate, water or survey evidence. Carry the same
world-anchored cover into the distant surface and through the transition
from fine relief to filtered material. Compare exposed and covered slopes
at several elevations, including dry high ground and repeat seasonal views.

#### Ground contacts and surface relief

At natural contacts of fitted at-grade pavement, mix mineral aggregate
into the asphalt over a world-anchored 0.18–0.52 m band. Decay the mixture
to zero toward the traffic lane. On a wooded verge the same aggregate
grades into the forest floor. Use the fitted road boundary and omit
protected sidewalks, bridge structures, water and other occupied edges.
The material band follows the solved elevations and carries the regular
pavement rain response.
[Victorian sealed-road shoulder photographs](https://www.surfcoast.vic.gov.au/files/assets/public/v/1/01-about-us/council/council-meetings-and-minutes/council-agendas-amp-minutes/2018/27-november-2018/council-meeting-agenda-27-november-2018.pdf#page=153)

For a pinned Python walk, keep the local relief window and subdivision
parameters at the origin camera. The eye follows the solved path over that
support while both renderers and the attachment queries use the same relief.

The Python sand and woodland relief recipes use bounded height fields and
aligned nested grids. Slope changes the contribution of shallow runoff
depressions. Select the denser grids from the estimated projected error of
each level. Snap each denser window to its coarser grid and triangulate the
combined edges on the fitted surface. Measure the actual projected error
against the height function and retain the fitted route and water geometry
as controls. Use `natural_terrain_relief=false` in the Python capture
configuration for a matched comparison with the earlier surface path.

For documented clay badlands, route contributing area on the coarse
elevation plus bounded geographic variation. Infer channel depth and width
from contributing area inside the mapped exposed substrate. Apply the
incision to the fitted ground with a smooth contact setback. Align the
tessellation grid to the sampled field and refine it using the estimated
projected interpolation error. Derive reflectance from the same
field. Retain the contact geometry for both rendering and attachment. The
inferred channels express a landform prior.
Use local surveys to constrain individual cuts where available.

Use the same clay reflectance field on native unpaved footpaths in the exposed
substrate. Keep compacted grain on the tread and blend to loose ground with
the fitted shoulder weights. Retain mapped paving and observed imported
finishes as their own surfaces.

Where the terrain recipe supports a larger clay exposure, extend the colour
field through the procedural parent material and its colonized surfaces.
Blend clay with plant fractions from the same inferred habitat field.
Keep near and regional colour samples on the same geographic grid and taper
the regional field at the inferred habitat edge. Limit incision to the
detailed terrain bounds.

For a documented sedimentary exposure, sample the fitted elevation along
the bedding direction. Use an ordered section of lithologies with finite
thicknesses and softer transitions where weathering exposes loose material.
Estimate exposure from local grade and cover evidence. Retain talus and
protected surfaces at the foot of the slopes. Keep the geographic section
fixed across cameras and treat unmapped bed positions as inferred.
Mix the classified substrates' reflectance and roughness on the same
world grid. Where the terrain resolves broad recesses, use the same
exposure and bedding weights to infer bounded incision on the fitted
surface. Fade the incision at transport, foundation and water contacts.
For documented badlands, route upslope area on the regional elevation
grid. Increase the depth and width of inferred cuts with contributing
area and attenuate them by substrate exposure and erodibility. Sample the
same incision field on local and regional ground before rooting. The
local mesh refines where the relief or a fitted contact requires it.
Fade to the fitted ties on both sides of the local mesh boundary and at
regional tile edges. On the regional mesh, reserve adjacent roads,
earthworks, buildings and water by at least the parent cell diagonal so
crossing triangles retain their fitted planes.

Give natural surfaces structure at every scale visible in reference views.
Continuous terrain provides landform and drainage relief. Rock shelves,
stones and other features that affect silhouette, contact or cast shadows
use geometry. Use metric height or normals for finer grain, pores, fibres
and crusts. Tie the direction and strength of the detail to the process
that formed it, such as bedding, growth, deposition or wear. Filter out
detail finer than a pixel while preserving broader, world-anchored
structure. Keep substrate detail visible between colonies and preserve
solved walkable and wetted contacts.

Define the feature size and relief amplitude in metres for each visible
band of a natural-surface recipe. Keep those values independent of
reflectance and roughness. Accept an exposed substrate only if its
expected relief is visible in grazing light with a neutral base colour.
Choose the character and distribution of each band from the substrate
and process. Litter curls and overlaps, shale splits along bedding, and
sand shows loose grains and wind ripples where local conditions support
them.

Review the shape of the surface and its light response independently.
A shallow depression can collect sediment on a broad rock face, and a
leaf can have a glossy cuticle over curved geometry and raised veins.
Record which features can be resolved at walking distance and which
only affect the aggregate light response. Where flow, abrasion or wetting
locally smooths the surface, retain the relief and material transitions
supported by the surrounding evidence.

When local detail is unknown, start with a conservative, structured
default for the evidenced substrate and climate. Refine scale, direction
and amplitude from local evidence. Check how the larger relief reads in
diffuse light too, with grain and cover visible at the intended distance.

On exposed soil, use separate scales for individual clods and broader
deposits. Compaction reduces the relief while an unpaved tread retains the
local substrate. Assess this scale separately from terrain grades, visible
ruts and other features that require geometry.

On unpaved paths that cross a substrate boundary, grade the tread along
the solved route. Across the route, blend the worn surface into the same
soil, sand and cover that the neighbouring terrain uses.

On rocky treads with fitted stones, derive the compacted fragments from
distance to the fitted stone footprints. Fade those fragments into the
local shoulder soil and leave gaps between stones. Use the fitted stone
geometry when sampling the walking surface.

Use mapped lithology and slope together to locate bedding relief. Anchor
the beds in absolute height and vary the ledge depth along the slope.
Keep fitted route, water and building contacts fixed. Apply the relief
before placing rocks and vegetation on the ground.

On the mapped Wadi Rum sandstone flanks, combine slope evidence with
intermittent bedding recesses at two scales and deeper joint recesses.
Anchor them in geodetic position and absolute elevation. Scale each
bedding cut to its width to preserve the fitted slope through the cut.
Subdivide fitted faces in two passes where midpoint or face-centre
samples exceed the relief error tolerance. Taper the inferred cuts to
the fitted heights at protected contacts and patch edges. Use the same
field on both sides of the local and regional join. The elevation input
controls the massif and valley envelope. The mapped interpretation and
photographs constrain the kind of relief within it.

On mapped sandstone coasts, intersect the fitted ocean edge with the
steep landward slopes and limit exposure to the mapped lithology and its
coastline uncertainty. At Kalbarri, use height below the nearby crest to
infer the base of the mapped Tamala cap. Use the same exposure for
bedding relief and the exposed-rock materials at both terrain distances.
Leave protected shore and route contacts at their fitted elevations.

For a documented sea stack that falls below the DEM sampling scale, use the
hole in the fitted ocean footprint as its rock base. Estimate its summit
height and setback from photographs, and tessellate the resulting land
surface in geodetic coordinates. Clip the same surface into local and
regional terrain. At the mainland cliff, resample the fitted bank profile
between DEM vertices. Where mapped rock and land elevations support a high
bluff, use a short toe profile and keep the shoreline level and civil
contacts fixed. The toe width is inferred from the photographed ledges.
Subdivide where the fitted profile bends and apply the bedding and joint
offsets on that support.

For documented low coastal heath, constrain the habitat with the mapped
community, mainland shoreline, exposure and substrate. Root the shrubs
on the finished terrain and leave steep faces, the wash zone, sea stacks
and route clearances open. Use the same species mixture and patch coverage
for resolved crowns and distant terrain reflectance. Use satellite cover
fractions to estimate openings at their observation scale.

Photographed root exposure on an unpaved woodland path can refine the
walking surface. Attach low woody ridges to existing stems, seat the edges
in the fitted ground and keep the ridge at a bounded height over the tread.
Start secondary roots at an existing root axis and taper them into soil.
Sample the finished surface when placing litter, including exposed wood.
Use the same geometry for shading, camera support and foot-height samples.
Record the permitted reach and the source for exposure. Keep other route
surfaces and protected clearances out of the root footprint.

When a dated survey or photograph shows paired wear on a route mapped as a
single unpaved path, derive two shallow treads within the solved width. Use
the same cross-section for terrain relief, material coverage and the reserve
for low plants. Let the observation fade out along the route and preserve
mapped crossings and clearances. Keep the width and depth of inferred
wear in the recipe provenance.

Inspect exposed substrates in grazing light at walking height and from a
distance that resolves larger relief. Measure height or normal variation
at both scales. Use bedding and weathering for broad rock and growth and
fracture for bark. Document evidence for locally smooth patches. Where
possible include a planar built finish with visible pores, joints and wear.

Evaluate water-surface reflection, water-column optics and submerged
structure independently. Compare the same visible bed patch from above
and below, carrying its recipes, weights, grain and relief across both
views. Use a grazing-light view where feasible.

Use matched Cycles and GLSL eye-level, oblique and moving views. Check a
dry/wet pair and a tile or detail boundary. Keep anchors and metric scale
through material, relief and geometry. Check for sliding cover, floating
plants, repetition and abrupt changes in coverage or shadow. Preserve
independent holdouts.

Record the Python/GLSL visual verdict on matched cameras and scenes. In later
realtime comparisons, record the workload, execution configuration, frame
time and peak memory during walking, driving and tile transitions. Use
EEVEE as a comparison backend under matched conditions where appropriate.
[Visual acceptance #2084](https://github.com/Weichwolf/outshine/issues/2084)
· [Movement acceptance #1960](https://github.com/Weichwolf/outshine/issues/1960)

[Worldwide environment #2225](https://github.com/Weichwolf/outshine/issues/2225)
· [Shared coordination #2090](https://github.com/Weichwolf/outshine/issues/2090)
· [Surface generation references](../papers.md#surface-sampling-and-growth)
