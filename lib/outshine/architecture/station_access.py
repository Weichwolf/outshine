"""Fit station platforms and their approaches in the local ground frame."""

from dataclasses import dataclass, replace

from .buildings.boarding_pads import fit_boarding_pads
from .buildings.boarding_walks import fit_boarding_walks
from .buildings.platform_ramps import connect_open_platforms, fit_crossing_walks
from .buildings.station_approaches import station_platforms
from .buildings.station_concourses import plan_station_concourses
from .buildings.station_walks import fit_platform_descents, plan_station_walks
from .buildings.surface_platforms import SurfacePlatform, fit_boarding_stops
from .transport.rail_footbridges import plan_connected_rail_footbridges


@dataclass(frozen=True, slots=True, eq=False)
class StationAccess:
    platforms: tuple[SurfacePlatform, ...]
    formations: tuple
    decks: tuple
    aprons: tuple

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
        return cls(tuple(platforms), formations, decks, aprons)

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
