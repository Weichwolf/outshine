"""Patch-weighted stand sites with locally inhibited stems."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.vegetation.plant_sites import patch_density, tile_sites

RECRUIT_CANDIDATES_PER_M2 = 0.08
CANOPY_CANDIDATES_PER_M2 = 0.012
MIN_STEM_SPACING_M = 2.9
EDGE_REGENERATION_M = 8.0
CANOPY_SCALE = (0.95, 1.90)
POLYLEPIS_EDGE_SPACING_M = 2.24
POLYLEPIS_INTERIOR_SPACING_M = (1.28, 1.62)
POLYLEPIS_INTERIOR_DEPTH_M = 4.8
POLYLEPIS_CANOPY_DENSITY_M2 = 0.22


@dataclass(frozen=True)
class DenseCanopy:
    footprint: shapely.Geometry
    additional_candidates_m2: float
    spacing_m: float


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


def cohort_sites(
    source, domain, centre, half_extent, seed, *, canopy, receipts=None, density=None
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
            receipts=receipts,
            footprint=domain if density is not None else None,
        )
    )
    if not candidates:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = (np.concatenate(rows) for rows in zip(*candidates, strict=True))
    halo = np.all(np.abs(xy - centre) < half_extent + MIN_STEM_SPACING_M, axis=1)
    xy, marks = xy[halo], marks[halo]
    if density is None:
        habitat = shapely.contains_xy(domain, *xy.T)
        xy, marks = xy[habitat], marks[habitat]
    if canopy:
        low, high = CANOPY_SCALE
        marks[:, 2] = low + marks[:, 2] * (high - low)
        return xy, marks
    patch = patch_density(source, xy, seed ^ 0x69DF, scale=9.0)
    selection = patch_density(source, xy, seed ^ 0x2F71, scale=0.125)
    edge = shapely.distance(shapely.points(xy), domain.boundary)
    interior = np.minimum(1, edge / EDGE_REGENERATION_M)
    keep = selection < (0.48 + 0.46 * patch) * (0.42 + 0.58 * interior)
    marks[:, 2] = 0.68 + marks[:, 2] * 0.74
    return xy[keep], marks[keep]


def canopy_sites(
    source, domain, centre, reach, seed, *, receipts=None, polylepis=None, dense_canopy=None,
):
    xy, marks = cohort_sites(
        source, domain, centre, reach, seed, canopy=True, receipts=receipts
    )
    if dense_canopy is not None:
        extra, extra_marks = cohort_sites(
            source, domain.intersection(dense_canopy.footprint), centre, reach, seed ^ 0x2C53,
            canopy=True, receipts=receipts, density=dense_canopy.additional_candidates_m2,
        )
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
    if dense_canopy is not None:
        within = shapely.contains_xy(dense_canopy.footprint, *xy.T)
        spacing[within] = dense_canopy.spacing_m
    if polylepis is None:
        return spacing
    selected = polylepis(xy)
    if not selected.any():
        return spacing
    sites = xy[selected]
    depth = shapely.distance(shapely.points(sites), domain.boundary)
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
):
    if domain is None or domain.is_empty:
        return np.empty((0, 2)), np.empty((0, 3))
    xy, marks = canopy_sites(
        source, domain, np.zeros(2), reach, seed,
        receipts=receipts, polylepis=polylepis, dense_canopy=dense_canopy,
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
    keep = spaced_sites(xy, ranks, stem_spacing(source, xy, domain, seed, polylepis, dense_canopy))
    return xy[keep], marks[keep]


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
    if mature is not None and (polylepis is not None or dense_canopy is not None):
        # The regional woodland mask owns the persistent canopy anchors.
        keep[: len(canopy)] |= spacing[: len(canopy)] < MIN_STEM_SPACING_M
    keep &= np.all(np.abs(xy - centre) < half_extent, axis=1)
    return xy[keep], marks[keep], np.flatnonzero(keep) < len(canopy)
