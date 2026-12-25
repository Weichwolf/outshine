"""Exercise horizon demand with the production vertex and logarithmic depth paths."""

import unittest
from contextlib import ExitStack
from types import SimpleNamespace

import numpy as np
from outshine.rendering.image import gl_context
from outshine.rendering.water_reflection import ReflectionPlane


class HorizonVisibilityTest(unittest.TestCase):
    def test_track_probes_enclose_slopes_and_slivers_and_defer_near_clip(self):
        from outshine.rendering.track_visibility import near_clip_bounds, track_probe
        from scipy.spatial import ConvexHull

        vertices = np.array([
            [100., 200., 10.], [101., 201., 12.], [102., 200., 11.], [101., 200., 10.5],
        ])
        faces = np.array([[0, 1, 2], [0, 3, 2]])
        points, quads = track_probe(vertices, faces, [])
        self.assertEqual(quads.shape, (12, 4))
        for panel, sides in zip(vertices[faces], quads.reshape(-1, 6, 4), strict=True):
            hull = ConvexHull(points[sides.ravel()])
            distances = panel @ hull.equations[:, :3].T + hull.equations[:, 3]
            self.assertLess(distances.max(), -.0049)

        # The near plane intersects the mesh only through the mirror.
        mirror = SimpleNamespace(mirror=lambda: np.array([
            [1., 0., 0., -100.], [0., 1., 0., -200.],
            [0., 0., 1., -11.], [0., 0., 0., 1.],
        ]))
        bounds = near_clip_bounds(np.eye(4), None, None, (mirror,))
        self.assertIsNotNone(track_probe(vertices, faces, bounds[:1]))
        self.assertIsNone(track_probe(vertices, faces, bounds))

    def test_water_capture_requires_a_receiver_or_incomplete_visibility(self):
        from outshine.rendering.glsl import needs_water_capture

        def needed(*names, known=True, submerged=None, film=False):
            return needs_water_capture(
                [SimpleNamespace(name=n) for n in names], known_views=known,
                submerged=submerged, shore=SimpleNamespace(has_film=film),
            )

        self.assertFalse(needed("ground", "stone"))
        self.assertTrue(needed("water"))
        self.assertTrue(needed("regional water"))
        self.assertTrue(needed("ground", known=False))
        self.assertTrue(needed("ground", submerged=object()))
        self.assertTrue(needed("ground", film=True))

    def test_occluders_ties_and_indirect_views(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")

        with context as ctx, ExitStack() as stack:
            program = ctx.program(
                vertex_shader=glsl.shader(glsl.HERE / "reference.vert"),
                fragment_shader=glsl.shader(glsl.HERE / "reference.frag"),
            )
            stack.callback(program.release)
            for texture in glsl.bind_surface_defaults(ctx, program):
                stack.callback(texture.release)
            sky = ctx.texture_array((1, 1, 1), 4)
            stack.callback(sky.release)
            sky.use(10)
            program["waterSky"].value = 10
            target = ctx.simple_framebuffer((96, 64))
            stack.callback(target.release)
            target.use()
            view = SimpleNamespace(eye=np.zeros(3), look=np.array([0., 1., 0.]), focal=720.)
            camera, _, _ = glsl.projection(view)
            rear = glsl.reverse_projection(camera, view.eye)
            mirror = ReflectionPlane(0., np.array([0., -1., 0.]), 0.)

            def panel(name, y, *, x=0., width=2.):
                height = max(2., abs(y) * .4)
                points = [(x + u * width, y, v * height) for u, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                batch = glsl.upload(ctx, program, name, points, [(0, 1, 2, 3)], [(0, 0, 0, 0, 1)])
                stack.callback(batch.release)
                return batch

            def demand(*batches, wide=None, reverse=None, mirrors=(), hidden=None):
                result = glsl.cover_demand(
                    ctx, program, target, batches, camera, wide, reverse, mirrors, None, view.eye,
                    hidden=hidden,
                )
                self.assertEqual(program["regionalLimits"].value, (0., 0.))
                self.assertEqual(ctx.error, "GL_NO_ERROR")
                self.assertIs(ctx.fbo, target)
                self.assertFalse(program["reflectionCapture"].value)
                self.assertEqual(program["glazingPass"].value, 0)
                return result

            def visible(*args, **kwargs):
                return demand(*args, **kwargs)[0]

            near = panel("ground", 2.)
            far = panel("ground", 2000., width=1500.)
            self.assertEqual(demand(near, far)[1], glsl.RegionalWindow(512., 32))
            self.assertIsNone(demand(far)[1])
            self.assertIsNone(demand(near, panel("grass", -2000., width=1500.), reverse=rear)[1])
            # Every point is inside the receiver square. A coarse projection
            # still needs distant texels for the mip filter.
            local = panel("ground", 900., width=1000.)
            self.assertEqual(demand(local)[1], glsl.RegionalWindow(1024., 64))
            behind_local = panel("grass", -900., width=1000.)
            self.assertEqual(demand(near, behind_local, reverse=rear)[1], demand(local)[1])
            # A quarter-width probe has a 13.5 px focal length. At 900 m
            # each horizontal pixel spans 200, 1200 or 1667 m respectively.
            for scale, window in (
                (3, glsl.RegionalWindow(1024., 64)),
                (18, glsl.RegionalWindow(1024., 128)),
                (25, None),
            ):
                coarse = camera.copy()
                coarse[0] /= scale
                self.assertEqual(demand(local, wide=coarse)[1], window)
            distant = panel("distant terrain", 5.)
            self.assertTrue(visible(distant))
            self.assertFalse(visible(distant, panel("ground", 2.)))
            self.assertTrue(visible(panel("ground", 5.), distant))
            self.assertTrue(visible(distant, panel(glsl.WINDOW_GLAZING, 2.)))
            side = panel("distant terrain", 5., x=6., width=0.5)
            wide = camera.copy()
            wide[:2] /= 2
            self.assertFalse(visible(side))
            self.assertTrue(visible(side, wide=wide))
            behind = panel("distant terrain", -5.)
            self.assertFalse(visible(behind))
            self.assertTrue(visible(behind, reverse=rear))
            self.assertTrue(visible(behind, panel("regional water", -2.), mirrors=(mirror,)))
            self.assertFalse(visible(behind, panel("ground", -2.), mirrors=(mirror,)))

            def needs_blend(candidate, *others, **views):
                hidden = {id(candidate): candidate}
                demand(candidate, *others, hidden=hidden, **views)
                return not hidden

            self.assertFalse(needs_blend(far, near))
            self.assertTrue(needs_blend(near, panel("ground", 2.)))
            self.assertTrue(needs_blend(near, panel(glsl.WINDOW_GLAZING, 1.)))
            self.assertFalse(needs_blend(panel("ground", 5., x=6., width=.5)))
            self.assertTrue(needs_blend(panel("ground", 5., x=6., width=.5), wide=wide))
            # A visible horizon in the first pass cannot end the search.
            back = panel("ground", -5.)
            self.assertFalse(needs_blend(back, distant))
            self.assertTrue(needs_blend(back, distant, reverse=rear))
            self.assertTrue(needs_blend(back, panel("regional water", -2.), mirrors=(mirror,)))
            self.assertFalse(needs_blend(back, panel("ground", -2.), mirrors=(mirror,)))

            # Water never appears in the mirror capture itself. Its probe
            # must neither request material nor hide the reflected wall.
            water = panel("regional water", -2.)
            wall = panel("regional walls", -5.)
            road = panel("road", 5.)
            tie = panel("grass", 2.)
            candidates = (near, water, wall, road, tie)
            hidden = {id(batch): batch for batch in candidates}
            demand(*candidates, mirrors=(mirror,), hidden=hidden)
            self.assertEqual(set(hidden), {id(water), id(road)})
            self.assertTrue(glsl.casts_opaque_shadow(road))
            hidden = {id(batch): batch for batch in candidates}
            demand(*candidates, reverse=rear, hidden=hidden)
            self.assertEqual(set(hidden), {id(wall), id(road)})

            def resolve(ys, *occluders, reverse=None, mirrors=(), known=True):
                roads, tracks, built = [], {}, []
                for y in ys:
                    vertices = np.array([[-1., y, -1.], [1., y, -1.], [1., y, 1.], [-1., y, 1.]])
                    faces = np.array([[0, 1, 2, 3]])
                    batch = glsl.upload(ctx, program, "unpaved road", vertices, faces, [(0, 0, 0, 0, 1)])
                    roads.append(batch)

                    def finish(y=y, points=vertices, cells=faces, *, visible, hidden):
                        if visible is not None:
                            self.assertTrue(any(v is points and f is cells for v, f in visible))
                        built.append(y)
                        yield glsl.NATIVE_ROAD, points, cells, np.ones(4, dtype="f4")

                    tracks[id(batch)] = vertices, faces, finish
                views = (camera, None, reverse, mirrors, None, view.eye) if known else None
                result = glsl.finish_tracks(ctx, program, target, [*roads, *occluders], tracks, views)
                for batch in result[:len(roads)]:
                    stack.callback(batch.release)
                    self.assertTrue(glsl.casts_opaque_shadow(batch))
                self.assertEqual(ctx.error, "GL_NO_ERROR")
                self.assertIs(ctx.fbo, target)
                return built

            self.assertEqual(resolve([5.], near), [])
            self.assertEqual(resolve([5.], near, known=False), [5.])
            # Probes cannot hide one another, and indirect views need the same tread.
            self.assertEqual(resolve([5., 8.]), [5., 8.])
            self.assertEqual(resolve([-5.]), [])
            self.assertEqual(resolve([-5.], reverse=rear), [-5.])
            self.assertEqual(resolve([-5.], mirrors=(mirror,)), [-5.])
            self.assertEqual(resolve([2.], near), [2.])
            self.assertTrue(visible(distant))
            self.assertFalse(visible(distant, near))

            # Disconnected sections share one upload. The reverse view
            # needs the rear section even though the primary camera misses it.
            for reverse in (None, rear):
                points = np.array([
                    [x, y, z] for y in (100., -100.) for x in np.arange(-4., 5.) for z in (-5., 5.)
                ])
                cells = np.array([[i, i+2, i+3, i+1] for i in range(0, 34, 2) if i != 16])
                road = glsl.upload(ctx, program, "unpaved road", points, cells, [(0, 0, 0, 0, 1)])

                def build(*, visible, hidden, points=points, cells=cells, reverse=reverse):
                    if reverse is None:
                        np.testing.assert_array_equal(hidden, np.arange(16) >= 8)
                        np.testing.assert_array_equal(visible[0][1], cells[:8])
                    else:
                        self.assertIsNone(hidden)
                        self.assertIsNone(visible)
                    yield "unpaved road", points, cells, None

                views = camera, None, reverse, (), None, view.eye
                tracks = {id(road): (points, cells, build)}
                [resolved] = glsl.finish_tracks(ctx, program, target, [road], tracks, views)
                stack.callback(resolved.release)
                self.assertIsNot(resolved, road)

            # Hidden geometry remains a caster and never requests material data.
            draws = [near, far]
            weights = np.arange(12, dtype="f4").reshape(4, 3)
            pending = {id(near): "near", id(far): "far"}

            def sample(visible):
                self.assertEqual(visible, {0: "near"})
                yield 0, weights

            glsl.bind_visible_floor(ctx, program, draws, pending, pending, self.fail)
            glsl.bind_visible_floor(ctx, program, draws, pending, {id(far): far}, sample)
            blend = draws[0].vertex_buffers[-1]
            stack.callback(blend.release)
            self.assertEqual(blend.read(), weights.tobytes())
            self.assertIs(draws[1], far)
            self.assertTrue(glsl.casts_opaque_shadow(far))
            self.assertEqual(ctx.error, "GL_NO_ERROR")
