"""Fit potential woodland to occupied surfaces before spacing individual stems."""

from itertools import chain, islice

import numpy as np
import shapely

from outshine.geometry.polygons import individual_polygons
from outshine.terrain.ground_surface import at_grade_width, route_area, route_strips
from outshine.vegetation.site_cache import reuse_stem_mask
from outshine.vegetation.woodland_prior import (
    ROOT_MARGIN_M,
    woodland_clearance,
)
from outshine.vegetation.woodland_sites import mature_stand

WOODLAND_WATER_SETBACK_M = 0.6
BUILDING_SETBACK_M = 0.6
PAVED_AREA_SETBACK_M = 0.6


def _stem_setback(props):
    return 1.4 if props.get("class") == "path" else 3.5


def woodland_surface_reservations(features, *, stems, building_footprints=None):
    if building_footprints is not None:
        yield from shapely.buffer(building_footprints, BUILDING_SETBACK_M, quad_segs=16)
    for layer, geom, props in features:
        if layer == "building" and building_footprints is None:
            footprints, _ = individual_polygons(geom)
            yield from shapely.buffer(footprints, BUILDING_SETBACK_M, quad_segs=16)
        elif layer == "water":
            yield shapely.make_valid(geom).buffer(WOODLAND_WATER_SETBACK_M)
        elif layer == "transportation" and props.get("brunnel") != "tunnel":
            if not stems and (width := at_grade_width(props)) is not None:
                yield route_area(geom, width)
                continue
            margin = _stem_setback(props)
            yield geom.buffer(margin if geom.geom_type.endswith("LineString") else PAVED_AREA_SETBACK_M)


def _building_reservations(features, sites, keep):
    # Buildings can arrive as very large collections. Query the individual
    # footprints, including courtyards, before constructing any round offsets.
    buildings = [geom for layer, geom, _ in features if layer == "building"]
    if buildings:
        parts, _ = individual_polygons(buildings)
        for first in range(0, len(parts), 4096):
            batch = parts[first:first + 4096]
            owners, hits = sites.query(batch, predicate="dwithin", distance=BUILDING_SETBACK_M + 1e-8)
            inside = shapely.intersects(batch[owners], sites.geometries[hits])
            keep[hits[inside]] = False
            near = np.unique(owners[keep[hits]])
            yield shapely.buffer(batch[near], BUILDING_SETBACK_M, quad_segs=16)


def _stem_reservations(woodland, features):
    """Test round offsets separately and preserve the fitted pavement at junctions."""
    shapely.prepare(woodland)
    obstacles = (
        (layer, geom, props) for layer, geom, props in features
        if layer == "water" or (layer == "transportation" and props.get("brunnel") != "tunnel")
    )
    while batch := tuple(islice(obstacles, 512)):
        water = [g for layer, g, _ in batch if layer == "water"]
        if water:
            yield shapely.buffer(shapely.make_valid(water), WOODLAND_WATER_SETBACK_M, quad_segs=16)
        roads = [(g, tags) for layer, g, tags in batch if layer == "transportation"]
        if not roads:
            continue
        axes = np.asarray([g for g, _ in roads], dtype=object)
        kinds = shapely.get_type_id(axes)
        linear = (kinds == shapely.GeometryType.LINESTRING) | (kinds == shapely.GeometryType.MULTILINESTRING)
        setbacks = np.where(linear, [_stem_setback(tags) for _, tags in roads], PAVED_AREA_SETBACK_M)
        # Round setbacks distribute over the member lines. Combine hits in
        # the site mask instead of dissolving the offsets into one polygon.
        parts, owners = shapely.get_parts(axes[linear], return_index=True)
        yield shapely.buffer(parts, setbacks[linear][owners], quad_segs=16)
        if not linear.all():
            yield shapely.buffer(axes[~linear], PAVED_AREA_SETBACK_M, quad_segs=16)

        # Skip pavement entirely inside the round stem setback, allowing
        # for chord error at the joins of its 16-segment quadrants.
        widths = np.array([at_grade_width(tags) or 0. for _, tags in roads])
        reach = widths / 2 + ROOT_MARGIN_M
        wide = (widths > 0) & (~linear | (reach >= 0.99 * setbacks))
        wide = shapely.dwithin(woodland, axes, reach, where=wide, out=np.zeros_like(wide))
        strips = wide & linear
        if strips.any():
            # Fit the flat ends and junctions together before the round offset.
            pavement = route_strips(axes[strips], widths[strips])
            yield shapely.buffer(shapely.get_parts(pavement), ROOT_MARGIN_M, quad_segs=2)
        areas = wide & ~linear
        if areas.any():
            yield shapely.buffer(shapely.make_valid(axes[areas]), ROOT_MARGIN_M, quad_segs=2)


def woodland_stem_filter(woodland, features, openings=None, *, cache=None):
    features = tuple(features)

    def available(xy):
        keep = np.ones(len(xy), dtype=bool)
        if not len(xy):
            return keep
        # Each cohort is queried once. Stream obstacle buffers through its point index.
        sites = shapely.STRtree(shapely.points(xy))
        reservations = chain(
            _building_reservations(features, sites, keep),
            _stem_reservations(woodland, features),
            () if openings is None else (openings,),
        )
        for batch in reservations:
            _, occupied = sites.query(shapely.get_parts(batch), predicate="intersects")
            keep[occupied] = False
        return keep

    if cache is None:
        return available

    shapes = [woodland]
    rules = [BUILDING_SETBACK_M, WOODLAND_WATER_SETBACK_M, ROOT_MARGIN_M, openings is not None]
    if openings is not None:
        shapes.append(openings)
    for layer, geom, props in features:
        if layer == "transportation":
            rules.append((layer, props.get("brunnel") == "tunnel", _stem_setback(props), at_grade_width(props)))
        elif layer in ("building", "water"):
            rules.append(layer)
        else:
            continue
        shapes.append(geom)
    return lambda xy: reuse_stem_mask(cache, xy, shapes, rules, available)


def habitat(
    source,
    *,
    stems=True,
    features=None,
    woodland_prior=None,
    woodland_openings=None,
    building_footprints=None,
):
    features = tuple(source.features if features is None else features)
    woods = [
        shapely.make_valid(geom)
        for layer, geom, props in features
        if layer == "landcover" and props.get("class") == "wood"
    ]
    if woodland_prior is not None and not woodland_prior.is_empty:
        woods.insert(0, woodland_prior)
    if not woods:
        return None
    excluded = list(
        woodland_surface_reservations(
            features,
            stems=stems,
            building_footprints=building_footprints,
        )
    )
    if woodland_openings is not None:
        excluded.append(woodland_openings)
    domain = shapely.union_all(woods).difference(shapely.union_all(excluded))
    return woodland_clearance(domain, features) if stems else domain


def regional_woodland(
    source, features, reach, seed, receipts, woodland_prior, woodland_openings, *,
    polylepis, cluster_habitat, dense_canopy, woodland_establishment,
):
    stem_filter = None
    if (
        not getattr(source, "development_land_cover", True)
        and woodland_prior is not None
        and polylepis is None
        and cluster_habitat is None
        and dense_canopy is None
    ):
        domain = woodland_prior
        if not domain.is_empty:
            stem_filter = woodland_stem_filter(
                domain, features, woodland_openings, cache=getattr(source, "canopy_site_cache", None),
            )
    else:
        domain = habitat(
            source, features=features, woodland_prior=woodland_prior, woodland_openings=woodland_openings,
        )
    return mature_stand(
        source, domain, reach, seed, receipts,
        polylepis=polylepis, cluster_habitat=cluster_habitat, dense_canopy=dense_canopy,
        establishment=woodland_establishment, stem_filter=stem_filter,
    )
