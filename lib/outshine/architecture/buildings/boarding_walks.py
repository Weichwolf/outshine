"""Fit connected walks from car landings to a shared platform stair."""

from dataclasses import replace
from itertools import product

import numpy as np
import shapely

from outshine.architecture.transport.crossing_approaches import _bands
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.architecture.transport.pavement_junction_fit import (
    JUNCTION_BUDGET,
    _crossing_lattice,
    fit_walk_grades,
    peak_surface_change,
)
from outshine.architecture.transport.pavement_links import LINK_SPACING_M
from outshine.architecture.transport.road_grade_contacts import pavement_seam_step
from outshine.architecture.transport.walk_approach_grades import PASSAGE_WIDTH_M
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import replace_terrain_patch
from outshine.terrain.wall_ground import WallGround

from .boarding_pads import MAXIMUM_CROSSFALL, available_pads
from .station_exit import turn_bands, usable_turn
from .station_sidewalks import _tie, station_grid
from .station_stops import DOOR_WIDTH_M

MAXIMUM_ADJUSTMENT_M = 0.05


def _long_grid(area, original, contacts, disks, bands, spacing, seam_spacing):
    """Spend the vertex budget on the seam, stair, door lips and turning disks."""
    xyz = original.vertices[original.triangles]
    cells = shapely.polygons(xyz[:, :, :2])
    seam = shapely.get_coordinates(shapely.intersection(cells, area.boundary))
    points = [np.vstack(contacts)]
    # Straddle the swept strip at the stair. A knot exactly on its edge
    # can pull a triangle from the steeper shoulder into the walk.
    across = 0.6 * PASSAGE_WIDTH_M
    points.append(
        np.stack(
            np.meshgrid(np.arange(0.1, 1.1, 0.2), np.linspace(-across, across, 5)),
            axis=-1,
        ).reshape(-1, 2)
    )
    half = DOOR_WIDTH_M / 2
    offsets = np.linspace(-half - 0.05, half + 0.05, 21)
    for anchor, centre in contacts:
        normal = (centre - anchor) / half
        side = normal[::-1] * [-1, 1]
        # Separate the pinned lip slope from the transverse pad limit.
        for depth in (-0.01, 0.04, 0.11, 0.18):
            points.append(anchor + depth * normal + np.outer(offsets, side))
    for region, _ in bands:
        points.append(shapely.get_coordinates(region.boundary.segmentize(0.5)))
    points.append(shapely.get_coordinates(disks))
    steps = np.arange(-5, 6) * spacing
    for disk in disks:
        x, y = disk.centroid.coords[0]
        points.append(
            np.stack(np.meshgrid(x + steps, y + steps), axis=-1).reshape(-1, 2)
        )
    interior = [xy[shapely.contains_xy(area, *xy.T)] for xy in points]
    return station_grid(
        area,
        xyz,
        [seam, shapely.get_coordinates(area.segmentize(seam_spacing)), *interior],
    )


def _pad(centre, axes):
    return shapely.Polygon(
        centre
        + np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
        @ axes
        * (DOOR_WIDTH_M / 2 + 0.01)
    )


def _fit(
    platform,
    landing,
    door,
    anchor,
    pavement,
    reserved,
    spacing,
    companion=None,
    adjacent=None,
    opposite=None,
    *,
    extend=False,
):
    origin, ahead = np.asarray(landing.approach.coords)[:2]
    if np.linalg.norm(origin - landing.edge.mean(axis=0)) > CONTACT_TOLERANCE_M:
        return
    along = ahead - origin
    normal = anchor[:2] - door[:2]
    if min(np.linalg.norm(along), np.linalg.norm(normal)) <= CONTACT_TOLERANCE_M:
        return
    along /= np.linalg.norm(along)
    normal /= np.linalg.norm(normal)
    frame = np.stack([along, along[::-1] * [-1, 1]])

    # Keep repeated ring endpoints bit-identical even in a partial BLAS block.
    def local(xy):
        return np.einsum("...i,ji->...j", xy - origin, frame)

    def world(xy):
        return np.einsum("...i,ij->...j", xy, frame) + origin

    axes = np.stack([normal, normal[::-1] * [-1, 1]]) @ frame.T
    contact = local(anchor[:2])
    half = DOOR_WIDTH_M / 2
    centre = contact + half * axes[0]
    pad = _pad(centre, axes)
    radius = PASSAGE_WIDTH_M / 2 + 0.015
    pivot = np.array([landing.run, 0.0])
    if landing.run <= 2 * radius or np.linalg.norm(centre - pivot) <= 2 * radius:
        return
    entry = shapely.LineString([[radius + 0.045, 0], [2 * landing.run - 0.5, 0]])
    path = shapely.LineString([pivot, centre])
    bands = (*_bands(entry, radius), *_bands(path, radius), (pad, axes))
    disks = tuple(shapely.Point(point).buffer(radius) for point in (centre, pivot))
    # Leave a fixed strip along the stair and keep the entire lip intact.
    area = shapely.union_all(
        [entry.buffer(0.88), path.buffer(1.10), pad.buffer(0.12)], grid_size=1e-6
    )
    _, south, east, north = area.bounds
    area = area.intersection(shapely.box(0.01, south - 1, east + 1, north + 1))
    guides = [shapely.LineString(world(np.array([contact, centre, pivot, [0, 0]])))]
    contacts = [(contact, centre)]
    anchors = [anchor]
    following = []
    if companion is not None:
        following.append((companion, axes))
    if adjacent is not None and not extend:
        for opening, point in sorted(
            zip(adjacent.doors, adjacent.landings, strict=True),
            key=lambda pair: np.linalg.norm(pair[1][:2] - companion[:2]),
        ):
            inward = point[:2] - opening[:2]
            if inward @ normal <= 0:
                return
            inward /= np.linalg.norm(inward)
            following.append(
                (point, np.stack([inward, inward[::-1] * [-1, 1]]) @ frame.T)
            )
    for point, directions in following:
        other = local(point[:2])
        far = other + half * directions[0]
        link = shapely.LineString([far, contacts[-1][1]])
        if link.length <= 2 * radius:
            return
        other_pad = _pad(far, directions)
        bands = (*bands, *_bands(link, radius), (other_pad, directions))
        disks = (*disks, shapely.Point(far).buffer(radius))
        contacts.append((other, far))
        anchors.append(point)
        guide = shapely.LineString(
            [world(other), world(far), *list(guides[-1].coords)[1:]]
        )
        if not guide.is_simple:
            return
        guides.append(guide)
        # Keep the blending shoulder inside the narrow strip beside
        # a seated stair. The full swept width is still required.
        area = shapely.union_all(
            [
                area,
                link.buffer(0.75 if extend and landing.seated else 0.85),
                other_pad.buffer(0.12),
            ],
            grid_size=1e-6,
        )

    domain = shapely.transform(platform.footprint, local)

    def grade(pavement, area, bands, disks, contacts, anchors, tie=None):
        """Fit one connected patch in the shared stair frame."""
        if area.area > JUNCTION_BUDGET.max_vertices * LINK_SPACING_M**2:
            return
        area = area.intersection(domain.buffer(-0.01))
        if (
            area.geom_type != "Polygon"
            or area.interiors
            or not all(area.covers(region) for region, _ in bands)
        ):
            return
        patch = shapely.transform(area, world)
        if any(patch.intersects(other) for other in reserved):
            return
        vertices, faces = crop_triangles(*pavement, patch.buffer(1).bounds)
        vertices = vertices.copy()
        vertices[:, :2] = local(vertices[:, :2])
        panels = shapely.polygons(vertices[faces, :2])
        tol = CONTACT_TOLERANCE_M
        if not shapely.union_all(panels).buffer(tol).covers(area):
            return
        original = Mesh(vertices, faces)
        grid_bands = bands
        if tie is not None:
            # Keep the full passage width constrained across the flat seam.
            bands = (*bands, *_bands(tie, PASSAGE_WIDTH_M / 2 + 0.015))
        check = tuple((region.buffer(-0.007), axis) for region, axis in bands)
        turns = shapely.union_all(disks).buffer(-0.01)
        if usable_turn(original, check, turns):
            return pavement, patch, None

        if adjacent is not None or platform.walk_surfaces:
            # Resolve the reentrant corners beside an open stair shaft.
            grid = _long_grid(
                area,
                original,
                contacts,
                disks,
                grid_bands,
                spacing,
                0.1 if extend and landing.seated else 0.2,
            )
        else:
            # Cross two short cuts at the door so the grid has a pinned vertex there.
            cuts = [
                *(region.boundary for region, _ in bands),
                *(disk.boundary for disk in disks),
                *(shapely.LineString(pair) for pair in contacts),
                *(
                    shapely.LineString([contact - 0.06 * axis, contact + 0.06 * axis])
                    for contact, _ in contacts
                    for axis in axes
                ),
            ]
            grid = _crossing_lattice(
                area, {"paving": (vertices, faces, panels)}, cuts, spacing, origin=pivot
            )
        if grid is None:
            return
        xy = grid.vertices[:, :2]
        pins = [np.linalg.norm(xy - point, axis=1) < tol for point, _ in contacts]
        pinned = np.logical_or.reduce(pins)
        if not all(mask.any() for mask in pins):
            return
        # The second door can lie behind the stair head. Only the strip
        # across the stair opening needs to stay fixed there.
        stair = xy[:, 0] < 0.5
        if companion is not None:
            half_width = np.linalg.norm(landing.edge[1] - landing.edge[0]) / 2
            stair &= abs(xy[:, 1]) < half_width + 0.1
        fixed = (
            pinned | stair | shapely.dwithin(shapely.points(xy), area.boundary, 2 * tol)
        )
        # A fixed tie can use almost the entire crossfall allowance.
        # Keep the 12 turn projections at 0.0198 even on these patches.
        crossfall = MAXIMUM_CROSSFALL - (1e-5 if tie is not None else 0.0002)
        turn_scale = crossfall / (MAXIMUM_CROSSFALL - 0.0002)
        delta = fit_walk_grades(
            grid,
            area,
            (
                *bands,
                *(
                    (region, directions * turn_scale)
                    for disk in disks
                    for region, directions in turn_bands(disk)
                ),
            ),
            fixed,
            MAXIMUM_ADJUSTMENT_M,
            MAXIMUM_GRADE - 0.0002,
            crossfall,
            surface_grade=MAXIMUM_GRADE - 0.0002,
            surface_frames=4,
            iteration_limited=True,
        )
        if delta is None:
            return
        levels = grid.vertices[:, 2] + delta
        fitted = Mesh(np.c_[xy, levels], grid.triangles)
        step = pavement_seam_step(original, fitted, area.boundary)
        if step is None or step > tol or not usable_turn(fitted, check, turns):
            return
        gradients = _face_gradients(xy, grid.triangles, levels)
        if np.max(np.linalg.norm(gradients, axis=1)) > MAXIMUM_GRADE:
            return
        if peak_surface_change(original, fitted) > MAXIMUM_ADJUSTMENT_M + tol:
            return
        points = np.c_[world(xy), levels]
        surface = WallGround.from_triangles(points[grid.triangles])
        if any(abs(surface.heights(pt[None, :2])[0] - pt[2]) > tol for pt in anchors):
            return
        revised = replace_terrain_patch(
            *pavement, points, grid.triangles, footprint=patch
        )
        return revised, patch, surface

    branch_stop = adjacent if extend else opposite
    if branch_stop is not None:
        if len(branch_stop.landings) != 2:
            return
        # Continue at the sibling pad or branch at the first pad.
        parent = -1 if extend else 0
        centre = contacts[parent][1]
        pairs = sorted(
            zip(branch_stop.doors, branch_stop.landings, strict=True),
            key=lambda pair: np.linalg.norm(pair[1][:2] - anchors[parent][:2]),
        )
        remote = []
        for opening, point in pairs:
            inward = point[:2] - opening[:2]
            inward /= np.linalg.norm(inward)
            directions = np.stack([inward, inward[::-1] * [-1, 1]]) @ frame.T
            lip = local(point[:2])
            remote.append((lip, lip + half * directions[0], directions, point))
        first, last = (r[1] for r in remote)
        for bends, start, end in _branches(
            centre, first, domain, pavement, local, radius
        ):
            bend = bends[-1]
            retained = shapely.LineString([world(start), world(end)]).buffer(radius)
            if any(retained.intersects(other) for other in reserved):
                continue
            route = [*world(np.array(bends[::-1])), *list(guides[parent].coords)[1:]]
            new_guides = []
            for lip, pt, _, _ in remote:
                route = [world(pt), *route]
                new_guides.append(shapely.LineString([world(lip), *route]))
            if not all(g.is_simple for g in new_guides):
                continue
            branch = shapely.LineString([end, first, last])
            axis = (end - start) / np.linalg.norm(end - start)
            far_cut = shapely.LineString([end - 0.5 * axis, first, last])
            near_cut = shapely.LineString([centre, *bends, start + 0.5 * axis])
            far_bands = _bands(branch, radius)
            pads = []
            for _, pt, directions, _ in remote:
                pad = _pad(pt, directions)
                pads.append(pad.buffer(0.12))
                far_bands = (*far_bands, (pad, directions))
            far_disks = tuple(shapely.Point(pt).buffer(radius) for pt in (first, last))
            widths = (PASSAGE_WIDTH_M - 0.1, PASSAGE_WIDTH_M)
            for width in widths:
                far_area = shapely.union_all(
                    [
                        far_cut.buffer(width, cap_style="flat"),
                        *pads,
                        *(shapely.Point(pt).buffer(width) for pt in (first, last)),
                    ],
                    grid_size=1e-6,
                )
                far_fit = grade(
                    pavement,
                    far_area,
                    far_bands,
                    far_disks,
                    [(r[0], r[1]) for r in remote],
                    [r[3] for r in remote],
                    shapely.LineString([start, first]),
                )
                if far_fit is not None:
                    break
            if far_fit is None:
                continue
            paving, far_patch, far_surface = far_fit
            link = shapely.LineString([centre, *bends, start])
            for width in widths:
                region = shapely.union_all(
                    [area, near_cut.buffer(width, cap_style="flat")], grid_size=1e-6
                )
                if shapely.transform(region, world).intersects(far_patch):
                    continue
                near_fit = grade(
                    paving,
                    region,
                    (*bands, *_bands(link, radius)),
                    (*disks, *(shapely.Point(pt).buffer(radius) for pt in bends)),
                    contacts,
                    anchors,
                    shapely.LineString([bend, end]),
                )
                if near_fit is not None:
                    revised, near_patch, near_surface = near_fit
                    return (
                        revised,
                        guides + new_guides,
                        shapely.union_all([near_patch, retained, far_patch]),
                        (near_surface, far_surface),
                    )
        return
    result = grade(pavement, area, bands, disks, contacts, anchors)
    if result is not None:
        revised, patch, surface = result
        return revised, guides, patch, (surface,)


def _branches(centre, first, domain, pavement, local, radius):
    """Split a long branch only inside a continuous, already usable strip."""
    vertices, faces = pavement
    xy = local(vertices[:, :2])
    cells = shapely.polygons(xy[faces])
    keep = shapely.area(cells) > CONTACT_TOLERANCE_M**2
    index = shapely.STRtree(cells[keep])
    floor = shapely.union_all(cells[keep]).buffer(CONTACT_TOLERANCE_M)
    gradients = _face_gradients(xy, faces[keep], vertices[:, 2])
    delta = first - centre
    if np.linalg.norm(delta) <= 2 * radius:
        return
    side = delta[::-1] * [-1, 1] / np.linalg.norm(delta)
    # Try single bends before detouring around a local obstruction
    # on the way to a long strip with acceptable crossfall.
    steps = (0, 1, -1, 2, -2, 3, -3, 4, -4)
    for extra_turn in (False, True):
        for step in steps:
            bend = centre + delta / 4 + side * (step * PASSAGE_WIDTH_M / 2)
            leg = shapely.LineString([bend, first])
            tie = _tie(leg, index, gradients)
            if tie is None:
                continue
            for offset in steps[1:] if extra_turn else (0,):
                bends = [bend]
                if offset:
                    bends.insert(
                        0, centre + delta / 8 + side * (offset * PASSAGE_WIDTH_M / 2)
                    )
                strip = shapely.LineString([centre, *bends, first]).buffer(radius)
                if domain.covers(strip) and floor.covers(strip):
                    yield (
                        bends,
                        *(np.asarray(leg.interpolate(dist).coords[0]) for dist in tie),
                    )
                    break


def _fit_pad(pavement, pad, frame):
    """Keep every rim knot and the centre of the door contact fixed."""
    area = pad.extent
    tol = CONTACT_TOLERANCE_M
    original = Mesh(*crop_triangles(*pavement, area.buffer(1).bounds))
    xyz = original.vertices[original.triangles]
    cells = shapely.polygons(xyz[:, :, :2])
    if not shapely.union_all(cells).buffer(tol).covers(area):
        return
    seam = shapely.get_coordinates(shapely.intersection(cells, area.boundary))
    half = DOOR_WIDTH_M / 2
    row = np.linspace(-half - 0.01, half + 0.01, 9)
    points = np.stack(np.meshgrid(row + half, row), axis=-1).reshape(-1, 2)
    grid = station_grid(
        area,
        xyz,
        [
            seam,
            shapely.get_coordinates(area.segmentize(0.15)),
            pad.origin[None],
            pad.origin + points @ frame,
        ],
    )
    if grid is None:
        return
    xy = grid.vertices[:, :2]
    anchor = np.linalg.norm(xy - pad.origin, axis=1) <= tol
    if not anchor.any() or np.any(abs(grid.vertices[anchor, 2] - pad.level) > tol):
        return
    pinned = anchor | shapely.dwithin(shapely.points(xy), area.boundary, tol)
    limit = MAXIMUM_GRADE - 0.0002
    delta = fit_walk_grades(
        grid,
        area,
        [(pad.core, frame)],
        pinned,
        MAXIMUM_ADJUSTMENT_M,
        limit,
        MAXIMUM_CROSSFALL - 0.0002,
        surface_grade=limit,
        surface_frames=8,
        minimize_peak=True,
    )
    if delta is None:
        return
    levels = grid.vertices[:, 2] + delta
    fitted = Mesh(np.c_[xy, levels], grid.triangles)
    step = pavement_seam_step(original, fitted, area.boundary)
    if (
        step is None
        or step > tol
        or peak_surface_change(original, fitted) > MAXIMUM_ADJUSTMENT_M
    ):
        return
    slopes = _face_gradients(xy, grid.triangles, levels)
    inside = shapely.intersects(
        shapely.polygons(xy[grid.triangles]), pad.core.buffer(-0.005)
    )
    if np.max(np.linalg.norm(slopes, axis=1)) > MAXIMUM_GRADE or np.any(
        abs(slopes[inside] @ frame[1]) > MAXIMUM_CROSSFALL
    ):
        return
    surface = WallGround.from_triangles(fitted.vertices[grid.triangles])
    revised = replace_terrain_patch(
        *pavement, fitted.vertices, grid.triangles, footprint=area
    )
    return revised, surface


def fit_boarding_walks(platform, vertices, faces):
    """Extend from the nearest car in both directions, keeping unjoined stops."""
    doors = [
        (door, point, stop)
        for stop in platform.stops
        for door, point in zip(stop.doors, stop.landings, strict=True)
    ]
    pavement = vertices, faces
    if not doors or platform.end_ramp or platform.boarding_walks:
        return platform, pavement
    # Retry narrow shoulders at millimetre resolution for the first
    # centimetre, then centimetres up to half a walk grid interval.
    for mm in (*range(11), *range(20, int(500 * LINK_SPACING_M) + 1, 10)):
        retry = False
        for pad, frame in available_pads(platform, extra=mm / 1000):
            fitted = _fit_pad(pavement, pad, frame)
            if fitted is None:
                retry = True
                continue
            pavement, surface = fitted
            pad = replace(pad, surface=surface)
            platform = replace(platform, boarding_pads=(*platform.boarding_pads, pad))
        if not retry:
            break
    walks, surfaces, areas = [], [], []
    for landing in platform.landings:
        origin = landing.edge.mean(axis=0)
        door, anchor, stop = min(
            doors, key=lambda pair: np.linalg.norm(pair[1][:2] - origin)
        )
        sibling = next(
            (pt for pt in stop.landings if not np.array_equal(pt, anchor)), None
        )
        reserved = [
            *(
                shapely.LineString(other.edge).buffer(2 * other.run)
                for other in platform.landings
                if other is not landing
            ),
            *areas,
        ]
        result = None
        spacings = (LINK_SPACING_M, 0.75 * LINK_SPACING_M)
        attempts = []
        if sibling is not None:
            # Extend away from the stair along the same platform edge.
            along = sibling[:2] - anchor[:2]
            candidates = [
                car
                for car in platform.stops
                if car is not stop
                and np.all((car.landings[:, :2] - sibling[:2]) @ along > 0)
                and np.all(
                    (car.landings[:, :2] - car.doors[:, :2]) @ (anchor[:2] - door[:2])
                    > 0
                )
            ]
            if candidates:
                adjacent = min(
                    candidates,
                    key=lambda car: np.linalg.norm(
                        car.landings[:, :2] - sibling[:2], axis=1
                    ).min(),
                )
                opposite = [
                    car
                    for car in platform.stops
                    if car is not stop
                    and len(car.landings) == 2
                    and np.all((car.landings[:, :2] - anchor[:2]) @ along < 0)
                    and np.all(
                        (car.landings[:, :2] - car.doors[:, :2])
                        @ (anchor[:2] - door[:2])
                        > 0
                    )
                ]
                if opposite:
                    other = min(
                        opposite,
                        key=lambda car: np.linalg.norm(
                            car.landings[:, :2] - anchor[:2], axis=1
                        ).min(),
                    )
                    attempts.append((sibling, adjacent, other, (0.16, 0.2)))
                attempts.append((sibling, adjacent, None, (0.16, 0.2)))
            attempts.append((sibling, None, None, (*spacings, 0.22)))
        attempts.append((None, None, None, spacings))
        for companion, adjacent, opposite, spacings in attempts:
            keep = reserved + [
                shapely.Point(point[:2]).buffer(1.5 * DOOR_WIDTH_M)
                for _, point, car in doors
                if point is not anchor
                and car is not adjacent
                and car is not opposite
                and (companion is None or car is not stop)
            ]
            # Exhaust the direct fits before introducing a detour.
            modes = (
                (False, True) if adjacent is not None and opposite is None else (False,)
            )
            for extend, spacing in product(modes, spacings):
                result = _fit(
                    platform,
                    landing,
                    door,
                    anchor,
                    pavement,
                    keep,
                    spacing,
                    companion,
                    adjacent,
                    opposite,
                    extend=extend,
                )
                if result is not None:
                    break
            if result is not None:
                break
        if result is None:
            continue
        pavement, guides, area, fitted = result
        walks.extend(guides)
        areas.append(area)
        surfaces.extend(surface for surface in fitted if surface is not None)
    if walks:
        platform = replace(
            platform,
            boarding_walks=tuple(walks),
            walk_surfaces=(*platform.walk_surfaces, *surfaces),
        )
    return platform, pavement
