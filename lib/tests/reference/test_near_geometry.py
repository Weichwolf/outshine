"""Travel selects cells and triangle ranges from resident mesh buffers."""

import unittest
from contextlib import ExitStack
from types import SimpleNamespace

import numpy as np
from outshine.rendering.glsl import shader
from outshine.rendering.image import gl_context
from outshine.rendering.near_geometry import (
    NearGeometry,
    NearMaterial,
    _cell_order,
    cluster_leaves,
)
from outshine.rendering.panorama import SHADERS
from outshine.rendering.shoot_impostors import ShootImpostors, ShootLevels
from outshine.rendering.view_instances import PART_CORNERS, placed_bounds
from outshine.vegetation import Blade
from outshine.vegetation.open_ground import small_shoot
from outshine.vegetation.understory import fern


class LeafPackingTest(unittest.TestCase):
    def test_adjacent_ground_cells_share_a_run_across_row_boundaries(self):
        x, y, z = np.mgrid[-4:4, -5:3, -1:2]
        cells = np.stack((x, y, z), axis=-1).reshape(-1, 3)
        cells = np.repeat(cells[::-1], 2, axis=0)
        order = _cell_order(cells)
        stacks = cells[order].reshape(-1, 6, 3)
        np.testing.assert_array_equal(np.ptp(stacks[:, :, :2], axis=1), 0)
        np.testing.assert_array_equal(stacks[0, :, 2], [-1, -1, 0, 0, 1, 1])
        np.testing.assert_array_equal(order[1::2], order[::2] + 1)
        steps = np.diff(stacks[:, 0, :2], axis=0)
        np.testing.assert_array_equal(np.abs(steps).sum(axis=1), 1)

    def test_interleaved_branches_keep_each_blade_and_tighten_bounds(self):
        blade = Blade(petiole=.01, base_fill=.4).mesh(4, 1)
        n = len(blade["vertices"])
        count = 2 * (PART_CORNERS // 12)
        offsets = np.zeros((count, 1, 3))
        offsets[1::2, :, 0] = 8.
        offsets[:, :, 2] = np.arange(count)[:, None] / count
        vertices = (blade["vertices"] + offsets).reshape(-1, 3)
        faces = (blade["faces"] + n * np.arange(count)[:, None, None]).reshape(-1, 3)
        blocks = cluster_leaves(vertices, faces).reshape(count, n, 3)
        self.assertLess(np.ptp(blocks[:count // 2, :, 0]), 1.)
        self.assertLess(np.ptp(blocks[count // 2:, :, 0]), 1.)
        restored = blocks[np.argsort(blocks[:, 0, 2])]
        np.testing.assert_array_equal(restored.reshape(-1, 3), vertices)
        # A clipped blade invalidates the whole fixed-stride layout.
        self.assertIs(cluster_leaves(vertices, faces[:-1]), vertices)


class NearbyGeometryTest(unittest.TestCase):
    def setUp(self):
        try:
            self.ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - drivers report different context errors
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(self.ctx.release)
        self.stack = self.enterContext(ExitStack())
        self.program = self._own(self.ctx.program(
            vertex_shader=(SHADERS / "near_surface.vert").read_text(),
            fragment_shader=shader(SHADERS / "near_surface.frag"),
        ))
        self._own(self.ctx.texture((1, 1), 4, bytes(4))).use(0)
        self.frame = self._own(self.ctx.simple_framebuffer((120, 60), components=4))
        self.base = np.array([[-.125, -.4, 0.], [.125, -.4, 0.], [0., .4, 0.]], dtype="f4")

    def _own(self, resource):
        self.stack.callback(resource.release)
        return resource

    def _prepare(
        self, points, faces, offsets, *, variant=None, magnification=None, name="markers", material=None, window=None,
        attributes=(),
    ):
        rows = np.array([(x, 0, 0, 0, 1) for x in offsets], dtype="f4")
        box = np.stack((points.min(axis=0), points.max(axis=0)), axis=1) if offsets == [0.] else None
        batch = SimpleNamespace(
            name=name, fixed_box=box, bounds=placed_bounds(points.min(axis=0), points.max(axis=0), rows),
            indices=self._own(self.ctx.buffer(faces)), points=self._own(self.ctx.buffer(points)),
            placements=rows, instances=self._own(self.ctx.buffer(rows)), attributes=attributes,
        )
        return NearGeometry(
            self.ctx, self.stack, self.program, [batch], {batch.indices: (points, faces)},
            material or (lambda _: NearMaterial((1., 0., 0., 0.), 0)), np.zeros(3), 2., 2.,
            variants={id(batch): variant} if variant else None, magnification=magnification, window=window,
            impostors=ShootImpostors(self.ctx, self.stack, shader) if variant else None, focal=120.,
        )

    def _draw(self, scene, x, *, span=1., height=.5):
        self.frame.use()
        self.frame.clear()
        clip = np.eye(4, dtype="f4")
        clip[0, 0] = 1. / span
        clip[0, 3] = -x / span
        eye = np.array([x, 0., height])
        self.program["viewProjection"].write(clip.T.copy())
        self.program["eye"].value = tuple(eye)
        counts = scene.submit(clip, eye)
        self.assertEqual(self.ctx.error, "GL_NO_ERROR")
        red = np.frombuffer(self.frame.read(components=1), dtype="u1").reshape(60, 120)
        return counts, red

    def test_exposed_trunks_and_facades_reuse_their_surface_texture(self):
        from outshine.rendering.travel import _material

        texture = self._own(self.ctx.texture((1, 1), 4, bytes((64, 0, 128, 128))))
        values = (
            ("detailScale", (1., 2., .01)), ("detailResponse", (1., 0., 0., 0.)),
            ("detailTint", (1., 1., 1.)), ("barkBoxBlend", .35),
        )
        neutral = self._own(self.ctx.texture((1, 1), 4, bytes(4)))
        for name in ("beech bark", "wall #adb3b6", "street base #adb3b6"):
            with self.subTest(name=name):
                material = _material(name, lambda _: (texture, values))
                scene = self._prepare(
                    self.base, np.array([[0, 1, 2]], "i4"), [0.], material=lambda _, m=material: m,
                )
                for _ in range(2):
                    neutral.use(0)
                    _, red = self._draw(scene, 0.)
                    self.assertAlmostEqual(red[30, 60], 255 * np.sqrt(material.colour[0] * 64 / 255), delta=1)

    def test_bark_variation_stays_on_the_tree_when_the_local_origin_moves(self):
        from outshine.materials.detail_coordinates import DetailFrame
        from outshine.rendering.glsl import SurfaceMaterials, _bind_detail_frame
        from outshine.rendering.travel import _material

        pattern = np.broadcast_to(np.arange(16, 240, 14, dtype="u1")[:, None, None], (16, 16, 4))
        texture = self._own(self.ctx.texture((16, 16), 4, pattern.tobytes()))
        frames = []
        for x in (0., 1.):
            frame = DetailFrame(np.array([1.e6 - x, 2.e6, 0.]), np.ones(3))
            world = SimpleNamespace(detail_frame=frame, weather_state=None, exterior_entrance_light_level=1.)
            materials = SurfaceMaterials(self.ctx, self.program, {}, {}, world, None)
            materials.texture = lambda _: texture
            _bind_detail_frame(self.program, frame)
            scene = self._prepare(
                self.base, np.array([[0, 1, 2]], "i4"), [x], name="redwood bark",
                material=lambda batch, detail=materials.travel_detail: _material(batch.name, detail),
            )
            _, red = self._draw(scene, x)
            frames.append(red)
        self.assertGreater(len(np.unique(frames[0])), 3)
        np.testing.assert_allclose(*frames, atol=1)

    def test_wheel_tracks_and_rain_change_the_paving_reflection(self):
        from outshine.materials.mineral_finishes import ASPHALT_POLISH
        from outshine.materials.pavement_rain import (
            PAVEMENT_DRY,
            wet_pavement_roughness,
        )
        from outshine.rendering.travel import _material

        texture = self._own(self.ctx.texture((1, 1), 4, bytes((255, 204, 128, 128))))
        values = (
            ("detailScale", (1., 2., 0.)), ("detailResponse", (1., 0., 0., 0.)),
            ("detailTint", (1., 1., 1.)), ("asphaltPolish", ASPHALT_POLISH),
        )

        def sample(wear, moisture):
            blend = self._own(self.ctx.buffer(np.array([(0., wear, 0.)] * 3, "f4")))
            material = _material("road", lambda _: (texture, values), moisture)
            scene = self._prepare(
                self.base, np.array([[0, 1, 2]], "i4"), [0.], material=lambda _: material,
                attributes=((blend, "3f", "groundBlend"),),
            )
            self._draw(scene, 0.)
            return np.asarray(tuple(self.frame.read(viewport=(60, 30, 1, 1), components=4))) / 255.

        dry = sample(0., PAVEMENT_DRY)
        polished = sample(1., PAVEMENT_DRY)
        wet = sample(1., (.52, 1.))
        self.assertGreater(dry[0], polished[0])
        self.assertGreater(polished[0], wet[0])
        self.assertAlmostEqual(dry[3] - polished[3], ASPHALT_POLISH[1], delta=1 / 255.)
        self.assertAlmostEqual(wet[3], wet_pavement_roughness("road"), delta=1 / 255.)

    def test_return_to_a_cell_after_looking_past_a_gap(self):
        scene = self._prepare(self.base, np.array([[0, 1, 2]], "i4"), [2., 100., -2., 0.])
        for x in (0., 2., -2., 0.):
            counts, red = self._draw(scene, x)
            self.assertEqual(counts, (1, 1))
            self.assertEqual(red[30, 60], 255)
        self.assertLess(scene.bytes, 4 * 20)

    def test_approaching_fine_cover_revisits_only_magnified_cells(self):
        scene = self._prepare(
            self.base, np.array([[0, 1, 2]], "i4"), [-7., -5., 0., 5., 7.], magnification=1.5,
        )
        # From x=2 the patch at x=5 grows by 5/3, the one at x=7 by 7/5.
        # Both and their opposite-side counterparts fit in the frame.
        for eye, visible in ((0, [0]), (2, [0, 5]), (-2, [-5, 0]), (0, [0])):
            (_, count), red = self._draw(scene, eye, span=10.)
            self.assertEqual(count, len(visible))
            for x in visible:
                self.assertEqual(red[22, 60 + (x - eye) * 6], 255)

    def test_return_to_last_partial_index_block_of_a_template(self):
        points = np.concatenate((self.base, self.base + np.float32([6., 0., 0.])))
        faces = np.array([[3, 4, 5]] * (PART_CORNERS // 3) + [[0, 1, 2]], "i4")
        scene = self._prepare(points, faces, [0., -6.])
        counts, red = self._draw(scene, 0.)
        self.assertEqual(counts, (2, 1 + PART_CORNERS // 3))
        self.assertEqual(red[30, 60], 255)
        self.assertEqual(scene.bytes, 0)

    def test_skip_empty_terrain_ring_but_keep_a_crossing_with_all_vertices_outside(self):
        points = np.concatenate((self.base - [8., 0., 0.], self.base + [8., 0., 0.], [[0., 9., 0.]])).astype("f4")
        faces = np.array([[0, 1, 2], [3, 4, 5]] * (PART_CORNERS // 6) + [[0, 4, 6]], "i4")
        window = np.array([[-4., -4.], [4., 4.]])
        scene = self._prepare(points, faces, [0.], window=window)
        counts, red = self._draw(scene, 0.)
        self.assertEqual(counts, (1, 1))
        self.assertEqual(red[30, 60], 255)

    def test_only_one_of_two_placements_needs_the_last_block(self):
        points = np.concatenate((self.base, self.base + np.float32([3., 0., 0.])))
        faces = np.array([[0, 1, 2]] * (PART_CORNERS // 3) + [[3, 4, 5]], "i4")
        scene = self._prepare(points, faces, [1.5, -1.5])
        counts, red = self._draw(scene, 0., span=2.)
        self.assertEqual(counts, (2, 2 * PART_CORNERS // 3 + 1))
        self.assertEqual(red[30, 15], 255)
        self.assertEqual(red[30, 105], 255)

    def test_walk_towards_last_leaf_block_and_back(self):
        blade = Blade(petiole=.01, base_fill=.4, bend=0., twist=0.).mesh(5)
        vertices, faces = blade["vertices"], blade["faces"]
        count = PART_CORNERS // 12 + 1
        plants = np.tile(vertices, (count, 1)).astype("f4")
        plants[:-len(vertices), 0] -= .35
        plants[-len(vertices):, 0] += .35
        indices = faces + len(vertices) * np.arange(count, dtype="i4")[:, None, None]
        scene = self._prepare(plants, indices.reshape(-1, 3), [0.], name="shrub leaves")
        for height, triangles in ((5., 4), (.5, len(faces)), (5., 4)):
            counts, red = self._draw(scene, .35, span=.15, height=height)
            self.assertEqual(counts, (1, triangles))
            self.assertEqual(red.max(), 255)
        self.assertEqual(self._draw(scene, 0., height=5.)[0], (1, count * 4))

    def test_fern_draws_in_all_three_levels_and_returns_to_full_detail(self):
        points, faces = fern()
        reduced = small_shoot("woodland ferns", points, faces)
        levels = ShootLevels.from_template(points, reduced, 120.)
        scene = self._prepare(
            np.ascontiguousarray(points, "f4"), np.ascontiguousarray(faces, "i4"),
            [0.], variant=levels, name="woodland ferns",
        )
        for height, count in ((.5, len(faces)), (3., len(reduced.faces)), (9., 2), (.5, len(faces))):
            counts, red = self._draw(scene, 0., height=height)
            self.assertEqual(counts, (1, count))
            self.assertTrue(red.any())

    def test_move_away_from_a_shoot_and_return_without_drawing_two_levels(self):
        detailed = np.array([[0, 1, 2], [0, 2, 1]], "i4")
        levels = ShootLevels(self.base, detailed[:1], .7, 1., (0., 0., 0., .5))
        scene = self._prepare(self.base, detailed, [0., 1.5], variant=levels)
        for x in (0., .75, 1.5, 0.):
            counts, red = self._draw(scene, x)
            self.assertEqual(counts, (1, 2))
            self.assertEqual(red.max(), 255)
            if x == .75:
                # Both small placements are visible and share one instanced draw.
                self.assertEqual(red[30, 15], 255)
                self.assertEqual(red[30, 105], 255)
        for height in (5., -5.):
            counts, red = self._draw(scene, .75, height=height)
            self.assertEqual(counts, (1, 4))
            self.assertEqual(red[30, 15], 255)
            self.assertEqual(red[30, 105], 255)
            self.assertEqual(red[30, 60], 0)
        self.assertEqual(self._draw(scene, .75)[0], (1, 2))
