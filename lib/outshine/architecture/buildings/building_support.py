"""Recover missing lower storeys underneath isolated upper blocks."""

import shapely

from .building_envelope import outline_matches
from .facade_layout import STOREY_PITCH_M, has_window_bays
from .structures import suppressed


def supported_parts(plans, tags):
    """Use an occupied part's own footprint when its mapped base is absent."""
    candidates = []
    parents = []
    for i, item in enumerate(tags):
        bottom = item.get("render_min_height", 0)
        top = item.get("render_height", 0)
        if suppressed(item):
            if not bottom and top > 0:
                parents.append(i)
        elif (
            bottom >= STOREY_PITCH_M
            and top - bottom >= STOREY_PITCH_M
            and item.get("building:part") not in {"roof", "bridge"}
            and item.get("building") not in {"roof", "bridge"}
            and has_window_bays(plans[i], item)
        ):
            candidates.append(i)
    if not candidates or not parents:
        return tags

    corrected = list(tags)
    index = shapely.STRtree(plans)
    for child, parent, _ in outline_matches(plans, parents, candidates):
        floor = tags[child]["render_min_height"]
        if tags[parent]["render_height"] < floor:
            continue
        if any(
            not suppressed(tags[j])
            and tags[j].get("render_min_height", 0) < floor
            and tags[j].get("render_height", 0) > 0
            for j in index.query(plans[child], "intersects")
        ):
            continue
        corrected[child] = tags[child] | {"render_min_height": 0}
    return corrected
