"""Qualify road bridge clearances against solved railway and bridge surfaces."""

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import face_height

from .rail_parameters import RAIL_CONTACT_TOLERANCE_M
from .rail_turnouts import ALIGNMENT_ALLOWANCE_M
from .road_tunnels import LINING_DEPTH, TerrainTunnel
from .viaducts import DEFAULT_ROAD_CLEARANCE_M, Viaduct, viaduct_columns

AREA_TOLERANCE_M2 = 1e-6


class RoadBridgeRailClearances:
    def __init__(self, features, tunnels):
        mapped = tuple(
            (line, tags.get("layer") or 0)
            for name, line, tags in features
            if name == "transportation"
            and tags.get("class") in {"rail", "transit"}
            and line.geom_type.endswith("LineString")
            and (
                tags.get("brunnel") == "tunnel"
                or ((tags.get("layer") or 0) < 0 and not tags.get("brunnel"))
            )
        )
        self.mapped = shapely.STRtree([line for line, _ in mapped])
        self.layers = tuple(layer for _, layer in mapped)
        self.tunnels = tuple(tunnels)
        self.footprints = shapely.STRtree(
            [tunnel.bore.footprint for tunnel in self.tunnels]
        )

    def floors(self, footprint):
        indices = self.mapped.query(footprint, "intersects")
        axes = [
            (part, self.layers[index])
            for part, index in zip(
                shapely.intersection(self.mapped.geometries[indices], footprint),
                indices,
                strict=True,
            )
            if part.length > RAIL_CONTACT_TOLERANCE_M
        ]
        if not axes:
            return ()
        floors, corridors, cuttings = [], [], {}
        for i in self.footprints.query(footprint, "intersects"):
            tunnel = self.tunnels[i]
            bore = tunnel.bore
            area = bore.footprint.intersection(footprint)
            if area.area <= AREA_TOLERANCE_M2:
                continue
            floors.append(
                (
                    Mesh(bore.points.reshape(-1, 3), bore.faces),
                    area,
                    bore.clearance + LINING_DEPTH,
                )
            )
            if isinstance(bore, TerrainTunnel):
                centre = shapely.LineString(bore.points[:, [0, -1], :2].mean(axis=1))
                corridor = centre.buffer(ALIGNMENT_ALLOWANCE_M).intersection(area)
                cutting = tunnel.cutting_floor
                if cutting is not None:
                    cuttings.setdefault(cutting.site.layer, []).append(
                        corridor.intersection(cutting.footprint)
                    )
                    corridor = corridor.difference(cutting.footprint)
                corridors.append(corridor)
        unlabelled = shapely.union_all(corridors)
        for axis, layer in axes:
            unknown = axis.difference(shapely.union_all(cuttings.get(layer, ())))
            if unknown.difference(unlabelled).length > RAIL_CONTACT_TOLERANCE_M:
                return ()
            if any(
                unknown.intersection(other).length > RAIL_CONTACT_TOLERANCE_M
                for other, other_layer in axes
                if layer != other_layer
            ):
                return ()
        return tuple(floors)


def fits_under_road_decks(top, footprint, layer, decks):
    panels = shapely.polygons(top.vertices[top.triangles, :2])
    for deck in decks:
        if deck.footprint.intersection(footprint).area <= AREA_TOLERANCE_M2:
            continue
        if (
            not isinstance(deck, Viaduct)
            or deck.outline_layer <= layer
            or deck.deck_grade is not None
            or deck.shore_approaches
            or any(column.intersects(footprint) for _, column in viaduct_columns(deck))
        ):
            return False
        xy, owners = shapely.get_coordinates(
            shapely.intersection(panels, deck.footprint), return_index=True
        )
        if len(xy) and np.any(
            deck.soffit(xy) - face_height(top, owners, xy) < DEFAULT_ROAD_CLEARANCE_M
        ):
            return False
    return True
