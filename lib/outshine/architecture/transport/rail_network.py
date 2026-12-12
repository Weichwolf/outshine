"""Connect surface tracks, bridge spans, bores and underground switches."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .rail_approaches import RailFormation
from .rail_bore_junctions import RailJunctionBore
from .rail_buffer_stops import BUFFER_WALL_SETBACK_M
from .rail_itineraries import FixedRailTrack, route_train
from .rail_parameters import BALLAST_DEPTH, PLATFORM_REACH_M, RAIL_CONTACT_TOLERANCE_M
from .viaduct_tracks import _track_parts


def _tunnel_tracks(tunnel):
    bore = tunnel.bore
    if isinstance(bore, RailJunctionBore):
        yield RailFormation(
            bore.footprint,
            np.asarray(bore.running_axes[0].coords),
            SurfaceSampler(
                Mesh(bore.points, bore.faces), xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M
            ),
            running_axes=bore.running_axes,
            layout=bore.layout,
            gauge_m=tunnel.gauge_m,
        )
        return
    centre = bore.points[:, [0, -1], :2].mean(axis=1)
    count, width = bore.points.shape[:2]
    retained = np.ones(count, dtype=bool)
    if tunnel.clip_bounds is not None:
        # Covered panels are kept in full, while exposed approaches are cropped.
        visible = shapely.box(*tunnel.clip_bounds)
        if tunnel.covered_footprint is not None:
            visible = visible.union(tunnel.covered_footprint)
        visible = visible.buffer(RAIL_CONTACT_TOLERANCE_M)
        shapely.prepare(visible)
        retained = shapely.intersects_xy(visible, *bore.points[:, [0, -1], :2].T).all(
            axis=0
        )
    if tunnel.closed_end:
        spans = np.linalg.norm(np.diff(centre, axis=0), axis=1)
        retained &= np.r_[np.cumsum(spans[::-1])[::-1], 0] > BUFFER_WALL_SETBACK_M
    panels = bore.faces.min(axis=1) // width
    boundaries = np.flatnonzero(np.diff(np.r_[False, retained, False]))
    for first, stop in boundaries.reshape(-1, 2):
        if stop - first < 2:
            continue
        # Only the terminal panels participate in cross-section comparisons.
        vertices, faces = np.unique(
            bore.faces[(panels == first) | (panels == stop - 2)], return_inverse=True
        )
        mesh = Mesh(bore.points.reshape(-1, 3)[vertices], faces.reshape(-1, 3)[:, ::-1])
        sampler = SurfaceSampler(mesh, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M)
        yield FixedRailTrack(
            shapely.LineString(centre[first:stop]),
            tunnel.gauge_m,
            sampler.partition_heights,
        )


def station_approaches(tunnels, platforms):
    """Expose the fitted open part of each replacement bore to platform planning."""
    for tunnel in tunnels:
        if not tunnel.replaced_formations or not tunnel.enclosures:
            continue
        bore = tunnel.bore
        if isinstance(bore, RailJunctionBore) or bore.covered is None:
            continue
        first, last = bore.covered
        width = bore.points.shape[1]
        panels = bore.faces.min(axis=1) // width
        for start, end in ((0, first), (last, len(bore.points) - 1)):
            if end <= start:
                continue
            points = bore.points[start : end + 1]
            axis = points[:, [0, -1], :2].mean(axis=1)
            area = shapely.Polygon(np.vstack((points[:, 0, :2], points[::-1, -1, :2])))
            if not area.dwithin(platforms, PLATFORM_REACH_M):
                continue
            faces = bore.faces[(panels >= start) & (panels < end), ::-1] - start * width
            surface = SurfaceSampler(
                Mesh(points.reshape(-1, 3), faces),
                xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M,
            )
            yield RailFormation(area, axis, surface, gauge_m=tunnel.gauge_m)


def _deck_span(axis, gauge, deck):
    return FixedRailTrack(axis, gauge, lambda xy: deck.height(xy) + BALLAST_DEPTH)


def reserved_deck_tracks(formations, forks, landings):
    return {
        *(axis for bed, _ in formations for _, axis in bed.deck_hardware),
        *(axis for fork in forks for axis in (fork.track, *fork.aliases)),
        *(fork.crossover.track for fork in forks if fork.crossover is not None),
        *(landing.track for landing in landings),
    }


def deck_tracks(
    viaducts,
    elevated,
    extent,
    *,
    approaches=None,
    formations=(),
    forks=(),
    landings=(),
    replaced=(),
):
    """Use the fitted deck spans, leaving shared fork hardware to its owner."""
    reserved = reserved_deck_tracks(formations, forks, landings)
    for deck in viaducts:
        if not deck.tracks:
            continue
        occupied = shapely.union_all(
            [deck.lane_space, *(area for _, area in deck.walks)]
        )
        for track in deck.tracks:
            if track.axis in reserved:
                continue
            for _, _, stations in _track_parts(track, deck, extent, occupied):
                yield _deck_span(
                    shapely.LineString(stations), track.recipe.gauge_m, deck
                )
    for deck in elevated:
        switched = {turn.track for turn in deck.turnouts}
        for axis in deck.tracks:
            if axis in reserved or axis in switched or (id(deck), axis) in replaced:
                continue
            gauge = deck.track_recipe(axis).gauge_m
            yield _deck_span(axis, gauge, deck)
            if approaches:
                for end in (0, -1):
                    approach = approaches.get((axis, end))
                    if approach is not None:
                        yield FixedRailTrack(
                            shapely.LineString(approach.centreline),
                            gauge,
                            approach.surface.partition_heights,
                        )


def route_rail_network(formations, tunnels, start, end, *, spans=()):
    network = list(formations)
    network.extend((span, ()) for span in spans)
    rooms = {}
    for index, tunnel in enumerate(tunnels):
        for bed in _tunnel_tracks(tunnel):
            if isinstance(bed, RailFormation):
                rooms[len(network)] = index
            network.append((bed, tunnel.hardware))
    path, selected = route_train(network, start, end)
    updated = list(tunnels)
    for owner, index in rooms.items():
        if selected[owner] is network[owner]:
            continue
        bed, hardware = selected[owner]
        tunnel = tunnels[index]
        updated[index] = replace(
            tunnel,
            bore=replace(tunnel.bore, running_axes=bed.running_axes),
            hardware=hardware,
        )
    return path, selected[: len(formations)], tuple(updated)


def route_ground_rail(formations, tunnels, crossings, spans, journey):
    """Pose switches on shared paved surfaces without re-emitting their beds."""
    network = list(formations)
    fixed = list(spans)
    owners = {}
    for i, crossing in enumerate(crossings):
        if crossing.switch is None:
            fixed.extend(crossing.tracks())
        else:
            owners[i] = len(network)
            network.append(crossing.switch)
    path, selected, tunnels = route_rail_network(
        network, tunnels, *journey, spans=fixed
    )
    posed = list(crossings)
    for i, owner in owners.items():
        bed, _ = selected[owner]
        posed[i] = replace(crossings[i], switch=selected[owner], axes=bed.running_axes)
    return path, selected[: len(formations)], tunnels, tuple(posed)
