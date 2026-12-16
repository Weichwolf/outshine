"""Fit roof supports beside walking surfaces and span stair openings."""

import numpy as np
import shapely

from outshine.architecture.transport.bridges import slab
from outshine.geometry.polygons import polygons

SUPPORT_RADIUS = 0.16
SHELTER_HEIGHT_M = (3.5, 7.0)


def _shelter_frames(outline, roof, walks, centre, along, across, span, width):
    """Keep the central supports clear of paths and boarding edges."""
    seats = outline.buffer(-1.2).difference(walks.buffer(SUPPORT_RADIUS + 0.25))
    deck = roof.buffer(-SUPPORT_RADIUS)
    count = max(2, int(np.ceil(span / 8)))
    frames = []
    for station in ((np.arange(count) + 0.5) / count - 0.5) * span:
        axis = centre + station * along
        if not deck.covers(shapely.Point(axis)):
            continue
        for offset in (0, -0.1, 0.1, -0.2, 0.2):
            point = shapely.Point(axis + offset * width * across)
            if seats.covers(point) and deck.covers(point):
                break
        else:
            return ()
        beam = shapely.LineString(axis + np.outer([-0.4, 0.4], width * across)).buffer(
            0.14, cap_style="flat"
        )
        beam = beam.intersection(roof)
        if beam.geom_type != "Polygon" or not beam.covers(point):
            return ()
        frames.append((point.buffer(SUPPORT_RADIUS, quad_segs=4), beam))
    return frames if len(frames) >= 2 else ()


def _stair_frames(roof, deck, walks, centre, along, across, span, width):
    """Shift supports along the roof to bridge stair openings."""
    seats = deck.buffer(-SUPPORT_RADIUS - 0.04).intersection(roof.buffer(-1.2))
    seats = seats.difference(walks.buffer(SUPPORT_RADIUS + 0.1))
    if seats.is_empty:
        return ()
    count = max(2, int(np.ceil(span / 8)))
    frames = []
    stations = []
    for station in ((np.arange(count) + 0.5) / count - 0.5) * span:
        axis = centre + station * along
        point = shapely.get_point(shapely.shortest_line(shapely.Point(axis), seats), -1)
        xy = np.array(point.coords[0])
        fitted = (xy - centre) @ along
        if stations and fitted - stations[-1] < 2:
            continue
        axis = centre + fitted * along
        beam = shapely.LineString(axis + np.outer([-0.4, 0.4], width * across)).buffer(
            0.14, cap_style="flat"
        )
        member = next(
            (p for p in polygons(beam.intersection(roof)) if p.covers(point)), None
        )
        if member is not None:
            stations.append(fitted)
            frames.append((point.buffer(SUPPORT_RADIUS, quad_segs=4), member))
    limits = (shapely.get_coordinates(roof) - centre) @ along
    if (
        len(frames) < 2
        or np.max(np.diff(stations)) > 16
        or stations[0] - limits.min() > 8
        or limits.max() - stations[-1] > 8
    ):
        return ()
    return frames


def shelter_layout(outline, roof, deck, walks, over_stairs):
    # Anchor the frame spacing to the complete survey before the view clips it.
    box = shapely.get_coordinates(outline.minimum_rotated_rectangle)[:4]
    edges = np.diff(box[:3], axis=0)
    lengths = np.linalg.norm(edges, axis=1)
    span, width = max(lengths), min(lengths)
    if span < 8 or width < 4:
        return
    along = edges[lengths.argmax()] / span
    if along[np.argmax(abs(along))] < 0:
        along = -along
    across = along[::-1] * [-1, 1]
    centre = box.mean(axis=0)
    if over_stairs:
        frames = _stair_frames(roof, deck, walks, centre, along, across, span, width)
    else:
        frames = _shelter_frames(
            outline, roof, walks, centre, along, across, span, width
        )
    if frames:
        return centre, along, across, frames


def draw_shelter_frame(meshes, roof, top, depth, frames, lengths):
    slab(meshes, "roof", roof, top, depth)

    def soffit(xy):
        return top(xy) - depth + 0.02

    for (post, beam), length in zip(frames, lengths, strict=True):
        slab(meshes, "painted iron", beam, soffit, 0.34)
        slab(meshes, "painted iron", post, soffit, length)
