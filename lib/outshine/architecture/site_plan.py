"""Fitted transport and shared structures in one local site."""

from dataclasses import dataclass, field

from outshine.terrain.ground_surface import GroundRouteReplacement

from .buildings.building_footprints import (
    BuildingFootprintAlias,
    BuildingFootprintOmission,
)


@dataclass(slots=True)
class ArchitecturePlan:
    access_omissions: tuple[GroundRouteReplacement, ...] = ()
    building_footprints: tuple = ()
    building_footprint_aliases: tuple[BuildingFootprintAlias, ...] = ()
    building_footprint_omissions: tuple[BuildingFootprintOmission, ...] = ()
    building_adjustments: tuple = ()
    building_entrances: dict = field(default_factory=dict)
    entrance_canopies: dict = field(default_factory=dict)
    entrance_luminaires: tuple = ()
    stoop_luminaires: tuple = ()
    service_access: tuple = ()
    covered_walks: tuple = ()
    fitted_paths: tuple = ()
    indoor_routes: tuple = ()
    parking_stair_access: tuple = ()
    parking_drives: tuple = ()
    pedestrian_tunnels: tuple = ()
    pedestrian_overpasses: tuple = ()
    surface_platforms: tuple = ()
    bus_platforms: tuple = ()
    bus_concourses: tuple = ()
    bus_station_entries: tuple = ()
    boarding_lifts: tuple = ()
    station_footbridges: tuple = ()
    bus_station_luminaires: tuple = ()
    platform_underpass: object | None = None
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
    relative_walk_approaches: tuple = ()
    relative_walk_ramps: tuple = ()
    ground_road_markings: tuple = ()
    water_bridgeheads: tuple = ()
    water_bridge_feeders: tuple = ()
    road_crossing_gaps: tuple = ()
    overpass_lower_routes: tuple = ()
    rejected_bridge_caps: tuple = ()
    road_deck_end_gaps: tuple = ()
    viaduct_stairs: tuple = ()
    viaduct_rail_landings: tuple = ()
    viaduct_rail_approaches: tuple = ()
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
