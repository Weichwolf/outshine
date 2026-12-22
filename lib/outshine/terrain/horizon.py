"""Terrain beyond the local square, sampled in WGS84 and placed in the eye's ENU frame."""

from concurrent.futures import ThreadPoolExecutor

import numpy as np
from shapely.geometry import Polygon

from outshine.geometry.geodesy import axes, ecef
from outshine.sources.elevation import Elevation
from outshine.sources.tiles import acquire, tile_source

HORIZON_RANGE_M = 100_000
HORIZON_STATIONS = 512


def view_sector(place, focal, reach):
    yaw = np.deg2rad(place["heading_deg"])
    half = np.arctan(640 / focal) + np.deg2rad(5)
    angles = np.linspace(yaw - half, yaw + half, 17)
    return Polygon(
        np.vstack(
            ([0, 0], np.column_stack((np.sin(angles), np.cos(angles))) * reach, [0, 0])
        )
    )


def _horizon_tiles(world, zoom):
    """Keep one key per run along each ring before merging revisited tiles."""
    x, y = np.floor(world.T * (2 ** zoom)).astype(int)
    zoom = np.broadcast_to(zoom, len(world))
    starts = np.ones(len(zoom), dtype=bool)
    starts[1:] = (zoom[1:] != zoom[:-1]) | (x[1:] != x[:-1]) | (y[1:] != y[:-1])
    return sorted(set(zip(zoom[starts].tolist(), x[starts].tolist(), y[starts].tolist(), strict=True)))


def horizon_heights(lat, lon, world, zoom, cache, pins, *, detail=None):
    tiles = _horizon_tiles(world, zoom)

    def load(tile):
        spec = tile_source("elevation", tile)
        if pins is not None and spec[2] not in pins:
            raise ValueError(f"Unpinned horizon elevation source: {spec[2]}")
        return acquire(spec, cache, fetch=True, pins=pins)

    with ThreadPoolExecutor(max_workers=6) as workers:
        receipts = list(workers.map(load, tiles))
        heights, used_zoom = Elevation(receipts).sample_with_zoom(
            lat, lon, allow_missing=True
        )
        requested = set(tiles)
        for level in range(int(zoom.max(initial=0)) - 1, -1, -1):
            gaps = ~np.isfinite(heights)
            if not gaps.any():
                break
            missing = world[gaps & (zoom > level)]
            parents = [tile for tile in _horizon_tiles(missing, level) if tile not in requested]
            requested.update(parents)
            fallback = list(workers.map(load, parents))
            receipts.extend(fallback)
            if any(not receipt.get("missing") for receipt in fallback):
                heights[gaps], used_zoom[gaps] = Elevation(receipts).sample_with_zoom(
                    lat[gaps], lon[gaps], allow_missing=True
                )
    if detail is not None:
        detail.blend(world, heights, used_zoom)
    if not np.isfinite(heights).all():
        raise ValueError("No pinned elevation coverage for the terrain horizon")
    return heights, receipts


def ring_faces(rings, stations):
    a = np.arange((rings - 1) * stations)
    b = a - a % stations + (a + 1) % stations
    return np.column_stack(
        (a, b + stations, b, a, a + stations, b + stations)
    ).reshape(-1, 3)


def terrain_horizon(source, cache, radius, *, pins=None):
    edge = np.linspace(-1, 1, HORIZON_STATIONS // 4 + 1)[:-1]
    side = np.ones_like(edge)
    perimeter = np.concatenate(
        [
            np.c_[edge, -side],
            np.c_[side, edge],
            np.c_[-edge, side],
            np.c_[-side, -edge],
        ]
    )
    radii = np.geomspace(radius, HORIZON_RANGE_M, 240)
    xy = radii[:, None, None] * perimeter
    lon, lat = (xy.reshape(-1, 2) / source.metres + [source.lon, source.lat]).T
    world = np.column_stack(
        ((lon + 180) / 360, (1 - np.arcsinh(np.tan(np.deg2rad(lat))) / np.pi) / 2)
    )
    zoom = np.repeat(
        np.clip(
            np.ceil(
                np.log2(
                    40075016.7
                    * np.cos(np.deg2rad(source.lat))
                    / (256 * np.maximum(1, radii / 96))
                )
            ),
            7,
            12,
        ).astype(int),
        len(perimeter),
    )
    heights, receipts = horizon_heights(
        lat, lon, world, zoom, cache, pins, detail=source.terrain_detail
    )
    anchor = ecef(source.lat, source.lon, source.datum)
    vertices = (ecef(lat, lon, heights) - anchor) @ axes(source.lat, source.lon).T
    count = len(perimeter)
    # Even vertices match the inner grid. Odd vertices subdivide its existing edges.
    anchor_z = source.height(xy[0, ::2])
    vertices[:count, :2] = xy[0]
    vertices[:count:2, 2] = anchor_z
    vertices[1:count:2, 2] = (anchor_z + np.roll(anchor_z, -1)) * 0.5
    return vertices, ring_faces(len(radii), count), heights, receipts
