"""Commit station turns only when the surrounding street can keep its uses."""

import numpy as np

from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.buildings.station_exit import (
    fit_exit_turn,
    receiving_sidewalk,
)
from outshine.architecture.buildings.station_tunnel import fit_street_tunnel
from outshine.architecture.transport.pavement_crossing_fit import CROSSING_CROSSFALL
from outshine.terrain.ground_surface import SOIL_MATERIALS

from .pavement_grade_surfaces import grade_surfaces, publish_grade_surfaces


def install_station_exit(
    support,
    architecture,
    forms,
    structures,
    features,
    water,
    plan,
    foot,
    routes,
    meshes,
    extent,
):
    receiver = receiving_sidewalk(plan.tunnel.axis, routes)
    if receiver is None:
        return
    tunnel = plan.tunnel
    floor = tunnel.floor
    spans = np.linalg.norm(floor[:, 0, :2] - floor[:, 1, :2], axis=1)
    if np.any(abs(floor[:, 0, 2] - floor[:, 1, 2]) > CROSSING_CROSSFALL * spans):
        tunnel = fit_street_tunnel(
            plan, foot, routes, meshes, extent, crossfall=CROSSING_CROSSFALL - 0.0002
        )
        if tunnel is None:
            return
    sections = support.ground_pavement_faces
    before, raised = grade_surfaces(meshes, sections, ("sidewalk", *SOIL_MATERIALS))
    fit = fit_exit_turn(tunnel, receiver, before["sidewalk"])
    if fit is None:
        return
    revised, pavement, area = fit
    if area is None:
        return revised
    if (
        not extent.covers(area)
        or water.intersects(area)
        or any(area.intersects(c.footprint) for c in architecture.ground_crosswalks)
    ):
        return
    plinths = PlinthGradeContacts(forms, structures, features, water)
    after = before | {"sidewalk": pavement}
    if not plinths.accepts(before, after, area, meshes, sections):
        return
    if len(raised["sidewalk"]):
        # Keep existing deck face indices stable when replacing a ground patch.
        v, _ = before["sidewalk"]
        ids = np.concatenate(
            [
                np.arange(len(meshes["sidewalk"][1]))[part]
                for part in sections["sidewalk"]
            ]
        )
        vertices, faces = pavement
        if len(faces) < len(ids):
            return
        previous = np.asarray(meshes["sidewalk"][1]).copy()
        previous[ids] = faces[: len(ids)] + len(v)
        sections["sidewalk"] = (
            *sections["sidewalk"],
            slice(len(previous), len(previous) + len(faces) - len(ids)),
        )
        meshes["sidewalk"] = (
            np.vstack([v, vertices]),
            np.vstack([previous, faces[len(ids) :] + len(v)]),
        )
    else:
        publish_grade_surfaces(meshes, sections, after, raised, {"sidewalk"})
    return revised
