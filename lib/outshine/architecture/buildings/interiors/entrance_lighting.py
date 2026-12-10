from dataclasses import dataclass

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.geometry.mesh_members import rectangular_member
from outshine.materials.palette import ENTRANCE_LIGHT_LENS

ENTRANCE_LIGHT_CD = 480.0
ENTRANCE_LIGHT_BEAM_DEG = 112.0
ENTRANCE_LIGHT_REACH_M = 5.5
FIXTURE_LENGTH_M = 0.46
FIXTURE_WIDTH_M = 0.21
FIXTURE_DEPTH_M = 0.045


@dataclass(frozen=True, slots=True)
class EntranceLightSeat:
    ceiling_seat: tuple[float, float, float]
    along_wall: tuple[float, float]


def install_entrance_luminaires(meshes, seats, clearances):
    positions = []
    for mounting in seats:
        seat = np.asarray(mounting.ceiling_seat)
        axis = np.r_[mounting.along_wall, 0.0]
        cross = np.array([-axis[1], axis[0], 0.0])
        centre = seat - [0.0, 0.0, FIXTURE_DEPTH_M / 2]
        half = axis * (FIXTURE_LENGTH_M / 2)
        fixture = MeshBuffers()
        rectangular_member(
            fixture,
            centre - half,
            centre + half,
            cross,
            FIXTURE_WIDTH_M,
            FIXTURE_DEPTH_M,
            "frame",
        )
        face = seat - [0.0, 0.0, FIXTURE_DEPTH_M + 0.002]
        lens_u = axis * (FIXTURE_LENGTH_M / 2 - 0.025)
        lens_v = cross * (FIXTURE_WIDTH_M / 2 - 0.018)
        pane = np.array(
            [
                face - lens_u - lens_v,
                face - lens_u + lens_v,
                face + lens_u + lens_v,
                face + lens_u - lens_v,
            ]
        )
        fixture.add(ENTRANCE_LIGHT_LENS, pane, [(0, 1, 2), (0, 2, 3)])
        if any(
            cut.intersects_surface(np.asarray(vertices), np.asarray(faces))
            for cut in clearances
            for vertices, faces in fixture.values()
        ):
            continue
        for material, (vertices, faces) in fixture.items():
            meshes.add(material, vertices, faces)
        positions.append(tuple(face - [0.0, 0.0, 0.016]))
    return tuple(positions)
