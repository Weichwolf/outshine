import numpy as np
import shapely

from outshine.geometry.segment_crossings import bounded_pairs

PAVEMENT_CROSS_SLOPE = 0.025
ROAD_CROSSFALL_LIMIT = 0.08
LANDING_CROSSFALL = 0.02
# Component limit for a constrained cut after ordinary shoulders fail.
CUT_BANK_GRADE = 1.2


def corridor_segments(lines):
    parts, owners = shapely.get_parts(lines, return_index=True)
    points, part = shapely.get_coordinates(parts, return_index=True)
    start = np.flatnonzero(part[:-1] == part[1:])
    return points[start[:, None] + [0, 1]], owners[part[start]]


def bounded_segments(segments, owners, widths, bounds):
    """Keep whole segments whose round buffers can touch the mesh, in input order."""
    lo, hi = bounds
    radius = widths[owners, None] / 2
    a, b = segments.transpose(1, 0, 2)
    lower = np.nextafter(np.minimum(a, b) - radius, -np.inf)
    upper = np.nextafter(np.maximum(a, b) + radius, np.inf)
    near = ((lower <= hi) & (upper >= lo)).all(axis=1)
    return segments[near], owners[near]


def corridor_faces(index, lines, widths, *, triangles=None, bounds=None):
    widths = np.broadcast_to(widths, (len(lines),))
    segments, owners = corridor_segments(lines)
    # Buffered vector tiles can carry long roads and tracks across many
    # terrain cells. Reject remote segments before constructing their beds.
    if bounds is not None and len(segments) >= 64:
        segments, owners = bounded_segments(segments, owners, widths, bounds)
    return segment_faces(index, segments, owners, widths, triangles=triangles)


def _strip_hits(index, bed, segments, directions, radii, triangles):
    # Diagonal path envelopes can span most of a terrain tile. The entire
    # buffered segment lies within a strip along its centre line. Reject
    # triangles strictly beyond that strip before testing the rounded ends.
    pairs = bounded_pairs(index, bed, 1 << 19)
    if pairs is None:
        return index.query(bed, predicate="intersects")
    route, face = pairs
    x, y = segments[:, 0].T
    nx, ny = directions[:, ::-1].T
    scale = max(1., abs(segments).max(), abs(triangles).max(), abs(radii).max())
    limit = (radii + 64 * np.finfo(float).eps * scale)[route]
    centre = (nx * x - ny * y)[route]
    return _strip_contacts(index, bed, triangles, route, face, nx, ny, centre - limit, centre + limit)


def pavement_faces(index, bed, triangles):
    """Cull broad diagonal envelopes using all corners of each clipped pavement."""
    if not len(bed):
        return np.empty(0, dtype=np.intp)
    pairs = bounded_pairs(index, bed, 1 << 19)
    if pairs is None or len(pairs[0]) < 512:
        return index.query(bed, predicate="intersects")[1]
    route, face = pairs
    xy, owners = shapely.get_coordinates(bed, return_index=True)
    x, y = xy.T
    west, south, east, north = shapely.bounds(bed).T
    # Choose a diagonal using the spread of the vertices. Any orientation
    # is safe because the extrema below include every bend and every hole.
    covariance = (x - ((west + east) / 2)[owners]) * (y - ((south + north) / 2)[owners])
    nx = np.copysign(north - south, np.bincount(owners, covariance, minlength=len(bed)))
    ny = east - west
    offset = nx[owners] * x - ny[owners] * y
    low = np.full(len(bed), np.inf)
    high = np.full(len(bed), -np.inf)
    np.minimum.at(low, owners, offset)
    np.maximum.at(high, owners, offset)
    scale = max(1., abs(xy).max(), abs(triangles).max())
    margin = 64 * np.finfo(float).eps * scale**2
    return _strip_contacts(
        index, bed, triangles, route, face, nx, ny, low[route] - margin, high[route] + margin,
    )[1]


def _strip_contacts(index, bed, triangles, route, face, nx, ny, low, high):
    a, b = nx[route], ny[route]
    left, right = np.ones((2, len(route)), dtype=bool)
    for u, v in triangles.transpose(1, 2, 0):
        offset = a * u[face] - b * v[face]
        left &= offset < low
        right &= offset > high
    keep = ~(left | right)
    route, face = route[keep], face[keep]
    shapely.prepare(bed)
    hit = shapely.intersects(bed[route], index.geometries[face])
    return route[hit], face[hit]


def segment_faces(index, segments, owners, widths, *, triangles=None):
    directions = segments[:, 1] - segments[:, 0]
    length = np.linalg.norm(directions, axis=1)
    valid = length > 0
    directions = directions[valid] / length[valid, None]
    owners = owners[valid]
    bed = shapely.buffer(
        shapely.linestrings(segments[valid]),
        widths[owners] / 2,
        quad_segs=2,
    )
    if triangles is not None and len(triangles) and len(bed) >= 16:
        route, face = _strip_hits(
            index, bed, segments[valid], directions, widths[owners] / 2, triangles
        )
    else:
        route, face = index.query(bed, predicate="intersects")
    order = np.lexsort((route, face))
    return face[order], directions[route[order]], owners[route[order]]


def axial_frames(direction, limit):
    frames = np.zeros((len(direction), 2, 2))
    frames[:, 0] = direction / np.broadcast_to(limit, (len(direction),))[:, None]
    return frames
