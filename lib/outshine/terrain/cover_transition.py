"""Blend the reflectance of adjoining natural land cover on a geographic grid."""

import numpy as np
import shapely
from scipy.ndimage import gaussian_filter, map_coordinates

from outshine.materials.detail_coordinates import DetailFrame
from outshine.materials.palette import SURFACES
from outshine.sources.tiles import decode_vector
from outshine.sources.vector_geometry import tile_rect
from outshine.terrain.land_cover import COVER_LAYERS
from outshine.terrain.regional_cover import (
    REGIONAL_CODES,
    REGIONAL_LAND,
    regional_cover_footprints,
)
from outshine.vegetation.landscape_cover import CoverDetail, LandscapeCover, smooth_ramp
from outshine.vegetation.plant_sites import patch_density

TRANSITION_REACH_M = 6200.0
TRANSITION_GRID_M = 7.5
TRANSITION_SIGMA_M = 13.0
TRANSITION_WARP_M = 7.0
DETAIL_GRID_M = 0.75
DETAIL_SIGMA_M = 1.5
DETAIL_WARP_M = 0.7
TRANSITION_SURFACES = frozenset((
    "regional soil", "grass", "meadow", "scrub", "regional wood", "scree", "bare rock",
    "wetland", "sand",
))
UNMAPPED = 255


def _scan_cells(geometry, x, y):
    """Fill runs between boundary crossings on a sorted sample grid."""
    rings = shapely.get_rings(shapely.get_parts(geometry))
    xy, owner = shapely.get_coordinates(rings, return_index=True)
    edges = np.flatnonzero(owner[1:] == owner[:-1])
    a, b = xy[edges], xy[edges + 1]
    start, stop = y.searchsorted(np.sort([a[:, 1], b[:, 1]], axis=0))
    counts = stop - start
    total = counts.sum()
    if total > min(1 << 20, len(x) * len(y) // 4):
        return None
    # Half-open row intervals exclude horizontal edges.
    edge = np.repeat(np.arange(len(edges)), counts)
    row = np.arange(total) + (stop - counts.cumsum())[edge]
    u, v = a[edge], b[edge]
    cross = u[:, 0] + (y[row] - u[:, 1]) / (v[:, 1] - u[:, 1]) * (v[:, 0] - u[:, 0])
    col = x.searchsorted(cross)
    flags = np.zeros((len(y), len(x) + 1), dtype=np.uint8)
    np.bitwise_xor.at(flags, (row, col), 1)
    np.bitwise_xor.accumulate(flags, axis=1, out=flags)
    selected = flags[:, :-1].view(bool)

    # GEOS decides inclusive boundaries and numerically ambiguous crossings.
    check = np.isin(y, xy[:, 1])
    tolerance = 32 * np.finfo(float).eps * max(1, np.abs(xy).max())
    for near in (col - 1, col):
        error = abs(x[near.clip(0, len(x) - 1)] - cross)
        check[row[error <= tolerance]] = True
    if check.any():
        selected[check] = shapely.intersects_xy(geometry, x[None], y[check, None])
    return selected


def paint_cells(labels, x, y, geometry, code):
    if geometry.is_empty:
        return
    west, south, east, north = geometry.bounds
    left, right = x.searchsorted(west), x.searchsorted(east, side="right")
    bottom, top = y.searchsorted(south), y.searchsorted(north, side="right")
    if right <= left or top <= bottom:
        return
    target = labels[bottom:top, left:right]
    if (
        isinstance(geometry, shapely.Polygon) and shapely.get_num_coordinates(geometry) == 5
        and geometry.equals(geometry.envelope)
    ):
        target[:] = code
        return
    shapely.prepare(geometry)
    xs, ys = x[left:right], y[bottom:top]
    selected = None
    if (
        target.size >= 32768 and isinstance(geometry, (shapely.Polygon, shapely.MultiPolygon))
        and shapely.get_num_coordinates(geometry) < target.size // 4 and geometry.is_valid
    ):
        selected = _scan_cells(geometry, xs, ys)
    if selected is None:
        selected = shapely.intersects_xy(geometry, xs[None], ys[:, None])
    target[selected] = code


def cover_cells(
    source, transport, water_plan, x, y, *,
    woodland_prior, woodland_openings, floodplain, procedural_open=False,
):
    labels = np.full((len(y), len(x)), UNMAPPED, dtype=np.uint8)
    area = shapely.box(x[0], y[0], x[-1], y[-1])
    receipts = {
        row["url"]: row
        for row in (*source.receipts, *transport.receipts)
        if row["kind"] == "vector" and not row.get("missing")
    }
    for row in receipts.values():
        nw, se = tile_rect(source, row["tile"])
        bounds = area.intersection(shapely.box(nw[0], se[1], se[0], nw[1]))
        if not bounds.area:
            continue
        data = transport.nearby.get(row["url"])
        if data is None:
            data = decode_vector(row, layers=COVER_LAYERS) if getattr(source, "development_land_cover", True) else {}
        paint_cells(labels, x, y, bounds, REGIONAL_CODES["regional soil"])
        cover = regional_cover_footprints(
            data, nw, se, bounds, woodland_prior, woodland_openings,
            infer_floodplain_wood=floodplain,
            procedural_open=procedural_open,
        )
        for code, footprint in cover.items():
            label = code if REGIONAL_LAND[code] in TRANSITION_SURFACES else UNMAPPED
            paint_cells(labels, x, y, footprint, label)
    for body in water_plan:
        if body.footprint.intersects(area):
            paint_cells(labels, x, y, body.footprint, UNMAPPED)
    return labels


def transition_pixels(
    source, labels, classes, x, y, pitch, seed, *, sigma_m, warp_m, edge_fade,
):
    """Mix natural neighbours in linear light and use no weight in class interiors."""
    valid = np.isin(labels, tuple(classes))
    codes = np.unique(labels[valid])
    if len(codes) < 2:
        return None
    sigma = sigma_m / pitch[::-1]
    total = np.zeros(labels.shape, dtype="f4")
    own = np.zeros_like(total)
    rgb = np.zeros((*labels.shape, 3), dtype="f4")
    for code in codes:
        cell = labels == code
        weight = gaussian_filter(cell.astype("f4"), sigma, mode="constant")
        own[cell] = weight[cell]
        total += weight
        rgb += weight[..., None] * classes[code]
    own = np.divide(own, total, out=own, where=total > 0)
    alpha = smooth_ramp(1 - own, 0.018, 0.19)
    distance = np.maximum(abs(x)[None, :], abs(y)[:, None])
    alpha *= 1 - smooth_ramp(distance, *edge_fade)
    selected = np.argwhere(valid & (alpha >= 0.5 / 255))
    if not len(selected):
        return None

    # Sample a bounded, world-anchored offset in the mixture to break a uniform band.
    rows, cols = selected.T
    xy = np.column_stack((x[cols], y[rows]))
    delta = warp_m * np.column_stack([
        2 * patch_density(source, xy, seed ^ salt, scale=5.0 * warp_m / TRANSITION_WARP_M) - 1
        for salt in (0xF403, 0xA561)
    ])
    sample = selected.T + (delta / pitch)[:, ::-1].T
    normalizer = map_coordinates(total, sample, order=1, mode="nearest")
    sampled = np.column_stack([
        map_coordinates(channel, sample, order=1, mode="nearest")
        for channel in np.moveaxis(rgb, -1, 0)
    ])
    colour = sampled / np.maximum(normalizer[:, None], 1e-6)
    strength = alpha[rows, cols]
    pixels = np.zeros((*labels.shape, 4), dtype=np.uint8)
    pixels[rows, cols] = np.rint(255 * np.column_stack((colour * strength[:, None], strength)))
    return pixels


def transition_grid(frame, spacing, reach):
    # Choose a power-of-two longitude stride as projected longitude cells contract.
    step = spacing * np.array((2 ** np.floor(np.log2(max(1, frame.scale[0]))), 1))
    pitch = step / frame.scale[:2]
    phase = np.remainder(frame.origin[:2], step) / frame.scale[:2]
    start = np.floor((-reach + phase) / pitch)
    end = np.ceil((reach + phase) / pitch)
    corner = start * pitch - phase
    sizes = (end - start).astype(int)
    x, y = (lower + (np.arange(count) + 0.5) * width
            for lower, count, width in zip(corner, sizes, pitch, strict=True))
    return x, y, pitch, (*corner, *(1 / (sizes * pitch)))


def ground_cover_transition(
    source, transport, water_plan, radius, seed, soil_surfaces,
    *, woodland_prior, woodland_openings, floodplain, procedural_open=False,
):
    frame = DetailFrame.from_source(source)
    fade = (radius - 35, radius + 45)
    materials = TRANSITION_SURFACES | {"ground", "forest floor"}

    def field(spacing, sigma, warp, edge_fade, aliases):
        x, y, pitch, transform = transition_grid(frame, spacing, edge_fade[1] + 4 * sigma)
        resolved = {}
        for code, mapped in enumerate(REGIONAL_LAND):
            if mapped in TRANSITION_SURFACES:
                name = aliases.get(mapped, mapped)
                resolved[code] = soil_surfaces.get(name, name)
        colours = {code: np.asarray(SURFACES[name][0], dtype="f4") for code, name in resolved.items()}
        labels = cover_cells(
            source, transport, water_plan, x, y, woodland_prior=woodland_prior,
            woodland_openings=woodland_openings, floodplain=floodplain,
            procedural_open=procedural_open,
        )
        pixels = transition_pixels(
            source, labels, colours, x, y, pitch, seed,
            sigma_m=sigma, warp_m=warp, edge_fade=edge_fade,
        )
        return pixels, transform, set(resolved.values())

    pixels, transform, regional = field(
        TRANSITION_GRID_M, TRANSITION_SIGMA_M, TRANSITION_WARP_M,
        (TRANSITION_REACH_M - 250, TRANSITION_REACH_M), {"regional soil": "ground"},
    )
    detail, detail_transform, local = field(
        DETAIL_GRID_M, DETAIL_SIGMA_M, DETAIL_WARP_M,
        (fade[1] + 3, fade[1] + 15), {"regional soil": "ground", "regional wood": "forest floor"},
    )
    if pixels is None and detail is None:
        return None
    transparent = np.zeros((1, 1, 4), dtype=np.uint8)
    return LandscapeCover(
        transparent if pixels is None else pixels,
        transform,
        materials | regional | local,
        CoverDetail(transparent if detail is None else detail, detail_transform, fade),
    )
