"""Keep excavation rights tied to the actual station earthwork triangles."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.materials.channel_bank import CHANNEL_BANK
from outshine.terrain.ground_surface import SOIL_MATERIALS


def _fingerprint(points, faces):
    return sha256(np.asarray(points, dtype=float)[faces].tobytes()).digest()


@dataclass(frozen=True, slots=True, eq=False)
class EarthworkFaces:
    material: str
    span: slice
    fingerprint: bytes
    rim: shapely.Geometry | None

    @classmethod
    def before_add(cls, meshes, material, points, faces, *, rim=None):
        start = len(meshes.get(material, ((), ()))[1])
        return cls(
            material,
            slice(start, start + len(faces)),
            _fingerprint(points, faces),
            rim,
        )

    def matches(self, meshes):
        if self.material not in meshes:
            return False
        v, f = meshes[self.material]
        return self.fingerprint == _fingerprint(v, f[self.span])


def excavate(meshes, records, cuts):
    """Clip only the recorded faces. The result has private face numbering."""
    spans = defaultdict(list)
    for item in records:
        if item.rim is None and (
            item.material not in SOIL_MATERIALS or item.material == CHANNEL_BANK
        ):
            continue
        if not item.matches(meshes) or item.material in meshes.surface_blends:
            raise ValueError("Changed or blended station earthwork")
        spans[item.material].append(item.span)
    candidate = MeshBuffers(meshes)
    candidate.surface_blends = meshes.surface_blends.copy()
    for name, parts in spans.items():
        v, f = meshes[name]
        selected = np.zeros(len(f), dtype=bool)
        for part in parts:
            selected[part] = True
        points, faces = v, f[selected]
        for cut in cuts:
            points, faces = cut.subtract(points, faces)
        if points is not v:
            candidate[name] = v, f[~selected]
            candidate.add(name, points, faces)
    return candidate
