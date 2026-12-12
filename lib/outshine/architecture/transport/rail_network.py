"""Connect fitted rail beds through covered alignments and underground switches."""

from dataclasses import replace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.sampling import SurfaceSampler

from .rail_approaches import RailFormation
from .rail_bore_junctions import RailJunctionBore
from .rail_buffer_stops import BUFFER_WALL_SETBACK_M
from .rail_itineraries import route_train
from .rail_parameters import RAIL_CONTACT_TOLERANCE_M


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
        yield RailFormation(
            bore.footprint,
            centre[first:stop],
            SurfaceSampler(mesh, xy_tolerance_m=RAIL_CONTACT_TOLERANCE_M),
            gauge_m=tunnel.gauge_m,
        )


def route_rail_network(formations, tunnels, start, end):
    network = list(formations)
    rooms = {}
    for index, tunnel in enumerate(tunnels):
        for bed in _tunnel_tracks(tunnel):
            if bed.layout is not None:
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
