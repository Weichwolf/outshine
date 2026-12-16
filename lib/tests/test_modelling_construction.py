"""Construction boundaries for procedural and imported geometry."""

import hashlib
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import shapely
from outshine.architecture.buildings.modelling import Asset, Part, Shape
from outshine.architecture.buildings.modelling.wire import Edge


class ShapeConstruction(unittest.TestCase):
    def test_swept_edges_and_split_solids_retain_shape_operations(self):
        edge = Shape.from_edges(
            [(0, 0, 0), (3, 0, 0)], [Edge((0, 1))], [(0, 1, 0)]
        )
        wall = edge.extrude(2)
        self.assertIsInstance(wall, Shape)
        np.testing.assert_allclose(wall.emit()["vertices"].max(axis=0), [3, 2, 0])
        body = Shape.from_polygon(shapely.box(0, 0, 6, 4)).extrude(2)
        left, right = body.split("x", Part(3), Part(3))
        for part in (left, right):
            self.assertIsInstance(part, Shape)
            self.assertIsInstance(part.insert(Asset.from_shape(wall)), Shape)

    @unittest.skipUnless(find_spec("trimesh"), "requires the assets extra")
    def test_obj_provenance_survives_axis_conversion(self):
        data = b"v 0 0 0\nv 2 0 0\nv 0 0 3\nf 1 3 2\n"
        with TemporaryDirectory() as folder:
            path = Path(folder) / "panel.obj"
            path.write_bytes(data)
            flat = Asset.from_file(path)
            upright = Asset.from_file(path, name="wall", up_axis="zUp")
        self.assertEqual((flat.name, upright.name), ("panel", "wall"))
        self.assertEqual(flat.import_info, upright.import_info)
        self.assertEqual(flat.import_info.sha256, hashlib.sha256(data).hexdigest())
        self.assertEqual(flat.geometry.reference_size, (2, 0, 3))
        self.assertEqual(upright.geometry.reference_size, (2, 3, 0))
