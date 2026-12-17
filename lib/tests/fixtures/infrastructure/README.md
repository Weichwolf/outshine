# Worldwide infrastructure corpus

[`survey.csv`](survey.csv) fixes 150 survey windows across six inhabited
continents. Two cases per window give each continent 40 development cases and 10
holdouts. Holdout windows are reserved for final acceptance. Catalog preparation
uses source observations to confirm the required feature families and pin the
tiles. Development renders start with the Freudenau crossing.

The manifest covers 15 infrastructure families, each represented in both
splits. It pins 474 vector tiles and 159 elevation tiles. The nearest
development and holdout cases are approximately 83 km apart.

[`cases.json`](cases.json) records the selected OSM evidence, crop bounds, expected
route legs and check families. The source receipts pin the vector survey and
the local elevation tiles. Each view has coordinates, heading, eye height,
pitch and a fixed local-daylight time for the case. A location's preferred
family in the survey and its selected family can differ. The evidence describes
the delivered geometry and identifies source gaps for later checks.

A route leg lists its source family, start and end as latitude/longitude,
followed by the delivered one-way, access and layer values. Endpoints for
compound junctions are on the source approaches. An at-grade rail crossing
requires a shared source vertex with two railside legs and two roadside legs.
Separate modes keep separate connectivity. Links are acceptance requirements
where the fixture selects them as essential. Their source coordinates locate
the approaches for review. The generated plan can move an approach or replace
its alignment if it still serves the required connection and access.

## Development input recovery

Run the offline check before replay. Add `--fetch` to restore missing files
in the reference cache. Install the `corpus` extra alongside the rendering
dependencies for PMTiles recovery.

```sh
PYTHONPATH=.:lib nice -n 10 python -m lib.tests.fixtures.infrastructure.development_sources
PYTHONPATH=.:lib nice -n 10 python -m lib.tests.fixtures.infrastructure.development_sources --fetch
```

The 240 development cases use 375 vector and 127 elevation tiles including
pinned terrain neighbours. The command reports blocked cases and exits with
failure if any required input is unavailable. Readiness covers inputs only.
Use `--cache` to select a fresh directory if existing files differ. Preserve
the verified cache because upstream editions expire.

[OpenFreeMap](https://github.com/hyperknot/openfreemap#tile-versions) can
serve current data for expired versions. The recovery command tries the
November 22, 2026 edition and original URLs, then reads individual vector
tiles from the [PMTiles archive](https://btrfs.openfreemap.com/files.txt)
using byte ranges. It reports the retrieval origin and retains data under
the original key only when byte count and SHA-256 match the manifest.
It never changes the pins or requests tiles solely for holdout cases.

## Catalog preparation

Regenerate and compare the pinned manifest from the repository root.

```sh
outshine_corpus_tmp=$(mktemp -d "${TMPDIR:-/tmp}/outshine-corpus-verify.XXXXXXXX")
PYTHONPATH=lib build/blender-python/bin/python -m lib.tests.fixtures.infrastructure.catalog \
  --output "$outshine_corpus_tmp/cases.json"
cmp lib/tests/fixtures/infrastructure/cases.json "$outshine_corpus_tmp/cases.json"
PYTHONPATH=lib build/blender-python/bin/python -m lib.tests.fixtures.infrastructure.inventory \
  lib/tests/fixtures/infrastructure/cases.json --output "$outshine_corpus_tmp/layers.json"
cmp lib/tests/fixtures/infrastructure/layers.json "$outshine_corpus_tmp/layers.json"
```

[`layers.json`](layers.json) counts delivered class values and keys in the
pinned vector tiles. Counts include buffered tile duplicates. The owning
issues define which values affect geometry, layout, access, materials or labels.
The corpus and checked output are tracked under [#2215](https://github.com/Weichwolf/outshine/issues/2215)
and [#2208](https://github.com/Weichwolf/outshine/issues/2208).

Replay the development assemblies from the pinned cache and screen route
support at intervals of at most 0.5 m. Use a case, family or continent filter for a
focused pass.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.route_review \
  --case af-nairobi-central-2
```

Use `--family bridge` for the development bridges. Profiles sample mapped
legs at most 0.05 m apart on emitted travel faces clipped to the selected
deck layer and footprint. Omitted bridge layers default to 1. A missing
sample leaves the maximum grade unknown. Road limits come from the road
profile solver. Rail samples require a bed and both rail heads.

For roads and paths, `strip` measures uncovered plan area and lists materials
intersecting the space from 0.05 m above the supported surface to 4.80 m
on a 2.75 m lane or 2.10 m on a 0.80 m walk. Null means no usable floor
for that sweep. These are screening dimensions. Check low obstacles,
joints, approach continuity, route shifts, same-layer overlaps, structural
contacts and drainage separately. A mapped trace can miss a usable relocated
route. Unfitted pavement and ground over a tunnel do not certify an elevated
deck. For outlines without a leg, projected areas by material describe the
overlap only and can overlap each other.

For a steps leg, `stair_axis` screens the entire matching source line when
it fits inside the review window. A pinned leg can begin halfway up a flight.
The screen checks horizontal coverage for each level over a 0.80 m walking
strip and vertical closure across each rise. It reports runs separated by
at least 1.50 m along the axis and flags runs above 16 risers, internal
goings below 0.27 m or rises outside 0.10–0.20 m. At each end,
`port_offsets_m` reports the largest absolute height difference across 81
points 0.1 mm outside the end edge, or null for incomplete pavement support.
`port_grades` reports maximum absolute rise over run along and across the
stair on a 17 × 17 grid covering the first 0.80 m of adjoining pavement.
A null entry means support was incomplete. Check turns and route alignment
separately. A flush edge can still lead to a steep slope.
When the ground planner continues the stairs onto a pedestrian approach,
`extended_axis` repeats the sweep along the combined route. Inspect the
outer exits and side paths separately. At a bend the original end grid
can cross a tread or miss the turning pavement. For verified treads
and risers, `obstructions` lists non-pavement materials intersecting a sweep
from 2 mm to 2.10 m above the clipped horizontal treads. Check the list
separately from tread status. Other faces with a stair pavement material
and the continuation beyond the ports need separate review. The ground planner
keeps existing steps where a new landing cannot fit. Review flagged flights,
turn clearances, headroom, guards, surrounding terrain and both connections
on the fitted scene before accepting the site.

Add `--rail-journeys` without a case filter to drive every development
turnout and crossing. Each route checks both running heads, return routing
and sampled vehicle bodies against emitted triangles in both directions.
The probes use an 8 m tram module or a 12 m inspection car. A clear sample
set covers those poses only. Stacked tracks need an explicit running level.

The JSON lines retain alternative source traces, join their fragments and
sample the generated surfaces along the actual curves. Rail traces require
both running heads at the expected spacing. The 5 cm height tolerance
applies to the range of heights above the bed, including the transition
from exposed ballast to the groove floor. Road and
footway traces accept a single missing pavement sample between paved samples
only where a rail or groove meets their level. Use a support gap
to choose a candidate for inspection. A matching material in plan can belong
to another level. A relocated but functional route can lie outside the
observed alignment. Verify levels, direction, grades, physical clearances,
connections and the visual result on the fitted plan. The command leaves
the fixed holdout unused.

Use the Blender reference uploader for cropped Cycles comparisons. It
filters triangles that collapse at Blender's float32 vertex precision.
Keep the camera, lighting and upload path fixed when comparing fits.

Use `python -m lib.tests.fixtures.infrastructure.pedestrian_crossing_review
--case paris-austerlitz-platform-plaza` to follow both station stairs onto
the plaza. The fixture checks each approach to the shared footway junction
and the connection between aprons. Rebuild each 1.20 m strip on the emitted
walking faces and sweep it to 2.20 m above the pavement. A direct centreline
between the aprons can cross the bottom steps even on continuous paving.
The ground route search allows 10 mm for surface finishes. Report a failed
search as unresolved within the window and work limits.

Replay the local pedestrian crossings in Seattle, Sydney, Bangkok and Valparaiso with
`python -m lib.tests.fixtures.infrastructure.pedestrian_crossing_review`
and the same Python environment and cache. The fixture fixes both receiving
ports and the trial limits. The report distinguishes a missing crossing,
a longitudinally usable route and a route that also meets the crossfall
limit across its walking width. Use `--offset-m 4 3` to rebuild an overlapping
scene while holding the ports at their original geographic positions.
The two Cordillera cases distinguish separate road crossings within one
grouped vector footway. The upper case fixes the tested ports six metres
beyond the two landings on the same observed footway. The lower case has a
short mapped crossing and checks that ordinary assembly finds and builds
a connection to separate paving. The Adelaide station crop checks the
same outcome between pinned ports at an already usable local crossing.
A second Adelaide replay crosses both roads and the connecting walk
between pinned ports. Quito San Roque checks a link into a long, diagonal
receiver and a route starting farther inside the original landing. The
`vienna-schwedenplatz-stair-turn` case uses the development window of
`eu-vienna-schwedenplatz-2`. It checks an oblique entrance walk from the
public sidewalk, the lower landing, seven risers and the recessed threshold.
Independent sweeps follow the sidewalk through the turn and a nearby
entrance walk. Repeat with `--offset-m 4 3` to change the crop origin. The
entrance check does not assess the mapped public stair flight. The
Queensboro crop verifies a separate 30 m minimum connection. Zurich HB
checks the crossing, rebuilt landing and turn along the steep waterfront
pavement. Brisbane Roma Street checks the ground crossing, both graded
ramps and their tie-ins farther along the mapped receiving footways.
The western endpoint now lies 9.017 m beyond the original port. The
179 m minimum applies to the complete walk to the new fixed endpoint.
The sweep must pass within 2 cm of the original port without looping.
The replay also checks the original pair and the extension separately,
then reports all three lengths. It reconstructs the full 0.80 m strip on
the emitted pavement and checks 2.10 m of headroom.

The same scene tests a straight public footway over three closed service
roads. The fixed 61.848 m sweep includes both approaches and the gaps
between the roads. Only the direct trace is eligible. Check its support on
walking surfaces alone and clearance against all emitted geometry. Run the
same check with `--offset-m 4 3`.

`sydney-central-service-walks` uses the `oc-sydney-central-2` development
window. Follow the 113.796 m hillside walk through both closed driveways
and check the separate 7.000 m walk. The direct strip across the long
section uses the same support, grade, crossfall and headroom checks as
Brisbane. Include both ties for grade and crossfall checks over 119.556 m
across the full pavement, inset by 0.1 mm for window translation.
Repeat across the entire 126.037 m middle leg. Check longitudinal
grade across both outer legs including their ties. Report their
full-width crossfall separately. Measure the drop from the emitted wall
columns. Require continuous grip coverage above an exposed cut and no
redundant rail along a low cut. Follow the 144.567 m route from the T
junction through both mapped bends to the far port. Check every swept
end cap and the combined strip for support and headroom. Repeat at the
shifted origin. Inspect the retaining faces and their ends against the
existing sidewalk.

A null port length means the whole 3.574 m link to the next fork is
required. Follow the 148.141 m connected walk and check both turning
disks. Verify the remaining T arm for 1.80 m and the two fork arms for
1.80 and 0.90 m in both directions. With `--certify-ties`, inspect
`knots_m` for the 35 steep seams on the short fork exit from 5.40 m
down to 2.68 m. The selected seam is at 2.60 m.

Inspect the three steep outer approaches separately. The 11.22% cap
retains the earlier T regression threshold. The walking limit
remains 8%. Inspect the last fitted bend's `excluded_grade_cap` and
positive contradiction margin with `--certify-ties`. A site rejection
can trigger a second fit with drainage constraints.

The last 5.40 m leg includes the former seam. Check the remaining
1.28 m transition separately. With `--certify-ties`, inspect
`knots_m` for each excluded `seam_extension_m` from zero through
0.96 m. A missing pair leaves that exclusion unresolved.

Check all 46 doors in each crop. The stopped car levels its floor at
both bogies within the available suspension travel. Verify each deployed
bridge against the finished platform, including slope, headroom and both
seams. The fixture pins the continuous runs and bridge lengths per crop.

Add `--certify-ties` to inspect boarding pads and retained walks in order.
Group pad attempts by `pad_enu_m`. Compare `area_m2` and check each
rejected grid for a positive contradiction margin. On a fitted grid,
`excluded_change_m` bounds the peak vertex change from below as for
the strict bend pair. A missing margin leaves the trial unresolved.

Factors multiply a reach of 1.5 pavement widths at each end. The
extension pair counts additional lengths of the same size carried over
unusable pavement beyond the base fit. A pair in `ties_m` gives the
trial lengths at the same seams. A null value uses the original
transitions. The rise test reports excess in metres over all pairs of
seam knots. An infeasible mesh reports
the exact positive contradiction margin for its scaled linear system.
For a strict bend pair, compare `peak_change_m` with `excluded_change_m`
when present. The positive rational margin excludes the smaller vertex
correction bound on the same mesh with both seams fixed. It gives no
lower bound for another layout or for the volume of earthworks.
For a fallback bend, `fitted_grade_cap` includes the excess on the first leg
outside the swept path. When present, `excluded_grade_cap` has a
positive contradiction margin on this mesh. The proof excludes that
tighter cap with the same constraints. A candidate still needs the
site checks. Treat other failures as unresolved.

Run `pedestrian_crossing_review` with
`--case brisbane-roma-street-station-exit` and repeat with `--offset-m 4 3`.
Start at the pinned platform approach. Follow the emitted pavement
onto the stair head, check both flights together with their common
landing and follow the lower turn through the tunnel to each sidewalk
arm. Check the swept width, headroom and gradients at the appropriate
level. The surface road above the tunnel cannot supply missing floor.
Replay both street turns in both directions through the public ground
route query and check the full slope on the turn disk. Report horizontal
distances including the stair runs. This route requires stairs.

Repeat from the four doors of the two connected stops. The doorway
rectangle supports the initial 0.60 m to the centre. Starting there,
sweep 0.80 m in both directions to the stair head and check 2.10 m
headroom. Verify all turning disks against the full gradient norm
and compare the heights where the legs meet. Each longer route must join
the previous one at its landing centre. Report the distance
from each landing to each sidewalk separately from the fixed approach.
A shifted crop can select a different reference stop. On the departure
platform, project the emitted iron faces at grip height and require
one connected component per opening within 20 mm of its entire rim.
Check the closed hole and both sides of the open slot up to its mouth.

In the same windows follow all ten boarding runs around the physical
platform rims. Verify the paving profile along each segment, including
mesh intersections. For the six reference car stops, check contact
across both 1.20 m doors, the step to the emitted lip, support and
headroom on each landing square. Check the landing height and the
grade limits along and across the doorway. For each adjusted square,
check the full gradient magnitude through the surrounding taper.
The contact checks alone do not establish a step-free transfer
or onward travel from the other doors. Repeat the
boarding checks with `--case sydney-central-service-walks` and
`--case paris-austerlitz-platform-plaza` at their pinned centres.
A passing replay requires zero `pads_over_crossfall`. The report
includes the number of adjusted pads and their steepest transition.

Run `python -m lib.tests.fixtures.infrastructure.station_journey_review`
and repeat with `--offset-m 4 3` to link the station and entrance windows.
From each of these four landings follow the station flight, tunnel and western
exit arm. Trace the public sidewalk from that arm and from the building
landing to the same point in both directions. Check the common
4.00 × 0.80 m strip in absolute height and finish at the sill. The
reported horizontal distances include the stair runs. This case and
the walk from the covered rail spans share the T junction and the
approach to the entrance. The two walks reach the junction from
different directions.

The separate
`brisbane-roma-street-rail-decks` case follows the eastern sidewalk under
three rail decks and across the two open gaps. It checks a single sweep
between fixed ports and the conservative clearance of the fitted passage.
A second sweep starts on the open approach, follows three bends and ends
at the same northern port. A third sweep starts across the unmarked
busway on the far landing. Check the crossing itself and the whole
connected course on the final pavement. Clearance uses the highest
incident faces beneath each deck. At the T junction beyond the
busway, check the two turns back to the northern port and a separate
sweep between the transverse arms. Continue west across the next road
to the second covered walk from both the northern port and the eastern
arm. Check that duplicate descriptions of that crossing agree on the
fitted profile. Follow the next turn across both carriageways and the
refuge to the junction inside the pedestrian plaza. Check that the two
marked crossings share one profile route and that both approaches reach
the plaza. Continue across a single road surface with two observed
axes and the following marked road to the building approach. Exclude
the stair footprint from ground travel. Continue the 208.935 m walk
from the northern port through the lower landing to the four risers
and sill. The 2.395 m from landing to sill is a horizontal distance.
Repeat the same entry checks at `vienna-schwedenplatz-stair-turn` and
run both cases with `--offset-m 4 3`.

Match the route endpoint to the lower landing in plan and height.
Reconstruct the full 0.80 m strip from the emitted pavement. Between
the landing and first riser, check both gradient components on each
intersecting face. Heights vary linearly on a triangle, so the extrema
of the first rise on a clipped edge occur at its endpoints. Check all
such vertices. Project each vertical riser into its own plane and
require full closure between tread levels across the strip.

Test 2.10 m of headroom over the approach, apron and individual
treads against the scene, allowing 10 mm for finishes. Exclude contact
with each uphill riser by the 2 µm contact tolerance. At a recessed
closed door check overhead space to the facade and floor support to
the sill. The door swing, interior passage, moving body dynamics and
step-free access remain unverified.
The independent `sydney-central-rail-deck` case checks both open approaches
and the intervening span on one continuous trace.

Run `python -m lib.tests.fixtures.infrastructure.pedestrian_link_review` to
replay the lower Cordillera link proposal against the assembled native scene.
The fixed plan checks both pavement seams, a swept trace over the crossing
and added sidewalk, drainage, and seated retaining faces. `--mesh` exports
both crops for inspection. The proposal starts from the original pavement
and exercises the grade solver separately from automatic link placement.

[`brisbane-surface-roads.json`](brisbane-surface-roads.json) supplies an explicit
surface layout proposal for two shallow tunnel lanes above a deep motorway.
The replay fits a lateral shift around a parallel sidewalk, retains both lane
ends and checks the emitted road grades and connections in two crops. The two
covered motorway interiors use circular horizontal bends and an absolute floor
from the same coarse terrain, foundation and water plan. Two more crops check
both river crossings against the inferred bed mesh and the emitted water
surface. The northern main approaches extend the buried plan using tile-joined
one-way routes. They fit the motorway grade limit, foundation clearance, the
emitted overpass and the actual road heights across each surface tie. Assemble
the accepted northern approaches in two shifted windows that include the west
ramp's next bridge and the adjacent railway. Check the open carriageways for
upper ground and pavement. A tangent west exit replaces three old ramp
segments and joins the generated landward bridge approach through a retained
cut. Both crops check directed ports, contact heights and driveable grades.
The east ramp and the southern portal layout remain open.
Pass `--north-mesh` to export the assembled site. `--mesh`
and `--river-mesh` export the corresponding interior bore checks.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.surface_road_review
```

The Enoggera replay selects a west ramp that merges into the existing
northbound viaduct before the creek. It fits the retained cut and deck in
one profile and checks the emitted drive through the merge and across the
water in two shifted windows. It also checks the lower path and reports
unfitted source caps displaced by the accepted pavement.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.enoggera_road_review
```

The six-port Enoggera study rebuilds its authored alignments from the same
pinned source ways. It fits the motorway, both exits and all three additional
approaches once, then assembles the same plan in two shifted windows. It
checks the emitted pavement, grades, seams against retained roads, railway
continuity and lower clearances. It reports the difference between the
assembled road elevations across the two windows.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.enoggera_interchange_review
```

Pass `--upper-join` to resolve the directed motorway joint in the shifted
window. The review assigns both source ways to pavement, searches terminal
cuts within 130 m of the joint and derives the profile lift from the lower
road mesh. At the study's 4.50 m width the 5 m search step allows at most
676 pairs. The mounted result is checked at both deck seams and above the
lower emitted roads.

The Enoggera fork review fits three mapped approaches to two retained deck
exits in a window with a 420 m half-width. It checks pavement, grades, five
seams and slab clearance against retained crossing surfaces after assembly.
Pass `--shifted` to mount the same fit in the shifted 426 m window and repeat
the checks against its pavement. Pass `--search` to select ground contacts
from the built approaches with up to 24 trials. The source graph supplies the
split, both outgoing courses and the nested ground feeders. Expected ways and
deck identities are pinned for the replay. Pass `--path-contacts` to discover
lower access corridors from the route graph and verify both contacts against
the built walkway and ground pavement. The replay reports source identity,
supported width and permitted travel modes in each direction.
Pass `--mount-paths` to require automatic access fitting in both the original
and fork scenes. The replay reports installed pavement area, route length,
supports and displaced unfitted caps. Use `--mesh` to export the fitted surfaces.
Pass `--native-fork` to require the ordinary scene assembler to select and fit
three ground inlets and both deck exits.
Pass `--airport --shifted --mount-paths` to verify both motorway forks and
the cycleway in the 390 m window. The airport fork ties to the retained deck
and ground pavement and checks its clearance over the retained railway.
Pass `--west-coupled` to check the returning terminal, lower inlet, north merge
and their two independent crossings. Pass `--east-terminals` to check the
eastern split, merge and single outlet on ordinary assembly. Each accepts
`--shifted` to repeat the checks in the overlapping window.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.enoggera_fork_review
```

The ordinary Enoggera review uses two 250 m camera windows with automatic
assembly. It checks that the mounted transition is published with its deck
seats and that sampled pavement stays fixed when the camera moves.

```sh
PYTHONPATH=.:lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.enoggera_normal_deck_review
```

[`supplemental.json`](supplemental.json) adds cases outside the fixed 300 and
reuses their source receipts by tile key. Add any case-local `source_receipts`
to the URL-to-SHA256 pins before loading that case. The Brisbane case
distinguishes two bores in one source feature. Miraflores follows one bore into
two clipped surface approaches. Both require mapped ground contacts and check
geometry and materials under [#2219](https://github.com/Weichwolf/outshine/issues/2219).
Basel, Wellington and Serra do Rio do Rastro pin covered stream reaches with
both open approaches and the crossing road. They cover a free portal, a portal
inside the shoulder and a steep outlet.
Körbersee, Denver Foothills, Hakone and Innsbruck cover a paved track, a paved
cycleway, an unpaved track and an unpaved path over wet culverts. Raising the
open bed towards the local terrain reduces excavation while keeping the portal
inverts fixed. The fit limits the raise at terrain breaks on both banks and
propagates the existing grade bounds upstream and downstream.

| Development case | Maximum rise of open bed (m) | Minimum cover under route (m) |
| --- | ---: | ---: |
| Körbersee | 1.306 | 0.382 |
| Denver Foothills | 0.446 | 0.300 |
| Hakone | 0.139 | 0.388 |
| Innsbruck | 0.000 | 0.300 |

Rise is the maximum difference at matching bed vertices. Cover is the minimum
vertical separation over the intersection of route and roof triangles. All
four retain 0.720 m of normal headroom and the pre-cut route profile. These
checks use the culvert recipe dimensions.

Both renderers preserve the bank's soil relief and shade it from the
water level carried by its triangles. The damp band fades over an inferred
0.24 m above flowing water. The dry culvert case keeps the soil response
without a water-driven band. Regionally distinct sediment, revetment and
vegetation still require visual review.

The paved Denver ford preserves its at-grade walking and cycling connections.
Its pinned crossing has no overlap with a mapped water surface.
The wet Kyoto case uses a crossing split across two tiles and checks both bank
joins, the submerged paved width and the independent river surface.
The Brisbane Roma Street development tile `14/15155/9492` includes the
33.18 m bus bridge under feature ID `236312062`. Its `access=no` applies to
public route queries. The physical fit follows both mapped paved approaches.
Overlays against the fitted ground give 4.95 m and 4.33 m minimum modelled
clearance above the road and footway. The corresponding recipe bounds are
4.80 m and 2.70 m. Lane widths follow the busway default when width and
lane count are absent.

At Johannesburg Park Station (`af-johannesburg-park-1`), the mapped busway
branches and parking access share an inferred slab with separate route axes.
Both southern bridgeheads use a common ground contact. The selected contacts
lie 113.00 m and 108.68 m along their mapped ground approaches. The other
three contacts retain their 65.00 m reach. The model retains 4.95 m minimum
clearance over each of the two lower roads and 3.20 m over the footway.
The restricted busways retain their access rules.

The same pinned Johannesburg vector tile contains a private service overpass
east of Park Station under feature ID `15696689402`. Its lower approach shares
one endpoint with the span and crosses its interior once. Fix both upper ground
ties and fit the lower pavement inside its mapped width. Overlays between the
finished pavement and soffit give 4.95 m of clearance. Retaining walls close
the sides of the inferred cut. The access restriction remains in the route
graph. The 276 m review crop has full coverage of both upper ties.

[`basel-badischer-portal-review.json`](basel-badischer-portal-review.json) pins
the opposing portal views of the pedestrian and shared tram bores at
`eu-basel-badischer-1`. Replay with `render_scene` using the recorded cameras
and render settings, the corpus snapshot and the combined corpus and review
`source_pins`.

The Otira `contexts` entry supplies pinned sources up to both rail portals for
the two existing development crops. Its 1,067 mm track design covers the
bore, approaches and both fragments of the south bridge track.
[`otira-portal-review.json`](otira-portal-review.json) pins two portal cameras
and their additional sources. To replay, pass each `views` entry to
`render_scene` with Cycles and the recorded sample count. Use the recorded
camera settings, time and seed, the corpus snapshot, and the context's
`rail_designs`. Combine the corpus and context receipt hashes with the review
`source_pins`. Both views belong to the existing development cases.
The southern approach meets a profiled dry rail deck. A crop at the opposite
portal must use the same deck level and gauge. Compare fitted ballast heights
at common geographic stations and sample the emitted lining against the floor.
Verify a network structure gauge separately from the recipe's lining height.
Run the pinned Otira traversal from the repository root.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python \
  -m lib.tests.fixtures.infrastructure.rail_review otira-portal-review.json \
  --render build/shots/places
```

The replay probes both running rails and the ballast at intervals of at most
0.25 m. It checks a 12.00 m by 2.60 m inspection body on its 8.00 m wheelbase
against the emitted geometry at intervals of at most 0.50 m. The box spans
0.15 m to 3.70 m above the railheads at the vehicle centre. Body checks stop
one metre short of the course ends. The fixture defines a synthetic inspection
vehicle. The buried window places both portals outside the local mesh. The
optional Cycles frames follow the track into both portals. The interior camera
exposure is four stops above the exterior, with a forward inspection light in
each view.

The Rabat Bouregreg context extends the existing approach crop to both river
spans and uses the same manifest pins. Check the emitted soffits against the
modeled water surface and the pier foundations against the inferred bed.

[`hanoi-long-bien-truss.json`](hanoi-long-bien-truss.json) restores the steel
truss tags on the identified outline from [OSM way 874082896 revision 17](https://www.openstreetmap.org/way/874082896/history/17).
The generated truss follows the fitted deck and pier pairs across its local
sections. Panel and member dimensions are inferred. River piers use the
inferred bed wherever the bounds of a navigation opening are unspecified and
there is no mapped ferry route through the outline. Check the road and rail
envelopes and both stair landings for interference from steel members.
Its bridge and east approach use the recorded 1,000 mm gauge. The vector
snapshot uses two feature IDs for fragments of the bridge track. The ordered
OSM node coordinates restrict the gauge to those tracks when a vector feature
also contains other lines.
[Bridge track revision 25](https://www.openstreetmap.org/way/28366870/history/25)
· [East approach revision 17](https://www.openstreetmap.org/way/28378132/history/17)
For the east-end check, center the 148 m window on the mapped rail tie at
21.0461032° N, 105.8657089° E. Loaded vector tiles contain the continuous
outline and the lower-route controls outside that window. Verify the same
deck height from the corpus camera and at the tie before fitting the land
approach. [OSM tie node](https://www.openstreetmap.org/node/75622718)
The carried one-way roads use their mapped 1 m widths and canonical tile
seams. On the east approach the single mapped residential lane uses 2.75 m
and the two mapped motorcycle lanes share 2.50 m under the procedural
1.25 m lane rule. The approach widths are inferred from the recorded lane
counts and access tags.
[South deck](https://www.openstreetmap.org/way/163049860/history/49)
· [North deck](https://www.openstreetmap.org/way/452316545/history/40)
· [South approach](https://www.openstreetmap.org/way/163049861/history/21)
· [North approach](https://www.openstreetmap.org/way/1242148491/history/9)

The pinned Arthur’s Pass pedestrian underpass uses the mapped approaches
on either side of the rail formation. The west approach fits a 22.32 m ramp
whose steepest surface grade is 6.40%. The steeper east approach retains
20 treads. Both meet the same level bore with a 1.80 m recipe width and
2.40 m headroom. These are geometric checks for the modeled passage.

[`central-park-glade-arch.json`](central-park-glade-arch.json) supplies
`masonry_vaults` for the upper path identified in OSM. The documented 29 ft 6 in
span, 50 ft 7 in covered length and 10 ft crown convert to 8.9916, 15.4178 and
3.048 metres. Generate the sandstone portals, balustrades and brick vault from
those inputs. Fit the two lower grades to the pinned surface paths. Arch curvature,
stone sections and approach elevations are recipe choices. The construction
catalog records sandstone on the portals and fired clay brick inside the
vault. The archive and Conservancy views show panelled piers, moulded caps
and turned balusters. The recipe fits eight bays per side using nominal
2.45 m openings, 1.05 m piers and nine balusters per bay. These dimensions
are inferred. All balusters share the resolved sandstone finish. The
restoration record identifies 30 cast-stone replacements from 1981 whose
positions require separate evidence.
[Central Park Conservancy](https://www.centralparknyc.org/locations/glade-arch) ·
[Greensward Foundation and Municipal Archives drawings](https://www.echonyc.com/~parks/books/bridges21.html)

The Conservancy documents the plaza above the arch. Keep its width and fit
the 1.80 m walking strip together with both mapped approaches. Each fitted
ground patch reaches 7.20 m beyond the deck in its frame. Every intersecting
walking facet over 36.28 m of the course meets the recipe bounds of 8.00%
longitudinal grade and 2.00% crossfall. This region includes the full deck
and 3.60 m of each ground patch measured in the deck frame. The outer parts
of both patches blend back to the native crossfall. The lower vault and ramps
retain their geometry.

[`chicago-union-levels.json`](chicago-union-levels.json) supplements
`na-chicago-union-2` with original OSM way revisions and shared nodes. The
pinned tile groups 70 corridor fragments under one feature ID, with no floor
labels on those fragments. The original ways distinguish levels 0, −1 and −2
and identify stair landings. Use level and node identity for indoor contacts.
The fixture records an evidenced −1 to −2 stair and a separate intermediate
landing whose metric elevation is still open.
Its geometry test fits the seven mapped risers over the measured run with
an assumed 1.12 m relative rise. The US tread and riser limits used in the test
come from [ADA §504.2](https://www.access-board.gov/files/ada/ADA-Standards.pdf).
That test supplies landing heights explicitly. Station floor heights and
headroom need separate evidence before world integration.
The same fixture also pins the walk from the Track 9/11 door to a public
surface threshold through an upward escalator. The selected static escalator
profile follows the transition and horizontal-step layout in the
[KONE design guide, sections 5.7 and 5.9](https://distributors.kone.com/ru/Images/planning-guide-kone-escalators-and-autowalks_tcm179-19920.pdf).
Profile dimensions are a fit assumption. The track-floor elevation still
needs an independent anchor.
The indoor-route test fits both corridor sections to the landed escalator
using the original joints. It checks the modeled floor and the permitted
travel direction. World composition uses the same itinerary and clips the
building shell at the matched threshold. The outside apron and indoor floor
share the assembled sidewalk height. The 6 m trial rise remains a recipe
assumption until the track-floor elevation can be checked independently.
The shared door node also pins the original platform and both rail axes.
The selected low-platform recipe uses 8 in above rail and 61 in from
track centerline from the [Amtrak vehicle interface specification §12.1](https://www.amtrak.com/content/dam/projects/dotcom/english/public/documents/corporate/foia/exhibit-d-amtrak-single-level-fleet-replacement-technical-specification-1139.pdf).
The test checks those chosen dimensions, the mapped gauges and the joined doorway.
The roof recipe keeps 5.20 m above rail. The reference Superliner is
16 ft 2 in (4.9276 m) tall, leaving 0.2724 m in this static envelope.
[FRA equipment dimensions](https://railroads.dot.gov/sites/fra.dot.gov/files/fra_net/17735/HQ-2016-1117%20Final_Cimarron%2C%20KS.pdf)

[`london-bank-rails.json`](london-bank-rails.json) pins the original Northern
Line ways at `eu-london-bank-1`, including the shared northbound node and the
realigned southbound bore. The vector feature ID represents a merged line
and omits gauge and electrification. The two rail beds use fixed estimated
elevations so changing the render crop keeps the same height and track phase.
TfL reports an approximate 30 m platform depth for the older works and a
5.4 m diameter in the newer running tunnel section. The recipe cross-sections
are fit dimensions. The northbound width was increased from 4.4 m to 5.1 m
after the carriage roof failed the check on the mapped bend.
[TfL subsurface study §4.2.1](https://content.tfl.gov.uk/bscu-twao-envstatement-appendix14-2-geotechnicaldeskstudy-part1of2.pdf) ·
[TfL heritage statement, figure 5](https://tfl.gov.uk/cdn/static/cms/documents/bscu-lbc-mansionhouse-heritagestatement.pdf) ·
[TfL stock dimensions](https://foi.tfl.gov.uk/FOI-0838-2122/1995ts%20%28Northern%29%20Fact%20Sheet%20-%204th%20Edition.pdf)

For the OSM `4th_rail` tracks, TfL G3212 A1 §4.2.1 places the center and
outer conductor tops 38 mm and 75 mm above the running rails. The outer
center sits 406 mm from the running edge. Side and insulator placement
are recipe choices. Both outer conductors use the side away from their
passenger platforms.
[TfL Track Handbook 12](https://foi.tfl.gov.uk/FOI-3494-2526/G3212_Redacted.pdf)

The southbound platform uses stop [5183300152](https://www.openstreetmap.org/node/5183300152)
on the current track. Member [310008919](https://www.openstreetmap.org/way/310008919)
of the older platform relation is marked outdated and belongs to the
former alignment. The selected platform is 5 m wide per TfL and 112 m
long for 109 m of stock plus 3 m from TfL's planning guide. Its 725 mm
rise uses the TLAF profile. The 705 mm offset from the running edge
adds 25 mm to the 680 mm TLAF nominal for the mapped curve. The bore
widens through both ends and keeps the rail datum and phase. Actual
elevations, dynamic clearance and a boarding accessibility assessment
remain open.
[TfL upgrade](https://tfl.gov.uk/info-for/media/press-releases/2022/may/mayor-re-opens-bank-branch-of-northern-line-to-new-spacious-underground-platform-and-concourse) ·
[Planning Guide §3.11](https://foi.tfl.gov.uk/FOI-0523-2122/SPSG%202012_Redacted.pdf) ·
[S1156 A11 §§5.3 and 11.3](https://foi.tfl.gov.uk/FOI-0539-2425/S1156_Redacted.pdf)

TfL records conversion of the former southbound tunnel into a concourse
and four cross-passages to the new platform. The former edge anchors the
converted gallery. The gallery width, passage locations and cross-sections
are recipe fits. Mouths of 3.20 m allow for skew at the ends while retaining
3 m along the measured passage interiors. The model joins both floors at
the same elevation. The draft plan shows a 79 mm difference between the
new platform and the converted concourse. Surface entrances and other
platforms still need their own connections.
[TfL updated station layout, figure 1](https://content.tfl.gov.uk/eqia-bank-blockade-2022.pdf) ·
[TfL platform plan 9402](https://content.tfl.gov.uk/bscu-twao-planningdirectiondrawings.pdf)

The northbound platform projects the ends of
[310008920](https://www.openstreetmap.org/way/310008920) onto the track
that contains stop 5183300153. The 107.75 m longitudinal extent follows
the mapped edge. A 765 mm offset from the running edge clears the sampled
static vehicle at the curved end. The trial 705 mm offset interfered
there. OSM footways [569024788](https://www.openstreetmap.org/way/569024788)
and [569024792](https://www.openstreetmap.org/way/569024792) join the
platform to the converted gallery. Their apertures follow the mapped
alignments with selected dimensions. The two modeled rail beds share
an estimated datum to match the adjoining floors. TfL shows several
additional openings and stairs. The survey elevations, other transfers,
surface access and dynamic boarding clearance remain open.
[TfL figure 4.1](https://content.tfl.gov.uk/bscu-twao-envstatement-esfiguresvolume.pdf)

[`brisbane-story-bridge.json`](brisbane-story-bridge.json) supplies
`water_bridge_profiles` to `render_png` for the Story Bridge. Chart BR-4 gives
30.0 m headroom. The modeled corridor follows the mapped river axis and spans
30.4 m, four 7.60 m CityCat beams for two vessels and two beam-widths of
combined separation and side margin. Its width is a simulation assumption.
The [heritage trail](https://www.brisbane.qld.gov.au/events-arts-and-culture/art-and-culture/heritage-trails/brisbane-river-heritage-trail)
records a 281.7 m main span. The [Concrete Institute](https://concreteinstitute.com.au/an-iconic-concrete-story/)
records the 94 m suspended center section. Place those spans on the mapped
outline and retain both mapped footways and the paved carriageways. Fit the
towers on paired bearings so the riverbank path stays open below. The
symmetrical vertical profile uses a 1.5% approach grade and a 1,700 m
vertical radius to fit the northern shared paths and their stairs. The
charted shipping clearance fixes the minimum elevation of the center bay.
The profile, visible bearing dimensions and member sizes are recipe
assumptions. Fit each mapped northern carriageway to its ground mouth. The
southern carriageways continue on the same elevated layer beyond the
historic outline. The directed graph traces two incoming branches and one
outgoing branch to separate ground contacts. Fit the continuation to the
historic deck and the ground ties, leaving lower corridors open. The fit
also reserves the generated roof envelopes along the elevated route. The
development crop includes the entire road continuation. Trace the western
shared path from the first crossing of the historic deck edge to its
mapped ground path. Exact shared ground nodes distinguish side-path joins
from separate lower crossings. The 577.37 m fit has a 1.80 m deck seam,
8.0% maximum longitudinal grade, 4.5% maximum elevated crossfall, and
32.48 m maximum spacing between columns or end bearings. The eastern
shared path follows a 75.82 m mapped intermediate level and reaches the
ground after 632.09 m. Its maximum longitudinal grade is 8.0%. Fit the
steep ground connection with a local landing pinned to the ramp and the
outer terrain. The walking strip across the first 5 m of ground uses a
2.0% recipe crossfall bound. Where the adjacent stair landing overlaps
the walking strip, both use the fitted ground height and transition to
the fixed stair edge. The elevated path uses its 4.5% crossfall
envelope along the mapped bridge sections. A 52.50 m steel truss clears
the building between two bearings and
gives at least 3.84 m headroom over a 1.26 m clear strip. These are recipe
checks. Pass the fixture's `transport_attributes` to keep the pinned
three-lane count for each one-way carriageway. The outlined main deck
fits six 3 m lanes within its 18 m carriageway recipe. Pack the southern
carriageways jointly between the shared paths. The northbound arms
contribute one and two lanes, and the southbound approach has three.
Fit the roadway heights along the resulting lane axes and project paint
onto those surfaces. Match the three ground ties to the mapped lane
counts with the trunk-road recipe of 3 m per lane: 3, 6 and 9 m. Use
the same widths in ground paving, grade fits and clearance checks.
Carry the edge stripes and dash phase onto the first mapped ground
section with the same lane count. Project paint onto its actual road
triangles. Stop where that ground section ends.
Connections farther into the ground network and end-to-end
accessibility of the eastern walking route remain open.
[Northbound source way](https://www.openstreetmap.org/way/575920451/history/11)
· [Southbound source way](https://www.openstreetmap.org/way/1154158840/history/6)
· [One-lane arm](https://www.openstreetmap.org/way/356917472/history/12)
· [Two-lane arm](https://www.openstreetmap.org/way/356917473/history/12)

[`venice-papadopoli.json`](venice-papadopoli.json) supplies `water_bridge_profiles`
to `render_png` for the Piazzale Roma stair bridge. The Iuav atlas records 12
steel inserts per flight, a 1.25 m lane, 7% treads and 20% overall insert grade.
Fit each insert length to the mapped stair run and estimated landing height.
The retrofit needs mapped stair flights with a ramp and adjoining walking ways.
The atlas documents a polycentric arch. The recipe fits three tangent
circular arcs to the mapped canal and the landing clearance. A shoulder
radius of half the rise is a recipe assumption. The crown radius follows
from tangency. A bounded solve sets the rise, the mesh limits arc
approximation error to 5 mm, and the fitted stair deck retains at least
0.25 m of cover. The pinned opening clears 2.40 m over 6.42 m across
5,445 samples. The limestone balustrades sit outside the documented ramp
and its handrails.

[`tsing-ma-suspension.json`](tsing-ma-suspension.json) supplies `suspension_designs`
to `render_png` for the two Tsing Ma development cases. OpenFreeMap preserves
the outline ID. The pinned original OSM way supplies the suspension tag. Its
outline and the published span dimensions place the cable saddles in one
geographic profile. A lower deck plane is fitted to the navigation opening
and the inferred eastern rail approach elevation. Both deck levels use this
grade across wet and dry windows. The cable, rail and pier elevations are
procedural estimates. At the eastern approach the slab cuts through the bank
while keeping water out of the excavation.
The grouped rail features use the node coordinates of the documented
[way 517711049](https://www.openstreetmap.org/way/517711049/history/10) and
[way 26321818](https://www.openstreetmap.org/way/26321818/history/37) to scope
the 1,432 mm gauge.
The two deck levels share their cable and tower assembly. The abutting Ma Wan
Viaduct uses both deck elevations, an outer concrete box and five estimated
intermediate pier positions across its six reported spans. Check the mapped
road and rail continuity across the shared seam and after a dry crop drops the
suspension outline. The Ma Wan context in [`supplemental.json`](supplemental.json)
pins the approach window. [#2219](https://github.com/Weichwolf/outshine/issues/2219)

The inland outline shares its end edge with Kap Shui Mun. The latter is mapped
on layer 3 while the two rail tracks and lower roads continue on layer 2. The
linked outlines use one deck profile for the carried layers so that the
outline's own layer cannot cut a track or change its elevation. Inspect this
seam at 22.34613° N, 114.05850° E with a 235 m render radius and the same pinned
source tiles. The profile estimates the seam geometry.

View the cable-stayed assembly at 22.34417156° N, 114.05549615° E with a
435 m render radius and 490 m source radius. The 160 m side spans and 430 m
main span scale to the 753.69 m outline, excluding the 70 m Lantau approach.
Two concrete towers carry 176 stays in paired fans. The main span uses steel
webs between the concrete slabs, and the side spans use concrete box walls.
Member sizes, tower cap datum, stay stations and founding elevations are
inferred. The documented lane cross-section and the central air gap still
require a fit.
[Highways Department factsheet](https://www.hyd.gov.hk/en/information_corner/hyd_factsheets/doc/e_Kap_Shui_Mun_Bridge.pdf)

At 22.34221916° N, 114.05250013° E, use a 190 m render radius with the
same source receipts for the 70 m concrete Lantau approach. Fit its upper
box to the two mapped motorway axes and retain the two tracks below it.
Carry the original single-lane operating-road width through its explicit
source join and keep the road private. The second operating road enters a
different tunnel directly from the main span. The approach ends at the
mapped transitions to layer 4 and tunnel ways. The two decks share a
100 m eased grade transition near the Ma Wan seam and descend toward
Lantau at up to 1.07%. The lower slab target is 52 m in the fixture datum.
At both mapped railway transitions the running bed is about 3 m above the
terrain. Run the two tracks on the mapped axes through open approaches.
The generated portals occur where the rising ground can cover the full bore,
about 80 m and 89 m from the bridge. Both transitions retain the gauge and
meet the deck grade. The modeled operating-road clearance below the deck
remains 5.71 m. At a 320 m render radius, follow the two layer-4 motorway
segments from the concrete deck to their at-grade continuations. Fit each
carriageway to both transverse contacts and keep supports clear of the
rail corridors. The tightest modeled rail opening below the extensions is
5.52 m above the running bed. The one-way operating road leaves the lower
deck under the upper slab, spans both crossing roads below it and enters the
hillside in one lane. Its covered section starts about 98 m along the modeled
route. The receiving road stays above the separate rail lining. The reversible
operating road uses one shared descending pavement and separate inbound and
outbound bores. The gallery and ramp limits apply to their respective sections.
Refine the terrain along the connected receiving roads, preserving the
original terrain edges at the patch boundary and the existing crossings.
At 350 m and 390 m crop radii, both centerlines peak at 7.00%. At 350 m
the same bound holds at roughly 0.125 m stations on the centerline and
four parallel alignments out to 3.5 m on each side. The raw centerlines
reached 8.79% and 9.19%. The 7% limit is the motorway recipe target.
At 390 m, the shared pavement stays within the 4.5% recipe crossfall over
the final 20 m on both incoming merge arms and the first 12 m on all three
arms of the reverse split. Both landing routes remain continuous, and the
tightest measured rail opening stays at 5.52 m. Blender driving views show
continuous pavement and angular cuts along some shoulders. At the long
ground join, fit deck and apron together. Across the central 6.75 m of the
7.5 m pavement, the change between adjacent 2 m mean grades drops from
5.00 to at most 1.20 percentage points on 21 tracks. The 20 interleaved
checks reach 1.24 percentage points. The 1.20 target is the recipe value.
Smooth the terrain correction along the shoulders with the pavement,
structure contacts and patch boundary pinned. At this crop, the 95th
percentile of the slope-vector change across affected triangle edges falls
from 0.243 to 0.206. Across the central 6.75 m of both parent-deck joins, 41
driving lines measure at most 1.01 and 1.20 percentage points between
adjacent 2 m mean grades. The short join previously reached 1.41. Select
the upper layer for this check so a rounded seam coordinate cannot return
the road below. The 32.83 m transverse edge reserves 15.46 m for the two
joined carriageways and their guard clearances. Guard mesh was found at all
666 sampled positions on the remaining edge spans and at none of 580
sampled positions inside the road ports. Four driving views replayed the
normal sidewalk edge blend. The pale hillside bands still trace to mapped
footways. The pinned at-grade footways carry neither `surface` nor `width`;
one group has `access=no`. Their concrete-like render and 1.8 m width are
provisional defaults. Field surface and width remain unverified.
Carry the edge lines and lane-divider dash phase onto each compatible
receiving way. Project the markings onto the emitted pavement.
[Lower road outside the approach](https://www.openstreetmap.org/way/226854604/history/24) ·
[Lower road over the approach](https://www.openstreetmap.org/way/1466757759/history/5)

Pass `transport_attributes` from the same fixture to retain the 1,432 mm
gauge and the single-lane private service roads. The Tsing Yi context pins
the eastern rail window and cross-tile approach. Both direct bridge-to-tunnel
entries inherit their grade and gauge from the bridge and stay lined through
the first buried stretch. The station-side window shows the layer-2 main track
and siding at 1,432 mm. The second main track approaches the station on layer 3.
Its transverse frames straddle the lower railway. The tunnel profile can lower
this deck within its independent clearance limits. A dry cut joins the deck to
the bore while retaining the footpath over the first covered section. Check
the soffit over the lower rails and the continuous upper running profile.
The rail clearance here is a geometric recipe envelope.
See OSM ways [220096046](https://www.openstreetmap.org/way/220096046/history/21),
[220096050](https://www.openstreetmap.org/way/220096050/history/14), and
[220096061](https://www.openstreetmap.org/way/220096061/history/13).

The Prague main station development tile `14/8849/5550` carries an access-restricted
service road and three rail tracks on deck `4990971682`. The tagged road extends
10.178 m west and 0.745 m east beyond the mapped deck. In a 160 m crop the
fallback pavement would drop 7.734 m at each deck edge. The generator records
two unjoined road ends. The middle track now connects east along its mapped
370.75 m course, including 3.30 m of overlap onto the deck. Across the 3.30 m
ballast seam the sampled height difference is at most 0.21 mm. The fitted
longitudinal grade is at most 3.00%. The eastern road ramp follows the mapped
service approach for 93.91 m from the deck edge. It retains a clear 3.00 m
driving corridor beside the building and footway. The emitted road samples
reach 14.02% grade and 0.00594 m⁻¹ grade change over the 2 m grade sample.
Both seams are height-matched. The western road ramp adds 80.11 m of continuous
profile to the existing three-arm junction and reaches 17.00% grade. The
longitudinal grade change on its through course stays within 0.006 m⁻¹. The
compact junction pavement matches the existing ground along 7.53 m of exposed
edge. Each measured turn has a swept 2.00 m envelope at 4.00 m centreline radius.
The outer eastern track also connects over a 370.59 m profile, including its
overlap with the deck. The centreline stays within 3.00% grade. Allowing 0.26 m
of cut below the terrain-derived axis target fits it through the upper part of
the approach at the original endpoint elevation. The ground outside the axis
has a separate cross-slope. At the steepest shoulder, the cut down to the top
of the ballast reaches 1.12 m. The northwestern track follows 10.59 m of mapped
bridge axis beyond the slab and then 214.40 m of mapped ground approach. It
meets the mapped portal and stays within 3.00% centreline grade. In the 250 m
reference crop the western turnout uses the last 49 m of that approach and
adds the shared bed to the western stem and the second mapped arm. The
3.30 m transfer section inherits both elevation and longitudinal grade. Both
rendered running rails were present at all 601 samples on the selected 60.19 m
path through the turnout. The 3.30 m formation also carries the fitted grade
across the ballast shoulders. At the discontinuity on the north rim, adjacent
points 0.171 m apart now differ by 5.14 mm in height, down from 146.06 mm
when the grade constraint covered only the sleeper band. The continuous
earthwork along that side meets 41.00 m of the fitted formation. The adjoining
yard turnout now shares a formation with the first turnout across their common
course. Its selected running path continues onto a 7.71 m stock-rail piece at
the west edge of the crop. The third turnout extends this route to 227.22 m.
Both rail heads are present at 2,272 samples spaced about 0.10 m apart, and the
sampled centreline grade stays within 3.00%. At the closest parallel track,
the two axes are 2.43 m apart. Trimming only the turnout's ballast shoulder
keeps the adjacent sleeper envelope. All 458 sampled positions on that track
retain both rail heads at their previous elevations in that comparison.
The next fit recovers an overshot yard end in tile `14/8849/5550`. Feature
`81028980` ends 2.34 m beyond its unique intersection with through feature
`46295320`. The crossing angle is 3.30° and the end is 0.14 m off the stock
axis, within the source quantization. Seating that end as a turnout gives
the fourth switch a connected stock route. Its connecting course and the
preceding branch carry both heads at 1,385 samples on 138.45 m. The fifth
turnout retains its through route and a shortened divergent path. Both rail
heads are present at 2,289 samples on the 228.86 m through course.
In the crop shifted 110 m west, a newly included track crowds the turnout's
shared stem. Shortening that stem preserves its existing junction contact
and restores both heads at all 2,289 through-course sample stations. The
adjacent routes retain every previously covered station in the measured windows.
Two yard lines in feature `81028980` approach within 0.38 m at an unjoined
endpoint, then diverge. They now share a fitted turnout at the projected
endpoint. The previous 1.3 m gap on the yard route is closed. Both running
heads are present at 2,421 samples over 241.99 m, and the sampled grade
stays within 3.00%. Both service ramps retain their footprints and
heights. A controlled viaduct with two landings carries both rail heads at
all 1,491 samples over 298 m with a grade of at most 3.00%. The two landings
share one rail and sleeper sweep.

The remaining two western tracks now share one grade solution with the
existing Prague yard turnouts. In the 250 m crop the running paths are
199.34 m and 193.46 m long and stay within 3.00% grade. Both rail heads are
present at 1,994 and 1,936 stations respectively. At each handoff all 4,001
samples per rail over 0.40 m have running surface. The maximum difference
across the two ballast seams is below 0.001 mm. Three existing paths retain
both heads at all 6,041 comparison stations. Both road ramps retain their
shapes and heights. Enlarging the crop to 350 m retains both joints and the
3.00% grade limit.

At the north track's eastern end, bridge `259213310` feeds routes
`46295320` and `81028980`. The latter reaches another switch after 39.16 m.
The short layer-zero bridge `14224279922` overlaps the explicitly layered
stem. The fit seats both switches against the selected deck's own grade and
publishes only the land portion as earthwork. In the 250 m crop the selected
main path is 208.54 m, with both heads at all 2,086 sampled stations. The
75.27 m selected yard path has both heads at all 754 stations. Both paths
stay within 3.00% grade. The 350 m crop retains the bridge switch and the
yard switch. Farther yard connections and the retaining-wall finish stay
open under [#2219](https://github.com/Weichwolf/outshine/issues/2219).

The same fork fit also applies to standalone rail decks. In the Brisbane
development tile, the approach at `-27.47778783, 153.02033007` keeps both
heads at all 2,053 stations over the 205.19 m main path and all 1,989 stations
over the 198.76 m yard path in the 250 m crop. At Washington Union
(`38.90785749, -77.00248182`), a 44.58 m source trace shares the other end of
the 45.60 m stem and stays within the 0.20 m alignment band. The fork uses one
set of rails there. Both heads are present at all 2,428 stations on its
242.69 m selected path. Both sites keep the deck seam in the 160 m and 250 m
crops and stay within 3.00% grade.

At Sydney Central (`-33.88317998, 151.20787024`), the 250 m crop joins the
compound bridge turnout to the retained ground track. The neighboring
platforms tagged with a positive layer have parallel surface tracks on
both sides. Their elongated roof footprints now produce open canopies,
and the mapped platform areas fit the boarding edges. The turnout and
adjacent track keep separate hardware and share a boundary where an
overlapping ballast shoulder was trimmed. Both heads are present at all
2,430 samples over the 242.84 m adjacent track. The lowest measured roof
clearance over its rail heads is 5.40 m. The short cross-track building
spans both tracks on two end supports. Both heads are present at 321 stations
over 32 m each, with measured soffit clearances of 5.754 m and 5.706 m.
The surveyed rail approaches, nearby platform evidence and support width
govern the inference. [#2219](https://github.com/Weichwolf/outshine/issues/2219)

The Eddy Avenue light-rail crossing in the same crop now uses one 59.12 m
deck through the bend between mapped layers 1 and 2. The emitted rail heads
cover all 600 and 584 samples at approximately 0.10 m. At the two road
centerline crossings the measured vertical gaps to the slab soffit are
7.41 m and 7.04 m. The restricted service way shares this trace. The
93.63 m mapped bore and the open ground tie still need continuous profiles.
The overview and underpass views expose both remaining ends. [#2219](https://github.com/Weichwolf/outshine/issues/2219)

The western road viaduct in the same crop carries a 147.08 m light-rail
course on one side of the independent carriageway. Both heads are present
at 1,461 and 1,481 samples at roughly 0.10 m. The peak sampled grade is
3.46%. The station passage joins both viaducts over a 94.20 m covered
course on the mapped building plinth. At the midpoint, the bridge heights
and grade limit put the rail floor 14.30 m above the earth-bore limit.
The shell meets the fitted decks and clears their guard openings. Both
heads are present at 948 and 937 interior samples and at all 24 portal
probes, including 5 mm before and after each seat. The peak sampled grade
is 2.44%. The floor-to-soffit distance is 4.70 m within 3 mm at 470
centerline stations.

The dense mapped knots at the east street bend now fit a continuous
horizontal alignment. In a 315 m source window measured from the eastern
deck seat, the 314.35 m fit has a minimum 14.00 m curve radius and stays
within 1.15 m of the source in both directions. It retains both end
tangents. The graph records a shared street contact at source station
229.47 m.

The east approach now crosses the street and reaches terrain after 308.80 m.
The solver fits the running heights and the adjoining road and path mesh
together. The narrow strip around the rail heads meets the crossing paving,
and the ballast shoulders retain their own grade. The interior grades stay
within 8.5% on the road and 8% on the paths. The apron meets the native
terrain at the sampled exterior to within 0.1 mm.

At `-33.88099, 151.20596` and `-33.88074, 151.20635`, both heads are
present at all 3,101 and 3,073 probes in each crop, and peak sampled rail
grade is 6.00%. The fitted course lengths agree within 1 mm. At the 241
probes on the paved crossing in the first crop, the head rise above the
paving ranges from 7.0 to 11.6 mm and both flangeways are present.

A second fit retains that approach and extends its rail bed by 141.13 m
through a service road, two footways and a tertiary road. It shares the
previous end section and grade, and sets the rail, flangeways and crossing
pavement together. The four contacts occur at 327.04, 348.85, 360.35 and
370.61 m on the source axis. At nine probes around each contact on each
rail, the head rises 7 mm above the pavement and the flangeway floor is
36 mm below the head. Seven probes on each head, from 20 mm before to
20 mm after the old end section, span 0.82 mm in elevation.

Both crops fit 449.94 m of continuous approach through those crossings.

The next fit extends the approach another 459.20 m. It lowers the rails
into the pedestrian plaza between source stations 476.60 and 899.40 m,
keeps the mapped footways attached to the plaza, and returns to ballast
beyond it. The curve at the previous fit's end takes the same transverse
section and grade. The complete fit is 909.14 m in both crops, within 2 mm,
and sampled head grade peaks at 6.00%. Both uncropped rail heads are
present at 9,105 and 9,076 probes in the shifted crop at about 0.10 m.
At six interior footway contacts, the local render meshes have pavement
and both flangeways at all nine samples on each rail. The heads rise
7.0–7.5 mm above the pavement.

The shared source-tile fit joins the plaza outlet to two footways and a
cycleway at source stations 905.40, 913.96 and 919.84 m in the farther
crop. It reaches 941.11 m in the near crop and 941.12 m at
`-33.87984, 151.20335`. The farther crop uses the same deck contact
outside its draw extent. The local meshes cover both heads at all 7,083
and 7,051 probes in the near crop and all 5,000 and 5,009 probes in the
farther crop, spaced about 0.10 m apart. The sampled grades peak at
6.00% and 5.81% respectively.

At 2,440 common probes across the 122 m overlap, the height difference
peaks at 1.72 mm, down from 0.17 m with independent fits. At the three
new outlet contacts, all nine samples per head find paving and
flangeways. Median head rise is 7.00–7.26 mm. A paved shoulder still
carries the adjacent track along the narrow plaza edge.

A mapped diverging course crosses the fitted through track at 20.6°.
The switch and crossing use the same projected heads and flangeways
in both crops. The flangeways cut through the affected through-rail
hardware while the remaining hardware retains the fitted profile.
The four running paths at the crossing have their intended heads or
clear slots at 801 probes per head in each crop over 8 m. Sampled grade
in that window peaks at 4.32%. Across the 54.63 m fitted diverging
course, both sides have rail or flangeway at all 1,101 probes per side
in the farther crop.

On the adjacent 198.58 m embedded course north of the switch, the
longitudinal mesh grades of the two rail heads drop from 6.51% and
6.66% to 6.00% at approximately 0.10 m probe spacing. In the crop
centered at `-33.87867, 151.20495`, both heads meet 6.00% across 1,977
and 1,976 usable intervals on that course. The fitter can correct
faces with free vertices next to fixed contacts. Farther north, two
148 m courses still reach 6.72%. Local steep faces near their plaza
entrance overlap reserved light-rail land or the underlying rail tunnel.

Where the source marks layered rail tunnels, the street-rail fit can add
cover while keeping the ends of each mapped tunnel segment fixed. The
fixed end length is 30 m, the distance for a 6 percentage point grade
reversal at the rail recipe's 0.2 percentage points per metre. All
vertices of terrain triangles that intersect the mapped bore footprint
stay at or above their input height. In the same crop the number of
0.10 m intervals above 6.001% drops from 2,119 to 847 across the four
heads on the two northern courses. The highest remaining grade is 6.72%.
The crop has mapped underground rails but no fitted bores for those lines.

The underground route graph now traces two separate Sydney Central courses
of 4.89 km and 5.24 km across source tile seams and the mapped layer changes
between -2, -3 and -4. At the south ends, each tunnel meets its own unroofed
rail approach tagged layer -1. Those approaches need fitted open-cut
profiles before the bores can be accepted. A controlled two-layer fixture
retains both rail heads at 41 stations per head across the layer change
and preserves 4.70 m of clearance above the ballast floor.

The open-cut recipe joins an existing formation to the buried continuation
and retains the mapped surface anchor when a reference crop clips that
formation. In the 67 m controlled fixture, both rail heads cover 669 samples
each at 0.10 m spacing and stay within the 3.00% grade limit. The portal
preserves 4.70 m above the ballast. The 42 m and 61 m crop radii agree at
all 117 sampled ballast elevations within 0.1 µm.

At the Sydney leads, mapped buildings span the cuttings about 47 m before
the tagged tunnel mouths. The rail profiles fit below the modelled flat
roof envelopes. The open shoulders narrow between the two tracks near
the surface junction, while both bores retain their running clearance.

The crop at `-33.89849, 151.18761` fits 430.42 m and 432.12 m from the two
surface formations into the covered tunnel. Each head is present at all
4,303 and 4,320 probes per track at roughly 0.10 m. The ballast profile stays
within 3.00%, and the tunnel roofs clear it by 4.70 m at all 1,941 and 1,923
interior probes. The lowest hosted roof envelope is 6.55 m above the ballast
after allowing for the lining. A crop at `-33.89884, 151.18798` repeats the
checks. Matching the common alignments gives at most 7.1 mm difference in
absolute ballast elevation.

The track with a mapped northern surface lead now continues under Central.
Its continuation in the southern handoff crop is 5,112.64 m, including
5,046.16 m of covered bore. The southern and northern reaches use the same
buried cross-section and grade. At `-33.89759009, 151.19055143` their end
sections coincide. Both heads are present at all 200 samples per head on
each side of the handoff at 0.10 m spacing, and both roofs give 4.70 m
above the ballast. The crop at `-33.87694, 151.20599` contains the same
continuation. Across the 300 m overlap tested, the height difference peaks
at 28 mm and the handoff elevation differs by 1.1 mm.

The interior is now fitted separately from the north daylight connection.
The crop at `-33.8698, 151.21678` contains the entire 4,851.53 m covered
reach, with fixed underground contacts at both ends. At its north end,
both rail heads and 4.70 m of lining clearance are present at 200 probes
per head over the last 20 m. The three crops agree within 0.2 mm on the
300 m ballast profile sampled beneath Central. Projection shifts the north
handoff by up to 4 cm along the course between crops.

The separate 261.86 m approach joins the north deck and the buried reach.
A supported 94.93 m service spur crosses the open cutting twice. It
uses the feeder height and approach grade, within the service limit on
the approach and 8% over the cutting. The fitted road and track give at least
4.70 m of clearance below the 0.30 m slab at all 633 vertices of their
triangle overlaps. The buried end cross-sections coincide.

The other Sydney course now joins three covered bores in one turnout room
near `-33.86789, 151.21323`. Its floor and ceiling span 625 m². The two test
crops have matching section positions and floor levels at all three ports.
Each crop retains 4.70 m of clearance at all 9,980 room samples on a 0.25 m
grid and all 80 centreline samples per port at 0.025 m spacing. Both heads
of the selected route are present at all 1,228 samples per head at 0.10 m
spacing within the room. The incoming bore joins the southern handoff.

The through bore now reaches the north deck via 385.37 m of fitted rail
and an existing 20 m ballast approach. The deck courses come from the
resolved tile seams, retaining both mapped bridge mouths. A single service
road slab crosses both tracks. Across two overlapping north crops, all
2,094 vertices of the road and rail triangle overlaps give at least 4.70 m
above the ballast and below the slab. Both heads are present at all 200
probes per contact in each crop, within 0.25 m of the joint at 5 mm spacing.
Both track profiles stay within 3.00% grade. Their joint elevations agree
between crops within 0.001 mm.

A 44.77 m bore connects the two mapped yard turnouts. The second room
has 469 m² of ballast floor and 4.70 m of clearance at every interior
probe on a 0.25 m grid in both crops. Both rail heads are continuous
at all 997 stations on the selected route. The 95.30 m and 130.26 m
storage tracks end with buffer stops and closed walls. One terminal
shifts by 0.16 m between crops. The lower main bore remains connected
under the west storage track. Across 14,467 vertices of the overlapping
floor triangles, the minimum vertical separation is 5.11 m, including
its 4.70 m airspace and 0.30 m lining allowance. Both northern deck
joints still pass the head and road clearance checks.

The dry elevated deck uses the longitudinal profile of the complete
417 m source group. The emitted underside clears the road by at least
4.95 m at 12,585 interior probes. The four rail heads are present at all
16,630 probes at 0.10 m intervals, within the 3% grade limit. The two
northern crops agree within 0.02 mm on the approach track and the crossing
road. The deck contact agrees within 1 μm. Both crops retain 4.70 m rail
clearance.

The west approach meets the existing road viaduct and follows the light-rail
course for 438.78 m, with 403.81 m on the deck. Independent roads and paths
remain below the crossing. Two side-column bents carry the deck above a
longitudinal pedestrian route. In the crop centered at
`-33.88099, 151.20596`, both rail heads are present at all 4,402 and 4,372
samples at approximately 0.10 m, and at six probes on each head on either
side of the viaduct contact, as close as 5 mm. The sampled head grade
peaks at 5.30%. The surveyed mesh probes give at least 4.95 m over roads
and 2.85 m over paths. The two crops fit the same course length to within
0.01 m. The approach meets the terrain at the ballast depth of 0.18 m.

The mapped pedestrian plaza now carries a continuous west extension. The
ballasted section descends into the paving. The same running rails continue
through the transition, and the paving has two cut flangeways. The mapped
axis stays within the plaza. The pavement shoulder can extend up to half the
trackbed width beyond the mapped outline and keeps clear of independently
mapped roads and reserved structures.

At `-33.88020, 151.20383`, the crop contains the whole 224.80 m extension.
The other crop, about 80.49 m east, fits 225.67 m and clips the far end.
The full crop contains both heads at all 2,406 and 2,405 probes at about
0.10 m, including a short approach segment. The peak sampled grade is
4.06%. Six additional probes on each head bracket the ground join, as close
as 5 mm. At 728 probes per head in the embedded section, the median head
rise above the paving is 7 mm and the median flangeway depth is 29 mm.

The deck-connected course now continues past the west plaza, through the
mapped curve and beneath road deck `10989531732` to the next footway.
The old rail end was 203.78 m before that crossing. The curve starts
after a shared tangent, and the footway shares the fitted rail profile.
Both heads are present at all 2,408 probes per head and crop, from 12 m
before the old end to 25 m beyond the crossing. The two crops agree to
0.23 mm vertically at 465 common stations. The rail grade stays within
6.00%. The emitted deck soffit leaves at least 9.22 m over ballast at
all 106 tested vertices.

The same road deck has a separate off-ramp terminal at
`-33.87780455, 151.20081067`. Way `31880152` and both ground arms
(`1966274022` and `3848042422`) carry the one-way ramp tags. The source
graph retains both exits through one directed bridge fork. The other
bridge and ground paths keep their existing connections. The fitted ramp
starts on the shared deck pavement and removes the 9.80 m step at the
fork. Its 120.55 m stem descends to both mapped ground arms. The isolated
deck end is removed where it serves no other route. The surface fit
reserves headroom over three footways and the service road, including
the raised walkway surface. Both arms and the stem have emitted pavement
at all 1,967 centreline probes in the walking crop. Peak sampled grade
is 11.32%. The emitted floor and soffit intersections leave at least
2.84 m above the footways and 4.95 m above the service road.

The eastern off-ramp joins way `2179125262` to `8870046592`. The descent
starts 32.85 m before the former deck terminal and reaches the existing
road surface before footway `27615490`. All 695 emitted road probes
along the ramp and past the crossing are present. Sampled grade stays
within 12%. Two probes 2 mm either side of the paved tie-in differ by
0.05 mm vertically. All 111 probes across the footway are present.

The source graph also qualifies three explicitly layered road approaches
around deck `10989531732`. Way `2259086842` is a 55.88 m eastbound
approach and way `1724112420` supplies 50.24 m and 48.57 m bidirectional
approaches at opposite ends of the deck. The graph keeps their source
layers and links each approach to its mapped bridge and ground junction.
The surface fit joins the west approach and both east arms. The east
arms share the same profiled deck junction. Each approach reaches the
finished ground surface before crossing footway `27615490`. The emitted
mesh covers all 1,551 road probes and all 303 footway probes. The maximum
sampled road grade is 11.98%.
The [two-crop Sydney deck replay](sydney_deck_review.py) checks motor
direction, emitted pavement and ground joints on these three approaches.
[#2219](https://github.com/Weichwolf/outshine/issues/2219)

On the Melbourne rail viaduct approach (`-37.81952684, 144.96164918`),
the original 250 m bank fit seated surface rails at the solved elevation. Existing
pavement and bridge accesses retain their footprints. Eleven additional
formations cover 463.78 m of mapped courses on the bank. Both heads are
present at all 4,650 bank stations sampled at approximately 0.10 m, with a
peak mean head grade of 3.00%. All 3,489 probes on the previous formations
retain both heads. Four 1.30 m gaps between bank and adjacent formations
close on their common mapped courses. Both heads are present at all 1,318
probes on the fitted transition windows and at each probe 2 mm before and
after the stock contacts. The peak mean head grade is 3.00% across these
windows. The elevated fit uses the solved bank and couples both mouths
of the mapped deck crossover to their ground courses. The 250 m crop
preserves the retained routes after refitting three ground exits and
selecting the compatible turnout positions. The crossover through the
deck mouth into the approach has both heads at 301 stations over
29.97 m, with a peak mean head grade of 2.58%.
Further infrastructure acceptance stays open under [#2219](https://github.com/Weichwolf/outshine/issues/2219).

OSM data © OpenStreetMap contributors, distributed by OpenFreeMap. Elevation
tiles are from Mapterhorn.
