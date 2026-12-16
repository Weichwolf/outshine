"""Commit station turns only when the surrounding street can keep its uses."""

import numpy as np
import shapely

from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.buildings.station_exit import (
    fit_exit_turn,
    receiving_sidewalk,
)
from outshine.architecture.buildings.station_sidewalks import (
    continuations,
    extend_sidewalk,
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
    if _publish(meshes, sections, before, after, raised):
        return revised


def _publish(meshes, sections, before, after, raised):
    pavement = after["sidewalk"]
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
    return True


def _arms(architecture):
    for plan in architecture.platform_passages:
        if plan.tunnel:
            for line in plan.tunnel.exit_walks:
                yield shapely.LineString(list(line.coords)[-2:]), (line,)
    for walk in architecture.covered_footways:
        if len(walk.connections) < 2:
            continue
        # The fork joins a covered course and the opposite sidewalk arm.
        # Keep all longer connections through the same node available.
        origin, end = list(walk.connections[0].coords)[-2:]
        links = []
        for line in walk.connections:
            if line.coords[0] == end:
                line = line.reverse()
            if line.coords[-1] == end and line.coords[-2] == origin:
                links.append(line)
        if links:
            yield shapely.LineString([origin, end]), links


def install_station_sidewalks(
    support, architecture, forms, structures, features, water, routes, meshes, extent
):
    arms = list(_arms(architecture))
    if not arms:
        return
    sections = support.ground_pavement_faces
    before, raised = grade_surfaces(meshes, sections, ("sidewalk", *SOIL_MATERIALS))
    plinths = PlinthGradeContacts(forms, structures, features, water)
    current = before
    guides = []
    reserved = [water, *(c.footprint for c in architecture.ground_crosswalks)]
    for arm, links in arms:
        for course, width in continuations(arm, routes, extent):
            result = extend_sidewalk(arm, course, width, current["sidewalk"])
            if result is None:
                continue
            guide, pavement, area = result
            if area is not None:
                if any(area.intersects(other) for other in reserved):
                    continue
                revised = current | {"sidewalk": pavement}
                if not plinths.accepts(current, revised, area, meshes, sections):
                    continue
                current = revised
                reserved.append(area)
            guides.extend(
                shapely.LineString([*list(line.coords)[:-2], *guide.coords])
                for line in links
            )
            break
    if guides and (
        current is before or _publish(meshes, sections, before, current, raised)
    ):
        architecture.station_sidewalks = tuple(guides)
