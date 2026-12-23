"""Patch-weighted stand sites with locally inhibited stems."""

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass

import numpy as np
import shapely
from scipy.spatial import cKDTree

from outshine.geometry.geodesy import ecef
from outshine.geometry.point_grid import PolygonGrid
from outshine.geometry.polygons import polygonal_area
from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.terrain.surface_relief import indexed_boundary_distance
from outshine.vegetation.plant_sites import patch_density, tile_sites

RECRUIT_CANDIDATES_PER_M2 = 0.08
CANOPY_CANDIDATES_PER_M2 = 0.012
MIN_STEM_SPACING_M = 2.9
stem_spacing_kernel = ContextVar("stem_spacing_kernel", default=None)
EDGE_REGENERATION_M = 8.0
CANOPY_SCALE = (0.95, 1.90)
WOODLAND_SCALE_SAMPLES = np.linspace(*CANOPY_SCALE, 11)[1::2]
POLYLEPIS_EDGE_SPACING_M = 2.24
POLYLEPIS_INTERIOR_SPACING_M = (1.28, 1.62)
POLYLEPIS_INTERIOR_DEPTH_M = 4.8
POLYLEPIS_CANOPY_DENSITY_M2 = 0.22
ROOT_SECTOR_RADIUS_M = 1.75
ROOT_SECTOR_GRADE_RANGE = (0.82, 1.28)
ROOT_SECTOR_ANGLES = np.arange(8) * np.pi / 4
ROOT_SECTOR_OFFSETS = ROOT_SECTOR_RADIUS_M * np.column_stack(
    (np.cos(ROOT_SECTOR_ANGLES), np.sin(ROOT_SECTOR_ANGLES))
)


@dataclass(frozen=True)
class DenseCanopy:
    footprint: shapely.Geometry
    additional_candidates_m2: float
    spacing_m: float
    recruitment_fraction: Callable[[np.ndarray], np.ndarray] | None = None


def woodland_footholds(source, xy, seed):
    """Thin inferred stems where a native survey resolves a face without a bench."""
    keep = np.ones(len(xy), dtype=bool)
    detail = getattr(source, "terrain_detail", None)
    spacing = getattr(detail, "spacing", None)
    if spacing is None or max(spacing) > 1.5 or not len(xy):
        return keep
    nearby = np.flatnonzero(source.raster_coverage(xy) > 0)
    if not len(nearby):
        return keep
    centres = xy[nearby]
    ring = centres[:, None] + ROOT_SECTOR_OFFSETS
    probes = np.concatenate((centres[:, None], ring), axis=1).reshape(-1, 2)
    confidence = source.raster_coverage(probes).reshape(-1, 9).min(axis=1)
    heights = source.covered_height(probes).reshape(-1, 9)
    valid = np.isfinite(heights).all(axis=1)
    # A stem on a rim can root into a bench on one side. Compare each
    # 90-degree sector and use the one with the smallest height variation.
    relief = np.abs(heights[valid, 1:] - heights[valid, :1])
    sectors = np.maximum.reduce((np.roll(relief, 1, axis=1), relief, np.roll(relief, -1, axis=1)))
    grade = sectors.min(axis=1) / ROOT_SECTOR_RADIUS_M
    low, high = ROOT_SECTOR_GRADE_RANGE
    t = np.clip((grade - low) / (high - low), 0, 1)
    face = confidence[valid] * t**2 * (3 - 2 * t)
    mark = patch_density(source, centres[valid], seed ^ 0xC219, scale=0.6)
    keep[nearby[valid]] = mark >= face
    return keep


def stem_reservations(features, bounds, *, margin):
    footprints = []
    for layer, geometry, tags in features:
        if not bounds.intersects(geometry):
            continue
        if layer in ("building", "water"):
            footprints.append(shapely.make_valid(geometry))
        elif layer == "transportation" and (width := at_grade_width(tags)) is not None:
            footprints.append(route_area(geometry, width))
    return shapely.union_all(footprints).buffer(margin)


def spaced_sites(xy, rank, spacing):
    """Thin candidates using the larger clearance when two stems differ."""
    points = shapely.points(xy)
    owner, neighbour = shapely.STRtree(points).query(
        points, predicate="dwithin", distance=spacing
    )
    left = xy[neighbour, 0] < xy[owner, 0]
    below = (xy[neighbour, 0] == xy[owner, 0]) & (xy[neighbour, 1] < xy[owner, 1])
    duplicate = np.all(xy[neighbour] == xy[owner], axis=1) & (neighbour < owner)
    better = (rank[neighbour] < rank[owner]) | (
        (rank[neighbour] == rank[owner]) & (left | below | duplicate)
    )
    keep = np.ones(len(xy), dtype=bool)
    keep[owner[better]] = False
    if np.ndim(spacing) > 0:
        keep[neighbour[(owner != neighbour) & ~better]] = False
    return keep


def geographically_spaced_sites(source, xy, rank, spacing):
    """Compare root clearances in one metric frame across camera origins."""
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    lon = (lon + 180) % 360 - 180
    earth = ecef(lat, lon, 0)
    kernel = stem_spacing_kernel.get()
    if kernel is not None:
        keep = kernel(earth, lon, lat, rank, spacing)
        if keep is not None:
            return keep
    # Midpoint splits avoid sorting the entire stand for a single pair query.
    tree = cKDTree(earth, balanced_tree=False, compact_nodes=False)
    first, second = tree.query_pairs(spacing, output_type="ndarray").T
    ordered = (lon[first] < lon[second]) | (
        (lon[first] == lon[second]) & (lat[first] <= lat[second])
    )
    first_wins = (rank[first] < rank[second]) | ((rank[first] == rank[second]) & ordered)
    keep = np.ones(len(xy), dtype=bool)
    keep[np.where(first_wins, second, first)] = False
    return keep


def _select_sites(xy, marks, keep):
    """Scan the mask once for both arrays and reuse unthinned cohorts."""
    keep = np.asarray(keep)
    if keep.dtype != bool or keep.shape != (len(xy),):
        return xy[keep], marks[keep]
    if keep.all():
        return xy, marks
    rows = np.flatnonzero(keep)
    return xy.take(rows, axis=0), marks.take(rows, axis=0)


def cohort_sites(
    source, domain, centre, half_extent, seed, *, canopy, receipts=None, density=None,
    stem_filter=None,
):
    default_density = CANOPY_CANDIDATES_PER_M2 if canopy else RECRUIT_CANDIDATES_PER_M2
    candidates = list(
        tile_sites(
            source,
            centre,
            np.sqrt(2) * half_extent + MIN_STEM_SPACING_M,
            seed if canopy else seed ^ 0x54A7,
            density=default_density if density is None else density,
            cell_size=16,
            half_extent=half_extent + MIN_STEM_SPACING_M,
            receipts=receipts,
            footprint=domain if density is not None else None,
            cache=getattr(source, "canopy_site_cache", None) if canopy else None,
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    del candidates
    if density is None:
        habitat = PolygonGrid(domain).test(xy, strict=True)
        xy, marks = _select_sites(xy, marks, habitat)
        if stem_filter is not None:
            xy, marks = _select_sites(xy, marks, stem_filter(xy))
        xy, marks = _select_sites(xy, marks, woodland_footholds(source, xy, seed))
    if canopy:
        low, high = CANOPY_SCALE
        marks[:, 2] = low + marks[:, 2] * (high - low)
        return xy, marks
    patch = patch_density(source, xy, seed ^ 0x69DF, scale=9.0)
    selection = patch_density(source, xy, seed ^ 0x2F71, scale=0.125)
    edge = indexed_boundary_distance(domain.boundary)(xy, EDGE_REGENERATION_M)
    interior = np.minimum(1, edge / EDGE_REGENERATION_M)
    keep = selection < (0.48 + 0.46 * patch) * (0.42 + 0.58 * interior)
    marks[:, 2] = 0.68 + marks[:, 2] * 0.74
    return _select_sites(xy, marks, keep)


def canopy_sites(
    source, domain, centre, reach, seed, *, receipts=None, polylepis=None, dense_canopy=None,
    stem_filter=None,
):
    xy, marks = cohort_sites(
        source, domain, centre, reach, seed, canopy=True, receipts=receipts,
        stem_filter=stem_filter,
    )
    if dense_canopy is not None:
        # Intersecting habitat polygons can also emit isolated edge contacts.
        # Supplemental stems require a shared rooting area.
        habitat = polygonal_area(domain.intersection(dense_canopy.footprint))
        extra, extra_marks = cohort_sites(
            source, habitat, centre, reach, seed ^ 0x2C53,
            canopy=True, receipts=receipts, density=dense_canopy.additional_candidates_m2,
        )
        if dense_canopy.recruitment_fraction is not None:
            # The fine part of yaw gives a geographic rank independent of tree size.
            rank = np.remainder(256 * extra_marks[:, 1], 1.0)
            keep = (rank < dense_canopy.recruitment_fraction(extra)) & woodland_footholds(
                source, extra, seed,
            )
            extra, extra_marks = extra[keep], extra_marks[keep]
        xy = np.concatenate((xy, extra))
        marks = np.concatenate((marks, extra_marks))
    if polylepis is None:
        return xy, marks
    substitute = polylepis(xy)
    dense, dense_marks = cohort_sites(
        source,
        domain,
        centre,
        reach,
        seed ^ 0x59ED,
        canopy=True,
        receipts=receipts,
        density=POLYLEPIS_CANOPY_DENSITY_M2,
    )
    keep = polylepis(dense)
    dense_marks = dense_marks[keep]
    fraction = (dense_marks[:, 2] - CANOPY_SCALE[0]) / (
        CANOPY_SCALE[1] - CANOPY_SCALE[0]
    )
    dense_marks[:, 2] = 0.89 + 0.32 * fraction
    return np.concatenate((xy[~substitute], dense[keep])), np.concatenate(
        (marks[~substitute], dense_marks)
    )


def stem_spacing(source, xy, domain, seed, polylepis, dense_canopy=None):
    if polylepis is None and dense_canopy is None:
        return MIN_STEM_SPACING_M
    spacing = np.full(len(xy), MIN_STEM_SPACING_M)
    if dense_canopy is not None and dense_canopy.spacing_m != MIN_STEM_SPACING_M:
        within = shapely.contains_xy(dense_canopy.footprint, *xy.T)
        spacing[within] = dense_canopy.spacing_m
    if polylepis is None:
        return spacing
    selected = polylepis(xy)
    if not selected.any():
        return spacing
    sites = xy[selected]
    depth = indexed_boundary_distance(domain.boundary)(sites, POLYLEPIS_INTERIOR_DEPTH_M)
    interior = np.clip(depth / POLYLEPIS_INTERIOR_DEPTH_M, 0, 1)
    interior = interior**2 * (3 - 2 * interior)
    neighbourhood = patch_density(source, sites, seed ^ 0x1F47, scale=1.5)
    low, high = POLYLEPIS_INTERIOR_SPACING_M
    competing = low + (high - low) * neighbourhood
    spacing[selected] = POLYLEPIS_EDGE_SPACING_M + interior * (
        competing - POLYLEPIS_EDGE_SPACING_M
    )
    return spacing


def mature_stand(
    source, domain, reach, seed, receipts, *, polylepis=None, cluster_habitat=None, dense_canopy=None,
    establishment=None, stem_filter=None,
):
    if domain is None or domain.is_empty:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = canopy_sites(
        source, domain, np.zeros(2), reach, seed,
        receipts=receipts, polylepis=polylepis, dense_canopy=dense_canopy,
        stem_filter=stem_filter,
    )
    if cluster_habitat is not None:
        clustered, clustered_marks = cohort_sites(
            source, domain.intersection(cluster_habitat), np.zeros(2), reach, seed ^ 0xF649,
            canopy=True, receipts=receipts, density=0.016,
        )
        patch = patch_density(source, clustered, seed ^ 0xD783, scale=3.4)
        selected = patch_density(source, clustered, seed ^ 0x7EF4, scale=0.19) < (
            0.19 + 0.71 * patch**1.3
        )
        xy = np.concatenate((xy, clustered[selected]))
        marks = np.concatenate((marks, clustered_marks[selected]))
    ranks = patch_density(source, xy, seed ^ 0xA91B, scale=0.125)
    spacing = stem_spacing(source, xy, domain, seed, polylepis, dense_canopy)
    keep = (
        geographically_spaced_sites(source, xy, ranks, spacing)
        if establishment is not None and np.ndim(spacing) == 0
        else spaced_sites(xy, ranks, spacing)
    )
    xy, marks = _select_sites(xy, marks, keep)
    if establishment is not None:
        # Use the fine part of each site's seeded yaw mark as a uniform rank.
        established = establishment(xy, np.remainder(256 * marks[:, 1], 1.0))
        xy, marks = _select_sites(xy, marks, established)
    return xy, marks


def woodland_sites(
    source, domain, centre, half_extent, seed, *, mature=None, polylepis=None, dense_canopy=None,
):
    if mature is None:
        canopy, canopy_marks = canopy_sites(
            source, domain, centre, half_extent, seed, polylepis=polylepis, dense_canopy=dense_canopy,
        )
    else:
        canopy, canopy_marks = mature
        halo = np.all(
            np.abs(canopy - centre) < half_extent + MIN_STEM_SPACING_M, axis=1
        )
        canopy, canopy_marks = canopy[halo], canopy_marks[halo]
    young, young_marks = cohort_sites(
        source, domain, centre, half_extent, seed, canopy=False
    )
    xy = np.concatenate((canopy, young))
    marks = np.concatenate((canopy_marks, young_marks))
    rank = patch_density(source, xy, seed ^ 0xA91B, scale=0.125)
    rank[len(canopy) :] += 1
    spacing = stem_spacing(source, xy, domain, seed, polylepis, dense_canopy)
    keep = spaced_sites(xy, rank, spacing)
    if mature is not None:
        # The prepared stand already solved mature spacing in world coordinates.
        keep[:len(canopy)] = True
    keep &= np.all(np.abs(xy - centre) < half_extent, axis=1)
    rows = np.flatnonzero(keep)
    return xy.take(rows, axis=0), marks.take(rows, axis=0), rows < len(canopy)
