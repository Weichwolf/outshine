"""Fitted transport and shared structures in one local site."""

from dataclasses import dataclass, field, replace

from shapely import Polygon

from outshine.terrain.ground_surface import GroundRouteReplacement

from .buildings.building_footprints import (
    BuildingFootprintAlias,
    BuildingFootprintOmission,
)


@dataclass(frozen=True, slots=True)
class HallRejection:
    """Unverified extension of a covered walk in this site revision."""

    walk_index: int
    source_way: int
    corridor: Polygon | None
    reason: str


@dataclass(frozen=True, slots=True, eq=False)
class AccessPlan:
    """One local ENU revision of covered walks and platform connections."""

    covered_walks: tuple = ()
    hall_concourses: tuple = ()
    surface_platforms: tuple = ()
    platform_descents: tuple = ()
    platform_passages: tuple = ()
    station_concourses: tuple = ()
    hall_rejections: tuple[HallRejection, ...] = ()
    hall_searches: tuple = ()

    def __post_init__(self):
        for hall in self.hall_concourses:
            if hall.link is not None and not any(
                hall.link is walk for walk in self.covered_walks
            ):
                raise ValueError("Hall link missing from the covered walks")
        for search in self.hall_searches:
            if not any(hall is search.hall for hall in self.hall_concourses):
                raise ValueError("Hall search refers to a different floor revision")
            for trial in search.approaches:
                if not any(p is trial.platform for p in self.surface_platforms):
                    raise ValueError("Hall search refers to a different platform revision")
        for concourse in self.station_concourses:
            for branch in concourse.branches:
                if (
                    not 0 <= branch.index < len(self.surface_platforms)
                    or self.surface_platforms[branch.index] is not branch.platform
                ):
                    raise ValueError(
                        "Concourse refers to a different platform revision"
                    )


@dataclass(slots=True)
class ArchitecturePlan:
    _access: AccessPlan = field(default_factory=AccessPlan, kw_only=True)
    access_omissions: tuple[GroundRouteReplacement, ...] = ()
    building_footprints: tuple = ()
    building_footprint_aliases: tuple[BuildingFootprintAlias, ...] = ()
    building_footprint_omissions: tuple[BuildingFootprintOmission, ...] = ()
    building_adjustments: tuple = ()
    building_entrances: dict = field(default_factory=dict)
    entrance_canopies: dict = field(default_factory=dict)
    entrance_luminaires: tuple = ()
    dining_pendants: tuple = ()
    task_lights: tuple = ()
    stoop_luminaires: tuple = ()
    service_access: tuple = ()
    fitted_paths: tuple = ()
    indoor_routes: tuple = ()
    parking_stair_access: tuple = ()
    parking_drives: tuple = ()
    pedestrian_tunnels: tuple = ()
    pedestrian_overpasses: tuple = ()
    bus_platforms: tuple = ()
    bus_concourses: tuple = ()
    bus_station_entries: tuple = ()
    boarding_lifts: tuple = ()
    station_footbridges: tuple = ()
    bus_station_luminaires: tuple = ()
    rail_station_luminaires: tuple = ()
    station_sidewalks: tuple = ()
    platform_underpass: object | None = None
    omitted_platform_access: tuple = ()
    road_bridges: tuple = ()
    bridge_networks: tuple = ()
    viaducts: tuple = ()
    road_deck_transitions: tuple = ()
    ground_deck_ramps: tuple = ()
    road_forks: tuple = ()
    road_terminal_connections: tuple = ()
    deck_landings: tuple[tuple, dict] = field(default_factory=lambda: ((), {}))
    landing_ground: object | None = None
    road_benches: tuple = ()
    ground_crosswalks: tuple = ()
    covered_footways: tuple = ()
    relative_walk_approaches: tuple = ()
    relative_walk_ramps: tuple = ()
    return_walk_options: tuple = ()
    passage_approach_options: tuple = ()
    passage_walks: tuple = ()
    ground_road_markings: tuple = ()
    water_bridgeheads: tuple = ()
    water_bridge_feeders: tuple = ()
    road_crossing_gaps: tuple = ()
    level_crossing_gaps: dict[tuple[float, float], str] = field(default_factory=dict)
    overpass_lower_routes: tuple = ()
    rejected_bridge_caps: tuple = ()
    road_deck_end_gaps: tuple = ()
    viaduct_stairs: tuple = ()
    platform_side_stairs: tuple = ()
    unresolved_platform_stairs: tuple = ()
    stair_extensions: tuple = ()
    stair_street_returns: tuple = ()
    stair_bank_landings: tuple = ()
    stair_bank_access: tuple = ()
    stair_bank_turns: tuple = ()
    bank_cycleways: tuple = ()
    bank_head_stairs: tuple = ()
    viaduct_rail_landings: tuple = ()
    viaduct_rail_approaches: tuple = ()
    surface_rail_corridors: tuple = ()
    elevated_rail_forks: tuple = ()
    ramp_rail_conflicts: tuple = ()
    covered_waterways: tuple = ()
    rail_tunnels: tuple = ()
    tram_tunnels: tuple = ()
    deck_road_tunnels: tuple = ()
    deck_road_forks: tuple = ()
    buried_rails: tuple = ()
    subway_corridors: tuple = ()
    funiculars: tuple = ()
    fords: tuple = ()
    rail_deck_hardware: frozenset = frozenset()

    @property
    def access(self) -> AccessPlan:
        return self._access

    def with_access(self, access: AccessPlan):
        """Publish a complete revision without changing any previous reader."""
        return replace(self, _access=access)

    @property
    def covered_walks(self):
        return self.access.covered_walks

    @property
    def hall_concourses(self):
        return self.access.hall_concourses

    @property
    def surface_platforms(self):
        return self.access.surface_platforms

    @property
    def platform_descents(self):
        return self.access.platform_descents

    @property
    def platform_passages(self):
        return self.access.platform_passages

    @property
    def station_concourses(self):
        return self.access.station_concourses
