"""Fit photographed angular stone treads into a solved uphill footpath."""

import numpy as np
import shapely

from outshine.geometry.polygons import mesh_footprint
from outshine.terrain.ground_surface import ROAD_WIDTH, indexed_surface_elevations
from outshine.terrain.rock_support import rock_field_mesh
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plant_sites import patch_density
from outshine.water.shore_grade import smoothstep

QUARTZ_TREAD = "quartz sandstone tread"
MAX_RISE_M = 0.20
PITCH_M = 0.89
TRAIL_FOOTPRINT_REACH_M = 115.0
STONE_RIM = np.array([
    [-0.94, -0.63], [-0.66, -0.98], [0.71, -0.94], [1.0, -0.52],
    [0.92, 0.70], [0.54, 1.0], [-0.68, 0.89], [-1.0, 0.44],
])

def tread_sediment_weight(source, vertices, trail, stones, seed):
    """Weathered fragments pool around installed stones and thin at the edge."""
    xy = np.asarray(vertices)[:, :2]
    observed = trail.weight(vertices)
    active = observed > 0
    weight = np.zeros(len(xy))
    if not active.any():
        return weight
    points = shapely.points(xy[active])
    noise = patch_density(source, xy[active], seed ^ 0x790AC, scale=0.17)
    margin = 0.25 + 0.22 * noise
    across = ROAD_WIDTH["path"] / 2 - shapely.distance(points, trail.axis)
    edge = smoothstep(np.clip(across / margin, 0, 1))
    parts = shapely.get_parts(stones.footprints)
    tree = shapely.STRtree(parts)
    pairs, hits = tree.query_nearest(
        points, max_distance=0.44, return_distance=True, all_matches=False
    )
    distance = np.full(len(points), 0.44)
    distance[pairs[0]] = hits
    mineral = 1 - smoothstep(np.clip(distance / (0.28 + 0.16 * noise), 0, 1))
    weight[active] = observed[active] * edge * (0.07 + 0.72 * mineral)
    return weight


def step_positions(axis, anchor, reach):
    origin = axis.project(anchor)
    lower, upper = max(0, origin - reach), min(axis.length, origin + reach)
    low = int(np.ceil((lower - origin) / PITCH_M))
    high = int(np.floor((upper - origin) / PITCH_M))
    return origin, np.arange(low, high + 1)


def tread_slab(centre, forward, radii, rng, field, domain, strength):
    across = np.array((-forward[1], forward[0]))
    frame = np.vstack((forward, across))
    rim = (STONE_RIM * rng.uniform(0.84, 1.10, STONE_RIM.shape) * radii) @ frame
    lower_xy = centre + rim
    upper_xy = centre + rim * rng.uniform(0.75, 0.96, (len(rim), 1))
    outline = shapely.MultiPoint(lower_xy).convex_hull
    if not domain.covers(outline):
        return None
    support = field(np.vstack((lower_xy, upper_xy, centre)))
    if not np.isfinite(support).all():
        return None
    lower, upper = support[:len(rim)], support[len(rim):-1]
    height = support[-1] + rng.uniform(0.055, 0.113)
    surface = np.clip(height + rng.uniform(-0.014, 0.014, len(rim)), upper, upper + MAX_RISE_M)
    if np.max(surface - upper) * strength < 0.032:
        return None
    points = np.vstack((
        np.c_[lower_xy, lower - 0.045],
        np.c_[upper_xy, upper + strength * (surface - upper)],
        np.r_[centre, support[-1] + strength * min(MAX_RISE_M, height - support[-1])],
    ))
    bottom = np.arange(len(rim))
    following = np.roll(bottom, -1)
    top, next_top = bottom + len(rim), following + len(rim)
    faces = np.vstack((
        np.c_[bottom, following, next_top],
        np.c_[bottom, next_top, top],
        np.c_[np.full(len(rim), 2 * len(rim)), top, next_top],
    ))
    return (points, faces), outline


def trail_treads(surfaces, eye_xy, trails, seed):
    trails = tuple(trail for trail in trails if trail.tread_rock == QUARTZ_TREAD)
    if not trails:
        return None
    path = planting_surface(
        surfaces, eye_xy, ("unpaved path",), reach=TRAIL_FOOTPRINT_REACH_M
    )
    if path is None:
        return None
    domain = mesh_footprint(path).buffer(-0.045)
    field = indexed_surface_elevations(path)
    shapely.prepare(domain)
    meshes, footprints = [], []
    for trail in trails:
        axis = trail.axis
        origin, rows = step_positions(axis, trail.anchor, trail.reach_m)
        for row in rows:
            rng = np.random.default_rng([seed & 0xFFFFFFFF, row + 0x100000])
            distance = origin + row * PITCH_M + rng.uniform(-0.22, 0.22)
            points = shapely.get_coordinates(shapely.line_interpolate_point(
                axis, np.clip(distance + [-0.41, 0, 0.41], 0, axis.length),
            ))
            start, centre, end = points
            axis_delta = end - start
            run = np.linalg.norm(axis_delta)
            heights = field(points)
            if (
                run <= 0.35
                or not np.isfinite(heights).all()
                or abs(heights[2] - heights[0]) < 0.12 * run
            ):
                continue
            strength = smoothstep(np.clip((trail.reach_m - abs(distance - origin)) / 8, 0, 1))
            forward = axis_delta / run
            across = np.array((-forward[1], forward[0]))
            count = rng.choice((2, 3, 4), p=(0.38, 0.48, 0.14))
            widths = rng.uniform(0.5, 1.5, count)
            widths *= rng.uniform(1.25, 1.68) / widths.sum()
            lateral = np.cumsum(widths) - 0.5 * (widths + widths.sum())
            lateral += rng.uniform(-0.12, 0.12)
            for side, width in zip(lateral, widths, strict=True):
                position = centre + side * across + rng.uniform(-0.19, 0.19) * forward
                skew = rng.uniform(-0.21, 0.21)
                bearing = np.cos(skew) * forward + np.sin(skew) * across
                radii = np.array((rng.uniform(0.21, 0.39), width * rng.uniform(0.40, 0.56)))
                slab = tread_slab(position, bearing, radii, rng, field, domain, strength)
                if slab is not None:
                    mesh, footprint = slab
                    meshes.append(mesh)
                    footprints.append(footprint)
    return rock_field_mesh(meshes, shapely.union_all(footprints)) if meshes else None
