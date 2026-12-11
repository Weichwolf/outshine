"""Read and publish grades without changing raised pavement ownership."""

import numpy as np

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
