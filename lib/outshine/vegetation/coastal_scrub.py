"""Root low woody cover from mapped coastal scrub and heath communities."""

from dataclasses import dataclass, replace
from functools import cache

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, ground_heights, route_area
from outshine.vegetation import Blade, PlantPlan
from outshine.vegetation.fractional_cover import sample_cover_fractions
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.woodland_shrubs import shrub_mesh, shrub_plan
from outshine.vegetation.woodland_sites import CANOPY_SCALE, spaced_sites
from outshine.water.shore_grade import smoothstep

SCRUB_BATCH = "low coastal scrub"
SCRUB_CROWN = "sclerophyll shrub crown"
SCRUB_TIPS = "sclerophyll shrub tips crown"
SCRUB_REACH_M = 970.0
SCRUB_LANDSCAPE_REACH_M = 4200.0
SCRUB_CROWN_SPREAD = 1.8
SUPPORT = frozenset(
    ("ground", "regional soil", "regional wood", "forest floor", "grass", "meadow", "scrub")
)
VIC_SCRUB_UNITS = (1, 5, 6, 161, 876)
VIC_OPEN_UNITS = (*VIC_SCRUB_UNITS, 163, 985, 986, 993)
SCRUB_PROFILES = frozenset(f"vic-evc-{code}" for code in VIC_SCRUB_UNITS)
# Retained stem fraction and scale range of the fallback 14 m crown.
# Wilsons Promontory EVC benchmarks describe sparse canopy above a shrub layer.
VIC_WOODLAND_STATURE = {
    "vic-evc-2": (0.55, 0.29, 0.98),
    "vic-evc-72": (0.45, 0.19, 0.68),
}


def coastal_habitat_footprints(atlas, source, reach):
    if atlas is None:
        return {}
    origin = np.array((source.lon, source.lat))
    span = reach / source.metres
    domain = shapely.box(*(origin - span), *(origin + span))
    return {
        profile: shapely.transform(area, lambda xy: source.metric(*xy.T))
        for profile, area in atlas.coastal_habitats(domain)
        if area.intersects(domain)
    }


def coastal_woodland_stand(stand, areas):
    """Thin and resize the same inferred stem cohort used by near and far trees."""
    xy, marks = stand
    if not areas or not len(xy):
        return stand
    adjusted = marks.copy()
    retain = np.ones(len(xy), dtype=bool)
    rank = np.mod(marks[:, 1] * 97.0, 1.0)
    for profile, area in areas.items():
        fraction, low, high = VIC_WOODLAND_STATURE[profile]
        inside = shapely.intersects_xy(area, *xy.T)
        retain[inside] &= rank[inside] < fraction
        adjusted[inside, 2] = np.interp(
            marks[inside, 2], CANOPY_SCALE, (low, high)
        )
    return xy[retain], adjusted[retain]


def scrub_patch(source, xy, seed, fractions=()):
    broad = patch_density(source, xy, seed ^ 0xAE15, scale=3.7)
    small = patch_density(source, xy, seed ^ 0x448A, scale=0.78)
    pattern = 0.64 * broad + 0.36 * small
    if not fractions:
        return pattern
    green, bare, confidence = sample_cover_fractions(source, xy, fractions)
    leaves = 0.58 + 0.42 * smoothstep(np.clip((green - 0.20) / 0.40, 0, 1))
    rooting = 1 - 0.93 * smoothstep(np.clip((bare - 0.10) / 0.50, 0, 1))
    supported = (0.38 + 0.62 * pattern) * leaves * rooting
    return pattern + 0.88 * confidence * (supported - pattern)


@dataclass(frozen=True, slots=True)
class ScrubSites:
    xy: np.ndarray
    marks: np.ndarray
    scales: np.ndarray
    footprint: shapely.Geometry

    def rooted(self, products, bounds, eye, *, batch=SCRUB_BATCH, burial=0.055, max_grade=None):
        low, high = np.asarray(bounds).reshape(2, 2)
        inside = np.all((self.xy >= low) & (self.xy < high), axis=1)
        if not inside.any():
            return
        xy, marks, scales = self.xy[inside], self.marks[inside], self.scales[inside]
        ground = [(v, f) for name, v, f in products if name in SUPPORT]
        if max_grade is None:
            heights = ground_heights(ground, xy)
            rooted = np.isfinite(heights)
        else:
            probes = xy[:, None, :] + np.array([[0, 0], [-0.25, 0], [0.25, 0], [0, -0.25], [0, 0.25]])
            heights, left, right, near, far = ground_heights(ground, probes.reshape(-1, 2)).reshape(-1, 5).T
            rooted = np.isfinite([heights, left, right, near, far]).all(axis=0)
            valid = rooted.nonzero()[0]
            grade = 2 * np.hypot(right[valid] - left[valid], far[valid] - near[valid])
            rooted[valid] = grade <= max_grade
        if not rooted.any():
            return
        xy, marks, scales, heights = (a[rooted] for a in (xy, marks, scales, heights))
        variant = (4 * marks[:, 0]).astype(int)
        distance = np.linalg.norm(xy - eye, axis=1)
        form = variant + 4 * (distance <= 18 * scales) + 4 * (distance <= 8 * scales)
        poses = np.column_stack((xy, heights - burial, 2 * np.pi * marks[:, 1], scales))
        for group in np.unique(form):
            yield (batch, int(group)), poses[form == group].astype("f4")


def scrub_planting_area(extent, features, exclusion, clearance_m):
    shapely.prepare(extent)
    # Reserve the full crown footprint beside travel, shore and buildings.
    reserves = [exclusion]
    for layer, geometry, tags in features:
        if not extent.dwithin(geometry, 10):
            continue
        if layer == "building":
            reserves.append(geometry)
        elif layer == "transportation" and (width := at_grade_width(tags)) is not None:
            reserves.append(route_area(geometry, width))
    clearance = shapely.union_all(reserves).buffer(clearance_m, quad_segs=3)
    return extent.difference(clearance)


def coastal_scrub_sites(source, areas, eye, seed, *, receipts, features, exclusion, fractions=()):
    if not areas:
        return None
    view = shapely.Point(eye)
    extent = shapely.union_all(list(areas.values())).intersection(
        view.buffer(SCRUB_LANDSCAPE_REACH_M)
    )
    if not extent.area:
        return None
    footprint = scrub_planting_area(extent, features, exclusion, 2.0)
    if footprint.is_empty:
        return None
    planting = footprint.intersection(view.buffer(SCRUB_REACH_M + 4))
    stamps = list(tile_sites(
        source, eye, SCRUB_REACH_M + 3, seed ^ 0xBA7E,
        density=0.32, cell_size=6, receipts=receipts, footprint=planting,
    ))
    if not stamps:
        return ScrubSites(np.empty((0, 2)), np.empty((0, 3)), np.empty(0), footprint)
    xy, marks = (np.concatenate(parts) for parts in zip(*stamps, strict=True))
    patch = scrub_patch(source, xy, seed, fractions)
    heath = areas.get("vic-evc-6", shapely.Polygon())
    on_heath = shapely.intersects_xy(heath, *xy.T)
    foliage = np.clip(0.06 + 0.92 * patch, 0, 1)
    density = foliage ** np.where(on_heath, 0.68, 1.07)
    woodland = shapely.union_all([
        area for profile, area in areas.items() if profile in VIC_WOODLAND_STATURE
    ])
    density[shapely.intersects_xy(woodland, *xy.T)] *= 0.65
    edge = shapely.distance(shapely.points(xy), planting.boundary)
    inner_weight = smoothstep(np.clip((edge - 1.0) / 5.0, 0, 1))
    distance = np.linalg.norm(xy - eye, axis=1)
    view_weight = 1 - smoothstep(np.clip((distance - 750) / 220, 0, 1))
    keep = marks[:, 2] < density * inner_weight * view_weight
    xy, marks, on_heath = xy[keep], marks[keep], on_heath[keep]
    stable = spaced_sites(xy, marks[:, 0], 0.82)
    xy, marks, on_heath = xy[stable], marks[stable], on_heath[stable]
    scale = 0.37 + np.where(on_heath, 0.87, 1.02) * np.mod(31 * marks[:, 0], 1)
    return ScrubSites(xy, marks, scale, footprint)


@cache
def scrub_geometry(group):
    lod, form = divmod(group, 4)
    foliage = SCRUB_TIPS if form % 2 else SCRUB_CROWN
    if lod == 0:
        return shrub_envelope(form, foliage)
    base = shrub_plan(False, form)
    stem, branches, shoots = base.levels
    plan = PlantPlan(
        base.seed,
        (
            replace(stem, length=0.30 + 0.025 * form),
            replace(branches, length=0.92, leaf_internode=0.055, upward_bias=0.39),
            replace(shoots, length=0.29, leaf_internode=0.016),
        ),
        (Blade(length=0.039, width=0.012, widest=0.56, fold=0.29, petiole=0.002),),
    )
    products, _ = shrub_mesh(
        plan, "shrub wood", foliage, 2, leaf_group=0 if lod == 2 else 12,
        wood_orders=3 if lod == 2 else 2, leaf_area_ratio=1.45,
    )
    return {
        name: (vertices * (SCRUB_CROWN_SPREAD, SCRUB_CROWN_SPREAD, 1), faces)
        for name, (vertices, faces) in products.items()
    }


def shrub_envelope(form, foliage):
    rng = np.random.default_rng(0x6EE0 + form)
    theta = np.arange(7) * (2 * np.pi / 7)
    ring = np.column_stack((np.cos(theta), np.sin(theta)))
    products = []
    sides = np.arange(len(theta))
    next_side = (sides + 1) % len(theta)
    for direction in np.arange(3) * 2 * np.pi / 3 + rng.uniform(-0.43, 0.43, 3):
        shift = rng.uniform(0.23, 0.37) * np.array((np.cos(direction), np.sin(direction)))
        sizes = rng.uniform(0.88, 1.04, len(theta))
        lower = np.column_stack((shift + ring * (0.33 * sizes[:, None]), sizes * 0.038))
        upper = np.column_stack((shift + ring * (0.39 * sizes[:, None]), 0.52 + sizes * 0.24))
        top = np.array([*shift, rng.uniform(0.83, 1.11)])
        faces = np.concatenate((
            np.column_stack((sides, next_side, sides + 7)),
            np.column_stack((next_side, next_side + 7, sides + 7)),
            np.column_stack((sides + 7, next_side + 7, np.full(7, 14))),
        ))
        products.append((np.vstack((lower, upper, top)), faces + 15 * len(products)))
    vertices, faces = zip(*products, strict=True)
    canopy = np.concatenate(vertices) * (SCRUB_CROWN_SPREAD, SCRUB_CROWN_SPREAD, 1)
    return {foliage: (canopy, np.concatenate(faces))}
