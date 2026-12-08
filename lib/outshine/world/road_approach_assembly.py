from collections import defaultdict
from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.architecture.transport.crossing_profiles import ProfileJoin
from outshine.architecture.transport.road_deck_connection import (
    PAVEMENT_SEAM_M,
    FittedRoadConnection,
)
from outshine.architecture.transport.road_grade_contacts import (
    pavement_seam_step,
    surface_index,
)
from outshine.architecture.transport.road_tunnels import TerrainTunnel
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import (
    CONTACT_TOLERANCE_M,
    has_matching_surface,
)

from .road_overpass_replacements import _surface


@dataclass(frozen=True, slots=True)
class RoadApproachAssembly:
    """One fitted bore and its linked spans. Join index zero denotes the bore."""

    bore: TerrainTunnel
    spans: tuple[FittedRoadConnection, ...]
    joins: tuple[ProfileJoin, ...]

    @property
    def bore_floor(self):
        return Mesh(self.bore.points.reshape(-1, 3), self.bore.faces)

    def ready_to_mount(self):
        pavements = (self.bore_floor, *(span.road.top for span in self.spans))
        footprints = (
            self.bore.footprint,
            *(span.road.footprint for span in self.spans),
        )
        indices = tuple(map(surface_index, pavements))
        openings = [[] for _ in pavements]
        neighbors = defaultdict(set)
        for join in self.joins:
            a, b, edge = join.first, join.second, join.contact
            if (
                a == b
                or not (0 <= min(a, b) and max(a, b) < len(pavements))
                or edge.geom_type != "LineString"
                or edge.length <= CONTACT_TOLERANCE_M
                or not all(
                    footprints[i].boundary.buffer(CONTACT_TOLERANCE_M).covers(edge)
                    for i in (a, b)
                )
            ):
                return None
            step = pavement_seam_step(
                pavements[a], pavements[b], edge, indices=(indices[a], indices[b])
            )
            if step is None or step > PAVEMENT_SEAM_M:
                return None
            openings[a].append(edge)
            openings[b].append(edge)
            neighbors[a].add(b)
            neighbors[b].add(a)
        linked = {0}
        pending = [0]
        while pending:
            next_spans = neighbors[pending.pop()] - linked
            linked.update(next_spans)
            pending.extend(next_spans)
        if not self.spans or len(linked) != len(pavements):
            return None
        return replace(
            self,
            spans=tuple(
                _with_open_deck_ends(span, edges)
                for span, edges in zip(self.spans, openings[1:], strict=True)
            ),
        )

    def mount_options(self, options):
        return options | {
            "planned_road_tunnels": (
                *options.get("planned_road_tunnels", ()),
                self.bore,
            ),
            "planned_road_connections": (
                *options.get("planned_road_connections", ()),
                *self.spans,
            ),
        }

    def accepts(self, world, radius):
        extent = shapely.box(-radius, -radius, radius, radius)
        cuts = self.bore.openings.intersection(extent)
        if world is None or (
            not cuts.is_empty
            and (
                world.support.transport_openings is None
                or not world.support.transport_openings.buffer(
                    CONTACT_TOLERANCE_M
                ).covers(cuts)
            )
        ):
            return False
        floor = self.bore.footprint.intersection(extent)
        if floor.area > CONTACT_TOLERANCE_M**2:
            emitted, _ = _surface(world, "road", floor)
            if emitted is None or not has_matching_surface(
                emitted, self.bore_floor, floor, PAVEMENT_SEAM_M
            ):
                return False
        records = {id(record.network): record for record in world.road_bridge_surfaces}
        for span in self.spans:
            road = span.road
            area = road.footprint.intersection(extent)
            if area.area <= CONTACT_TOLERANCE_M**2:
                continue
            record = records.get(id(road))
            section = None if record is None else record.faces.get(road.road_material)
            if section is None or road.road_material not in world:
                return False
            vertices, faces = map(np.asarray, world[road.road_material])
            road_faces = faces[section]
            if not len(road_faces) or not has_matching_surface(
                Mesh(vertices, road_faces), road.top, area, PAVEMENT_SEAM_M
            ):
                return False
        return True


def _with_open_deck_ends(span, edges):
    seams = tuple(edge for edge in edges if edge not in span.span_seams)
    return replace(
        span,
        road=replace(span.road, deck_seams=(*span.road.deck_seams, *seams)),
        span_seams=(*span.span_seams, *seams),
    )
