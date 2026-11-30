import unittest
from functools import partial
from types import SimpleNamespace

import numpy as np
import shapely
from outshine.places.sources import covering_tiles
from outshine.terrain.open_trails import OpenTrailShoulders
from outshine.vegetation.atlas import VegetationAtlas, VegetationObservation
from outshine.vegetation.plants.quercus import rotundifolia, suber
from outshine.vegetation.wood_pasture import (
    DEHESA_UNIT,
    ROOT_MARGIN_M,
    STEM_SPACING_M,
    oak_cover,
    oak_geometry,
    pasture_sites,
)
from outshine.vegetation.wood_pasture_shrubs import shrub_layer
from scipy.spatial.distance import pdist
from shapely.geometry import LineString, box


def dehesa_atlas():
    record = VegetationObservation(
        DEHESA_UNIT,
        "Bosque Adehesado",
        0,
        40,
        canopy_taxa=((rotundifolia.TAXON_ID, 70), (suber.TAXON_ID, 20)),
    )
    atlas = SimpleNamespace(
        observations=(None, record),
        observation_indices={DEHESA_UNIT: (1,)},
        observed_cells=lambda lat, lon: (np.ones(len(lon), int), np.full(len(lon), 40)),
        land_cells=lambda lat, lon: (np.where(lat < 39.0504, 30, 40), None),
        native_mask=lambda lat, lon, taxon: (
            np.ones(len(lon), bool) if taxon == rotundifolia.TAXON_ID else lon > -6.425
        ),
    )
    atlas.observation_mask = partial(VegetationAtlas.observation_mask, atlas)
    return atlas


class WoodPastureTest(unittest.TestCase):
    def test_shrub_layer_uses_mapped_formation_coverage_and_height(self):
        def stand(formation, cover, height):
            return VegetationObservation(
                DEHESA_UNIT,
                "Bosque Adehesado",
                0,
                40,
                shrub_formation=formation,
                shrub_cover_pct=cover,
                shrub_height_dm=height,
            )

        atlas = dehesa_atlas()
        atlas.observations = (
            None,
            stand("Cantuesares (Lavandula spp.)", 20, 6),
            stand("Retamares", 10, 5),
            stand("Jarales", 50, 8),
            stand("Cantuesares (Lavandula spp.)", 15, 7),
        )
        atlas.observation_indices = {DEHESA_UNIT: (1, 2, 3, 4)}
        atlas.observed_cells = lambda lat, lon: (
            np.minimum(lon.astype(int) + 1, 4),
            np.full(len(lon), 40),
        )
        atlas.land_cells = lambda lat, lon: (np.where(lon == 3, 40, 30), None)
        atlas.native_mask = lambda lat, lon, taxon: lon != 4
        cover = SimpleNamespace(atlas=atlas, coordinates=lambda xy: xy.T)
        species, fraction, height = shrub_layer(cover, np.c_[np.arange(5), np.zeros(5)])
        np.testing.assert_array_equal(species, (0, 1, -1, -1, 0))
        np.testing.assert_allclose(fraction, (0.20, 0.10, 0, 0, 0))
        np.testing.assert_allclose(height, (0.6, 0.5, 0, 0, 0.7))

    def test_turf_varies_existing_trail_feather_and_preserves_tread(self):
        edge = LineString([(-8, 0), (8, 0)])
        shoulder = OpenTrailShoulders(edge, shapely.GeometryCollection())
        vertices = np.array([[0, 0, 0], [0, 0.40, 0], [4, 0.40, 0], [4, 0.75, 0]])
        wear = np.full(4, 0.5)
        pure = shoulder.weights(vertices, wear)
        patchy = shoulder.weights(vertices, wear, turf=np.array([1, 1, 0, 1]))
        np.testing.assert_array_equal(pure, [1, 0, 0, 0])
        self.assertGreater(patchy[1], 0.15)
        np.testing.assert_array_equal(patchy[[0, 2, 3]], [1, 0, 0])

    def test_cover_keeps_unrepresented_species_and_crop_cells_open(self):
        source = SimpleNamespace(
            lat=39.05, lon=-6.423, metres=np.array([86000, 111000])
        )
        xy = np.array([[10, 10], [-190, 10], [10, 60]])
        cover = oak_cover(dehesa_atlas(), source, xy)
        np.testing.assert_allclose(cover, ((0.28, 0.08), (0.28, 0), (0, 0)))

    def test_seed_and_form_transfer_across_edge_and_clear_mapped_surfaces(self):
        source = SimpleNamespace(
            lat=39.05, lon=-6.423, metres=np.array([86000, 111000])
        )
        receipts = [
            {"kind": "vector", "tile": tile}
            for tile in covering_tiles(source.lat, source.lon, 145, 14)
        ]
        features = [
            ("transportation", LineString([(-170, 0), (170, 0)]), {"class": "path"}),
            ("water", box(-60, -70, -35, -34), {}),
        ]
        atlas = dehesa_atlas()
        original, marks = pasture_sites(atlas, source, features, receipts, 128, 2083)
        self.assertGreater(len(original), 50)
        self.assertGreaterEqual(pdist(original).min(), STEM_SPACING_M)
        self.assertTrue((np.abs(original[:, 1]) > ROOT_MARGIN_M).all())
        self.assertFalse(shapely.intersects_xy(features[1][1], *original.T).any())
        shift = np.array([48, 0])
        moved = SimpleNamespace(
            **(vars(source) | {"lon": source.lon + shift[0] / source.metres[0]})
        )
        moved_features = [
            (layer, shapely.affinity.translate(shape, -shift[0]), tags)
            for layer, shape, tags in features
        ]
        recentered, recentered_marks = pasture_sites(
            atlas, moved, moved_features, receipts, 128, 2083
        )
        shared = np.all(np.abs(original - shift) < 110, axis=1) & np.all(
            np.abs(original) < 110, axis=1
        )
        recentered += shift
        replay = np.all(np.abs(recentered - shift) < 110, axis=1) & np.all(
            np.abs(recentered) < 110, axis=1
        )
        np.testing.assert_allclose(
            original[shared], recentered[replay], rtol=0, atol=1e-9
        )
        np.testing.assert_array_equal(marks[shared], recentered_marks[replay])

    def test_regional_forms_retain_broad_foliage_with_visible_stems(self):
        for form in range(4):
            with self.subTest(form=form):
                oak = (rotundifolia, suber)[form // 2]
                meshes = oak_geometry(form, 512)
                leaves, faces = meshes[oak.LEAVES]
                self.assertGreater(len(faces), 100)
                self.assertGreater(np.ptp(leaves, axis=0)[:2].min(), 6)
                self.assertEqual(meshes[oak.BARK][0].min(axis=0)[2], 0)
