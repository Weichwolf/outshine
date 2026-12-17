"""Read and publish grades without changing raised pavement ownership."""

from dataclasses import replace

import numpy as np

from outshine.geometry.clearance_cut import cut_indexed_surface
from outshine.terrain.ground_surface import SOIL_MATERIALS


def grade_surfaces(meshes, ground_faces, names):
    surfaces, raised = {}, {}
    for name in names:
        v, f = meshes.get(name, (np.empty((0, 3)), np.empty((0, 3), dtype=int)))
        v, f = np.asarray(v).reshape(-1, 3), np.asarray(f, dtype=int).reshape(-1, 3)
        if name in SOIL_MATERIALS:
            surfaces[name] = v, f
            continue
        ground = np.zeros(len(f), dtype=bool)
        for part in ground_faces.get(name, ()):
            ground[part] = True
        surfaces[name] = v, f[ground]
        raised[name] = f[~ground]
    return surfaces, raised


def publish_grade_surfaces(meshes, ground_faces, surfaces, raised, edited):
    for name in sorted(edited):
        vertices, faces = surfaces[name]
        if name in raised:
            remaining = raised[name]
            if len(remaining):
                faces = np.vstack((remaining, faces))
            ground_faces[name] = [slice(len(remaining), len(faces))]
        used, indices = np.unique(faces, return_inverse=True)
        points, topology = vertices[used], indices.reshape(-1, 3)
        meshes[name] = (
            (points, topology)
            if isinstance(meshes[name][0], np.ndarray)
            else (points.tolist(), topology.tolist())
        )


def cut_access_surfaces(meshes, materials, cuts, support, routes, bridges):
    """Open passages without transferring pavement between floors."""
    for name in materials:
        if name not in meshes or not len(meshes[name][1]):
            continue
        vertices, faces = meshes[name]
        if name in SOIL_MATERIALS:
            for cut in cuts:
                vertices, faces = cut.subtract(vertices, faces)
        else:
            vertices, faces, parents = cut_indexed_surface(vertices, faces, cuts)
            _remap_pavement(name, parents, support, routes, bridges)
        meshes[name] = vertices.tolist(), faces.tolist()


def _remap_pavement(name, parents, support, routes, bridges):
    def moved(section):
        start, stop = parents.searchsorted([section.start, section.stop])
        return slice(int(start), int(stop))

    ground = support.ground_pavement_faces
    if name in ground:
        ground[name] = tuple(map(moved, ground[name]))
    raised = support.raised_pavement_faces
    if name in raised:
        raised[name] = moved(raised[name])
    for deck in (*support.deck_faces, *bridges):
        if name in deck.faces:
            deck.faces[name] = moved(deck.faces[name])
    for i, route in enumerate(routes):
        if route.material == name:
            routes[i] = replace(route, faces=moved(route.faces))
    support.suspended_route_decks = tuple(
        replace(deck, faces=moved(deck.faces)) if deck.material == name else deck
        for deck in support.suspended_route_decks
    )
