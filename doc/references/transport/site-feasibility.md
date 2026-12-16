# Feasibility and minimum simplification

Design target for [#3262](https://github.com/Weichwolf/outshine/issues/3262)
and [#2219](https://github.com/Weichwolf/outshine/issues/2219). The stair result
below applies today. The site guarantee remains open.

## What a site must preserve

Freeze the requested uses before fitting. Record directed through connections,
destination access by mode, continuous water paths, terrain and boundary
contacts. Give each a stable identity across alternative layouts. A stair
cannot discharge an obligation for step-free access. Closing one of two
required entrances fails even if the station remains reachable.

Distinguish required uses from optional features and preferred shapes.
Try to keep every feature. Move an axis, change a profile, redistribute steps,
relocate a support or replan a plot while retaining its function. Measure
deviation from the input separately. A merge that loses independent access
counts as a loss even if the mesh still contains both original names.

## How little can change?

For a fixed input let F be the finite set of optional features and D a subset
proposed for removal. Require every feature outside D. Search D empty first.
Enumerate subsets in increasing cardinality. Within each size prefer less
geometric change using a declared, reproducible comparison. Keep incomparable
alternatives visible when their effects differ. Count losses over the whole
affected component, including neighbours.

A valid plan losing k features and exclusions for **every** alternative losing
fewer than k prove minimum loss in the stated domain. Testing one restoration
at a time can miss a better exchange. For example, a single optional alignment
can conflict with each of two mutually compatible paths. Keeping that alignment
and dropping both paths is irreducible by single restorations, yet loses one
feature too many. A count optimum alone does not prove that one particular loss
is mandatory. That claim needs an exclusion for all equally good plans that
retain it.

Report the plan, the input obligations, the losses and the scope of the
exclusions. A time limit, an unsuccessful heuristic, floating point ambiguity
or an unmodelled layout leaves the corresponding question **unresolved**.
A usable incumbent can be retained with its unproven minimum clearly marked.

For example, the triangles of a ramp landing constrain where its slope can
change. A failed grade fit on one triangulation leaves other triangulations
open. The receiving walk fitter retries the same turn at half the mesh
spacing before trying another layout. Both attempts keep the pinned contacts,
grade limits and vertex budget. A successful fit witnesses feasibility for
that turn. Two failures still leave the need to shorten the walk unresolved.

An independent upper bound can exclude some layouts. On a continuous
piecewise planar surface, split any polyline at triangle boundaries. The
height change on each piece is bounded by its length times the slope limit
in that direction. Summing gives a necessary condition between pinned
heights, independent of the triangulation.

In the right-angle receiving walk test, follow the two 3 m axes from the
level seam, then walk sideways to the pinned outer corner. The first 0.40 m
is within the passage and the last 0.50 m crosses the shoulder. The absolute
rise is at most

    6 × 0.08 + 0.40 × 0.02 + 0.50 × 0.55 = 0.763 m.

This excludes a rise of 0.80 m for these contacts and bands on every mesh.
For 0.39 m the test checks the emitted triangle gradients on both legs.
Changing the contacts or lengthening the route requires a new bound.

### Keeping an alley connected to a bridge

For a fixed through deck, rank side road variants by the pair
(number of mouths closed, length of removed axis). The road bridge planner
tries the original contacts with a direct fit, walk adjustments and an
extended side span over the sidewalk. Only then does it consider eligible
single closures in increasing order of cut length. Each attempt starts
from the original contacts. An expired fit budget still permits another
method at the same rank but stops progression to a worse rank.

With m eligible cuts this visits at most 3(m + 1) top-level fitting stages.
If the intact variant succeeds, (0, 0) attains the lower bound for these
two quantities. The regression in `test_road_bridges.py` admits a cut and
fits the cut deck, yet keeps the mouth by moving the landing beyond the
walk. It checks the emitted driving and walking surfaces and the clearance
over the walk.

A positive cut is the first success in this ordered search. Its necessity
remains open because the fitters can miss feasible shapes. This ordering
also leaves changes to walking routes and other parts of the site outside
the objective. A site-wide certificate must account for those separately.

## Lateral clearance beside a stair

Consider a straight walk of half-width r and a fixed stair on one side.
Measure lateral distance toward the stair from the original axis. Let d be
the smallest such distance on its footprint, with d positive. Require the
whole walk to pass on the original side, with a gap g. Keep the segment
parallel through the full longitudinal projection of the stair.

At a closest point the translated edge has coordinate r − x for a shift x
away from the stair. Hence r − x ≤ d − g, so the least nonnegative shift is

    x = max(0, r + g − d).

This shift suffices on the parallel segment because every point of the stair
has lateral coordinate at least d. The covered walk fitter tries this repair
when a ground stair enters the required walking strip. It keeps the mapped
bends and tapers outside the obstacle. The bound assumes fixed width and
a fixed stair. It proves neither that the tapers fit nor that shifting the
walk is preferable to moving the stair. Check the emitted route and both
bank contacts separately.

## Minimum height change along a straight walk

Fix a rectangular strip with longitudinal coordinate s, lateral coordinate t
and slope limits g and c respectively. At two points i and j the absolute
height difference cannot exceed

    d(i,j) = g |sᵢ − sⱼ| + c |tᵢ − tⱼ|.

Follow the axes inside the strip and sum the two bounds. If each measured
height hᵢ can move by at most ε, every pair therefore requires

    2 ε ≥ |hᵢ − hⱼ| − d(i,j).

For a finite nonempty sample with freely adjustable heights this bound is
sharp. Let ε be half the maximum excess over all pairs, including self
pairs. A surface on the strip is

    H(x) = maxᵢ (hᵢ − ε − d(i,x)).

Each term obeys both slope limits and their maximum preserves them. At
sample j its own term gives H(j) ≥ hⱼ − ε. The pair inequalities bound
every term by hⱼ + ε. This proves the minimum possible peak displacement
for this sample and these two limits.

The result gives a lower bound for the full pavement problem. The envelope
can violate pinned seams, drainage, prescribed triangles or clearance.
The [service walk fit](../../../lib/outshine/architecture/transport/service_walks.py)
keeps the axis and tests the emitted strip. Its area-weighted correction
objective differs from minimizing peak displacement. A gap above the bound
alone cannot show whether a smaller edit is feasible with all contacts fixed.

## Fixed sides on a hillside

At one station let W be the existing pavement width and w the width of
the required walking strip. Fix the two outer heights. A continuous surface
with crossfall at most c over the strip and slope at most b on the remaining
pavement requires

    |hᵣ − hₗ| ≤ c w + b (W − w).

Integrate the lateral slope over the three intervals. The bound holds
regardless of the strip's lateral position. With only the two endpoint
heights prescribed it is sharp for this section. Use slopes c and b with
the sign of the rise, scaled together to reach the required difference.
This construction says nothing about the next section or drainage.

Exceeding the bound rules out a continuous tie to both fixed sides at this
station. The [retained walk](../../../lib/outshine/architecture/transport/service_walks.py)
can instead keep the two end seams and carry the side differences on low
retaining faces. It excludes side branches and rejects drops reaching the
guard threshold. The complete site still needs support and runoff checks.

In a straight walk's own frame let p and q be the along and across slopes.
For elastic ties bound |p ± q| by the verge limit b. Their maximum
is |p| + |q|, which bounds the gradient norm. For strict ties the
independent constraint |p| ≤ g < b allows more of the slope disk.
Use both signs in

    |k p ± q| ≤ b,    k = g / (b + √(b² − g²)).

In the first quadrant the upper edge joins (0, b) to (g, √(b² − g²)).
The segment lies inside the disk by convexity. Reflection covers the
other quadrants. If a seam inherits a larger cap B, the chord for B
has smaller k. Keeping k and increasing the right hand side to B
remains sufficient. This bound still excludes some feasible gradients.

The two transverse profiles and the rectangular strip share exact
longitudinal coordinates in the local frame. Otherwise a rotated seam
can miss an interior knot during clipping. A chord across that knot
can introduce a step even when all surviving vertices match. Recheck
the fitted surface at the union of old and new seam breakpoints.

### Minimum length of an isolated straight transition

Let h(y) be the fixed transverse seam profile on [0, W]. Let the opposite
port have a free profile with crossfall at most c. With a positive
longitudinal grade limit g and no other constraints, the minimum length is

    L = max over y,t of (|h(y) − h(t)| − c |y − t|) / (2 g).

The maximum is nonnegative since y = t is allowed. Each longitudinal
line can absorb at most g L of rise. Comparing two such lines at the
seam and port proves necessity by the triangle inequality. A hump
between level outer edges can therefore force a positive length.

For sufficiency, choose the following port profile

    f(y) = max over t of (h(t) − g L − c |y − t|).

Every function inside the maximum is c-Lipschitz in y, so f is too.
Taking t = y gives f(y) ≥ h(y) − g L. The pairwise bound gives
f(y) ≤ h(y) + g L. Interpolate longitudinally from h to f. Every
longitudinal slope has magnitude at most g. At L = 0 use h itself.

For a continuous piecewise linear seam, pairs of knots suffice. Split
the square of station pairs at every knot in each coordinate and along
the diagonal. For either sign of the height difference the objective is
affine on each resulting cell and attains its maximum at a vertex. For
ordered knots i ≤ j compare ±h(j) − c yⱼ to the running minimum of
±h(i) − c yᵢ for each sign. This takes linear time in the knot count.

The [link fitter](../../../lib/outshine/architecture/transport/pavement_links.py)
subtracts twice the contact tolerance from the maximum rise, floored
at zero, for a conservative rejection test. Each measured height may
move by that tolerance. The construction above concerns exact isolated
profiles. It omits the rounded strip, slope norm, grid, other port,
walls, runoff and site constraints. It cannot certify those conditions.

Search the two ends independently. Let D be 1.5 pavement widths. For
each pair of reaches in {D, 2D, 3D, 4D} move each port outward by half
the extra reach on its side. The remaining tie length is (reach + D)/2.
Reject violations of the bound before meshing. Keep the longitudinal
limit hard through both ties and check the extended walk. Test pairs
by increasing total reach. For constant width and fixed original length,
edited area increases with the sum of the reaches. This orders the base
candidates by footprint for the original ports. A continuation serves
additional pavement and changes the footprint comparison.

For any orthonormal walking frame, a triangle gradient satisfies
‖∇h‖² = p² + q². If its norm exceeds the hypotenuse of the permitted
grade and crossfall, every heading fails on that triangle. If every
positive-area face covering a rectangle fails, no walking strip of
positive width can traverse that rectangle on this surface. This test
also excludes lateral shifts inside the rectangle. It says nothing about
routes outside the rectangle or surfaces at other levels.

After finding a base fit, inspect the existing pavement beyond each seam.
Use the routing slope tolerances and require coverage within contact
tolerance. Stop at any potentially usable face, obstruction or break
in coverage. Leave one pavement width beyond the last whole increment.
Try continuing both ends, then each end in decreasing order of added
length, then the base fit. Start by moving the seam and port together.
At each extended end round the larger of the lower bound and half
the passage width up to a multiple of grid spacing. Also try one and
two more intervals, capping each choice at the original tie length.
Try the pairs by increasing total tie length within this footprint.
This gives at most nine shorter trials before the original transition.
Recheck the whole strip, side contacts and site constraints. This
bounded search can miss intermediate port positions and shorter extensions.

A transverse edge pinned to an old seam fixes the slope along that edge
on its incident triangle. Where that slope exceeds the verge limit, allow
the peak inherited transverse slope plus 0.0002 in the slope bound
on triangles within one grid spacing of that seam. This also includes
the next row of incident triangles. Keep the usual limit elsewhere.
The ties can still be too steep transversely for continued walking.

If no pair passes, retry the short ties. For this mesh the [grade fit](../../../lib/outshine/architecture/transport/pavement_junction_fit.py)
first minimizes a shared nonnegative excess e subject to |p| ≤ grade + e
on every triangle. The through walk keeps its hard limits. The next solve
allows the computed excess plus 1e−7 and minimizes area-weighted absolute
height change before smoothing. This orders the objectives on one mesh.

For retained walks, each simplex stage has a pivot limit of eight times
the vertex budget. The smoothing step uses the height iteration limit.
Elapsed time cannot select a shorter candidate or skip smoothing in
these stages. A numerical optimum depends on solver tolerances. An
iteration stop or failed site check leaves the case unresolved. Neither
proves that removing a feature is necessary.

### Checking a rejected grade system

For the strict ties, take the assembled rows A x ≤ b after eliminating
pinned vertices and fixing excess grade to zero. Each free correction
satisfies |xᵢ| ≤ h. Any nonnegative row weights y imply

    −h ∑ᵢ |(Aᵀ y)ᵢ| ≤ yᵀ A x ≤ yᵀ b.

A lower bound strictly above the right side excludes all corrections in
the box. The [diagnostic replay](../../../lib/tests/fixtures/infrastructure/grade_certificates.py)
finds trial weights by minimizing a shared slack. It checks the inequality
with rational arithmetic on the stored binary coefficients and weights.
No exact cancellation or optimal dual solution is needed. A positive
margin certifies this matrix only. A missing margin leaves it unresolved.

## Constructive guarantee to establish

1. Define admissible inputs by checkable conditions on port widths, required
   connections, available space, heights and resources. Defining admission
   as success of the planner would make the claim circular.
2. Construct a baseline for every admitted input. Reserve the full swept
   volumes, supports, water and terrain changes. Bound the construction work
   from those inputs. A baseline with losses gives an upper bound on k.
3. Prove that refinements preserve the obligations. Check matching sections,
   directions, heights, slopes and free volumes at each shared boundary.
   Compose local routes by concatenating their directed paths. This argument
   requires disjoint reservations except at verified interfaces, plus a global
   check of connectivity and water flow. Matching endpoint positions alone
   cannot establish it.
4. For a finite catalogue, complete enumeration terminates after at most
   2^|F| subset decisions if each decision terminates. Each decision must
   consider all admitted arrangements and continuous parameters or exclude
   them by sound bounds. A finite grid needs a coverage proof before its
   exclusions apply to continuous space.
5. Independently check emitted triangles against the obligations. Repeat
   across overlapping windows and load orders. A rejected mesh invalidates
   that witness. It does not exclude other realizations.

## Fixed stair segments

[Stair fitting](../../../lib/outshine/architecture/transport/stairs.py)
chooses a total number N of equal rises. Fix segment capacities, zero-capacity
rests, endpoint levels, per-segment ceiling bounds and a flight limit L.
Treat intermediate target heights as preferences. Assume finite representable
costs and the capacities and comparisons computed by the recipe. Round each squared
height error to the nearest square micrometre before summing. This keeps
symmetric alternatives tied across minor coordinate roundoff. The measured
heights and clearance comparisons retain their full precision.

After each segment keep the minimum sum of squared target errors for each
pair (total rises, rises since the last rest). The empty prefix starts at
(0, 0). Extend by each integer from zero to the smallest of remaining total,
segment capacity and remaining flight allowance. Check both ends against
the ceiling. A rest resets the second coordinate. Any two prefixes reaching
the same pair admit exactly the same suffixes with the same incremental
costs. Induction therefore permits discarding the more expensive prefix.
A terminal pair with total N reconstructs a feasible optimum. Absence of
such a pair excludes this N. For m segments the bounded search has at most
(m + 1)(N + 1)(L + 1) stored states and at most L + 1 choices per state.

The unrestricted optimum is sufficient when it obeys the limit. Otherwise
repeat the search with the pair state before reducing N. Descending through
the recipe's candidate counts keeps the preferred count whenever feasible.
This proves allocation within fixed segments. It leaves the choice of axis,
landing locations, clearance between samples, supports and access at both
ends to the surrounding planner.

### Keeping both flights at an isolated overlap

First try the fitted widths. If exactly two otherwise eligible stairs
overlap and their axes are disjoint, keep the section centres, riser
stations, heights and explicit widths fixed. Allow each inferred width
to decrease uniformly along its flight down to the compact minimum.
Minimize the larger loss in whole millimetres.

For a loss budget d the most compact permitted section is concentric with
the original one. It lies inside every section attainable with that budget.
Between consecutive sections the straight side edges interpolate their
endpoints, so this containment extends to each ordinary, non-folded tread.
If the two most compact footprints still overlap, no smaller loss can
separate them. Otherwise they supply a witness. Binary search finds the
first feasible budget under this nesting condition. Rebuild the panels
on the geometry grid and check the footprint separation against the contact
tolerance. Rounding or an invalid panel can invalidate a trial. A rejected
fit alone gives no exclusion proof for other geometries.

Leave larger conflict groups to the existing selection order. Check both
flights on the emitted mesh, including tread coverage and riser closure.
An intact flight can still run into a wall or end on a steep apron.

## Joint access to open platforms

[Side stair planning](../../../lib/outshine/architecture/buildings/platform_side_stairs.py)
treats every selected platform as required. For each one, form a finite list
of candidates along straight edges in both directions. A candidate reserves
the stair, turning space and bottom apron. Reject overlapping reservations.
Among the remaining complete assignments minimize the sum of flight areas
projected over existing walks. This secondary objective preserves space for
other users. It cannot replace a check that those users can still get through.

The search extends one platform at a time. Every complete assignment has a
prefix in each preceding layer. A conflict within a prefix persists in every
extension. Its accumulated area is a lower bound on final area because all
terms are nonnegative. Discarding conflicts and prefixes that cannot improve
the best complete assignment therefore retains an optimum if one exists.
For candidate counts n₁ through nₘ, the number of prefixes including the
empty one is bounded by 1 + n₁ + n₁n₂ + … + n₁⋯nₘ.

This statement concerns the generated list and computed intersection areas.
Edge spacing, flight lengths and pier selection restrict that list. An empty
result leaves access unresolved. Keep the guards closed and record the
outstanding platforms. A different layout or another access mode may work.

### Continuous boarding contact

[Boarding edges](../../../lib/outshine/architecture/buildings/surface_platforms.py)
follow the platform boundary between consecutive rail targets. On one
ring the two arc lengths sum to its perimeter. If the perimeter exceeds
twice the permitted sample gap, at most one arc can meet the gap bound.
Keep its intermediate vertices, interpolating target height by arc length.
Break the run at ring changes, long gaps and rejected heights. The height
test uses sampled rail targets. Recheck the final paving at the mesh
breakpoints along every accepted edge.

For each [door](../../../lib/outshine/architecture/buildings/station_stops.py),
clip the lip to the rectangle between the car opening and its landing.
The projection of a connected line onto the door axis is an interval.
If it reaches both jambs, every point across the opening has a contact
within the specified reach, up to the geometric tolerance. Two isolated
contacts near the jambs cannot establish that property. This sufficient
test can reject a fragmented representation. It proves horizontal reach
only. Step height, landing support, grades, headroom and onward travel
need separate checks.

### Temporary boarding bridge

Call `LocalGeometry.boarding_bridge(stop, door_index)` with a stop from
the assembled scene to obtain a [deployed walking surface](../../../lib/outshine/architecture/buildings/boarding_bridge.py)
and its platform endpoint. The caller supplies the stopped state. Remove
the surface before departure. It never becomes static paving. The sill
is level across the 0.80 m passage at the reference door elevation.
The model covers the top surface only. Vehicle interiors, actuation,
plate thickness and structural capacity remain outside this check.

Try the nominal landing first. Increase the reach in four equal steps
up to the near side of the pad's turning disk. Demand continuous paving
in plan from 30 mm before the nominal landing through 30 mm beyond the
end. The first accepted length is the shortest passing trial in this
ordered set. A rejected fit leaves the platform and the stop unchanged.

For fixed reach `L`, take height relative to the sill, forward coordinate
`x` and transverse coordinate `y`. Read the piecewise linear end profile
`p(y)` from the emitted paving. Use the lower of two surfaces
`a x` and `p(y) + b (L - x)` with nonnegative slopes `a` and `b`.
To meet both ends and clear paving of height `h`, require

- `a L >= p(y)` and `b L >= -p(y)` at every end profile knot.
- `a x >= h` and `b (L - x) >= h - p(y)` wherever paving lies below the span.

Clip each paving triangle at the strip edges and every transverse knot.
Each inequality is affine on each clipped polygon, so its vertices
suffice. Taking the greatest required ratio for each slope gives a
componentwise lower bound. Where the two surfaces intersect strictly
inside the strip and meet the limits, their minimum attains this bound
in exact arithmetic. Its transverse slope is zero or the slope of the
end profile. This argument is local to the two surfaces and fixed ends.

The implementation omits divisions within contact tolerance of an end,
reserves up to 0.001 additional slope to separate coincident finishes,
and checks the actual triangles, seam and swept headroom. The end can
lie inside the existing pad. Count the overlap only once in projected
journey lengths. The station replay reports both `car_doors_to_sill_m`
and the historical pad-start distances in `doors_to_sill_m`.

### Least change to a planar boarding pad

Measure lateral distance across the door and forward distance into the
platform. Let the original plane have lateral slope `c` and let the
permitted magnitude be `C`. At any forward distance the original heights
on opposite sides of a pad of half-width `w` differ by `2w |c|`. A
compliant surface can span at most `2w C`. At least one side must move
by at least `w max(0, |c| - C)`. Clamping the lateral slope while keeping
the centreline fixed attains that bound for the maximum absolute change.

[Boarding pads](../../../lib/outshine/architecture/buildings/boarding_pads.py)
leave compliant profiles alone. For a correction, reserve 0.0002 of
slope for mesh rounding and extend the square by 10 mm on each side.
The bound applies to that guarded limit on a single plane. Across
profile knots the fit uses the mean of the two transverse chords and
the forward chord through the landing. Optimality there and in the
taper remains open. Keep the taper inside the platform and split its
corners before triangulation. Check the emitted faces throughout the
taper, since a small height change can still create a steep triangle.
A skipped fit leaves the original surface subject to the same checks.

### When the planar taper exceeds the grade budget

A steep chord or a ridge can defeat the plane even when a triangulated
surface fits. If the sum of plane grade and peak corner correction divided
by shoulder width exceeds the limit, [fit the emitted paving](../../../lib/outshine/architecture/buildings/boarding_walks.py)
before joining walks to the stair. Keep the door centre and all height
breaks along the outer seam fixed. Include a nine by nine grid over the
guarded square. Bound transverse grade there and gradient magnitude on
the entire patch using eight frames. Minimize peak vertex change before
the weighted fit. Check the seam, face gradients and the largest height
difference at vertices of the old and new triangle intersections.

Try the original footprint first. Extend the shoulder in 1 mm steps
through 10 mm and then 10 mm steps up to half a walk grid interval.
Clip to the platform interior with a 5 mm setback and recheck stair
heads and neighbouring doors on every attempt. Stop on success. The
rational check below can exclude individual smaller trials. It leaves
intermediate widths and different triangulations open.

### Turning from a door towards a stair

A walking strip limits the longitudinal and transverse components of
each face gradient. A turn through arbitrary bearings requires the norm
of that gradient to meet the transverse limit on the whole turning disk.
[Turn constraints](../../../lib/outshine/architecture/buildings/station_exit.py)
use twelve unoriented transverse axes. Each gradient lies within π/24 of
an axis up to sign. A projected limit of 0.0198 therefore bounds the
norm by 0.0198 / cos(π/24), below 0.02.

For a surrounding surface with grade limit G, use n equally spaced
orthogonal frames over a quarter turn. The largest projection among
their 2n axes is at least the norm times cos(π/(4n)). Bounding each
projection by G times this cosine suffices. Four frames retain a larger
set of safe grades than a single axis-aligned square. Rejection by
either polygon does not prove rejection by the disk.

The [platform walk](../../../lib/outshine/architecture/buildings/boarding_walks.py)
starts with the nearest door and follows the car to the second landing.
Try to extend this chain to the next stop along the same edge. The
directions into the platform must agree and both additional landings
must be ahead of the second. Check each pad in its own door frame.
Both doors of a car share the path from the first landing centre.

Before settling for two cars, try the nearest compatible pair beyond
the first landing in the other direction. Combine intact and clipped
platform triangles before testing coverage. Try the straight course
and then offsets of one to four half widths on either side at a
quarter of the span. If a direct extension to the next stop fails,
try this same search from the second pad. After single bends, try
another turn at one eighth of the span. This can clear a cut near
the car while keeping the longer leg aligned with the platform slope.
Check every added turning disk and reject a gap anywhere along the swept strip.
On the longer leg, project faces exceeding either slope limit onto the
route. A gap in those projected intervals leaves a candidate interval
where every intersecting face passes both limits. The separate coverage
test matters here. A hole would also have no steep faces.

Fit the two ends independently with flat seams inside that interval.
Extend each directional constraint across its seam and keep the turning
disk bounds. Try two shoulder widths at each end. Accept the branch
only when both patches pass. Keep the intervening strip reserved and
unchanged. A failed attempt discards both edits and leaves the shorter
chains available.

For a fixed set of platform doors, a distinct verified
route from every door to the entrance achieves the lower bound of zero
lost connections. This proves minimum loss for that set alone. It leaves
the minimum geometric change, access beyond the set and completeness
of the bounded search open.

Keep all landing heights, the stair and the outer seam fixed. Retain
passing paving. For two stops, spend the junction vertex budget along
the seam, strip edges, stair approach and turning disks. Place short
rows across each door to separate the fixed lip slope from the pad
crossfall. Triangulate and verify coverage before solving. Try two
turn grid spacings. If this fails, keep the three single-car attempts
and then the two nearest-door attempts, reserving all other landings.
An unconnected door remains unresolved. Pivot counts and smoothing
iterations bound the work independently of elapsed time.
The fit targets
small area-weighted changes and can smooth them. Check the maximum
change at all vertices of the old and new triangle intersections. The
difference is affine on each piece, so this also tests old ridges that
the new lattice crosses. Skipping a candidate leaves the platform and
stair intact. Neither a failed trial nor absence of a guide proves that
the site lacks a route. Verify clearance and continuity on the assembled
surfaces before accepting a guide.

### Branches from the lower turn

The [station branch planner](../../../lib/outshine/architecture/buildings/station_branches.py)
starts at a lower turn with a fitted street exit. Require a unique
continuous public tunnel axis across the other islands. Continue the
floor at the existing lower elevation. Only open the end wall after
checking the gallery and roof against the assembled scene.

For each unserved island, project the nearest landing onto the extension.
Try that position and twenty offsets in each direction at quarter-width
spacing. Try both stair directions and runs from 8 to 14 m in half-metre
increments. Reserve the door pads, fit level end treads and intermediate
rests, and blend the entire upper stair edge into the platform. The
outer seam must agree at the breakpoints of both triangulations. Keep
the stair clear of other structures. Only replace paving faces whose
corners match the fitted island at their own elevations.

The first fitting slot is a candidate. Search the boarding walks with the
seat fixed and retain the original scene if a selected stair serves no
door. A site can still have unserved doors. Neither the slot search nor
a failed fit proves that a missing connection is impossible.

A platform lies directly above the lower apron. Sampling the highest
paving at both ends would measure the platform height at the stair toe.
Check the toe against the lower terrazzo and the head against the upper
paving. Check tread coverage, individual risers and overhead clearance
on emitted faces. Trace both directions through the former wall to both
street arms and count unverified doors separately.

### Joining sidewalk sections across windows

[Station sidewalks](../../../lib/outshine/architecture/buildings/station_sidewalks.py)
follow a public footway containing the already graded arm in either
orientation. On each straight leg, project faces with excessive grade
or crossfall onto the leg. Outside the union of those intervals, no
such face can cross the strip. Projecting the whole triangle can reject
a usable interval. A gap in the pavement can also look level in this
test. Independently require coverage and trace the final strip.

Choose the longest qualifying interval for an unchanged overlap. Keep
a passing walk intact. Otherwise pin every seam knot and fit rows along
the course. For successive unit normals u and v, the vector
`(u + v) / (1 + u·v)` projects to one on both. Scaling it by the row
offset keeps a common vertex at that distance from both legs. Reject
folds sharper than a right angle, an incomplete triangulation, excessive
height change or a broken seam. Up to three row spacings use the
junction vertex and iteration bounds. Check ponding and building
contacts before publishing a changed sidewalk.

Two mapped centrelines can disagree where tiles overlap. The
[station journey replay](../../../lib/tests/fixtures/infrastructure/station_journey_review.py)
projects a common strip into both scenes, recovers absolute height from
the local datum and compares the clipped triangles at all overlap
vertices. This bounds disagreement across the tested strip. It does
not prove continuity across arbitrary windows or validity of another
route. Check each side for floor, grades, headroom and the connection
to the shared point.

### Crossfall at a skew stair head

A deck may meet the crossfall limit in the track frame and exceed it in
the stair frame. The [stair approach](../../../lib/outshine/architecture/buildings/station_walks.py)
checks transverse sections in the stair frame. For a fixed centre grade
g, desired transverse slope c and half width w, use distance x ≥ 0 away
from the stair and signed offset y. Recover c over length L by setting
k = |c|w/L and the height above the stair head to

    g x + clamp(c y, −k x, k x).

At x = 0 the edge is level. From x = L onward the entire strip has
crossfall c. In between, the three planar regions have slopes (g, c),
(g − k, 0) and (g + k, 0). Thus |g| + k and |c| bound the two grades.
For each point the clamp is the closest value to c y within the allowed
interval. This only minimizes deviation from that prescribed transverse
profile with this bound. It does not optimize the deck layout.

Include both folds in the mesh partition. The proof covers the ideal
strip. Check the emitted triangles after clipping and the transition
outside the strip separately. A rejected fit leaves other approaches
unresolved.

## Least movement at two arms of a walk

Consider two rectangular strips of half-width `r` starting at the same
centre and extending along rays at angle `0 < θ ≤ π/2`. Both strips
impose their own absolute grade `g` and crossfall `0 ≤ c ≤ g` throughout
their area, including the overlap. Require a continuous piecewise planar
floor. Each far end is perpendicular to its ray. Measure the maximum
absolute change of the two end-centre heights. If each far end must be
level, set `f = 0`. Otherwise set `f = c`.

The inside edges meet at Q, distance `s = r cot(θ/2)` along each ray.
Assume both arm lengths `Lᵢ > s`. Each straight segment from an end
centre to Q stays in its strip. Integrating the two slope bounds gives
`Rᵢ = g (Lᵢ − s) + f r` as an upper bound on the height difference to
Q. For a level end, start at its inner edge so the transverse term
vanishes. If the initial height difference is D in absolute value, the
least possible peak movement is

`max(0, D − R₁ − R₂) / 2`.

Indeed, moving both ends by at most m can reduce D by at most 2m.
For equality, move them equally towards one another by the stated amount.
Take the first end to be higher. Through the bisector use one plane
with gradient `f (u − v) / sin θ`, where u and v are the outgoing unit
directions. Its axial slopes have magnitude `f tan(θ/2) ≤ g` and its
crossfalls have magnitude f. Beyond station s each arm is outside the
overlap. Continue each transverse section at s with unchanged crossfall
and axial slope +g or −g respectively. This realizes the full difference
`R₁ + R₂`. Scale the slopes down uniformly if the desired difference is
smaller, then translate vertically. A zero budget gives a horizontal floor.

The [construction](../../../lib/outshine/architecture/transport/walk_elbows.py)
keeps the width and both arms. The [independent bound](../../../lib/tests/fixtures/infrastructure/grade_certificates.py)
checks a point just inside the overlap using rational projections and
outward rounding. Extra branches can impose tighter limits. Skew stair
edges, full landing pads, clearance, support and drainage require separate
checks before replacing the floor.

## Continuing a retained strip around a bend

A seam that worked as the end of a straight patch can obstruct the next
leg. If two fixed heights differ by H along a proposed path of length S,
a grade limit g requires |H| ≤ g S by integration along the path. Apply
this to each offset path too. The inside and outside of a turn have
different lengths. Passing the centre check alone cannot certify the
walking strip.

After a straight continuation fits, look for the adjacent segment of
the same mapped public path. A corner one to two and a half pavement
widths from the end seam is within the last search interval. Leave one
width clear at the next node and use the usual transition of one and
a half widths. Retain the straight solution as a fallback. An already
usable outer leg, a branch through the collar or a site reservation
excludes this edit.

When the opposite seam also approaches a corner of that same mapped
segment, count consecutive blocked intervals beyond it. Each interval
spans one and a half widths with another width of pavement in reserve.
Stop at the first possible exit or obstruction and leave at least one
width before the next node. Only extend if a walking section remains
after reserving the outer transition. Try both corners together before
falling back to the single corner. This search can miss a longer solution
beyond a locally passable face.

A single passable face can still leave the entire end row tilted.
If the seam rise bound excludes a full-width row there, try moving
the fixed seam outwards on the opposite leg. Keep the old seam as
the walking port. Visit multiples of the link spacing in increasing
order up to one additional tie, leaving a width before the next node.
Keep reservations and side accesses clear. Retry the original fit
if no extension survives installation.

For a proposed extension d, compare each pair of new seam knots with
horizontal separation w and height difference h. The two longitudinal
segments can absorb at most 2gd at grade g. The recovered row can
absorb cw at crossfall c. Allow contact tolerance t at each knot.
If r = |h| − 2gd − 2t is positive and r² > c²w², no such row exists.
The diagnostic checks the squared comparison with rational arithmetic
on the stored values. A successful fit at the first remaining distance
is minimal on this grid if every shorter distance has a witness.
This leaves intermediate distances and alternative alignments open.

The [bend fit](../../../lib/outshine/architecture/transport/retained_bends.py)
replaces the interior seam with a common triangulation. A rectangular
cell has four cocircular corners, so either diagonal satisfies the
Delaunay criterion. Different diagonals can change slope constraints.
Choose connectivity in the straight leg's frame with a shear of one
contact tolerance per grid interval. Keep the unmodified coordinates
for coverage, fitting and output. This breaks ties on axis-aligned
rectangles without guaranteeing identical meshes for different crops.

Reserve the boundary vertices, both seam profiles and two port rows.
Let R be the remaining number of whole transverse rows. A leg of length
s starts with n = ceil(s / 0.32 m) − 1 interior rows. If their sum N
exceeds R, any fit with these reservations must remove at least N − R
rows. Remove exactly that many. Each removal on a leg with n > 0 leaves
n intervals of length s/n. Choose the smallest such length each time.
These costs increase as n decreases, so the greedy merge takes the
cheapest N − R removals across all legs. This minimizes the largest
interval among these uniform subdivisions with the same reservations.
It does not establish which triangulation best fits the terrain.
Every resulting face still has to pass the same checks.

For an unbranched path pin the two outer profiles. Try full width
on all three legs. Keep the longitudinal cap hard through both outer
ties. Preserve the footprint and the side accesses.

For each outer seam, let b be the lower bound from all pairs of profile
knots in the straight transition argument above. With uniform row spacing
s, the earliest possible full-width row has index at least ceil(b/s),
counting the seam as row zero. The extra row at the walking port may
precede it. Try the earlier of those two stations on each side, keeping
the full width from there to the corner. If the bound is beyond the
port, the port attempt cannot establish an earlier feasible transition.
An unsuccessful fit does not prove that the selected row is impossible.

A fixed linear seam interval with rise h and transverse length w fixes
the incident face's transverse slope at h/w. Therefore the maximum
absolute slope over all seam intervals is a lower bound for peak
crossfall over that tie. Cap it at the larger of this bound (with
1e-7 numerical allowance) and the walking limit. The separate surface
grade bound remains in force. Steep tie portions are outside the
verified walk. Moving a seam or refitting its neighbours changes both
lower bounds.

If either outer fit fails, retry the two walking ports, then the
full-width middle with the original swept outer strips. The same
sequence applies after rejection by the wall, guard or site checks.
These three attempts have the same mesh budget.

For each free vertex correction x impose −t ≤ x ≤ t
with 0 ≤ t ≤ half the pavement width. Minimizing t minimizes the largest
absolute vertex correction since the smallest feasible t for any fixed
vector is its infinity norm. Allow 1 µm above this numerical optimum,
within the original bound, for the usual weighted fit. This objective
does not bound the difference from intervening terrain samples.

To test whether a smaller bound b could suffice, write the constraints
on free vertices as Ax ≤ c. For any nonnegative row weights w a feasible
solution must satisfy

    −b ‖Aᵀw‖₁ ≤ (Aᵀw) · x ≤ w · c.

The [diagnostic](../../../lib/tests/fixtures/infrastructure/grade_certificates.py)
uses numerical weights and checks this inequality with exact rational
arithmetic on the stored coefficients. A strict reversal excludes b
even if the weights do not cancel every column. A solver timeout or a
missing contradiction leaves the smaller bound unresolved. Trying a
fallback after a failed search does not prove that losing width or a
bend was necessary.

Reject exposed high fills. For a high cut, require a complete guard on
the upper side. Check the offset post band against soil coverage, the
walk and existing reservations. At the slope breaks of both profiles,
require seat and crest elevations to agree within the post radius.
Reserve the band for subsequent walks. If
fitting or installation fails, retry the original full-width interval
between the straight ports before dropping a bend.

On the extension each swept leg limits both gradient components in
its own frame. A triangle in the overlapping caps must satisfy both
frames. The endpoint checks alone can miss a peak during the turn.

Check every face touching the swept disk at the corner. For gradient v
and rotating unit axis u, the absolute projection |v · u| reaches its
maximum at an endpoint or where u is parallel to v or −v. For a turn
shorter than a half circle from a to b, alignment occurs if the signed
planar cross products a × v and v × b have the same sign or either is
zero. In that case use ‖v‖. Apply the test to both the longitudinal and
transverse axes. This covers a turn in place at the mapped corner. A
moving turn on a different centreline needs its own swept area.

For the fallback keep longitudinal grade hard across the straight
pavement and any opposite extension. On the first outer leg minimize
the maximum excess longitudinal grade outside the swept strip, then
fit corrections at that bound. A successful sweep says nothing about
the walkability of its remaining shoulders or outer tie. Recheck coverage, both end profiles, wall contacts, all
sweeps and site acceptance before replacing the straight solution.

## Sharing a retained turn with a transverse path

A mapped tip can lie inside the paving of another public path of the
same width. When the axes cross there, try a common T before stopping
short of the junction. Leave a half width before the next mapped node
on either arm. Search inwards from at most two tie lengths until the
seam clears the next opening. Reject a reserved footprint, other road
surfaces, a usable existing arm or a collar that would close another
access. Both arms must participate. The fit can still fail at the site
checks, in which case the unbranched alternatives remain available.

When a transverse arm reaches the two-tie search limit, look up to one
more tie ahead in quarter link intervals. Require continuous pavement
over the added strip. For each intersected face with gradient g, any
orthonormal walking frame (u,v) satisfies
‖g‖² = (g·u)² + (g·v)². Only advance over faces whose norm exceeds
the hypotenuse of the grade and crossfall limits including tolerance.
This excludes every walking direction on those faces. Stop short of
other roads, openings and reservations. Try the furthest eligible seam
and keep the original as a fallback. Add the entire gain to the walking
port, leaving the transition length unchanged. The search can miss
feasible intermediate seams.

If an arm reaches another mapped fork within three widths, try the
two junctions together first. Require exactly two distinct outgoing
segments of the same width at that endpoint. Keep their common link
walkable across the full width. Leave its elevation free at both turns.
Check the entire collar again and retain the single T as a fallback.
The search covers one neighbouring fork per candidate.

Search the two new exits in quarter link intervals. Reject a fixed
profile if any interval with horizontal displacement (x,y) and rise z
satisfies z² > G²(x²+y²), where G is the surface grade cap. The incident
face must reproduce z along that edge. Cauchy–Schwarz bounds its rise
by G times the edge length. The audit checks the strict inequality on
the stored knots using rational arithmetic. An exclusion applies only
to that seam with its profile pinned. Other positions between samples
remain open.

Use one pavement mesh and pin the three or four outer profiles. Keep
the stem, the two main bends, the link and every walking port hard.
Each side port starts at half to one width before extension. Impose
twelve transverse directions on each turning disk. For any gradient,
one of these axes is within 7.5 degrees of alignment up to sign.
A component limit of 0.0198 bounds the norm by
0.0198 / cos(7.5°) < 0.02. Check every disk on the fitted mesh.

Only the side transitions outside the walking ports may exceed the
longitudinal grade target. First minimize the largest excess. Then give
each exit its own nonnegative excess bounded by that optimum plus 1e-7.
Minimize their sum. A common cap alone could leave a gentler exit as
steep as the most constrained exit. A minimum sum rules out lowering
any exit without increasing another at that cap. This does not establish
a unique distribution. Freeze the chosen limits with up to 1e-8 slack
inside the cap before minimizing peak height change and then total
change. Crossfall remains bounded by each seam and the walking limit.
Exclude the outer transitions from the usable route.

For the second certificate, measure each exit's maximum positive
longitudinal excess on the fit. Bound every excess variable by the
observed peak and require their sum to be at least 1e-6 smaller than
observed. A positive rational contradiction margin excludes that
improvement on this mesh with these pinned profiles, ports and hard
constraints. A failed certificate leaves the lower bound open. A different
layout, topology or choice of seams may still improve both objectives.

If the site rejects the patch and identifies increased ponding, repeat
the fit with the previous spill paths constrained. Add intermediate
headings at both main bends at most 7.5 degrees apart. This bounds
longitudinal projection between headings by 0.0798 / cos(3.75°) < 0.08
when the peak occurs at an interior alignment. Recheck the continuous
turn, retaining faces, guards and site. Include the drainage inequalities
in the grade certificate. The sampled drainage comparison can miss
smaller basins between samples.

### Bounds between fixed pavement cross sections

An unfinished arm can end at a steep seam long before the next mapped
turn. Check the whole segment before trying more seams. Take transverse
segments across the full pavement at both ends. On each projected
triangle clip the segment parameter to the interval where all three
barycentric weights are nonnegative. Height is affine there, so evaluating
both interval ends gives its extrema. Use rational arithmetic on the
stored binary coordinates. Include every overlapping sheet. Missing
support on an entire section leaves the check undecided.

Let R be the distance between the two resulting height intervals (zero
when they overlap). Let D be the largest horizontal distance between
a pair of segment ends. Convexity bounds the distance between any two
points on the sections by D. With longitudinal grade g > 0, integrating
along any continuous piecewise linear walk gives a horizontal run of at
least R/g. A straight walk therefore requires a combined absolute change
in endpoint elevations of at least max(0, R − gD).

Even if the walking bearing varies by face, the gradient norm of a
walkable face is at most sqrt(g² + c²) for crossfall limit c. If the
entire chord remains on one continuous walkable surface, integrate along
that chord to get the weaker bound max(0, R − D sqrt(g² + c²)) on the
same elevation change. A switchback separated by walls or a void can
avoid this hypothesis. The run bound still applies to a continuous ramp.

The pedestrian review rounds required rise and run down and the chord
length and possible rises up to whole millimetres. The two endpoint
change fields are lower bounds, independent of the interior triangulation.
They apply to endpoints on the measured sections. Moving the sections,
adding steps or changing the required mode needs a separate comparison.
A zero bound does not establish feasibility.

### A three-run return beside a steep exit

After a retained service walk passes the site checks, look at mapped
walking segments of the same width with one end inside the patch. Limit
this search to segments longer than three widths and within the profile
reach. If the current centre heights already allow a straight grade,
skip the fold. Otherwise try one return layout on each side. Keep the
two centre heights and the full width. Reserve room between adjacent
flights for edge protection. Reject overlap with another pavement,
a reservation or the edge of the scene.

For width w write h = w/2 and let p be the spacing between parallel
axes. Place a half landing at the fork and a transverse landing of depth
w at the other end of a segment of length L. The last ramp ends at
T = L − w. The first two flights meet their level landing at F = T − p.
With the nearer return at h − b, the sloping lengths sum to

    S(b) = (F − h) + (F − h + b) + (T − h + b).

For centre rise R and design grade g, any three such flights require
g S(b) ≥ |R|. Choosing b = max(0, (|R|/g − S(0))/2) and a common signed
grade R/S(b) attains the least nonnegative setback for these fixed
landings and lane positions. The design leaves 0.0002 below the walking
grade limit. Different footprints and moving either centre remain open.

The architecture plan keeps these alternatives in return_walk_options.
They make no reservations and supply no routing edges. Test the proposed
floor across both turns, measure the mismatch at each contact and report
cut, fill and existing obstacles separately. Before replacing an arm,
fit both ends to their adjoining surfaces, check clearances again after
grading, seat the exposed edges and guards, and verify runoff.

### Fitting the road before the fork

A road can meet a walking arm just before its fixed seam. A steep road
then fixes too much crossfall for any continuation. When the ordinary
crossing fits fail, look for a straight paved approach with a side turn
between the crossing and the next bend. Try both orders of the mapped
line. Keep both landings, the crossing and half a width of extra approach
inside the scene. The surrounding road patch can end at a pinned crop
edge. Reject a missing tread, another reservation or an obstructed exit.

Let w be the walk width and g the walking grade with numerical margin.
Project the existing bend height onto the interval reachable from the
opposite arm's fixed centre after reserving w/2 for turning. Call the
result h. At the incoming landing vertices with distances s from the
bend, ask for

    |z(s) − h| ≤ g (s − r) + δ

Reserve r = 1.5 w for the two turns, capped at the shortest s. First
minimize δ in [0, g r] with all road and walking limits enforced. Then
minimize weighted height change and smooth the correction at that bound.
Only the estimate of the height needed by the next planner has slack.
The diagnostic replay fixes δ one micrometre below the candidate, rounds
the right hand sides outwards and tries to prove a contradiction with
rational row weights. This tests one mesh and one choice of h and r.
The later junction fit, runoff, headroom and continuous walking sweep
still have to pass.

For the vehicle check let d be half the wheelbase and z the height on
one straight wheel track. The second difference

    (z(s − d) − 2 z(s) + z(s + d)) / d²

is affine between consecutive pavement knots and their shifts by ±d.
Check these stations on both meshes and include the places where the
original profile crosses the allowed curvature. At the patch boundary
use the unchanged heights for samples outside. This bounds the absolute
second difference by the larger of the local limit and the original
magnitude along each tested track, up to geometric and solver tolerances.
The check covers three tracks and a fixed wheelbase. A different line
of travel or a different vehicle needs its own check.

## A pedestrian crossing over two tram tracks

Two disjoint ballast beds can share a pavement and the terrain vertices
under it. Fitting one bed first can lock heights needed by the other.
For a pair with a cropped end and one contact per bed, try a common
surface across the existing walk. Require compatible headings, continuous
paving and a clear strip between the contacts. Keep carriageways out of
the join. Fit the running heads, curvature, both walk directions and
pinned pavement contacts together. Keep the independent attempts available
if this fails.

A crop can leave a rail end without an adjoining bed. Give that end a
level cross section. Keep the other isolated ends at their terrain
targets first. Try subsets of additional level ends in increasing order
of cardinality. Paved caps retain their fixed contacts. The first success
preserves the most end targets among the tried choices when every earlier
choice has been excluded. This ordering says nothing about different
track alignments or which equal-size subset moves the least material.

If the terrain must change, write world heights as z + B d, where B
interpolates the movable terrain vertices and d is their signed change.
For each free end, constrain successive differences of z + B d to zero.
Levelling z alone would allow the terrain correction to tilt the end.

During a diagnostic replay, drop the two sets of absolute deviation
inequalities and their auxiliary variables. These variables have no
upper bounds and occur in no other constraints. Add both signs of each
equality and the explicit box bounds on all remaining variables. Check
a rational contradiction for each unsuccessful linear program. A solver
status alone proves no exclusion. The check applies to the assembled
binary coefficients, chosen grade rows, cap masks and movable vertices.

The walk sweep uses the stepping surface over narrow slots. Independently
intersect the emitted heads and grooves with the walk axis and verify
their widths and centre heights. This checks the geometry at each crossing
and does not simulate a wheel traversing the groove.

### Reaching the crossing from a fork

A pedestrian crossing can meet both grade limits and still leave a steep
gap to its approach. When the terrain fit serves two contacts on the same
straight walk, consider each endpoint inside the lattice. Use its terrain
height before grading as a reference h. Reserve half the walk width w/2
for turning. For each pavement contact knot between the turn and the first
track, let s be its station measured from that endpoint. Constrain its
world height H by

    |H - h| <= 0.0798 (s - w/2).

This bound is necessary for a straight profile starting at height h after
a level turn of that radius. Integrate the grade bound along the profile.
It is a design choice to use a common reference across the width. A real
turn may slope and its final height may differ. The bound alone cannot
establish a usable connection. Apply it to z + B d so that cut and fill
move the rail and approach seam together. Within a terrain adjustment try
both ends, then individual ends in increasing order of distance to the
nearest track, then the unconstrained approach. Preserve the rail and
crossing limits in every attempt.

After fitting the terrain, probe a half passage width beyond each fixed
exit of the retained walk. Try to connect the most usable exits first.
For each chosen exit require the full width to meet the longitudinal and
transverse limits up to the seam. Keep the short walking ports on the
remaining arms and minimize their peak excess followed by the sum.
Try the spill path repair for the same connections before giving one up.
For the same stem and fork structure, try all seam variants with more
connected exits before dropping one. Break ties by total walking port
length. This ordering gives no global minimum across terrain and
junction choices.

Verify the complete swept strip over the emitted pavement and stepping
surface in one pass. Compare heights at all intersecting face contacts,
including the shared turn. Check the through route for cover and headroom
and trace the fork to the far side of the rails in both directions.

## Turning at a street portal

A transverse sidewalk can be continuous with the tunnel yet too steep
for a person turning at the exit. The [portal fit](../../../lib/outshine/architecture/buildings/station_exit.py)
uses the unique public footway segment across the projected tunnel axis.
Reserve four sidewalk widths each way. Three widths serve the walk and
one accommodates the return to the existing street. Keep the external
seam profiles fixed and solve the last tunnel bay with the sidewalk.
Keep the tunnel profile if its crossfall already meets the limit.
Otherwise reduce the transverse rise about the same centre elevation.
Try the unchanged paving first. If necessary, minimize the sum of
absolute vertex height changes on the chosen triangulation, weighting
each vertex by one third of the area of its incident triangles. Limit
each change to 0.15 m and retain both arms. This objective compares
solutions on one mesh. It does not rank different meshes or tunnel
profiles. Retain the earlier tunnel if the fit or the site checks fail.

For a turn in place either way, the transverse axis sweeps a half circle.
On each incident triangle, the largest absolute projection of the floor
gradient is its norm. Bound its projections onto twelve equally spaced
unoriented axes by 0.0198. One axis lies within π/24 of the gradient,
so the norm is at most 0.0198 / cos(π/24) < 0.02. Recheck the norm
directly on the fitted faces. The finite set is sufficient and slightly
conservative. Failure of these inequalities cannot establish global
infeasibility. The route query checks both straight legs and their end
caps on the finished surfaces. The underground route beyond the last
bay remains separate from the ground network.

## A continuous walk through a polygon

[Walk routing](../../../lib/outshine/architecture/transport/paved_walk_routes.py)
searches a region of eligible centre positions after allowing for the strip
width. Its grid moves with the midpoint of the two ports. A connected strip
can pass entirely between grid rows, so failure on the grid says little about
whether the site needs to change.

Suppose the centre region has a polygonal component with connected interior
containing both ports and a finite conforming triangulation. Put a node at
the midpoint of each shared triangle edge. Within each triangle connect all
its nodes, including any ports it contains. In exact planar geometry this
graph connects the ports. An interior path can be perturbed to avoid the
finitely many vertices and cross edges transversely. Each crossing can move
to its edge midpoint because the straight segment between consecutive
midpoints stays inside their common convex triangle. The same argument joins
the ports to the first and last crossings. With T triangles there are at most
3T/2 shared edges, hence at most 2 + 3T/2 nodes.

This proves planar connectivity within that component only. The generated
pavement may have steps or excessive grades, and a midpoint can fail where a
different crossing works. The solver checks used segments and any shortcuts
against the original strip, heights and requested slope limits. Precision,
polygonal clearance approximations and work limits can exclude candidates.
Failure leaves the walk unresolved. Shortcuts provide an upper bound on
route length with no claim of optimality.

## Drainage when correcting a ramp crossing

For a sampled basin floor 0 and an established outlet path through points i,
let h be the original surface elevation, δ the interpolated correction and
D the accepted spill depth. Require

    δᵢ − δ₀ ≤ D + h₀ − hᵢ

at every sample along the path. Outside the edited grid δ is zero. Rearranging
bounds every corrected path elevation by the corrected basin floor plus D.
The lowest spill over all available paths is at most the spill on this one.
A grid of corrections therefore needs the original surveyed elevations, even
when all its vertex heights start at zero. A grid carrying absolute terrain
heights uses its own interpolated elevations inside the edit.

[Crossing fitting](../../../lib/outshine/world/crossing_contacts.py) can add
paths for newly affected basins and solve again. Recheck ponding on the
emitted surface, including samples away from the constrained paths. This is
a sufficient condition on a sampled path. Failing it leaves other outlets
possible, and a finite sample cannot rule out sub-grid depressions.

## When a descent must be longer

Fix a bank contact at height h and a crossing point under a deck with soffit
height s. Require clearance c and a maximum absolute longitudinal grade g > 0.
For a continuous piecewise planar path of horizontal length L to that point,
sum the grade bounds along the path. Its final height is at least h − gL
and at most s − c. Hence

    L ≥ max(0, h + c − s) / g.

In the [bank passage test](../../../lib/tests/reference/test_bank_cycleways.py),
the low deck has a soffit at 2.5 m. Starting at 2 m with 2.6 m clearance
and an 8% grade limit requires at least 26.25 m of descent. The direct line
has only 11.1 m before the deck. This excludes every height profile on
that line with those contacts. Raising the soffit to 6 m removes this
obstruction and the test checks that the generated path stays straight.

[Bank passage fitting](../../../lib/outshine/architecture/transport/bank_cycle_passages.py)
tries the source line first. Among folded candidates it prefers the earliest
return to the source, then the shortest path to that return. The bound alone
does not establish that a particular fold is necessary or optimal. Moving the
bank contact or crossing elsewhere under a sloped deck changes the inputs.

### A lower bound under a fixed deck

A bank path can turn after leaving the bridge. Projecting the soffit to
the end of the ramp can then reject a straight descent that fits. In the
sloping deck regression the path turns along the falling span. The first
eligible return is 12.6 m past the deck and 6.6 m past the turn. The
projected soffit would require a rise of 0.5 + 0.12 × 6.6 / √2 ≈ 1.060 m,
exceeding 0.08 × 12.6 = 1.008 m. The path actually clears the deck before
turning. The full fit retains its mapped axis.

For a fixed triangulated candidate let zᵢ be the section reference height.
Each varying face grade bounds a difference by

    lᵢ ≤ zᵢ₊₁ − zᵢ ≤ uᵢ.

Intersect all such intervals on each panel. Start each height at the
water minimum minus its lowest lateral offset and include both pinned
heights as lower bounds. Sweep forward raising zᵢ₊₁ to at least zᵢ + lᵢ,
then backward raising zᵢ to at least zᵢ₊₁ − uᵢ.

Every raise is necessary by the corresponding inequality. For nonempty
intervals the backward sweep preserves the forward bounds since lᵢ ≤ uᵢ.
The result is therefore the componentwise least profile for these lower
bounds and differences. If it exceeds a pin, or its highest lateral
offset puts a covered section above the fixed ceiling, this candidate
cannot fit the section model. The two sweeps take linear work in the
number of sections after one pass over the faces.

This argument uses exact arithmetic. The implementation leaves nearly
constant rows to the full fit and allows 0.1 µm in the rejection comparisons.
The full solve still checks grade changes and the fixed deck. Missing a
fit does not establish the need for a detour across all possible layouts.

### A low crossing and the walk over its abutment

At a fixed point on a bank route, let w be water level, f the dry margin,
s the soffit height and c the required headroom. A floor z requires

    w + f ≤ z ≤ s − c.

A positive deficit w + f + c − s excludes every profile at that point.
It leaves open a lateral diversion or a different structure. The
[bank head passage](../../../lib/outshine/architecture/transport/bank_head_passages.py)
looks inland when the continued axis also meets a reserved footprint.
It retains the near approach and returns to the same source part. It tries
shorter replaced intervals first, then smaller inland offsets. It tries at
most 32 floor fits. The finite selection of contact stations, bends and
offsets cannot establish a shortest possible diversion.

For each covered pavement triangle intersect its projection with each
overlapping terrain triangle. Over each resulting polygon the vertical
gap between the two planes is affine. Its minimum occurs at a vertex.
Both triangles at a terrain seam contribute their own heights. After
grading the walk above the bore, repeat the overlay with the new terrain
and require the lining depth everywhere on the checked overlap.

Where an isolated stair meets the affected walk, keep the opposite stair
contact fixed unless the raised bank leaves a drop at least as high as
the retaining guard threshold there. In that case fit both approaches.
Fit new rises inside the original footprint. Pin every
triangle touching the new port to that level and grade the receiving walk.
Apply the crossfall bound in
both the approach and stair frames at the turn. Stage the cut and the
new stair together. A failed stair tie or
insufficient final cover retains the previous plan. A successful fit
still needs a sweep against the emitted scene. The upper walk can obstruct
the rider but cannot supply missing floor inside the bore. The dry margin
alone says nothing about the escape of rainwater from the low point.

### Minimum number of gravity inlets on a fixed underpass floor

Take a conforming triangulation with linear face heights. Treat the side
walls as impermeable and the open end seams as exits. For a vertex v, the
lowest spill level is the minimum over all paths to an exit of the maximum
height along the path. Subtract the vertex height to obtain static ponding
depth. An isolated component without exits has infinite spill level.

At a given level, the part of each triangle at or below that level is
convex and, if nonempty, contains a vertex. Neighbouring triangles connected
through an edge at that level share at least the lower endpoint. Hence the
edge graph decides the same connectivity as the continuous floor. Flood
from the exits in increasing spill order. The first reached neighbour gives
the lowest possible spill level for an unvisited vertex after taking the
maximum with its height. The maximum depth occurs at a vertex since each
point can descend to the lowest corner of its face.

Collapse connected equal-height vertices. Each resulting minimum without
an exit needs an inlet touching it, since leaving the minimum otherwise
requires a rise. Conversely, with one exit in each such minimum, following
strictly lower neighbours on the finite collapsed graph always reaches an
exit. This proves the minimum count for point inlets, or openings that
each touch at most one minimum. It assumes fixed geometry, free discharge
and no flow resistance. It gives neither a flow rate nor a flood guarantee.

For bank underpasses the planner tries shoulder grates on level transverse
minima, with a straight or single-bend gravity duct to nearby water. A
failed search leaves the original floor and its unresolved sinks visible
in route review. The review welds cut corners at eight decimal places in
metres, checks depth to the seams and inlet rims, and separately checks
grate openings, duct obstructions and height over the emitted water. Flow
beyond the approach seams and changing water levels remain outside this test.

If a preliminary profile has more than two strict lows, try retaining the
first and last lows and the station of the highest crest between them.
Pin every row outside this interval and both low rows. Constrain successive
heights to be nondecreasing up to the crest and nonincreasing thereafter.
Reuse the tunnel fit with its original water, grade, curvature and cover
bounds and minimize the sum of absolute row displacements from the first
solution. Keep the same covered spans. The objective applies to these
fixed choices. In particular, correcting an isolated reversal of height h
requires at least h total displacement of its two endpoints by the triangle
inequality. The 2 mm regression attains that bound.
