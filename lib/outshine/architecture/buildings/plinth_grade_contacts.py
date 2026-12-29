"""Check grading against retained building plinths and street access."""

import numpy as np
import shapely

from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.geometry.face_windows import MeshFaceWindows
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.drainage import (
    added_ponding_depth,
    retained_drainage_outlet,
    retained_drainage_paths,
)
from outshine.terrain.ground_surface import ROUTE_MATERIALS
from outshine.terrain.wall_ground import WallGround

from .building_envelope import building_neighbours
from .building_foundations import SINK_M
from .entrances import STREET_STOREY_M
from .facade_layout import RELIEF_M
from .frontage_cache import fitted_frontages

DRAINAGE_SAMPLE_M = 0.20
DRAINAGE_MARGIN_M = 4.0
DRAINAGE_SAMPLE_LIMIT = 131_072
DRAINAGE_DEPTH_RESOLUTION_M = MAXIMUM_GRADE * DRAINAGE_SAMPLE_M / np.sqrt(2)


def keeps_drainage(old_ground, new_ground, area, barriers, *, added_barriers=None):
    # At coarse pitch a pair of narrow piers can close an open drain.
    refinement = 2 if added_barriers is not None else 1
    ponding = added_ponding_depth(
        old_ground.heights,
        new_ground.heights,
        area,
        barriers,
        added_barriers=added_barriers,
        pitch_m=DRAINAGE_SAMPLE_M / refinement,
        margin_m=DRAINAGE_MARGIN_M,
        max_samples=DRAINAGE_SAMPLE_LIMIT * refinement**2,
        refine_above_m=DRAINAGE_DEPTH_RESOLUTION_M,
    )
    return ponding is not None and ponding <= DRAINAGE_DEPTH_RESOLUTION_M


class PlinthGradeContacts:
    def __init__(self, forms, structures, features, water, *, cache=None):
        self._cache = cache
        self.forms = forms
        self.features = features
        self.water = water
        self.index = shapely.STRtree([form.polygon for form in forms])
        self._windows = MeshFaceWindows()
        self.eligible = {
            form.polygon: form
            for form in forms
            if form.foundation is not None
            and form.foundation.footprint == form.polygon
            and form.foundation.apron_m == 0
            and not form.passages
            and form.station is None
            and form.group is None
        }
        self.fixed = shapely.union_all(
            [shape for shape in structures if shape not in self.eligible]
        )
        self.reserved = self.fixed.union(shapely.union_all(list(self.eligible)))

    def facade_clearance(self, centre, reach):
        """Reserve projecting sills on nearby buildings before fitting a walk."""
        nearby = self.index.query(centre, "dwithin", distance=reach + RELIEF_M)
        return shapely.union_all(self.index.geometries[nearby]).buffer(RELIEF_M)

    def drainage_outlet(self, before, after, area):
        return self._drainage_hint(before, after, area, retained_drainage_outlet)

    def drainage_paths(self, before, after, area):
        return self._drainage_hint(before, after, area, retained_drainage_paths)

    def _comparison_meshes(self, before, after, bounds):
        old = {
            name: self._windows.crop(name, *map(np.asarray, mesh), bounds)
            for name, mesh in before.items()
            if len(mesh[1])
        }
        new = {
            name: old[name]
            if before.get(name) is mesh
            else crop_triangles(*map(np.asarray, mesh), bounds)
            for name, mesh in after.items()
            if len(mesh[1])
        }
        return old, new

    def _drainage_hint(self, before, after, area, choose):
        bounds = area.buffer(DRAINAGE_MARGIN_M * np.sqrt(2)).bounds
        old, new = map(WallGround, self._comparison_meshes(before, after, bounds))
        return choose(
            old.heights,
            new.heights,
            area,
            self.reserved.union(self.water),
            pitch_m=DRAINAGE_SAMPLE_M,
            margin_m=DRAINAGE_MARGIN_M,
            max_samples=DRAINAGE_SAMPLE_LIMIT,
            maximum_depth_change=DRAINAGE_DEPTH_RESOLUTION_M,
        )

    def passage_obstacles(self, area):
        # A passage clears only its own footprint, never a second building.
        cuts = []
        retained = []
        for i in self.index.query(area, "intersects"):
            form = self.forms[i]
            halls = shapely.union_all([p.corridor for p in form.passages])
            occupied = form.polygon.intersection(self.reserved)
            retained.append(occupied.difference(halls))
            cuts.append(occupied.intersection(halls))
        return shapely.union_all(
            [self.reserved.difference(shapely.union_all(cuts)), self.water, *retained]
        )

    def accepts(
        self, before, after, area, meshes, ground_faces, *, added_barriers=None
    ):
        touched = [
            (form, wall)
            for footprint in self.index.geometries[self.index.query(area, "intersects")]
            if (form := self.eligible.get(footprint)) is not None
            and (wall := footprint.boundary.intersection(area)).length
            > CONTACT_TOLERANCE_M
        ]
        nearby = self.index.query(area, "dwithin", distance=20.0)
        forms = tuple(self.forms[i] for i in np.sort(nearby))
        outlines = [form.polygon for form in forms]
        window = shapely.union_all([area, *outlines]).buffer(20.0, quad_segs=1)
        unchanged = {}
        for name in ROUTE_MATERIALS:
            if name not in before and (sections := ground_faces.get(name)):
                points, faces = map(np.asarray, meshes[name])
                unchanged[name] = (
                    points,
                    np.concatenate([faces[part] for part in sections]),
                )
        old, new = self._comparison_meshes(
            before | unchanged, after | unchanged, window.bounds
        )
        old_ground, new_ground = WallGround(old), WallGround(new)
        for form, wall in touched:
            previous, proposed = (
                old_ground.height_range(wall),
                new_ground.height_range(wall),
            )
            if previous is None or proposed is None:
                return False
            if proposed[0] < form.foundation.sole_m + SINK_M - CONTACT_TOLERANCE_M:
                return False
            ceiling = min(form.top, form.bottom + STREET_STOREY_M)
            if proposed[1] > max(previous[1], ceiling) + CONTACT_TOLERANCE_M:
                return False
        if not keeps_drainage(
            old_ground,
            new_ground,
            area,
            self.reserved.union(self.water)
            if added_barriers is None
            else self.passage_obstacles(area),
            added_barriers=added_barriers,
        ):
            return False
        if not forms:
            return True
        neighbours = building_neighbours(
            outlines, [form.volumes(form.top) for form in forms]
        )
        rails = {
            name: crop_triangles(*map(np.asarray, meshes[name]), window.bounds)
            for name in ("rail ballast", "tram slab")
            if name in meshes and len(meshes[name][1])
        }
        water = self.water.intersection(window)
        before_fronts = fitted_frontages(
            forms, neighbours, self.features, water, old | rails, old, old_ground,
            cache=self._cache,
        )
        if not before_fronts:
            return True
        after_fronts = fitted_frontages(
            forms, neighbours, self.features, water, new | rails, new, new_ground,
            cache=self._cache,
        )
        return all(
            (proposed := after_fronts.get(i)) is not None
            and (
                (previous.sill is None and previous.walk is None)
                or proposed.sill is not None
                or proposed.walk is not None
            )
            for i, previous in before_fronts.items()
        )
