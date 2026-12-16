"""Reserve mapped underground rail corridors for foundation placement."""

import shapely

from outshine.architecture.transport.rail_parameters import TRACK_HALF_WIDTH
from outshine.terrain.ground_surface import route_area


class RailFoundationIndex:
    def __init__(self, features):
        self.index = shapely.STRtree(
            [
                line
                for name, line, tags in features
                if name == "transportation"
                and tags.get("class") in {"rail", "transit"}
                and line.geom_type.endswith("LineString")
                and (
                    tags.get("brunnel") == "tunnel"
                    or ((tags.get("layer") or 0) < 0 and not tags.get("brunnel"))
                )
            ]
        )

    def query(self, footprint):
        hits = self.index.query(footprint, "dwithin", TRACK_HALF_WIDTH)
        for axis in self.index.geometries[hits]:
            area = route_area(axis, 2 * TRACK_HALF_WIDTH)
            if area.intersects(footprint):
                yield area
