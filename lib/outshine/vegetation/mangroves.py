"""Atlantic mangrove stands rooted in mapped coastal habitat and solved ground."""

from functools import cache
from itertools import product

import numpy as np
import shapely
from scipy.spatial import ConvexHull

from outshine.terrain.ground_surface import (
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.vegetation import AxisLevel, Blade, PlantPlan
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.tube_topology import close_rings
from outshine.vegetation.woodland_shrubs import shrub_mesh
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.world.mesh import Meshes

BAHAMIAN_ANTILLEAN_MANGROVES = 612
MANGROVE_PROFILE = "Atlantic mangrove"
MANGROVE_MARGIN = "mangrove margin"
MANGROVE_SEDIMENT = "mangrove sediment"
MANGROVE_COVER = 95
MANGROVE_GROUND = (*SOIL_MATERIALS, "wetland", "scrub", "sand")
MANGROVE_HEIGHT = (1.65, 2.65, 1.95, 3.25)
MANGROVE_SPACING_M = 1.95
MANGROVE_REACH_M = 480
BARK = ("red mangrove bark", "black mangrove bark")
LEAVES = ("red mangrove leaves", "black mangrove leaves")


def mangrove_mask(atlas, source, xy):
    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    cover, ecoregion = atlas.land_cells(lat, lon)
    return (cover == MANGROVE_COVER) & (ecoregion == BAHAMIAN_ANTILLEAN_MANGROVES)


def mangrove_margin(atlas, source, xy):
    offsets = np.array(((0, 0), (3.6, 0), (-3.6, 0), (0, 3.6), (0, -3.6)))
    points = (xy[:, None, :] + offsets).reshape(-1, 2)
    return mangrove_mask(atlas, source, points).reshape(-1, 5) @ [
        0.36,
        0.16,
        0.16,
        0.16,
        0.16,
    ]


def mangrove_reservations(features, extent):
    blocked, shores = [], []
    for layer, geometry, tags in features:
        if layer == "water":
            if tags.get("class") == "ocean":
                part = shapely.make_valid(geometry).intersection(extent)
                if not part.is_empty:
                    shores.append(part)
            blocked.append(shapely.make_valid(geometry).intersection(extent))
        elif layer == "building":
            blocked.append(
                shapely.make_valid(geometry).buffer(0.4).intersection(extent)
            )
        elif layer == "transportation" and tags.get("brunnel") != "tunnel":
            if (width := at_grade_width(tags)) is not None:
                blocked.append(route_area(geometry, width).intersection(extent))
            elif tags.get("brunnel") == "bridge":
                blocked.append(geometry.buffer(1.4).intersection(extent))
        elif layer == "landcover" and tags.get("subclass") == "pitch":
            blocked.append(shapely.make_valid(geometry).intersection(extent))
    return shapely.union_all(blocked), shapely.union_all(shores)


def mangrove_sites(atlas, source, features, reach, seed, receipts):
    reach = min(reach, MANGROVE_REACH_M)
    halo = reach + MANGROVE_SPACING_M
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x5D8F,
            density=0.16,
            cell_size=12,
            receipts=receipts,
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    relevant = np.all(np.abs(xy) < halo, axis=1)
    xy, marks = xy[relevant], marks[relevant]
    relevant = mangrove_mask(atlas, source, xy)
    xy, marks = xy[relevant], marks[relevant]
    extent = shapely.box(-halo - 16, -halo - 16, halo + 16, halo + 16)
    blocked, sea = mangrove_reservations(features, extent)
    points = shapely.points(xy)
    wet = (
        np.exp(-shapely.distance(points, sea) / 50)
        if not sea.is_empty
        else np.zeros(len(xy))
    )
    red = marks[:, 0] < 0.16 + 0.83 * wet
    patch = patch_density(source, xy, seed ^ 0xFBD9, scale=10)
    scale = (0.68 + 0.37 * marks[:, 2]) * (0.85 + 0.24 * patch)
    form = np.where(red, 0, 2) + (marks[:, 1] > 0.53)
    radius = np.array(
        [
            max(mangrove_geometry(i, detail)[1] for detail in (True, False))
            for i in range(4)
        ]
    )
    clearance = radius[form] * scale + 0.12
    keep = (marks[:, 2] < 0.40 + 0.60 * patch**1.25) & ~shapely.dwithin(
        blocked, points, clearance
    )
    xy, marks = xy[keep], marks[keep]
    form, scale = form[keep], scale[keep]
    retained = spaced_sites(xy, marks[:, 0], MANGROVE_SPACING_M)
    retained &= np.all(np.abs(xy) < reach, axis=1)
    placements = np.column_stack((form, np.mod(marks[:, 1] * 17, 1), scale))
    return xy[retained], placements[retained]


def mangrove_plan(form, detailed):
    red = form < 2
    stem = AxisLevel(
        branches=1,
        length=MANGROVE_HEIGHT[form],
        base_radius=(0.095, 0.13, 0.14, 0.18)[form],
        tip_radius=0.014,
        bend=(0.29, 0.46, 0.32, 0.49)[form],
    )
    limbs = AxisLevel(
        branches=11,
        length=(2.10, 2.65, 2.19, 2.72)[form],
        base_radius=0.051,
        tip_radius=0.005,
        radius_parent_ratio=0.67,
        first=0.32 if red else 0.24,
        last=0.92,
        tip_scale=0.45,
        angle=1.38,
        angle_tip=0.77,
        angle_variation=0.32,
        azimuth_variation=0.48,
        bend=0.44,
        upward_bias=0.20,
        leaf_internode=0.091 if detailed else 0.124,
        arrangement="opposite",
        length_shape="rounded",
    )
    shoots = AxisLevel(
        branches=14 if detailed else 8,
        length=0.78,
        base_radius=0.0052,
        tip_radius=0.0010,
        radius_parent_ratio=0.48,
        first=0.10,
        last=0.97,
        angle=1.08,
        angle_variation=0.51,
        azimuth_variation=0.52,
        bend=0.18,
        length_shape="rounded",
        leaf_internode=0.037 if detailed else 0.063,
        leaf_sky_alignment=0.26,
        arrangement="opposite",
    )
    blade = Blade(
        length=(0.135 if red else 0.105) * (1 if detailed else 1.92),
        width=(0.056 if red else 0.043) * (1 if detailed else 1.82),
        widest=0.46,
        fold=0.26,
        petiole=0.012,
        lobes=0,
    )
    return PlantPlan(9939 + 101 * form, (stem, limbs, shoots), (blade,))


@cache
def mangrove_geometry(form, detailed):
    species = form // 2
    plan = mangrove_plan(form, detailed)
    return shrub_mesh(plan, BARK[species], LEAVES[species], 3 if detailed else 2)


@cache
def mangrove_crown(form):
    species = form // 2
    geometry, _ = mangrove_geometry(form, False)
    leaves = geometry[LEAVES[species]][0]
    centre = np.mean(leaves, axis=0)
    angular = np.mod(np.arctan2(*((leaves - centre)[:, :2].T)), 2 * np.pi)
    sectors = (angular * (7 / (2 * np.pi))).astype(int)
    directions = np.asarray(tuple(product((-1, 0, 1), repeat=3)))
    meshes = Meshes()
    for sector in range(7):
        patch = leaves[sectors == sector]
        if len(patch) < 12:
            continue
        tips = np.unique(patch[np.argmax(patch @ directions.T, axis=0)], axis=0)
        hull = ConvexHull(tips)
        faces = hull.simplices.copy()
        a, b, c = tips[faces].transpose(1, 0, 2)
        reverse = np.sum(np.cross(b - a, c - a) * hull.equations[:, :3], axis=1) < 0
        faces[reverse] = faces[reverse, ::-1]
        meshes.add(LEAVES[species], tips, faces)
    stem = mangrove_plan(form, False).levels[0]
    mesh = axis_mesh(stem.length, stem.bend, stem.base_radius, stem.tip_radius, 4, 5)
    upright = mesh["vertices"][:, (0, 2, 1)] * (1, -1, 1)
    meshes.add(BARK[species], upright, mesh["faces"])
    return meshes


def root_mesh(start, end, radii, exponent, sides):
    t = np.linspace(0, 1, 6)
    difference = end - start
    centre = start + np.column_stack(
        (t * difference[0], t * difference[1], t**exponent * difference[2])
    )
    along = np.gradient(centre, axis=0)
    tangent = along / np.linalg.norm(along, axis=1, keepdims=True)
    lateral = np.array([difference[1], -difference[0], 0.0])
    if not lateral.any():
        lateral[0] = 1
    lateral /= np.linalg.norm(lateral)
    normal = np.cross(lateral, tangent)
    angle = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    radial = (
        np.cos(angle)[None, :, None] * lateral
        + np.sin(angle)[None, :, None] * normal[:, None]
    )
    surface = centre[:, None] + np.interp(t, (0, 1), radii)[:, None, None] * radial
    mesh = close_rings(surface, radial, centre, tangent)
    return mesh["vertices"], mesh["faces"]


@cache
def root_guides(form):
    rng = np.random.default_rng(96431 + 371 * form)
    stem = mangrove_plan(form, True).levels[0]
    headings = np.linspace(0, 2 * np.pi, 9, endpoint=False) + rng.uniform(
        -0.24, 0.24, 9
    )
    radii = rng.uniform(0.56, 1.35, 9) * (1 + 0.18 * form)
    directions = np.column_stack((np.cos(headings), np.sin(headings)))
    start = arc_frame(stem.length, stem.bend, 0, rng.uniform(0.12, 0.43, 9))[0]
    start = start[:, (0, 2, 1)] * (1, -1, 1)
    return start, directions * radii[:, None], rng.uniform(0.034, 0.064, 9)


def mangrove_roots(form, placements, sample):
    species = form // 2
    guide, feet, radii = root_guides(form)
    if species:
        # Black mangroves produce short aerating pegs from shallow cable roots.
        feet = np.concatenate((feet * 0.67, feet * 0.95, feet * 1.22))
    meshes = Meshes()
    for x, y, z, yaw, scale in placements:
        rotation = np.array(((np.cos(yaw), np.sin(yaw)), (-np.sin(yaw), np.cos(yaw))))
        tips = feet @ rotation * scale + [x, y]
        height = sample(tips)
        starts = np.column_stack(
            (guide[:, :2] @ rotation * scale + [x, y], z + guide[:, 2] * scale)
        )
        for index in np.flatnonzero(np.isfinite(height)):
            foot = np.r_[tips[index], height[index] - 0.045]
            if species:
                peg = foot + [0.0, 0.0, 0.09 + 0.095 * (index % 5) / 4]
                mesh = root_mesh(foot, peg, (0.013 * scale, 0.004 * scale), 1, 4)
            elif height[index] < starts[index, 2] - 0.11:
                radius = radii[index] * scale
                mesh = root_mesh(starts[index], foot, (radius, radius * 0.49), 1.70, 6)
            else:
                continue
            meshes.add(BARK[species], *mesh)
    return meshes


def mangrove_batches(surfaces, sites, eye, radius, *, eye_route=None):
    xy, marks = sites
    active = np.all(np.abs(xy) < radius, axis=1)
    xy, marks = xy[active], marks[active]
    if not len(xy):
        return
    ground = planting_surface(surfaces, np.zeros(2), MANGROVE_GROUND, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    height = sample(xy)
    poses = np.column_stack(
        (xy, height - 0.035, marks[:, 1] * (2 * np.pi), marks[:, 2])
    )
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    for form in range(4):
        valid = (marks[:, 0] == form) & np.isfinite(height)
        close = distance < 22
        middle = distance < 68
        for detailed, selected in (
            (True, valid & close),
            (False, valid & middle & ~close),
        ):
            if selected.any():
                geometry, _ = mangrove_geometry(form, detailed)
                yield MANGROVE_PROFILE, form, geometry, poses[selected]
        far = valid & ~middle
        if far.any():
            yield MANGROVE_PROFILE, form, mangrove_crown(form), poses[far]
        roots = mangrove_roots(form, poses[valid & (distance < 52)], sample)
        if roots:
            yield "mangrove roots", None, roots, np.array([[0, 0, 0, 0, 1]])
