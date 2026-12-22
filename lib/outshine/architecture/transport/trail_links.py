"""Complete short public footway branches on walkable terrain."""

import numpy as np
import shapely

from outshine.geometry.face_windows import scan_window_faces
from outshine.terrain.ground_surface import (
    PASSAGE_WIDTH_M,
    at_grade_width,
    path_material,
)

from .footway_joins import public_footway
from .passage_pavement import MAXIMUM_GRADE


def _supported(strip, vertices, faces):
    rows = scan_window_faces(vertices, faces, strip.bounds)
    triangles = vertices[faces[rows]]
    polygons = shapely.polygons(triangles[:, :, :2])
    inside = shapely.intersects(polygons, strip)
    a, b, c = triangles[inside].transpose(1, 0, 2)
    normals = np.cross(b - a, c - a)
    if not np.all(np.linalg.norm(normals[:, :2], axis=1) <= MAXIMUM_GRADE * abs(normals[:, 2])):
        return False
    return shapely.union_all(polygons[inside]).covers(strip)


def _branches(features, extent):
    paved, dirt, excluded = [], [], []
    for geom, tags in features:
        if (
            not public_footway(tags) or tags.get("brunnel") or tags.get("noexit") in ("yes", "1", True)
            or tags.get("foot") not in (None, "yes", "designated", "permissive", "public")
        ):
            excluded.append(geom)
            continue
        width = at_grade_width(tags)
        if not width or geom.geom_type not in ("LineString", "MultiLineString"):
            excluded.append(geom)
            continue
        target = dirt if path_material(tags) == "unpaved path" else paved
        if type(geom) is shapely.LineString:
            target.append((geom, width))
        else:
            target.extend((line, width) for line in shapely.get_parts(geom))
    if not dirt or len(paved) < 2:
        return
    trails = shapely.STRtree([line for line, _ in dirt])
    walks = shapely.STRtree([line for line, _ in paved])
    blockers = None
    widths = np.asarray([width for _, width in paved])
    lengths = shapely.length(walks.geometries)
    short = np.flatnonzero(
        (shapely.get_num_coordinates(walks.geometries) == 2)
        & (lengths >= 2 * widths) & (lengths <= 10 * widths)
    )
    if not len(short):
        return
    coordinates = shapely.get_coordinates(walks.geometries[short])
    ends = shapely.points(coordinates)
    # A branch must leave a public through walk and point to a single trail.
    rows, targets = trails.query(
        ends, predicate="dwithin", distance=np.minimum(2 * widths[short], 4.).repeat(2),
    )
    counts = np.bincount(rows, minlength=len(ends))
    for row, target in zip(rows, targets, strict=True):
        tip = ends[row]
        if counts[row] != 1 or not extent.contains(tip):
            continue
        i = short[row // 2]
        width = widths[i]
        other = row ^ 1  # Opposite endpoint of the same two-point line.
        anchors = walks.query(ends[other], predicate="dwithin", distance=width / 2)
        contacts = walks.query(tip, predicate="dwithin", distance=width / 2)
        if not np.any(anchors != i) or np.any(contacts != i):
            continue
        trail, span = dirt[target]
        if 0.9 * min(width, span) < PASSAGE_WIDTH_M:
            continue
        reach = min(2.5 * width, 5.0)
        start = coordinates[row]
        direction = (start - coordinates[other]) / lengths[i]
        hit = shapely.LineString([start, start + direction * reach]).intersection(trail)
        if hit.is_empty or hit.geom_type != "Point" or hit.distance(tip) <= span / 2:
            continue
        # Leave a small inset on each side of the narrower tread so the
        # entire end section can land inside the actual fitted surface.
        across = direction[::-1] * [-1, 1] * (min(width, span) * 0.45)
        near = start - direction * (width / 4)
        far = np.asarray(hit.coords[0])
        strip = shapely.Polygon([near - across, near + across, far + across, far - across])
        if blockers is None:
            blockers = shapely.STRtree(excluded)
        if not extent.contains_properly(strip) or blockers.query(strip, predicate="intersects").size:
            continue
        yield (
            strip,
            shapely.LineString([near - across, near + across]),
            shapely.LineString([far - across, far + across]),
        )


def trail_links(features, extent, roads, reserved, vertices, faces):
    """Continue a branch only when both full-width ends meet retained surfaces."""
    dirt, walk = roads["unpaved path"], roads["sidewalk"]
    if dirt.is_empty or walk.is_empty:
        return None
    obstacles = None
    links = []
    for strip, near, far in _branches(features, extent):
        if not walk.covers(near) or not dirt.covers(far) or dirt.intersects(near):
            continue
        if obstacles is None:
            obstacles = shapely.STRtree([*reserved, roads["road"], roads["unpaved road"], roads["paving"]])
        if obstacles.query(strip, predicate="intersects").size or not _supported(strip, vertices, faces):
            continue
        links.append(strip)
    if not links:
        return None
    return shapely.union_all(links).difference(walk)
