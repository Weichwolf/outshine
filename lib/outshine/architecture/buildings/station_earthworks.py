"""Keep excavation rights tied to the actual station earthwork triangles."""

from collections import defaultdict
from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.terrain.ground_surface import SOIL_MATERIALS


def _keys(points, faces):
    """Use all nine coordinates, including winding, without spatial rounding."""
    cells = np.ascontiguousarray(np.asarray(points, dtype=float)[faces])
    return (
        cells.reshape(-1, 9).view(np.dtype((np.void, 9 * cells.itemsize))).reshape(-1)
    )


@dataclass(frozen=True, slots=True, eq=False)
class EarthworkFaces:
    material: str
    keys: np.ndarray
    rim: shapely.Geometry | None

    @classmethod
    def record(cls, material, points, faces, *, rim=None):
        keys = _keys(points, faces)
        keys.flags.writeable = False
        return cls(material, keys, rim)


def _owned_faces(v, f, batches):
    # Ground fitting can split or reorder earlier faces. A changed triangle
    # or an ambiguous pair of coincident faces must remain in the scene.
    source, times = np.unique(np.concatenate(batches), return_counts=True)
    actual, ids, counts = np.unique(_keys(v, f), return_index=True, return_counts=True)
    return ids[(counts == 1) & np.isin(actual, source[times == 1])]


def excavate(meshes, records, cuts):
    """Clip only the recorded faces. The result has private face numbering."""
    batches = defaultdict(list)
    for item in records:
        if item.rim is None and (
            item.material not in SOIL_MATERIALS or item.material == CHANNEL_BANK
        ):
            continue
        if item.material in meshes and item.material not in meshes.surface_blends:
            batches[item.material].append(item.keys)
    candidate = MeshBuffers(meshes)
    candidate.surface_blends = meshes.surface_blends.copy()
    for name, keys in batches.items():
        v, f = meshes[name]
        ids = _owned_faces(v, f, keys)
        if not len(ids):
            continue
        points, faces = v, f[ids]
        for cut in cuts:
            points, faces = cut.subtract(points, faces)
        if points is not v:
            candidate[name] = v, np.delete(f, ids, axis=0)
            candidate.add(name, points, faces)
    return candidate
