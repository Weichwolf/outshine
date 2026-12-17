import numpy as np
import shapely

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


def corridor_faces(index, lines, widths):
    widths = np.broadcast_to(widths, (len(lines),))
    return segment_faces(index, *corridor_segments(lines), widths)


def segment_faces(index, segments, owners, widths):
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
    route, face = index.query(bed, predicate="intersects")
    order = np.lexsort((route, face))
    return face[order], directions[route[order]], owners[route[order]]


def axial_frames(direction, limit):
    frames = np.zeros((len(direction), 2, 2))
    frames[:, 0] = direction / np.broadcast_to(limit, (len(direction),))[:, None]
    return frames
