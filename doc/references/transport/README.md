# Procedural transport from map inputs

Owner: [#1964](https://github.com/Weichwolf/outshine/issues/1964).
OSM suggests destinations, connections, route envelopes and transport classes.
Outshine chooses which uses to serve and designs the routes within the terrain and
water constraints. A generated layout can relocate crossings, share carriageways
and omit optional branches only when necessary. Judge it by access, clearances,
grades and visual coherence.

Outshine's OSM/MVT topology reconstruction, endpoint-port/junction recipes and coupled
grade/profile fitting are our own development, not an implementation supplied wholesale
by Galin or Chen. [Python reference and generation research gaps](../procedural/outshine-generation.md)
identify the procedures and limits. Every new or revised algorithm first demonstrates
correctness and adequate cost in Python; shared GLSL may be tested on the GPU there.
The older investigations below retain historical context, not current acceptance claims.

| Reference | Relevant method | Boundary |
|---|---|---|
| [Galin et al., Eurographics 2010](https://perso.liris.cnrs.fr/egalin/Articles/2010-roads.pdf), [local PDF](eurographics/2010-procedural-generation-of-roads.pdf) | Smooth trajectories, procedural cross-sections, road/bridge/tunnel geometry and terrain excavation/embankments | Use model/contact generation; retain useful supplied OSM layout rather than rerouting every road |
| [Chen et al., SIGGRAPH 2008](siggraph/2008-interactive-procedural-street-modeling.pdf) | Street graph separated from generated geometry | Tensor-field network invention is not required for existing map inputs |
| [OSM2World RoadModule](https://github.com/tordanik/OSM2World/blob/master/core/src/main/java/org/osm2world/world/modules/RoadModule.java) | Road classes, lane layout, separate junction/connector recipes and surface selection | Java reference for geometry methods. Outshine verifies network behavior and measures performance in its own scenes. |
| [SUMO OSM import](https://sumo.dlr.de/docs/Networks/Import/OpenStreetMap.html), [source](https://github.com/eclipse-sumo/sumo/tree/main/src/netbuild) | Functional road/rail networks, junctions and explicit type mappings | Original OSM topology differs from clipped/generalized MVT; elevation reconstruction is heuristic |
| [CARLA standalone OpenDRIVE](https://carla.readthedocs.io/en/latest/adv_opendrive/), [source](https://github.com/carla-simulator/carla/tree/ue5-dev/LibCarla/source/carla/road) | Independently generated drivable road meshes, junction smoothing and spatial mesh chunks | OpenDRIVE already contains a richer road description; diagnostics must not hide gaps with widened roads or safety walls |

These are reusable building blocks, not proof of a complete functional 240 km world.
No requirement to add their runtimes, formats or source code to Outshine.

[Feasibility and minimum simplification](site-feasibility.md) explains how to
distinguish a necessary change from an incomplete search.

## Design references

Use shared construction rules worldwide. Climate and elevation can influence
design. Infer dimensions from use, mapped geometry and physical contacts.
Never select a style or a clearance profile by place, country or jurisdiction.
Use documented structures and regional standards as development comparisons.
Distinguish measured features from inferred details in each fixture.

When adopting a clause as a shared geometric bound, cite it. Record the edition,
use class, limit, measured extremum, location and coverage in
[#2208](https://github.com/Weichwolf/outshine/issues/2208). Measure the emitted
geometry along the full required route, including transitions. An opening
meets a vehicle clearance requirement only if the full swept envelope fits.
Keep inferred recipe limits separate from limits derived from a clause.
Load capacity, fire safety and other physical claims need their own inputs
and verification.

For single one-way bridge carriageways, project paint onto the fitted asphalt
triangles. Keep supplied lane counts when they fit. With only a trunk or
motorway classification, infer the count from the fitted width and the
existing 3.0 m or 3.75 m lane recipe. Markings signify the generated layout.
Curve offsets, stripe width and dash spacing are recipe parameters.
Keep a shared dash phase across loaded deck and ground surfaces. Continue
through an unambiguous at-grade chain while width, lane count, surface and
travel direction match. Project approach paint only on fitted bank pavement.
On a shared bridge surface, join equal-width, equal-count sections before
spacing dashes. Keep separators clear of overlapping merge and split arms.
Join equal-width pavement axes before buffering so bends at OSM way splits
keep a continuous asphalt surface.

River piers on shared bridge surfaces bear against the solved slab underside
and embed at least 3 m into the inferred bed, using the same geometric
footing recipe as other water spans. Bathymetry and structural capacity
require independent evidence.
Dry viaduct piers overlap the slab underside and extend at least 0.20 m below
the lowest terrain-lattice height under the whole footing. These offsets are
mesh contact allowances. Keep piers whose footprints cross the scene boundary.

| Scope | Recipe use | Source |
|---|---|---|
| Historic fabric | Preserve evidence from each construction phase and distinguish modern additions | [ICOMOS Venice Charter, Articles 9–13](https://www.icomos.org/images/DOCUMENTS/Charters/venice_e.pdf) |
| Building access | Clear openings, thresholds, ramps and paths serving buildings | [DIN 18040-1:2010-10](https://www.dinmedia.de/en/standard/din-18040-1/133692028), [ISO 21542:2021](https://www.iso.org/standard/71860.html) |
| Building stairs | Treads, risers and clear space by stair and occupancy category | [DIN 18065:2020-08](https://www.dinmedia.de/en/standard/din-18065/322316050) |
| Public walking surfaces | Public routes and open spaces. The shared, walkable cover deck uses a 2% gradient cap in every direction, rounded conservatively from the US pedestrian cross-slope reference of 1:48 (2.083%). Approach ramps have separate criteria. | [DIN 18040-3](https://www.dinmedia.de/de/norm/din-18040-3/223713891), [US Access Board R302 and R407](https://www.access-board.gov/prowag/technical.html) |
| Rail clearance | Choose a structure gauge by vehicle profile. The current scalar rail height and width are recipe defaults. | [DIN EN 15273-3](https://www.dinmedia.de/en/standard/din-en-15273-3/395762224), [DIN EN 15273-4](https://www.dinmedia.de/de/norm/din-en-15273-4/395762099) |
| Road clearance | Check the swept design vehicle for the road class. | [FHWA highway design](https://highways.fhwa.dot.gov/sites/fhwa.dot.gov/files/Chapter_09.pdf) |
| Bridge structure | Select plausible bearing and deck families. Current pier reach and slab depth are procedural geometry parameters. | [JRC Eurocode 1 bridge loads](https://eurocodes.jrc.ec.europa.eu/EN-Eurocodes/eurocode-1-actions-structures) |
| Canal passage | Fit the underside and an inferred channel bed across a mapped strip at the modeled water level. Des Seigneurs uses the charted 2.44 m headroom, 2 m draft and an 11 m test corridor based on the lock chamber width. Keep survey depths where available. Operating beam and water-level range need separate evidence. | [Parks Canada navigation diagram](https://parks.canada.ca/lhn-nhs/qc/canallachine/visit/cartes-maps/schema-navigation-diagram.aspx), [technical data](https://parks.canada.ca/lhn-nhs/qc/canallachine/visit/cartes-maps/technique-technical) |
| Historic balanced cantilever | Two towers, anchored outer arms, cantilevered inner arms and a suspended center truss. Fit the deck profile and check road and water clearance separately. | [Howrah Bridge authority, archived construction details](https://web.archive.org/web/20160304002803id_/http://www.howrahbridgekolkata.gov.in/Bridge_details_middle.htm) |

## Development comparisons

The Howrah development case has a mapped footprint with a verified source
outline and a published balanced-cantilever layout. Its original OSM outline
records both `bridge=cantilever` and `bridge:structure=suspension`. The authority
describes a suspended deck carried by cantilever trusses. Use the documented
construction to select the recipe. [OSM outline revision 8](https://www.openstreetmap.org/way/325369042/history/8)

The authority specifies a 1,500 ft central bay and a 564 ft suspended section
(457.20 m and 171.91 m at 0.3048 m/ft). It describes a 71 ft roadway and two
15 ft footways (21.64 m and 4.57 m each). Fit the published 1:40 grades
with a 4,000 ft radius vertical curve between the two bank contacts. Check
the 5.8 m carriageway opening and 8.8 m water opening independently. The
development crop supplies a scene water level. The published water opening
still needs its reference water level for comparison with the real bridge.
[Howrah Bridge authority](https://web.archive.org/web/20160304002803id_/http://www.howrahbridgekolkata.gov.in/Bridge_details_middle.htm)

The mapped span ends locate the outer arms. Fit the bank bearings to the entire
ground contact footprint. Keep the arm independent of the new approach deck and
check both road and footway clearances. The fitted bearing dimensions are inferred.

The freestanding stair overpass recipe joins mapped flights to a common deck.
Its geometric checks use the default 5.40 m opening above the emitted rail
heads, a 0.20 m riser cap and a 0.27 m minimum tread. Those are recipe limits.
Network-specific gauges, intermediate landings and structural design require
their own profiles and checks.

For a mapped bridge stair with a generic ramp flag, the stepped deck can fit
an inferred 0.65 m rolling strip inside the guard line. The recipe preserves
a continuous 1.20 m stair aisle, connects the strip to the flat treads at both
ends and derives its grade from the fitted bridge. The generic flag supplies
no accessibility classification. Use independently mapped accessible routes
and their applicable width, grade and landing profiles where available.

## Local source review

External revisions reviewed for comparison include
`OSM2World` (`8ec26a9e`), `sumo` (`fcc45c07`), `carla` (`28244ba2`), reviewed 2026-10-09.
Shallow sparse clones retain relevant geometry, network,
elevation and test modules. Record the actual commit when deriving an implementation.
Inspect topology, vertical constraints, shared boundary vertices and mesh recipes separately.
Evaluate selected methods against the same real Place inputs and visual/functional requirements.

## Closed surface bodies (Python, #50)

The SIGGRAPH 2008 pipeline separates the retained street graph from 3D geometry
(page 2, Figure 2). Galin et al. describe parameterized road cross-sections and
explicit terrain-relative road/bridge/tunnel segmentation (page 8, Figures 17–18).
Both local PDF pages were inspected visually on 2026-10-13.

`transport.close_surface` implements one smaller geometry step: cap an already
validated conforming XY mesh at its supplied vertex heights with a vertically
offset bottom and walls on directed outer/hole boundaries. Interior interfaces
receive no duplicate walls. This does not implement either paper's complete
network, profile or terrain solver.

`surface_solid_benchmark.py` compares sorting and dictionary grouping on identical
T/ring fixtures and a saved Vienna tile, requiring byte-identical closed meshes
and an independent oriented-edge/volume audit. Runtime and worker peak RSS are
offline CPU measurements; the showcase opens the exact meshes in Blender
Workbench. Heights in these inspections are explicit recipe assumptions.

## Whole-face anisotropic heights (Python, #20)

Following the SIGGRAPH graph/geometry separation and Galin cross-section model
above, an affine triangle has a constant height gradient. Bounding its normalized
two-dimensional norm therefore bounds the entire face; bounding edges alone does
not. `transport.fit_surface_heights` uses shared vertex heights and minimizes the
maximum change from a coarse DEM prior with fixed vertex contacts when supplied.
This is a smaller fixed-mesh reference operator, not either paper's full road solver.

[Clarabel's Python cone formulation](https://clarabel.org/stable/python/getting_started_py/)
provides the selected second-order cone solve. Its
[settings](https://clarabel.org/stable/api_settings/) supply iteration/time/thread
limits. The experiment compares it with SciPy/HiGHS and an inscribed regular
16-sided approximation of the same norm bound: conservative, with a smaller
feasible set. Both use identical saved inputs, quality bounds and solver time.
An independent cross-product normal audit decides whether a result is valid;
timeout alone neither authorizes nor forbids output. Time limits can overrun
within a solver step; preparation and full-worker peak RSS are measured separately.

[Mapterhorn data access](https://mapterhorn.com/data-access/) specifies the 512-pixel
Terrarium WebP source. A saved zoom-11 Vienna tile is sampled at pixel centres;
source bytes/URL/hash and original OpenFreeMap IDs are retained. Recipe grade bounds
are procedural choices, not measured lane tags. Shared heights remove steps but
do not prove C1, superelevation, drivable turns or terrain/building/plant contacts.
The latter require the coordinated spatial products in #18/#20/#47 before an API change.

## Conforming ground and explicit contacts (Python, #20)

Galin's section 6.2 and Figure 20 describe terrain modification around the generated
road, using refined terrain and excavation/embankment. Page 9 was inspected visually
on 2026-10-13. The current experiment partitions one domain into existing traffic
faces and their exterior with
[constrained Delaunay triangulation](https://shapely.readthedocs.io/en/2.1.2/reference/shapely.constrained_delaunay_triangles.html).
A shared bounded height solve avoids incompatible independently fixed road/soil
contacts. This is a coarse C0 composite top surface; it does not implement the paper's
clothoid trajectories, adaptive terrain fidelity, earth volumes or smooth transitions.

The footprint comparison checks
[coverage union](https://shapely.readthedocs.io/en/stable/reference/shapely.coverage_union.html)
against general union only after verifying edge-matched nonoverlapping inputs; output
coverage and boundary audit are identical. `geometry.SurfaceSampler` uses the
[query-only STRtree](https://shapely.readthedocs.io/en/2.1.2/strtree.html) over projected
facets, then evaluates their affine planes. The benchmark compares the distance
predicate with boxes plus the same exact distance filter and requires equal complete
contact results. Shared topological features select deterministically; stacked,
unshared or conflicting hits are unresolved. Surface kind/frame/source association
remain explicit at the caller; a projected spatial index has no implicit ground meaning.

## Constrained terrain repair (#434)

Deering, SIGGRAPH 1995, [author paper](https://www.michaelfrankdeering.com/Projects/HardWare/CompressedGeometry/SigGeometryCompression.pdf),
[local PDF](../geometry/siggraph/1995-geometry-compression.pdf), page 3 §4, inspected visually:
local position ranges and bounded precision. This author version omits result photos.
The transport facet-gradient/corner bound is independently derived; the compression
paper supplies background, not its correctness proof or any imported implementation.

For the real stair/bridge terrain repair (#434), Desbrun et al., SIGGRAPH 1999,
[original paper](https://people.eecs.berkeley.edu/~jrs/meshpapers/DesbrunMeyerSchroderBarr.pdf),
[local PDF](../geometry/siggraph/1999-implicit-fairing.pdf), page 2 §2.1 equation 2 and page 3 §2.7,
provides the membrane-energy and hard/soft-contact background. Both pages were
inspected visually. The experiment uses its own constrained scalar displacement
energy on fixed XY, with whole-facet class/bridge bounds; it does not implement
the paper's complete curvature-flow or volume-preservation algorithm.

## Fixed-plan terrain refinement: rejected visual candidate (#20)

Research starts with Lindstrom et al., SIGGRAPH 1996,
[primary paper](https://www.cs.princeton.edu/courses/archive/spr01/cs598b/papers/lindstrom96.pdf),
[local PDF](../terrain/siggraph/1996-continuous-height-field-lod.pdf): edge delta segments and
compatible neighbouring levels (page 4, Figure 3). Duchaineau et al., Visualization
1997, [primary paper](https://www.classes.cs.uchicago.edu/archive/2003/fall/23700-1/docs/roam.pdf),
[local PDF](../terrain/visualization/1997-roaming-terrain.pdf), page 4 Figures 3–5, describes
paired splits preserving conformity. Both diagram pages were inspected visually.

`ground_refinement.py` compares paired edge midpoints and face centroids on the
same saved Vienna mesh, 2500 added vertices, 65536 faces and 2:3 soil-grade limit.
Old vertices/roads/outer edges remain fixed. Each new height is projected onto
the exact scalar interval induced by whole-child gradient bounds; face-disjoint
batches keep those intervals independent. A local 45-point-per-face DEM check
further restricts changes. This is not ROAM's hierarchy or optimality algorithm;
the DEM check is sampled and is not a global source-error certificate.

The first version reduced RMS but increased held-out extreme errors. The local
quality interval corrected the measured regression. Centroids then improved
mean/RMS/p95 at lower cost than edge midpoints, while midpoints had the smaller
measured maximum. The actual 3D inspections still show triangular tent forms
and sharp creases. This candidate remains a rejected visual experiment, not an
approved terrain generator or library migration. Numeric grade/coverage and a
smaller aggregate source error do not prove an aesthetic improvement.

Fine triangles stay within their original affine parent. Maximum vertical
coarse/fine difference is therefore attained at a fine vertex. Linear vertex
morphs preserve gradient limits by convexity of the norm, but do not remove the
tent shapes or establish C1. The next method must reconsider interior terrain
connectivity instead of accumulating more fixed-edge fans.

## Soil connectivity after fixed-point refinement (#20)

Hoppe et al., SIGGRAPH 1993, [primary paper](https://hhoppe.com/meshopt.pdf),
[local PDF](../geometry/siggraph/1993-mesh-optimization.pdf), separates mesh connectivity from
positions and uses local edge swaps (page 5, Figures 4–6, visually inspected).
The experiment implements a smaller fixed-XYZ soil exchange, not the paper's
joint vertex/topology optimization. Roads, interfaces and outer edges remain fixed.

[GEOS Delaunay through Shapely](https://shapely.readthedocs.io/en/stable/reference/shapely.delaunay_triangles.html)
selects a candidate diagonal on strictly convex four-point patches; an angle gain
avoids cocircular tie cycles. The equal-budget alternative uses data-dependent
swaps. Both check every proposed whole-face gradient and the same 60 local DEM
probes, requiring lower squared residual and no larger sampled local maximum.
Face-disjoint batches retain a valid partial result on work-budget exhaustion.
Near-degenerate floating-point patches are skipped conservatively; neither path
claims complete constrained Delaunay or globally optimal fitting.

Reconnection removes many star-shaped ridges in opened same-camera 3D views and
improves independent saved-source probes without changing any XYZ. It remains C0.
Once new edges cross old parents, the earlier root-face vertical LOD certificate
no longer applies. Do not interpolate meshes using that invalid certificate.
Height/time/mesh/DEM limits and measured host costs are separate from runtime gates.

## External SDK operation handbook (#19)

The user-supplied CityEngine SDK 3.4.12206 core is an external comparison source.
`esri_transport_catalog.py` keeps exact ELF ranges, demangled signatures and PLT
imports; `esri_transport_ghidra.py` reuses the repository's Buildings protocol with
restricted disassembly and fresh complete exports. Boundary jumps use explicitly
recorded [Ghidra CALL_RETURN models](https://ghidra.re/ghidra_docs/api/ghidra/program/model/listing/FlowOverride.html).
These constrain analysis; they do not establish external control flow or C++ types.
Binary hashes, instruction ranges, call sites, generated reference hashes and
unverified paths remain in build outputs, never in the native library/runtime.

Isolated scalar oracles verify the public SDK version, offset helper, edge query
and line/ray modes. Analytic controls and saved traffic footprints distinguish
full inset domains from the helper's largest fragment, closed source endpoints
from SDK half-open queries, and real 3D contacts from closest-approach results.
Keep Python's required full domain/contact semantics; do not infer a generator
from matching individual functions or copy decompiled implementations.

SDK triangulation calls resolve to its pinned `libglutess.so` dependency. The
[Khronos GLU callback ABI](https://github.com/KhronosGroup/OpenGL-Refpages/blob/main/gl2.1/xhtml/gluTessCallback.xml)
permits an opaque-handle reference without guessed SDK object layouts. Raw
triangle strips can contain exact-zero primitives; the disclosed CAD adapter
removes those and conforms declared boundary points. This verifies the backend
with that adapter, not SDK Triangulator attributes, modes or Processor extrusion.
Those object ABIs remain open. Research continues from SIGGRAPH's graph/geometry
separation and the bounded Python comparisons above; the SDK is a handbook.
