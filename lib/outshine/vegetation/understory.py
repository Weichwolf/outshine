"""Generate fern and tall-grass patches on exposed woodland ground."""

from functools import cache

import numpy as np
import shapely
from scipy.spatial.transform import Rotation

from outshine.terrain.ground_surface import surface_elevations
from outshine.vegetation import Blade, FrondGuide, PinnatePattern
from outshine.vegetation.axis_surface import axis_mesh
from outshine.vegetation.graminoid import graminoid_tuft_mesh
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.shoot_proxy import SmallShoot

UNDERSTORY_REACH_M = 35.0
LOW_COVER_REACH_M = 20.0
LOW_COVER_MAX_SCALE = 1.16


def _leaflet_strips(frond):
    """Keep both ends and two width samples of each five-segment leaflet."""
    blades = frond["vertices"].reshape(-1, 16, 3)
    points = np.ascontiguousarray(blades[:, (1, 3, 5, 9, 11, 15)])
    faces = np.array(((0, 2, 1), (1, 2, 4), (1, 4, 3), (3, 4, 5)), dtype=np.int32)

    def area(triangles):
        a, b, c = np.moveaxis(triangles, 2, 0)
        return np.linalg.norm(np.cross(b - a, c - a), axis=2).sum(axis=1)

    # Compensate for lost area at the curved margins without moving the midrib.
    original = frond["vertices"][frond["faces"]].reshape(len(blades), -1, 3, 3)
    gain = area(original) / area(points[:, faces])
    margins = points[:, 1:5].reshape(-1, 2, 2, 3)
    margins += (margins - margins.mean(axis=2, keepdims=True)) * (gain - 1.)[:, None, None, None]
    width = np.linalg.norm(margins[:, :, 1] - margins[:, :, 0], axis=2).max()
    indices = faces + 6 * np.arange(len(points), dtype=np.int32)[:, None, None]
    return {"vertices": points.reshape(-1, 3), "faces": indices.reshape(-1, 3)}, width


def _fern(reduced):
    vertices, faces = [], []
    start = 0
    width = 0.
    for i in range(7):
        length = 0.64 + 0.11 * np.sin(3 * i + 0.7)
        bend = -1.13
        pattern = PinnatePattern(
            seed=31 + i,
            length=length,
            pairs=11,
            leaflet_length=0.24,
            aspect=0.29,
        )
        frond = FrondGuide(length=length, bend=bend, fold_per_m=1.2).deform(
            pattern.mesh(5, 1)
        )
        if reduced:
            frond, leaf_width = _leaflet_strips(frond)
            width = max(width, leaf_width)
        segments, sides = (4, 3) if reduced else (7, 5)
        rachis = axis_mesh(length, bend, 0.0033, 0.0007, segments, sides)
        heading, lean = i * 2.4, 0.95 + 0.23 * np.sin(i * 4.1)
        rotation = Rotation.from_euler("ZX", (heading, lean))
        for part in (frond, rachis):
            vertices.append(rotation.apply(part["vertices"]))
            faces.append(part["faces"] + start)
            start += len(part["vertices"])
    return np.concatenate(vertices), np.concatenate(faces), width


@cache
def fern():
    return _fern(False)[:2]


@cache
def small_fern():
    vertices, faces, width = _fern(True)
    # The folded margins become visible above eight pixels across a leaflet.
    return SmallShoot(np.ascontiguousarray(vertices, "f4"), np.ascontiguousarray(faces, "i4"), float(width) / 4.)


@cache
def tall_grass():
    mesh = graminoid_tuft_mesh(55, blades=19, segments=4)
    return mesh["vertices"], mesh["faces"]


@cache
def low_cover_tuft():
    stem = axis_mesh(0.062, 0, 0.0036, 0.0014, 3, 4)
    vertices = [stem["vertices"][:, [0, 2, 1]] * [1, -1, 1]]
    faces = [stem["faces"]]
    for i, (length, height, tilt) in enumerate(
        (
            (0.18, 0.04, 0.29),
            (0.14, 0.03, 0.21),
            (0.17, 0.03, 0.39),
            (0.12, 0.05, 0.28),
            (0.14, 0.06, 0.48),
        )
    ):
        leaf = Blade(
            length=length,
            width=length * 0.64,
            widest=0.37,
            lobes=5,
            lobe_depth=0.15,
            base_fill=0.42,
            bend=0.18,
            fold=0.11,
            petiole=0.014,
        ).mesh(3)
        rotation = Rotation.from_euler("ZX", (i * 2.4, tilt))
        faces.append(leaf["faces"] + sum(map(len, vertices)))
        vertices.append(rotation.apply(leaf["vertices"]) + [0, 0, height])
    return np.concatenate(vertices), np.concatenate(faces)


def woodland_low_cover(mesh, source, domain, eye, seed, *, exclude=None, scatter=scatter_mesh):
    centre = eye[:2]
    template = low_cover_tuft()
    reach = np.linalg.norm(template[0][:, :2], axis=1).max() * LOW_COVER_MAX_SCALE
    # Reserve the template's whole footprint along paths and around water.
    area = domain.intersection(
        shapely.Point(centre).buffer(LOW_COVER_REACH_M + reach)
    ).buffer(-reach)
    if area.is_empty:
        return
    sites = list(
        tile_sites(
            source, centre, LOW_COVER_REACH_M, seed ^ 0x42CF, density=12, cell_size=4
        )
    )
    if not sites:
        return
    xy, marks = (np.concatenate(col) for col in zip(*sites, strict=True))
    nearby = shapely.contains_xy(area, *xy.T)
    if exclude is not None:
        nearby &= ~exclude(xy)
    xy, marks = xy[nearby], marks[nearby]
    patches = patch_density(source, xy, seed ^ 0x7D71, scale=0.55)
    fade = np.clip((LOW_COVER_REACH_M - np.linalg.norm(xy - centre, axis=1)) / 7, 0, 1)
    planted = marks[:, 2] < fade * np.clip((patches - 0.32) * 1.55, 0, 0.86)
    if not planted.any():
        return
    xy, marks = xy[planted], marks[planted]
    heights = surface_elevations(mesh, xy)
    grounded = np.isfinite(heights)
    if grounded.any():
        anchors = np.column_stack((xy[grounded], heights[grounded] - 0.009))
        marks = marks[grounded]
        sizes = 0.64 + (LOW_COVER_MAX_SCALE - 0.64) * marks[:, 1]
        yield (
            "woodland low leaves",
            *scatter(template, anchors, marks[:, 0] * (2 * np.pi), sizes),
        )


def woodland_cover(
    mesh, source, domain, eye, seed, *, exclude=None, fern_exclude=None, grasses=True, low_cover=True, scatter=None,
):
    if domain is None:
        return
    scatter = scatter or scatter_mesh
    if low_cover:
        yield from woodland_low_cover(mesh, source, domain, eye, seed, exclude=exclude, scatter=scatter)
    centre = eye[:2]
    window = shapely.Point(centre).buffer(UNDERSTORY_REACH_M)
    planting = domain.intersection(window.buffer(1))
    if planting.is_empty:
        return
    sites = list(
        tile_sites(
            source, centre, UNDERSTORY_REACH_M, seed ^ 763981, density=1.35, cell_size=4
        )
    )
    if not sites:
        return
    xy = np.concatenate([b[0] for b in sites])
    marks = np.concatenate([b[1] for b in sites])
    inside = shapely.contains_xy(planting, *xy.T)
    if exclude is not None:
        inside &= ~exclude(xy)
    xy, marks = xy[inside], marks[inside]
    heights = surface_elevations(mesh, xy)
    grounded = np.isfinite(heights)
    xy, marks = xy[grounded], marks[grounded]
    anchors = np.column_stack((xy, heights[grounded] - 0.018))

    lon, lat = (np.array([source.lon, source.lat]) + xy / source.metres).T
    patches = np.sin(28200 * lon + 23300 * lat) * np.sin(12600 * lon - 52200 * lat)
    fern_cover = np.maximum(patches, 0)
    reach = np.linalg.norm(anchors - eye, axis=1)
    coverage = np.clip((UNDERSTORY_REACH_M - reach) / 12, 0, 1)
    scales = 0.62 + 0.56 * marks[:, 1]
    angles = 2 * np.pi * marks[:, 0]
    ferns = marks[:, 2] < coverage * (0.07 + 0.57 * fern_cover)
    if fern_exclude is not None:
        ferns[ferns] = ~fern_exclude(xy[ferns])
    for name, group, plant in (
        ("woodland ferns", ferns, fern),
        (
            "woodland grasses",
            grasses & (1 - marks[:, 2] < coverage * (0.55 - 0.32 * fern_cover)),
            tall_grass,
        ),
    ):
        if not group.any():
            continue
        template = plant()
        radius = np.linalg.norm(template[0][:, :2], axis=1).max()
        selected = np.flatnonzero(group)
        clearance = shapely.distance(planting.boundary, shapely.points(xy[selected]))
        keep = selected[clearance > radius * scales[selected]]
        if len(keep):
            yield (
                name,
                *scatter(template, anchors[keep], angles[keep], scales[keep]),
            )
