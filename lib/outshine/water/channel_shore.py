import numpy as np
import shapely

from .axis_channels import ChannelProfile
from .connected_water import CONTACT_GRID_M


class ChannelShore:
    def __init__(self, bodies, coast_segments):
        self.bodies = bodies
        self.groups = np.array(
            [
                body.profile.junction_group
                if isinstance(body.profile, ChannelProfile)
                and body.profile.junction_group is not None
                else -1
                for body in bodies
            ]
        )
        coast, owners = coast_segments
        self.owners = np.flatnonzero(self.groups >= 0)
        self.banks = {
            i: shapely.STRtree(coast.geometries[owners == i]) for i in self.owners
        }
        self.bounds = shapely.STRtree(
            [
                shapely.geometrycollections(bank.geometries).envelope
                for bank in self.banks.values()
            ]
        )

    def levels(self, source, points, xy, bodies, distances, reach):
        active = np.flatnonzero(
            (self.groups[bodies] >= 0) & (distances > 2 * CONTACT_GRID_M)
        )
        if not len(active):
            return active, np.empty(0), np.empty(0)
        # The blend vanishes at the wet rim and fits inside the natural bank's reach.
        support = np.minimum(2 * distances[active], reach)
        rows, hits = self.bounds.query(
            points[active], predicate="dwithin", distance=support
        )
        other = self.owners[hits]
        nearest = bodies[active[rows]]
        peers = (nearest != other) & (self.groups[nearest] == self.groups[other])
        rows, other = rows[peers], other[peers]
        weights = np.zeros(len(active))
        levels = np.zeros(len(active))
        for i in np.unique(other):
            candidates = rows[other == i]
            (matches, _), distance = self.banks[i].query_nearest(
                points[active[candidates]],
                max_distance=reach,
                all_matches=False,
                return_distance=True,
            )
            found = candidates[matches]
            inside = distance < support[found]
            found, distance = found[inside], distance[inside]
            strength = np.square(support[found] - distance)
            weights[found] += strength
            levels[found] += strength * self.bodies[i].heights(
                source, xy[active[found]]
            )
        keep = weights > 0
        rows = active[keep]
        base = np.square(support[keep] - distances[rows])
        total = base + weights[keep]
        return rows, base / total, levels[keep] / total
