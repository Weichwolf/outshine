"""Infer drainage incision in documented clay badlands on fitted terrain."""

from dataclasses import dataclass, replace
from heapq import heapify, heappop, heappush

import numpy as np
import shapely
from scipy.ndimage import distance_transform_edt, gaussian_filter

from outshine.geometry.mesh_buffers import index_triangles
from outshine.materials.detail_coordinates import METRES_PER_DEGREE, DetailFrame
from outshine.sources.tiles import decode_vector
from outshine.terrain.exposure import TerrainExposure
from outshine.terrain.land_cover import CLAY_FOOTPATH, WEATHERED_CLAY_ROCK
from outshine.terrain.natural_relief import TARGET_ERROR_PIXELS, relief_contacts
from outshine.terrain.open_trails import OPEN_SOIL_FOOTPATH
from outshine.terrain.stone_cover import CRUST_SURFACES, DAMP_STONE_SURFACES
from outshine.terrain.surface_relief import (
    indexed_boundary_distance,
    refine_surface_reliefs,
)
from outshine.vegetation.landscape_cover import LandscapeCover, smooth_ramp
from outshine.vegetation.plant_sites import patch_density
from outshine.vegetation.stand_habitat import polygon_components
from outshine.world.regional import tile_rect

CELLS_PER_DEGREE = 60_000
MAX_DEPTH_M = 7.5
CONTACT_FADE_M = 7.0
CONTACT_CLEARANCE_M = 0.30
MATERIALS = ("ground", "bare rock", "scrub", "sand", "scree", "grass", "meadow")
REGIONAL_CLAY_SURFACES = frozenset((
    "bare rock", CRUST_SURFACES["bare rock"], DAMP_STONE_SURFACES["bare rock"],
))
CLAY_COVER_OPACITY = 0.94
REGIONAL_EDGE_M = 30.0
NEIGHBOURS = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))


def drainage_guide(height):
    """Fill internal pits to the lowest open outlet before routing runoff."""
    height = np.asarray(height, dtype=float)
    north, east = height.shape
    filled = height.copy()
    interior = np.ones((north, east), dtype=bool)
    interior[[0, -1], :] = False
    interior[:, [0, -1]] = False
    pending = [(float(filled[row, col]), int(row), int(col)) for row, col in np.argwhere(~interior)]
    heapify(pending)
    while pending:
        z, row, col = heappop(pending)
        for dr, dc in NEIGHBOURS:
            y, x = row + dr, col + dc
            if 0 < y < north - 1 and 0 < x < east - 1 and interior[y, x]:
                interior[y, x] = False
                filled[y, x] = next_height = max(float(height[y, x]), z + 1e-5)
                heappush(pending, (next_height, y, x))
    return filled


def contributing_area(height, pitch):
    """Accumulate grid-cell area along the steepest downhill connection."""
    height = np.asarray(height, dtype=float)
    north, east = height.shape
    padded = np.pad(height, 1, constant_values=np.inf)
    receivers = np.full(height.shape, -1, dtype=np.int32)
    grade = np.zeros_like(height)
    cells = np.arange(height.size, dtype=np.int32).reshape(height.shape)
    for dr, dc in NEIGHBOURS:
        adjacent = padded[1 + dr:1 + dr + north, 1 + dc:1 + dc + east]
        slope = (height - adjacent) / np.hypot(dr * pitch[1], dc * pitch[0])
        steeper = slope > grade
        receivers[steeper] = cells[steeper] + dr * east + dc
        grade[steeper] = slope[steeper]
    receivers = receivers.ravel()
    area = np.full(height.size, np.prod(pitch))
    for cell in np.argsort(height.ravel())[::-1]:
        downstream = receivers[cell]
        if downstream >= 0:
            area[downstream] += area[cell]
    return area.reshape(height.shape)


def channel_incisions(height, pitch):
    area = contributing_area(drainage_guide(height), pitch)
    channel = area >= 68.0
    if not channel.any():
        return np.zeros_like(height)
    distance, index = distance_transform_edt(~channel, sampling=pitch[::-1], return_indices=True)
    nearest = area[tuple(index)]
    discharge = smooth_ramp(np.log(nearest), np.log(68.0), np.log(2700.0))
    depth = 0.75 + (MAX_DEPTH_M - 0.75) * discharge
    radius = 3.0 + 5.2 * discharge
    wall = (1 - smooth_ramp(distance / radius, 0.04, 1.0)) ** 0.76
    return -gaussian_filter(depth * wall, 0.47, mode="nearest")


def regional_bare_rock(source, transport, extent):
    parts = []
    for receipt in transport.receipts:
        if receipt["kind"] != "vector" or receipt.get("missing"):
            continue
        nw, se = tile_rect(source, receipt["tile"])
        tile = shapely.box(nw[0], se[1], se[0], nw[1])
        if not tile.intersects(extent):
            continue
        data = transport.nearby.get(receipt["url"])
        if data is None:
            data = decode_vector(receipt, layers=("landcover",))
        for _, geometry, tags in source.metric_features(receipt, ("landcover",), data):
            if tags.get("class") == "rock" and tags.get("subclass") == "bare_rock":
                parts.append(shapely.make_valid(geometry).intersection(tile))
    if not parts:
        return shapely.Polygon()
    footprint = shapely.union_all(parts, grid_size=1e-6).intersection(extent)
    if footprint.geom_type == "GeometryCollection":
        return shapely.union_all(polygon_components(footprint))
    return footprint


def regional_clay_reflectance(source, bounds, footprint, near, atlas, seed):
    """Fill the mapped exposures around detailed gullies on the same geographic grid."""
    pitch = source.metres / CELLS_PER_DEGREE
    local_corner = np.asarray(near.transform[:2])
    lo, hi = (np.asarray(bounds) - local_corner) / pitch
    near_size = np.array(near.pixels.shape[1::-1])
    first = np.minimum(0, np.floor(lo).astype(int)) - 2
    stop = np.maximum(near_size, np.ceil(hi).astype(int)) + 2
    size = stop - first
    centre = local_corner + (first + 0.5) * pitch
    xx, yy = (axis + np.arange(n) * step for axis, n, step in zip(centre, size, pitch, strict=True))
    points = np.stack(np.meshgrid(xx, yy), axis=-1)
    xy = points.reshape(-1, 2)

    inside = shapely.intersects_xy(footprint, *xy.T)
    edge = indexed_boundary_distance(footprint.boundary)(xy[inside], REGIONAL_EDGE_M)
    weight = np.zeros(len(xy))
    weight[inside] = CLAY_COVER_OPACITY * smooth_ramp(edge, 0, REGIONAL_EDGE_M)
    broad = patch_density(source, xy, seed ^ 0x69B4, scale=12.0)
    patch = patch_density(source, xy, seed ^ 0x12B6, scale=2.4)
    ochre = 0.46 * broad + 0.54 * patch
    red_bed = np.array((0.292, 0.100, 0.043))
    pale_bed = np.array((0.475, 0.245, 0.116))
    mineral = red_bed + ochre[:, None] * (pale_bed - red_bed)
    if atlas is None:
        cover = np.zeros(points.shape[:2], dtype="u1")
    else:
        cover, _ = atlas.land_cells(
            (source.lat + yy / source.metres[1])[:, None],
            source.lon + xx / source.metres[0],
        )
    # WorldCover classes constrain fractions below a 10 m cell. The fractions
    # remain inferred, and filter across adjacent cells in world coordinates.
    fraction = np.select(
        (cover == 10, cover == 20, cover == 30, cover == 60),
        (0.78, 0.56, 0.42, 0.05),
        default=0.08,
    )
    filtered = gaussian_filter(fraction, sigma=(4.5 / pitch)[::-1], mode="nearest").ravel()
    vegetation = filtered * (0.60 + 0.70 * patch)
    dry_cover = np.array((0.115, 0.135, 0.050))
    reflectance = mineral + vegetation[:, None] * (dry_cover - mineral)
    pixels = np.column_stack((reflectance * weight[:, None], weight)).reshape(*points.shape[:2], 4)

    # Keep the detailed colour and its original metres-per-texel. The regional
    # mixture fills the opacity lost at the boundary of the local relief field.
    x, y = -first
    width, height = near_size
    local = near.pixels.astype(float) / 255
    remainder = 1 - np.clip(local[..., 3:4] / CLAY_COVER_OPACITY, 0, 1)
    window = pixels[y:y + height, x:x + width]
    window *= remainder
    window += local
    packed = np.rint(np.clip(pixels, 0, 1) * 255).astype("u1")
    return LandscapeCover(
        packed, (*(centre - pitch / 2), *(1 / (size * pitch))),
        near.materials | REGIONAL_CLAY_SURFACES,
    )


@dataclass(frozen=True, slots=True)
class ClayBadland:
    habitat: object
    incision: TerrainExposure
    reflectance: LandscapeCover
    regional_surface: shapely.Geometry | None = None

    @classmethod
    def from_scene(cls, source, regions, seed, reach, *, transport=None, atlas=None):
        if not regions:
            return None
        origin = np.array((source.lon, source.lat))
        visible = shapely.box(-reach, -reach, reach, reach)
        mapped = [
            geometry for layer, geometry, tags in source.features
            if layer == "landcover" and tags.get("class") == "rock"
            and tags.get("subclass") == "bare_rock" and geometry.intersects(visible)
        ]
        if not mapped:
            return None
        for record in regions:
            coordinates = np.asarray(record["bounds_wgs84"], dtype=float).reshape(2, 2)
            bounds = (coordinates - origin) * source.metres
            extent = shapely.box(*bounds.ravel())
            if not extent.intersects(visible):
                continue
            found = extent.intersection(shapely.union_all(mapped))
            if not found.is_empty and found.area > 0:
                plan = cls.build(source, coordinates, found, seed)
                if transport is not None and (area := record.get("regional_surface_bounds_wgs84")):
                    regional = (np.asarray(area).reshape(2, 2) - origin) * source.metres
                    footprint = regional_bare_rock(source, transport, shapely.box(*regional.ravel()))
                    if footprint.area > 0:
                        reflectance = regional_clay_reflectance(
                            source, regional, footprint, plan.reflectance, atlas, seed,
                        )
                        plan = replace(plan, reflectance=reflectance, regional_surface=footprint.union(found))
                return plan
        return None

    @classmethod
    def build(cls, source, coordinates, habitat, seed):
        origin = np.array((source.lon, source.lat))
        low, high = np.floor(np.asarray(coordinates) * CELLS_PER_DEGREE).astype(int) + [[-5], [6]]
        longitude, latitude = (np.arange(a, b) / CELLS_PER_DEGREE for a, b in zip(low, high, strict=True))
        points = (np.stack(np.meshgrid(longitude, latitude), axis=-1) - origin) * source.metres
        xy = points.reshape(-1, 2)
        pitch = source.metres / CELLS_PER_DEGREE
        height = source.height(xy)
        broad = patch_density(source, xy, seed ^ 0x57C1, scale=1.64)
        fine = patch_density(source, xy, seed ^ 0x490E, scale=0.47)
        guide = height + 2.9 * (broad - 0.5) + 0.66 * (fine - 0.5)
        depth = channel_incisions(guide.reshape(points.shape[:2]), pitch)
        margin = shapely.distance(habitat.boundary, shapely.points(xy))
        strength = smooth_ramp(margin, 0, 13) * shapely.intersects_xy(habitat, *xy.T)
        incision = TerrainExposure((depth.ravel() * strength).reshape(points.shape[:2]), points[0, 0], pitch)
        # Infer alternating iron-rich clay and paler sediment from the relief.
        z = height + depth.ravel() + source.datum
        seam = 0.5 + 0.5 * np.sin(z * 4.6 + broad * 2.6)
        fraction = np.clip(0.26 * fine + 0.38 * seam + 0.19 * (-depth.ravel() / MAX_DEPTH_M), 0, 1)
        red = np.array((0.285, 0.079, 0.029))
        ochre = np.array((0.48, 0.233, 0.086))
        colour = red + fraction[:, None] * (ochre - red)
        alpha = CLAY_COVER_OPACITY * strength
        pixels = np.rint(255 * np.column_stack((colour * alpha[:, None], alpha))).astype(np.uint8)
        corners = points[0, 0] - pitch / 2
        span = pitch * np.array(points.shape[1::-1])
        appearance = LandscapeCover(
            pixels.reshape(*points.shape[:2], 4), (*corners, *(1 / span)),
            frozenset((*MATERIALS, "regional soil", WEATHERED_CLAY_ROCK, CLAY_FOOTPATH)),
        )
        return cls(habitat, incision, appearance)

    def trail_draws(self, draws, path_vertices, native):
        """Give fitted native treads the surrounding clay's reflectance."""
        # Include the outer row that can pick up the field during texture filtering.
        habitat = self.habitat if self.regional_surface is None else self.regional_surface
        domain = native.intersection(habitat.buffer(self.incision.pitch.max()))
        for name, vertices, faces in draws:
            if not len(faces):
                continue
            if vertices is path_vertices and name in ("unpaved path", OPEN_SOIL_FOOTPATH):
                faces = np.asarray(faces, dtype=int)
                centres = np.asarray(vertices)[faces, :2].mean(axis=1)
                clay = shapely.intersects_xy(domain, *centres.T)
                if clay.any():
                    yield CLAY_FOOTPATH, vertices, faces[clay]
                    faces = faces[~clay]
            if len(faces):
                yield name, vertices, faces

    def refine(self, source, local, reach, *, projection_origin, focal, altitude_m):
        centre = np.zeros(2)
        shore = local.support.shore
        reserve, exclusion = relief_contacts(
            local, centre, reach, MATERIALS, 0.0,
            exclusion=shore.protection.footprint if shore is not None else None,
        )
        meshes = {name: local[name] for name in MATERIALS if name in local}

        def displacement(points, distance_to_boundary, _sample):
            xy = points[:, :2]
            distance = distance_to_boundary(xy, CONTACT_CLEARANCE_M + CONTACT_FADE_M)
            return self.incision.sample(xy) * smooth_ramp(
                distance, CONTACT_CLEARANCE_M, CONTACT_CLEARANCE_M + CONTACT_FADE_M,
            )

        # Start with two raster intervals per cell so refinement samples the
        # breaks in slope of the geographic height field at its own grid lines.
        refined = refine_surface_reliefs(
            meshes, centre, displacement, reach_m=reach - 4,
            step_m=2 * METRES_PER_DEGREE / CELLS_PER_DEGREE,
            clearance_m=CONTACT_CLEARANCE_M, reserve=reserve, exclusion=exclusion,
            habitat=self.habitat, frame=DetailFrame.from_source(source),
            adaptive_projection=(focal, altitude_m, TARGET_ERROR_PIXELS, 4),
            projection_origin=projection_origin,
        )
        return {
            name: mesh if mesh is meshes[name] else index_triangles(*mesh)
            for name, mesh in refined.items()
        }
