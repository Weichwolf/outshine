"""Enamel infill between vertically stacked windows, grouped from the roof down."""

import numpy as np
import shapely

from .facade_geometry import face_grid, members, rectangles
from .facade_layout import SILL_MARGIN_M, opening_axes

FINISH = "painted iron"


def stack_height(pier_spacing):
    # Keep the horizontal beams visible between groups of three or four floors.
    return pier_spacing + 1


def local_panels(repeat, spacing, detail, doors, clear, rise):
    if repeat.rows < 2:
        return
    usable = detail > 0
    usable[list(doors)] = False
    columns = np.flatnonzero(usable)
    spans, levels = opening_axes(repeat)
    rows = np.arange(1, repeat.rows)
    rows = rows[(repeat.rows - rows) % stack_height(spacing) != 0]
    for relief in (False, True):
        active = columns[(detail[columns] == 2) == relief]
        if not len(active):
            continue
        gaps = np.column_stack(
            (levels[rows - 1, 1], levels[rows, 0] - (SILL_MARGIN_M if relief else 0))
        )
        gaps = gaps[gaps[:, 1] > gaps[:, 0]]
        if not len(gaps):
            continue
        if relief:
            points, faces = members(spans[active], gaps, 0, 0.025)
        else:
            xy = rectangles(spans[active], gaps).reshape(-1, 2)
            points = np.column_stack((xy, np.full(len(xy), 0.025)))
            faces = face_grid(len(xy) // 4)
        if clear is not None:
            blocks = points.reshape(-1, 8 if relief else 4, 3)
            x, z = blocks[:, :, :2].min(axis=1).T
            right, head = blocks[:, :, :2].max(axis=1).T
            keep = shapely.covers(clear, shapely.box(x, z + rise, right, head + rise))
            faces = faces.reshape(len(blocks), -1, 3)[keep].reshape(-1, 3)
            if not len(faces):
                continue
            used, faces = np.unique(faces, return_inverse=True)
            points = points[used]
        yield points, faces


def regional_panels(panes, owner, rows, floors, cols, spacing, outward):
    """A single opaque strip behind the flat panes of each resolved stack."""
    if not (spacing > 1).any():
        return None
    period = stack_height(spacing)
    below_top = floors[owner] - rows
    select = (
        (spacing[owner] > 1)
        & (below_top > 1)
        & ((rows == 0) | (below_top % period[owner] == 0))
    )
    first = np.flatnonzero(select)
    if not len(first):
        return None
    wall = owner[first]
    last = first + ((below_top[first] - 1) % period[wall]) * cols[wall]
    keep = last > first
    if not keep.any():
        return None
    panels = panes[first[keep]]
    panels[:, :2, 2] = panels[:, 2:, 2]
    panels[:, 2:, 2] = panes[last[keep], :2, 2]
    panels[:, :, :2] -= 0.018 * outward[wall[keep], None, :]
    return FINISH, panels.reshape(-1, 3), np.arange(panels.size // 3).reshape(-1, 4)
