"""Fit potential woodland to occupied surfaces before spacing individual stems."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import at_grade_width, route_area
from outshine.vegetation.woodland_prior import (
    woodland_clearance,
    woodland_route_reservations,
)
from outshine.vegetation.woodland_sites import mature_stand

WOODLAND_WATER_SETBACK_M = 0.6


def woodland_surface_reservations(features, *, stems):
    for layer, geom, props in features:
        if layer in ("building", "water"):
            clearance = WOODLAND_WATER_SETBACK_M if layer == "water" else 0.6
            yield shapely.make_valid(geom).buffer(clearance)
        elif layer == "transportation" and props.get("brunnel") != "tunnel":
            if not stems and (width := at_grade_width(props)) is not None:
                yield route_area(geom, width)
                continue
            margin = 1.4 if props.get("class") == "path" else 3.5
            yield geom.buffer(margin if geom.geom_type.endswith("LineString") else 0.6)


def woodland_stem_filter(woodland, features, openings=None):
    features = tuple(features)
    reservations = list(woodland_surface_reservations(features, stems=True))
    reservations.extend(woodland_route_reservations(woodland, features))
    if openings is not None:
        reservations.append(openings)
    index = shapely.STRtree(shapely.get_parts(reservations))
    shapely.prepare(index.geometries)

    def available(xy):
        keep = np.ones(len(xy), dtype=bool)
        batch_size = 16384
        for start in range(0, len(xy), batch_size):
            batch = xy[start:start + batch_size]
            sites, parts = index.query(shapely.points(batch))
            # Keep the reusable prepared polygons on the left of the predicate.
            occupied = shapely.intersects_xy(index.geometries[parts], *batch[sites].T)
            keep[start + sites[occupied]] = False
        return keep

    return available


def habitat(source, *, stems=True, features=None, woodland_prior=None, woodland_openings=None):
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
    excluded = list(woodland_surface_reservations(features, stems=stems))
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
            stem_filter = woodland_stem_filter(domain, features, woodland_openings)
    else:
        domain = habitat(
            source, features=features, woodland_prior=woodland_prior, woodland_openings=woodland_openings,
        )
    return mature_stand(
        source, domain, reach, seed, receipts,
        polylepis=polylepis, cluster_habitat=cluster_habitat, dense_canopy=dense_canopy,
        establishment=woodland_establishment, stem_filter=stem_filter,
    )
