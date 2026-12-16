"""Read station turns from the finished wall triangles, in both directions."""

import unittest

import numpy as np
import shapely
from outshine.architecture.buildings.station_wayfinding import signed_station_walls
from outshine.architecture.site_plan import ArchitecturePlan
from outshine.materials.palette import STATION_SIGN_DIFFUSER, surface_emission
from outshine.world.geometry_products import LocalGeometry
from outshine.world.mesh import assemble

from .test_platform_underpass import station
from .test_station_branches import fit, scene


def area(cells):
    a, b, c = cells.transpose(1, 0, 2)
    return np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2


def read_walls(world):
    groups = {}
    for name, vertices, faces in world.material_surfaces():
        if name.partition(" #")[0] in {
            "station wall panel",
            "green enamel",
            STATION_SIGN_DIFFUSER,
        }:
            groups.setdefault(name, []).append(vertices[faces])
    return {name: np.concatenate(cells) for name, cells in groups.items()}


class StationWayfinding(unittest.TestCase):
    def test_signs_face_inwards_and_point_to_both_stairs(self):
        world = assemble(station(), 50)
        vertices, faces = world["station wall panel"]
        original = vertices[faces].copy()
        draws = read_walls(world)
        np.testing.assert_array_equal(vertices[faces], original)
        self.assertAlmostEqual(
            sum(area(cells) for cells in draws.values()), area(original)
        )
        plan = world.architecture.platform_underpass
        icons = draws[STATION_SIGN_DIFFUSER]
        self.assertGreater(min(surface_emission(STATION_SIGN_DIFFUSER)), 0)
        for stair in plan.stairs:
            low, high = stair.ports
            along = np.subtract(high.point, low.point)
            along /= np.linalg.norm(along)
            outside = max(low.edge, key=lambda p: abs(p[0]))
            inward = np.subtract(low.point, outside)
            delta = icons[:, :, :2] - outside
            on_wall = (np.abs(delta @ inward) < 2e-6).all(axis=1)
            a, b, c = icons[on_wall].transpose(1, 0, 2)
            self.assertTrue((np.cross(b - a, c - a)[:, :2] @ inward > 0).all())
            symbols = shapely.union_all(
                shapely.polygons(
                    np.stack(
                        (delta[on_wall] @ along, icons[on_wall, :, 2] - low.elevation),
                        axis=2,
                    )
                )
            )
            # The point of the arrow faces the opening. The opposite end
            # of the shaft is narrow and the stairs rise towards the tip.
            self.assertTrue(symbols.contains(shapely.Point(-1.44, 1.53)))
            self.assertTrue(symbols.contains(shapely.Point(-1.60, 1.65)))
            self.assertFalse(symbols.contains(shapely.Point(-1.88, 1.65)))
            self.assertTrue(symbols.contains(shapely.Point(-2.51, 1.33)))
            self.assertTrue(symbols.contains(shapely.Point(-2.13, 1.72)))

    def test_lining_covers_both_runs_up_to_the_openings(self):
        world = assemble(station(), 50)
        plan = world.architecture.platform_underpass
        walls = read_walls(world)
        lined = np.concatenate(
            [v for k, v in walls.items() if k.startswith("station wall panel #")]
        )
        # Inner and outer offsets cancel across the two turns.
        start, end = np.asarray(plan.axis.coords)[1:3]
        self.assertAlmostEqual(area(lined), 2 * (end[0] - start[0]) * 2.5)
        a, b, c = lined.transpose(1, 0, 2)
        inward = start[1] - a[:, 1]
        self.assertTrue((np.cross(b - a, c - a)[:, 1] * inward > 0).all())
        # Both continuous strips end only at the physical openings.
        for low, high in ((0, 0.12), (0.82, 0.85)):
            strips = [
                t
                for k, t in walls.items()
                if k.startswith("station wall panel #")
                and np.isclose(t[:, :, 2].min(), plan.floor + low)
                and np.isclose(t[:, :, 2].max(), plan.floor + high)
            ]
            (strip,) = strips
            self.assertAlmostEqual(area(strip), 2 * (end[0] - start[0]) * (high - low))

        # At the centre of the passage both courses have a joint on both
        # walls, even where the original triangle edges split the joint.
        for side in (-1, 1):
            side_wall = lined[(lined[:, 0, 1] - start[1]) * side > 0]
            for height in (0.5, 1.5):
                z = side_wall[:, :, 2] - plan.floor
                section = side_wall[(z.min(axis=1) < height) & (z.max(axis=1) > height)]
                x = section[:, :, 0]
                self.assertAlmostEqual(x.min(), -x.max())
                self.assertAlmostEqual(abs(x[abs(x) < 0.02]).max(), 0.01)

    def test_short_return_gets_only_the_chevron_and_never_marks_a_gap(self):
        revision = fit(*scene())
        architecture = ArchitecturePlan().with_access(revision.access)
        (gallery,) = architecture.station_concourses
        (branch,) = gallery.branches
        low, high = branch.stair.ports
        along = np.subtract(high.point, low.point)
        along /= np.linalg.norm(along)
        corner = low.edge[0]
        edge = np.stack([corner - 0.35 * along, corner])
        vertices = np.c_[np.vstack([edge, edge]), [0, 0, 2.5, 2.5]]
        faces = np.array([[0, 1, 2], [2, 1, 3]])
        inward = np.subtract(low.point, corner)
        if along[::-1] * [1, -1] @ inward < 0:
            faces = faces[:, ::-1]
        draws = list(signed_station_walls(vertices, faces, architecture))
        (icon,) = [v[f] for name, v, f in draws if name == STATION_SIGN_DIFFUSER]
        self.assertLess(np.ptp(icon[:, :, 2]), 0.35)
        self.assertAlmostEqual(sum(area(v[f]) for _, v, f in draws), 0.35 * 2.5)
        for remaining in (faces[:1], faces[1:], faces[:, ::-1]):
            (wall,) = signed_station_walls(vertices, remaining, architecture)
            np.testing.assert_array_equal(wall[2], remaining)

    def test_unselected_stairs_leave_the_wall_intact(self):
        revision = fit(*scene())
        architecture = ArchitecturePlan().with_access(revision.access)
        vertices, faces = revision.meshes["station wall panel"]
        world = LocalGeometry(revision.meshes, architecture)
        walls = read_walls(world)
        self.assertIn("green enamel", walls)
        self.assertTrue(any(k.startswith("station wall panel #") for k in walls))
        self.assertAlmostEqual(
            sum(area(t) for t in walls.values()), area(vertices[faces])
        )
        (wall,) = signed_station_walls(vertices, faces, ArchitecturePlan())
        np.testing.assert_array_equal(wall[2], faces)
