"""Navigation profiles and their mapped waterway axes."""

from dataclasses import dataclass

import numpy as np
import shapely


@dataclass(frozen=True, slots=True)
class NavigationProfile:
    waterway_id: int
    width_m: float
    headroom_m: float
    draft_m: float | None = None

    def __post_init__(self):
        dimensions = [self.width_m, self.headroom_m]
        if self.draft_m is not None:
            dimensions.append(self.draft_m)
        if (
            type(self.waterway_id) is not int
            or self.waterway_id <= 0
            or not np.isfinite(dimensions).all()
            or min(dimensions) <= 0
        ):
            raise ValueError(
                "navigation requires a mapped waterway and positive dimensions"
            )


def navigation_axes(features, openings):
    fragments = {opening.waterway_id * 10 + 2: [] for opening in openings}
    if not fragments:
        return {}
    for name, geom, props in features:
        if name == "waterway" and (identifier := props.get("id")) in fragments:
            fragments[identifier].extend(
                part
                for part in shapely.get_parts(geom)
                if part.geom_type == "LineString"
            )
    return {
        (identifier - 2) // 10: shapely.line_merge(shapely.union_all(parts))
        for identifier, parts in fragments.items()
        if parts
    }
