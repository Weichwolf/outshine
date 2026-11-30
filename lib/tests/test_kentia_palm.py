import unittest

import numpy as np
from outshine.vegetation.plants.howea.forsteriana import (
    PINNAE,
    SCARS,
    STIPE,
    TAXON_ID,
    VARIANTS,
    kentia_palm,
)
from outshine.vegetation.species_catalog import load_species_catalog


class KentiaPalmTest(unittest.TestCase):
    def test_inventory_dimensions_and_lods(self):
        for variant in range(VARIANTS):
            for height, canopy, diameter in ((4, 3, 0.14), (10, 2, 0.18)):
                with self.subTest(variant=variant, height=height):
                    angle = 0.55 + variant
                    north = np.array([np.sin(angle), np.cos(angle)])
                    near = kentia_palm(variant, True, height, canopy, diameter, angle)
                    far = kentia_palm(variant, False, height, canopy, diameter, angle)
                    crown, near_faces = near[PINNAE]
                    distant, far_faces = far[PINNAE]
                    self.assertAlmostEqual(
                        np.ptp(crown[:, :2] @ north), canopy, places=5
                    )
                    self.assertAlmostEqual(float(crown[:, 2].max()), height, places=5)
                    self.assertAlmostEqual(
                        float(distant[:, 2].max()), height, delta=0.05
                    )
                    self.assertAlmostEqual(
                        np.ptp(distant[:, :2] @ north), canopy, delta=0.15
                    )
                    self.assertLess(len(far_faces), len(near_faces) // 4)
                    for meshes in (near, far):
                        self.assertAlmostEqual(
                            float(meshes[STIPE][0][:, 2].min()), -0.07
                        )
                        self.assertGreater(len(meshes[SCARS][1]), 0)
                        for vertices, faces in meshes.values():
                            self.assertTrue(np.isfinite(vertices).all())
                            triangles = vertices[faces]
                            areas = np.cross(
                                triangles[:, 1] - triangles[:, 0],
                                triangles[:, 2] - triangles[:, 0],
                            )
                            self.assertTrue((np.linalg.norm(areas, axis=1) > 0).all())

    def test_introduced_planting_does_not_extend_native_range(self):
        catalog = load_species_catalog()
        species = catalog.records[TAXON_ID]
        self.assertEqual(species["scientific_name"], "Howea forsteriana")
        self.assertIn(TAXON_ID, catalog.candidate_ids(("NFK",)))
        self.assertNotIn(TAXON_ID, catalog.candidate_ids(("NSW",)))


if __name__ == "__main__":
    unittest.main()
