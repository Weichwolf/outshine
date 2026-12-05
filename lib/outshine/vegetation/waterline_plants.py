"""Put rooted floating leaves and emergent culms on the fitted water interface."""

from dataclasses import dataclass
from functools import cache, lru_cache

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.vegetation.emergent_mesh import EmergentMeshes
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.vegetation.plants.distichlis import spicata
from outshine.vegetation.plants.gomphrena import elegans
from outshine.vegetation.plants.paspalum import vaginatum
from outshine.vegetation.plants.pontederia import azurea
from outshine.vegetation.plants.schoenoplectus import americanus, californicus
from outshine.vegetation.plants.typha import domingensis
from outshine.water.shore_grade import smoothstep

LEAF_HEIGHT_M = 0.003
LEAF_DRAFT_M = 0.004
LILY_UNDERSIDE = "water lily underside"
REACH_M = 27


@dataclass(frozen=True)
class BankGrowth:
    fade_start_m: float
    reach_m: float
    detail_m: float
    edge_m: float
    colours: tuple[tuple[float, ...], tuple[float, ...]]
    flooded: bool = True
    ground_cover: float = 0.27
    ground_live: float = 0.0
    clump_scale: float | None = None


BANK_FORMS = {
    domingensis.TAXON_ID: BankGrowth(
        102, 135, 0.048, 3.6,
        tuple(domingensis.MATERIALS[name].colour for name in (domingensis.LEAF, domingensis.LITTER)),
        clump_scale=domingensis.CLUMP_SCALE,
    ),
    americanus.TAXON_ID: BankGrowth(
        72, 100, 0.020, 2.8,
        tuple(americanus.MATERIALS[name].colour for name in (americanus.GREEN, americanus.STRAW)),
    ),
    spicata.TAXON_ID: BankGrowth(
        44, 67, 0.013, 1.7,
        tuple(spicata.MATERIALS[name].colour for name in (spicata.GREEN, spicata.STRAW)),
        flooded=False,
    ),
    vaginatum.TAXON_ID: BankGrowth(
        37, 62, 0.033, 2.3,
        tuple(vaginatum.MATERIALS[name].colour for name in (vaginatum.LEAF, vaginatum.DRY)),
        flooded=False, ground_cover=0.88, ground_live=0.65,
    ),
}


@dataclass(frozen=True)
class WaterlineStand:
    form: str
    lon_lat: tuple[tuple[float, float], ...]
    depth: tuple[float, float]
    shoots_per_m2: float
    depth_fade_m: float = 0.23
    emergent_height_m: tuple[float, float] | None = None
    senescent_fraction: float = 0.0
    holes: tuple[tuple[tuple[float, float], ...], ...] = ()

    def __post_init__(self):
        if self.form not in WATERLINE_SHOOTS:
            raise ValueError(f"unknown waterline growth form {self.form}")
        if not (0 <= self.depth[0] < self.depth[1] < np.inf):
            raise ValueError("waterline stands require ordered finite depths")
        if not (0 < self.shoots_per_m2 < np.inf):
            raise ValueError("waterline stands require finite positive density")
        if not (0 < self.depth_fade_m < np.inf):
            raise ValueError("waterline stands require a finite positive depth fade")
        if self.emergent_height_m is not None:
            low, high = self.emergent_height_m
            if self.form != californicus.TAXON_ID or not (0 < low < high < np.inf):
                raise ValueError("junco emergence requires ordered finite positive heights")
        if not (0 <= self.senescent_fraction <= 1) or (
            self.senescent_fraction and self.form != californicus.TAXON_ID
        ):
            raise ValueError("junco senescence requires a fraction in [0, 1]")
        polygon = shapely.Polygon(self.lon_lat, self.holes)
        if not polygon.is_valid or polygon.area == 0:
            raise ValueError("waterline stands require a valid footprint")

    def local_polygon(self, source):
        anchor = [source.lon, source.lat]
        shell = (np.asarray(self.lon_lat) - anchor) * source.metres
        holes = [(np.asarray(ring) - anchor) * source.metres for ring in self.holes]
        return shapely.Polygon(shell, holes)

    @property
    def banks(self):
        return BANK_FORMS.get(self.form)

    @property
    def reach_m(self):
        return self.banks.reach_m if self.banks else REACH_M


def waterline_stands(recipes):
    for recipe in recipes:
        outline = tuple(map(tuple, recipe["lon_lat"]))
        holes = tuple(tuple(map(tuple, ring)) for ring in recipe.get("holes", ()))
        for stand in (recipe, *recipe.get("understory", ())):
            yield WaterlineStand(
                stand["form"], outline, tuple(stand["depth_m"]), stand["shoots_per_m2"],
                stand.get("depth_fade_m", 0.23),
                emergent_height_m=tuple(heights)
                if (heights := stand.get("emergent_height_m")) is not None
                else None,
                senescent_fraction=stand.get("senescent_fraction", 0.0),
                holes=holes,
            )


def bank_density(source, xy, patch, seed, growth):
    edge = shapely.distance(shapely.points(xy), patch.boundary)
    scale = growth.clump_scale or 0.48
    cluster = patch_density(source, xy, seed ^ 29881, scale=scale)
    occupancy = 0.34 + 0.61 * cluster
    if growth.clump_scale is not None:
        fine = patch_density(source, xy, seed ^ 0x5CF31, scale=scale * 0.44)
        cluster = 0.72 * cluster + 0.28 * fine
        occupancy = 0.09 + 0.91 * smoothstep(np.clip((cluster - 0.23) / 0.49, 0, 1))
    return occupancy * smoothstep(np.clip(edge / growth.edge_m, 0, 1))


def bank_mesh_share(xy, eye, growth):
    distance = np.linalg.norm(xy - eye, axis=1)
    fade = growth.reach_m - growth.fade_start_m
    return smoothstep(np.clip((growth.reach_m - distance) / fade, 0, 1))


def waterline_meshes(
    source, body, mesh, exclusion, eye, seed, stands, *, focal_px=np.inf, bank=None, instance_dry=False,
):
    above = EmergentMeshes() if instance_dry else MeshBuffers()
    below = MeshBuffers()
    if not stands or (mesh is None and bank is None):
        return above, below
    habitat = body.footprint.difference(exclusion)
    sample_bed = indexed_surface_elevations(mesh) if mesh is not None and len(mesh[1]) else None
    sample_bank = indexed_surface_elevations(bank) if bank is not None else None
    for stand in stands:
        patch = stand.local_polygon(source)
        growth = stand.banks
        reach = stand.reach_m
        if patch.distance(shapely.Point(eye)) >= reach:
            continue
        if growth and sample_bank is not None:
            planting = patch.difference(exclusion)
            if not growth.flooded:
                planting = planting.difference(body.footprint)
        else:
            if growth and not growth.flooded:
                continue
            planting = patch.intersection(habitat)
        sites = list(
            tile_sites(
                source,
                eye,
                reach,
                seed,
                density=stand.shoots_per_m2,
                cell_size=4,
                footprint=planting,
            )
        )
        if not sites:
            continue
        xy = np.concatenate([points for points, _ in sites])
        marks = np.concatenate([values for _, values in sites])
        wet = shapely.intersects_xy(body.footprint, *xy.T)
        bed = np.full(len(xy), np.nan) if sample_bed is None else sample_bed(xy)
        if growth and sample_bank is not None:
            bed[~wet] = sample_bank(xy[~wet])
        depth = np.where(wet, body.heights(source, xy) - bed, 0.0)
        low, high = stand.depth
        valid = (depth > low) & (depth < high)
        if growth:
            valid |= ~wet & np.isfinite(bed)
        xy, marks, bed, depth = xy[valid], marks[valid], bed[valid], depth[valid]
        if not len(xy):
            continue
        points = shapely.points(xy)
        clearance = shapely.distance(points, planting.boundary if growth else habitat.boundary)
        if growth:
            density = bank_density(source, xy, patch, seed, growth)
            if growth.clump_scale is not None:
                # Clump interiors carry taller shoots throughout the distance fade.
                marks[:, 1] = 0.53 * marks[:, 1] + 0.47 * density
            density *= bank_mesh_share(xy, eye, growth)
            depth_margin = high - depth
            if low:
                depth_margin = np.where(depth > 0, np.minimum(depth - low, depth_margin), depth_margin)
        else:
            edge = shapely.distance(points, patch.boundary)
            density = patch_density(source, xy, seed ^ 29881, scale=0.48)
            if stand.form == "water lily":
                density = smoothstep(np.clip((density - 0.24) / 0.60, 0, 1))
            density *= smoothstep(np.clip(edge / 1.6, 0, 1))
            depth_margin = np.minimum(depth - low, high - depth)
        density *= smoothstep(np.clip(depth_margin / stand.depth_fade_m, 0, 1))
        keep = marks[:, 2] < density
        shoot = WATERLINE_SHOOTS[stand.form]
        distance = np.linalg.norm(xy[keep] - eye, axis=1)
        for root, base, water_depth, mark, free, weight, metres in zip(
            xy[keep], bed[keep], depth[keep], marks[keep], clearance[keep],
            density[keep], distance, strict=True,
        ):
            yaw = 2 * np.pi * mark[0]
            direction = np.array([np.cos(yaw), np.sin(yaw)])
            args = (above, below, root, base, water_depth, mark[1], direction, free)
            if stand.form == californicus.TAXON_ID:
                # Stagger the projected threshold over the stems' size distribution.
                threshold = 0.9 + 0.5 * mark[1]
                resolved = metres * threshold < focal_px * californicus.SPIKELET_LENGTH_M
                shoot(
                    *args,
                    emergent_height_m=stand.emergent_height_m,
                    senescent=mark[2] < stand.senescent_fraction * weight,
                    detailed_panicle=resolved,
                )
            elif growth:
                shoot(*args, detailed=metres * (0.65 + 0.25 * mark[1]) < focal_px * growth.detail_m)
            else:
                shoot(*args)
    return above, below


@cache
def tube_cross_section(sides):
    angles = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    return np.column_stack((np.cos(angles), np.sin(angles), np.zeros(sides)))


@cache
def tube_link(sides):
    a = np.arange(sides, dtype=np.int32)
    b = (a + 1) % sides
    return np.stack((a, b, b + sides, a, b + sides, a + sides), axis=-1).reshape(-1, 3)


@lru_cache(maxsize=128)
def tube_indices(rings, sides):
    starts = np.arange(rings - 1, dtype=np.int32) * sides
    return (tube_link(sides)[None] + starts[:, None, None]).reshape(-1, 3)


def tube(meshes, material, centres, radii, sides=6, *, lateral=None, links=None):
    section = tube_cross_section(sides)
    if lateral is None:
        ring = section
    else:
        ring = lateral[:, None, :] * section[None, :, :1]
        ring[..., 2] += section[:, 1]
    vertices = centres[:, None, :] + radii[:, None, None] * ring
    if links is None:
        faces = tube_indices(len(centres), sides)
    else:
        starts = np.flatnonzero(links).astype(np.int32) * sides
        faces = (tube_link(sides)[None] + starts[:, None, None]).reshape(-1, 3)
    meshes.add(material, vertices.reshape(-1, 3), faces)


def lily(above, below, root, bed, depth, size, direction, clearance):
    radius = 0.068 + 0.115 * size
    offset = min(0.52, 0.34 * depth) * (0.48 + 0.52 * size)
    if clearance <= offset + 1.20 * radius:
        return
    material = "young water lily" if size < 0.34 else "water lily"
    tip = root + direction * offset
    level = bed + depth
    t = np.linspace(0.0, 1.0, 9)
    curve = t * (0.25 + 0.75 * t) * offset
    centres = np.column_stack((root + curve[:, None] * direction, bed + depth * t))
    thickness = (0.0015 + radius * 0.017) * (1 - 0.45 * t)
    tube(below, "lily petiole", centres, thickness)
    tube(
        above,
        "lily petiole",
        np.array([centres[-1], [*tip, level + LEAF_HEIGHT_M]]),
        np.repeat(thickness[-1], 2),
    )
    lily_leaf(above, below, tip, level, radius, size, direction, material)


def lily_leaf(above, below, anchor, level, radius, size, direction, material):
    # The two basal lobes come back toward the petiole, leaving a narrow open sinus.
    angle = np.linspace(-np.pi + 0.18, np.pi - 0.18, 29)
    wave = 1 + 0.035 * np.sin(7 * angle + size * 12) + 0.031 * np.sin(3 * angle)
    dist = radius * wave * (1 + 0.12 * np.cos(angle))
    dist[[0, -1]] *= 0.34
    dist[[1, -2]] *= 0.86
    perpendicular = np.array([-direction[1], direction[0]])
    xy = dist[:, None] * (
        np.cos(angle)[:, None] * direction
        + 0.91 * np.sin(angle)[:, None] * perpendicular
    )
    lift = radius * (0.045 + 0.036 * np.cos(2 * angle + size * 9))
    z = level + LEAF_HEIGHT_M
    inner = np.column_stack((anchor + 0.61 * xy, z + 0.35 * lift))
    edge = np.column_stack((anchor + xy, z + lift))
    top = np.vstack(([*anchor, z], inner, edge))
    i = np.arange(1, len(angle))
    j = i + len(angle)
    triangles = np.concatenate(
        (
            np.column_stack((np.zeros_like(i), i, i + 1)),
            np.column_stack((i, j, j + 1)),
            np.column_stack((i, j + 1, i + 1)),
        )
    )
    underside = top.copy()
    underside[:, 2] = level - LEAF_DRAFT_M + 0.18 * (top[:, 2] - z)
    rim = np.r_[0, 1, j, j[-1] + 1, i[-1] + 1]
    after = np.roll(rim, -1)
    n = len(top)
    sides = np.vstack(
        (
            np.column_stack((rim, n + rim, after)),
            np.column_stack((after, n + rim, n + after)),
        )
    )
    above.add(material, top, triangles)
    above.add(material, np.vstack((top, underside)), sides)
    below.add(LILY_UNDERSIDE, underside, triangles[:, ::-1])
    lily_veins(above, top[0], inner, edge, radius, size)


def lily_veins(meshes, attachment, inner, edge, radius, size):
    rays = np.arange(3 + int(3 * size), len(inner) - 3, 3)
    tips = 0.22 * inner[rays] + 0.78 * edge[rays]
    base = attachment + 0.09 * (inner[rays] - attachment)
    vein = np.stack((base, inner[rays], tips), axis=1) + [0, 0, 0.0007]
    xy = tips[:, :2] - attachment[:2]
    side = np.column_stack((-xy[:, 1], xy[:, 0], np.zeros(len(rays))))
    side /= np.linalg.norm(side, axis=1, keepdims=True)
    widths = radius * np.array([0.008, 0.004, 0.001])
    offsets = side[:, None, :] * widths[None, :, None]
    points = np.stack((vein - offsets, vein + offsets), axis=2)
    rows = 6 * np.arange(len(rays))[:, None, None]
    faces = rows + np.array(((0, 2, 3), (0, 3, 1), (2, 4, 5), (2, 5, 3)))
    meshes.add("water lily veins", points.reshape(-1, 3), faces.reshape(-1, 3))


def bulrush(above, below, root, bed, depth, size, direction, clearance):
    height = 0.72 + 0.90 * size
    lean = height * (0.065 + 0.11 * size)
    if clearance <= lean + 0.081:
        return
    split = min(1.0, depth / height)

    def culm(meshes, start, end, rings):
        t = np.linspace(start, end, rings)
        curve = lean * t**2
        centres = np.column_stack((root + curve[:, None] * direction, bed + height * t))
        radius = (0.0035 + 0.0030 * size) * (1 - 0.82 * t**1.8)
        tube(meshes, "bulrush culm", centres, radius)

    culm(below, 0, split, 7)
    if split < 1:
        culm(above, split, 1, 7)
    if depth + 0.12 < height and size > 0.48:
        centre = root + lean * 0.94**2 * direction
        spikelets(above, centre, bed + height * 0.94, direction, size)


def spikelets(meshes, centre, height, direction, size):
    across = np.array([-direction[1], direction[0]])
    for spread, rise in ((-0.55, 0.015), (0.08, 0.035), (0.72, 0.028), (0.37, 0.009)):
        offset = (0.019 * direction + spread * 0.028 * across) * size
        route = np.column_stack(
            (
                centre + np.arange(4)[:, None] * offset / 3,
                height + [0, rise, rise + 0.014, rise + 0.021],
            )
        )
        tube(
            meshes,
            "bulrush spikelets",
            route,
            np.array([0.0008, 0.0036, 0.0029, 0.0006]),
            sides=5,
        )


WATERLINE_SHOOTS = {
    "water lily": lily,
    "lake bulrush": bulrush,
    elegans.TAXON_ID: elegans.shoot,
    azurea.TAXON_ID: azurea.shoot,
    californicus.TAXON_ID: californicus.shoot,
    domingensis.TAXON_ID: domingensis.shoot,
    americanus.TAXON_ID: americanus.shoot,
    spicata.TAXON_ID: spicata.shoot,
    vaginatum.TAXON_ID: vaginatum.shoot,
}
