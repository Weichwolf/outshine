"""Fit station platforms and their approaches in the local ground frame."""

from dataclasses import dataclass, field, replace

import shapely

from .buildings.boarding_pads import fit_boarding_pads
from .buildings.boarding_walks import fit_boarding_walks
from .buildings.hall_approaches import screen_hall_approaches
from .buildings.hall_draft import HallDraft
from .buildings.hall_routes import HallRoutes, plan_hall_routes
from .buildings.platform_ramps import connect_open_platforms, fit_crossing_walks
from .buildings.station_approaches import station_platforms
from .buildings.station_branches import ConcourseRevision, fit_concourse
from .buildings.station_concourses import plan_station_concourses
from .buildings.station_contacts import hall_contact_failure
from .buildings.station_earthworks import EarthworkFaces
from .buildings.station_walks import fit_platform_descents, plan_station_walks
from .buildings.surface_platforms import SurfacePlatform, fit_boarding_stops
from .covered_access import PassagePlan
from .site_plan import AccessPlan, HallRejection
from .transport.rail_footbridges import plan_connected_rail_footbridges


@dataclass(frozen=True, slots=True, eq=False)
class StationAccess:
    platforms: tuple[SurfacePlatform, ...]
    formations: tuple
    decks: tuple
    aprons: tuple
    passages: PassagePlan = field(default_factory=PassagePlan)

    def check_halls(self, pavement, stairs, meshes):
        """Check the ground revision after station and bank stair replacements."""
        for floor in self.passages.halls:
            failure = hall_contact_failure(
                floor, pavement.get(id(floor)), stairs, meshes
            )
            if failure:
                return HallRejection(
                    floor.walk_index,
                    floor.source_way,
                    floor.link.corridor if floor.link is not None else None,
                    failure,
                )
        return None

    def access_plan(self, descents):
        return AccessPlan(
            covered_walks=self.passages.walks,
            hall_concourses=self.passages.halls,
            surface_platforms=self.platforms,
            platform_descents=descents,
            hall_rejections=self.passages.rejections,
        )

    @classmethod
    def plan(
        cls,
        features,
        extent,
        transport,
        mapped,
        halls,
        rails,
        structures,
        height,
        *,
        occupied,
        excluded,
        tunnels,
        reservations,
        volumes,
        passages,
        fixed,
    ):
        platforms, formations = station_platforms(
            transport,
            mapped,
            tuple(halls.values()),
            occupied,
            rails,
            extent,
            excluded=excluded,
            tunnels=tunnels,
        )
        decks, platforms = plan_station_walks(
            features,
            extent,
            platforms,
            halls,
            formations,
            structures,
            reservations,
        )
        concourses, platforms, aprons = plan_station_concourses(
            features,
            extent,
            platforms,
            halls,
            formations,
            structures,
            (*reservations, *(deck.footprint for deck in decks)),
            height,
        )
        decks += concourses
        decks += plan_connected_rail_footbridges(
            features,
            extent,
            formations,
            volumes,
            height,
            reservations,
            platforms=platforms,
            fixed=(*fixed, *decks),
        )
        return cls(tuple(platforms), formations, decks, aprons, passages)

    def fit_approaches(
        self,
        transport,
        crossings,
        height,
        halls,
        extent,
        stairs,
        aprons,
        obstacles,
    ):
        """Return the revision and the stair replacements and apron IDs it consumes."""
        platforms, ramps = self.platforms, ()
        if any(p.on_tunnel_approach for p in platforms):
            platforms, ramps = connect_open_platforms(
                platforms,
                self.formations,
                height,
                extent,
                tuple(obstacles),
            )
        platforms = fit_crossing_walks(platforms, transport, crossings, height, halls)
        platforms, descents, absorbed = fit_platform_descents(
            platforms,
            stairs,
            [*aprons, *self.aprons, *ramps],
            transport,
        )
        platforms = fit_boarding_stops(platforms, self.formations)
        return (
            replace(
                self,
                platforms=tuple(fit_boarding_pads(p) for p in platforms),
                aprons=(*self.aprons, *ramps),
            ),
            descents,
            absorbed,
        )

    def fit_boarding(self, platform, vertices, faces):
        """Bind a fitted walk to the exact platform that supplied the pavement."""
        index = next((i for i, p in enumerate(self.platforms) if p is platform), None)
        if index is None:
            raise ValueError(
                "Boarding pavement belongs to a different platform revision"
            )
        revised, pavement = fit_boarding_walks(platform, vertices, faces)
        if revised is platform:
            return self, pavement
        platforms = (*self.platforms[:index], revised, *self.platforms[index + 1 :])
        return replace(self, platforms=platforms), pavement


@dataclass(frozen=True, slots=True, eq=False)
class StationTrials:
    access: AccessPlan
    forms: tuple
    transport: tuple
    extent: shapely.Polygon
    rails: shapely.STRtree
    plans: tuple[HallRoutes, ...]
    earthworks: tuple[EarthworkFaces, ...] = ()
    pavement: tuple = ()

    def draft(self, route):
        """Bind the two stages of a private replay to this planning revision."""
        for plan in self.plans:
            if any(route is item for item in plan.routes):
                return HallDraft.prepare(plan.hall, route, self.forms, self.earthworks)
        raise ValueError("Route belongs to a different station revision")


def prepare_station_access(
    access, forms, transport, extent, rails, *, earthworks=(), pavement=()
):
    """Freeze the fitted owners and plan alternatives before drawing frontages."""
    forms = tuple(forms) if access.hall_concourses else ()
    pavement = tuple(pavement) if access.hall_concourses else ()
    routes = tuple(
        plan_hall_routes(
            access.hall_concourses,
            access.surface_platforms,
            transport,
            extent,
            forms,
            rails,
            pavement,
        )
    )
    return StationTrials(
        access,
        forms,
        tuple(transport),
        extent,
        rails,
        routes,
        tuple(earthworks),
        pavement,
    )


def finish_station_access(meshes, trials, ground_faces, openings):
    """Reuse the plans unless gallery cuts have changed the boarding surfaces."""
    access = trials.access
    revision = fit_concourse(
        meshes, access, ground_faces, openings, trials.transport, trials.extent
    )
    if not access.hall_concourses:
        return revision
    if revision is not None:
        meshes, access, openings = revision.meshes, revision.access, revision.openings
        trials = prepare_station_access(
            access,
            trials.forms,
            trials.transport,
            trials.extent,
            trials.rails,
            pavement=trials.pavement,
        )
    searches = screen_hall_approaches(
        trials.plans, meshes, ground_faces.get("paving", ())
    )
    return ConcourseRevision(
        meshes, replace(access, hall_searches=tuple(searches)), openings
    )
