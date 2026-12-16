import unittest

import numpy as np
from outshine.architecture.buildings.balconies import BalconyPlan
from outshine.architecture.buildings.balcony_bays import privacy_screen
from outshine.architecture.buildings.balcony_planters import DEPTH
from outshine.architecture.buildings.balcony_seating import seating


class BalconySeating(unittest.TestCase):
    def test_fit_to_sliding_door_fins_and_troughs(self):
        for width, counts in ((2.4, {0}), (2.72, {0, 1}), (3.2, {0, 1, 2})):
            plan = BalconyPlan(width)
            fin = privacy_screen(plan, 3.2, 1)
            limit = fin[0][:, 0].min() if fin is not None else width / 2 - plan.guard_m
            seen = set()
            for row in range(32):
                parts = list(seating(plan, 5, 3, row, (0, -1)))
                frames = [v for name, v, _ in parts if name == "ivory enamel"]
                seen.add(len(frames))
                for frame in frames:
                    feet = frame[frame[:, 1] == 0]
                    self.assertEqual(len(feet), 16)
                    self.assertGreater(np.ptp(feet[:, 2]), 0.45)
                    self.assertGreater(np.ptp(feet[:, 0]), 0.40)
                for _, points, _ in parts:
                    along, up, out = points.T
                    self.assertGreaterEqual(up.min(), 0)
                    self.assertGreater(out.min(), 0)
                    self.assertLess(out.max(), plan.depth_m - plan.guard_m - DEPTH)
                    self.assertLess(abs(along).max(), limit)
                    self.assertGreaterEqual(
                        abs(along).min(), 0.6 if len(frames) == 2 else 0.5
                    )
            self.assertEqual(seen, counts)

    def test_mirrored_frames_and_canvas_keep_outward_faces(self):
        for row in range(32):
            for _, points, indices in seating(BalconyPlan(3.2), 1, 2, row, (1, 0)):
                a, b, c = points[indices].transpose(1, 0, 2)
                volumes = (
                    np.einsum("ij,ij->i", a, np.cross(b, c)).reshape(-1, 12).sum(axis=1)
                )
                self.assertTrue(np.all(volumes > 0))
