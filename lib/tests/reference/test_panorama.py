"""Station turns sample continuous incident radiance before display mapping."""

import unittest
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
from outshine.rendering import glsl
from outshine.rendering.depth_reprojection import DepthReprojection
from outshine.rendering.glsl import projection, shader, upload
from outshine.rendering.ground_pages import PAGE_M, PAGE_SPAN, GroundWindow
from outshine.rendering.image import gl_context
from outshine.rendering.panorama import (
    PANEL_FOCAL,
    PANEL_LOOKS,
    SHADERS,
    StationPanorama,
    panorama_available,
    ray_basis,
)
from outshine.rendering.travel import Travel, _material
from outshine.world.view import direction


class PanoramaTest(unittest.TestCase):
    def test_fine_zoom_particles_and_submerged_views_keep_geometry(self):
        target = SimpleNamespace(size=(1920, 1080), height=1080)
        ctx = SimpleNamespace(info={"GL_MAX_TEXTURE_SIZE": 8192})
        world = SimpleNamespace(focal=710, weather_state=None, submerged=None)
        self.assertTrue(panorama_available(ctx, target, world))
        world.focal = 1200
        self.assertFalse(panorama_available(ctx, target, world))
        world.focal = 710
        world.weather_state = SimpleNamespace(snowfall_cm_h=2)
        self.assertFalse(panorama_available(ctx, target, world))
        world.weather_state = None
        world.submerged = object()
        self.assertFalse(panorama_available(ctx, target, world))
        world.submerged = None
        ctx.info["GL_MAX_TEXTURE_SIZE"] = 4096
        self.assertFalse(panorama_available(ctx, target, world))

    def _station(self):
        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001 - drivers report different context errors
            self.skipTest(f"GLSL unavailable: {error}")
        self.addCleanup(ctx.release)
        width, height = size = (192, 108)
        colour = ctx.texture(size, 4, dtype="f4")
        self.addCleanup(colour.release)
        depth = ctx.depth_texture(size)
        depth.compare_func = ""
        self.addCleanup(depth.release)
        target = ctx.framebuffer([colour], depth)
        self.addCleanup(target.release)
        xy = (np.moveaxis(np.indices((height, width)), 0, -1)[:, :, ::-1] + .5) * 2 / size - 1
        return ctx, target, np.dstack((xy, np.ones((height, width))))

    def test_glass_reflects_the_street_below_and_the_environment_beyond_it(self):
        ctx, target, _ = self._station()
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", "1")
        fragment = fragment.split("void main()")[0] + """
void main() {
  float rise = gl_FragCoord.x < 1. || gl_FragCoord.x > 2. ? -.5 : .5;
  vec3 point = vec3(gl_FragCoord.x < 2. ? 0. : 32., 0., 1.);
  colour = vec4(paneLight(normalize(vec3(0., 1., rise)), point), 1.);
}
"""
        with ExitStack() as stack:
            def own(obj):
                stack.callback(obj.release)
                return obj

            program = own(ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment))
            screen = own(ctx.vertex_array(program, []))
            own(ctx.texture((1, 1), 4, bytes((0, 255, 0, 0)))).use(0)
            own(ctx.texture((32, 32), 4, bytes((0, 0, 255, 0)) * 32**2)).use(1)
            program["surroundings"].value = 1
            program["lookup"].write(np.eye(3, dtype="f4")[[0, 2, 1]])
            program["grid"].value = 1, 1
            program["paneSpread"].value = glsl.PANE_SPREAD
            program["groundSpan"].value = 20.
            program["reach"].value = 10.
            program["waterReach"].value = 20.
            target.use()
            screen.render(vertices=3)
            pixels = target.read(viewport=(0, 0, 3, 1), components=3, dtype="f4")
            np.testing.assert_allclose(np.frombuffer(pixels, "f4"), [0, 1, 0, 0, 0, 1, 0, 0, 1], atol=1e-6)

    def test_newly_exposed_ground_crosses_a_cloud_shadow_in_world_space(self):
        ctx, target, _ = self._station()
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", "1")
        fragment = fragment.split("void main()")[0] + """
void main() {
  vec3 point = eye + vec3(gl_FragCoord.x - 1., 0., -2.);
  colour = vec4(transmittedSun(point), 1.);
}
"""
        program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
        self.addCleanup(program.release)
        screen = ctx.vertex_array(program, [])
        self.addCleanup(screen.release)
        clouds = ctx.texture((2, 1), 1, np.array([.125, 1.], "f4"), dtype="f4")
        self.addCleanup(clouds.release)
        program["cloudSunMap"].value = 11
        program["cloudSunMapScale"].value = .5
        program["cloudSunMapOrigin"].value = (10., 8., 0.)
        program["cloudSunMapBounds"].value = ((100., 250.), (0., 0.), (0., 0.))
        program["cloudSunMapBands"].value = 1
        program["directSunRadiance"].value = (4., 2., 1.)
        program["sun"].value = (0., 0., 1.)
        program["eye"].value = (10., 8., 2.)
        target.use()
        clouds.use(11)
        screen.render(vertices=3)
        pixels = target.read(viewport=(0, 0, 2, 1), components=3, dtype="f4")
        np.testing.assert_allclose(np.frombuffer(pixels, "f4"), [.5, .25, .125, 4., 2., 1.], atol=1e-6)

    def test_trunk_edge_never_borrows_a_depth_between_bark_and_background(self):
        ctx, target, _ = self._station()
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", "1")
        fragment = fragment.split("void main()")[0] + """
void main() {
  colour = capturedLight(vec3(0., 0., gl_FragCoord.x < 1. ? 1. : 2.));
}
"""
        program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
        self.addCleanup(program.release)
        screen = ctx.vertex_array(program, [])
        self.addCleanup(screen.release)
        panel = ctx.texture((2, 1), 4, np.array([[1., 0., 0., 1.5], [0., 1., 0., .5]], "f4"), dtype="f4")
        self.addCleanup(panel.release)
        program["grid"].value = (1, 1)
        program["lookup"].write(np.eye(3, dtype="f4"))
        target.use()
        panel.use(0)
        screen.render(vertices=3)
        pixels = target.read(viewport=(0, 0, 2, 1), components=4, dtype="f4")
        np.testing.assert_allclose(np.frombuffer(pixels, "f4"), [0., 0., 0., 0., 0., 1., 0., .5], atol=1e-6)

    def test_passing_a_corner_exposes_the_shell_without_exposing_bare_soil(self):
        ctx, target, _ = self._station()
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", "1")
        fragment = fragment.split("void main()")[0] + """
uniform ivec4 receivers;
void main() {
  float occlusion = gl_FragCoord.x < 1. ? 0. : 1.;
  for (int i = 0; i < 4; ++i)
    colour[i] = backgroundWeight(receivers[i], 36., occlusion);
}
"""
        program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
        self.addCleanup(program.release)
        screen = ctx.vertex_array(program, [])
        self.addCleanup(screen.release)
        names = ("wall #d6d7cc", "roof tile #935444", "forest floor", "road")
        program["receivers"].value = tuple(_material(name).family for name in names)
        program["reach"].value = 24.
        program["shellReach"].value = 48.
        target.use()
        screen.render(vertices=3)
        pixels = target.read(viewport=(0, 0, 2, 1), components=4, dtype="f4")
        np.testing.assert_allclose(np.frombuffer(pixels, "f4"), [0., 0., 1., 1., 1., 1., 1., 1.])

    def test_newly_visible_surfaces_inherit_shelter_inside_the_sky_window(self):
        ctx, target, _ = self._station()
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", "1")
        fragment = fragment.split("void main()")[0] + """
void main() {
  float x = gl_FragCoord.x < 1. ? 0. : (gl_FragCoord.x < 2. ? 10. : 20.);
  colour = vec4(skyVisibility(skyCentre + vec3(x, 0., 0.), vec3(0., 0., 1.), 0., x > 0.));
}
"""
        program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
        self.addCleanup(program.release)
        screen = ctx.vertex_array(program, [])
        self.addCleanup(screen.release)
        centre = np.array([53., -72., 1.7])
        volume = glsl.SkylightVolume(centre, (32., 64.), (8., 10.))
        world = SimpleNamespace(look=direction(0, 0))
        with patch.object(glsl, "SKYLIGHT_TILE", 8):
            maps = glsl.SkylightMaps(world, glsl.sky_depth_volume(volume, centre), 0, True)
            maps.window_key = tuple(centre)
            maps.bind_travel(program)
        depth = ctx.texture((70, 50), 1)
        self.addCleanup(depth.release)
        target.use()
        depth.use(0)
        for value, expected in ((0, .03), (255, 1.)):
            depth.write(bytes([value]) * 70 * 50)
            screen.render(vertices=3)
            first = target.read(viewport=(0, 0, 3, 1), components=1, dtype="f4")
            np.testing.assert_allclose(np.frombuffer(first, "f4"), [expected, expected, 1.], atol=1e-6)

    def test_radiance_crosses_seams_and_poles_with_the_original_camera_restored(self):
        ctx, target, pixels = self._station()
        width, height = target.size
        colour = target.color_attachments[0]
        initial = direction(35, -8)
        world = SimpleNamespace(focal=700, look=initial)

        def gradient(look):
            rays = pixels @ ray_basis(look, world.focal)
            return 2 + rays / np.linalg.norm(rays, axis=-1, keepdims=True)

        def draw(look):
            world.look = look
            target.use()
            target.clear(depth=np.log2(5.) / np.log2(240001.))
            colour.write(np.dstack((gradient(look), np.ones((height, width)))).astype("f4"))

        with ExitStack() as resources:
            panorama = StationPanorama(ctx, target, resources)
            panorama.capture(world, draw)
            self.assertIs(world.look, initial)
            self.assertEqual(world.focal, 700)
            for look in (initial, direction(45, 0), direction(135, -24), direction(9, 90), direction(60, -90)):
                panorama.project(look, world.focal)
                actual = np.frombuffer(colour.read(), dtype="f4").reshape(height, width, 4)
                np.testing.assert_allclose(actual[:, :, :3], gradient(look), atol=.004, rtol=0.)
            samples = np.frombuffer(panorama.atlas.read(), dtype="f2").reshape(
                panorama.atlas.height, panorama.atlas.width, 4,
            )
            centre = samples[height // 2::height, width // 2::width, 3].ravel()
            np.testing.assert_allclose(centre[:len(PANEL_LOOKS)], .25, rtol=.001)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_half_block_walk_keeps_the_last_verge_in_light_and_bounds_parallax(self):
        ctx, target, _ = self._station()
        world = SimpleNamespace(eye=np.array([0., 0., 1.7]), focal=700.)
        local_side = glsl.shadow_atlas_layout(resident=True)[2]["localShadowTile"][2]
        outer = glsl.LOCAL_SHADOW_SPAN[0] * local_side / glsl.LOCAL_SHADOW_RESOLUTION
        shared = glsl.LOCAL_SHADOW_SPAN[0] - 2 * glsl.LOCAL_SHADOW_OFFSET
        for padded, walk, available in ((True, 46., outer), (False, 24., shared)):
            with self.subTest(padded=padded), ExitStack() as resources:
                station = StationPanorama(ctx, target, resources)
                reach = Travel.reach_for(glsl.travel_light_width(padded))
                trip = Travel(station, resources, world, reach, [], {}, shader)
                self.assertGreaterEqual(trip.radius, walk)
                self.assertLessEqual(trip.aperture / (trip.aperture - trip.radius), 3. + 1.e-6)
                for sign in (-1, 1):
                    window = GroundWindow()
                    window.request((sign * trip.radius, 0.))
                    edge = max(abs((x + .5) * PAGE_M) for x, _ in window.missing) + .5 * PAGE_SPAN
                    self.assertLessEqual(edge, .5 * min(available, trip.span))

    def test_walking_past_a_corner_reveals_the_lens_and_a_lit_wall(self):
        from outshine import Spotlight
        from outshine.materials.palette import TUNNEL_LIGHT_LENS, surface_emission

        ctx, target, _ = self._station()
        world = SimpleNamespace(
            eye=np.array([-3., 0., 1.7]), look=direction(0., 0.), focal=700.,
            frame=SimpleNamespace(datum=0., metric=lambda lon, lat: [(lon, lat)]),
            spotlights=(Spotlight(0, 0, 1.7, 0, 0, 38, 300, 12),),
        )
        with ExitStack() as resources:
            program = ctx.program(
                vertex_shader=shader(SHADERS / "reference.vert"),
                fragment_shader="#version 410 core\nvoid main() {}",
            )
            resources.callback(program.release)

            def panel(name, left, right):
                batch = upload(
                    ctx, program, name, [(left, 4., 0.), (right, 4., 0.), (right, 4., 3.), (left, 4., 3.)],
                    [(0, 1, 2), (0, 2, 3)], [(0., 0., 0., 0., 1.)],
                )
                resources.callback(batch.release)
                return batch

            station = StationPanorama(ctx, target, resources)
            panels = [panel(TUNNEL_LIGHT_LENS, -3., -2.), panel("wall", -2., 3.)]
            trip = Travel(station, resources, world, 24., panels, {}, shader, spotlights=True)
            for field in (station, trip.distant):
                field.capture(world, lambda _: target.clear(depth=1.))
            trip.view = DepthReprojection(trip.distant, resources, shader, target=trip.background)
            trip.shadow = ctx.texture((1, 1), 1)
            resources.callback(trip.shadow.release)
            trip.program["spotlightData"].value = glsl.SPOTLIGHT_TEXTURE_UNIT
            trip.program["spotlightDepth"].value = glsl.SPOTLIGHT_DEPTH_UNIT
            for texture in glsl.render_spotlight_shadows(ctx, trip.program, (), world):
                resources.callback(texture.release)
            world.eye = np.array([0., 0., 1.7])
            trip.project(world, projection(world)[0], world.eye - trip.origin, nullcontext)
            pixels = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(*target.size[::-1], 4)
            row = pixels[target.height // 2, :, :3]
            np.testing.assert_allclose(row[30], surface_emission(TUNNEL_LIGHT_LENS), atol=1e-5)
            self.assertGreater(row[96].min(), 0.)
            self.assertEqual(row[160].max(), 0.)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_pavement_and_a_more_distant_trunk_move_at_different_rates(self):
        ctx, target, _ = self._station()
        world = SimpleNamespace(eye=np.array([0., 0., 1.7]), focal=700., look=direction(0, -21))
        program = ctx.program(
            vertex_shader=shader(SHADERS / "reference.vert"),
            fragment_shader="#version 410 core\nout vec4 colour; void main(){colour=vec4(1.);}",
        )
        self.addCleanup(program.release)
        pavement = upload(
            ctx, program, "sidewalk", [(-7., -3., 0.), (7., -3., 0.), (7., 8., 0.), (-7., 8., 0.)],
            [(0, 1, 2), (0, 2, 3)], [(0., 0., 0., 0., 1.)],
        )
        self.addCleanup(pavement.release)
        trunk = upload(
            ctx, program, "beech bark", [(-.35, 16., 0.), (.35, 16., 0.), (.35, 16., 3.), (-.35, 16., 3.)],
            [(0, 1, 2), (0, 2, 3)], [(0., 0., 0., 0., 1.)],
        )
        self.addCleanup(trunk.release)
        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            trip = Travel(station, resources, world, 24., [pavement, trunk], {}, shader)
            for field in (station, trip.distant):
                field.capture(world, lambda _: target.clear(0., 0., 1., 1., depth=1.))
            trip.view = DepthReprojection(trip.distant, resources, shader, target=trip.background)
            self.assertEqual(trip.view.samples.size, (128, 72))
            self.assertEqual(trip.depth.size, target.size)
            trip.shadow = ctx.texture((1, 1), 1)
            resources.callback(trip.shadow.release)
            side = trip.ground.width
            chart = np.zeros((side, side, 4), dtype="f2")
            chart[:, :, 3] = -1.7
            chart[:, :, 1] = 1.
            chart[:, abs(np.arange(side) + .5 - side / 2) < .3 * side / trip.span, :2] = 1., 0.
            trip.ground.write(chart)
            trip.ground.build_mipmaps()
            focal_px = world.focal * target.width / 1280
            horizon = round(target.height / 2 + np.tan(np.radians(21.)) * focal_px)
            frames = []
            for x in (-1., 0., 1., -1.):
                world.eye[0] = x
                samples, upload_bytes, calls, triangles = trip.project(
                    world, projection(world)[0], world.eye - trip.origin, nullcontext,
                )
                self.assertEqual((samples, upload_bytes), (0, 0))
                self.assertEqual((calls, triangles), (2, 4))
                rgb = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(*target.size[::-1], 4)
                frames.append(rgb)
                self.assertGreater(rgb[-1, 96, 2], .95)
                self.assertGreater(rgb[20, 96, int(x != 0.)], .95)
                silhouette = np.flatnonzero(rgb[horizon, :, 2] < .05)
                self.assertGreaterEqual(len(silhouette), 4)
                expected = 95.5 - x * focal_px / (16. * np.cos(np.radians(21.)))
                self.assertAlmostEqual(silhouette.mean(), expected, delta=.6)
            self.assertLess(np.nonzero(frames[2][20, :, 0] > .5)[0].mean(), 96)
            self.assertGreater(np.nonzero(frames[0][20, :, 0] > .5)[0].mean(), 96)
            np.testing.assert_array_equal(frames[0], frames[-1])
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def _pass_tree(self, *, wall):
        ctx, target, pixels = self._station()
        world = SimpleNamespace(focal=700, look=direction(0, 0))

        def draw(look):
            rays = pixels @ ray_basis(look, world.focal)
            forward = rays[:, :, 1]
            x = rays[:, :, 0]
            trunk = abs(x) < .24 * forward
            if wall:
                building = (forward > 0) & (rays[:, :, 2] < .6 * forward)
            else:
                building = abs(x - .32 * forward) < .04 * forward
            depth = np.where(trunk, 40., 240.) / np.maximum(.001, forward)
            target.use()
            depth = np.where(trunk | building, depth, 240000.)
            target.depth_attachment.write((np.log1p(depth) / np.log(240001.)).astype("f4"))
            colour = np.dstack((building & ~trunk, trunk, ~(trunk | building), np.ones_like(trunk)))
            target.color_attachments[0].write(colour.astype("f4"))

        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            station.capture(world, draw)
            sky = ctx.texture((1, 1), 3, bytes((0, 0, 255)))
            resources.callback(sky.release)
            view = DepthReprojection(station, resources, shader, sky=sky)
            view.project(world.look, world.focal, np.array([18., 0., 0.]))
            frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(*target.size[::-1], 4)
            self.assertGreater(frame[85, 58, 1], .75)
            self.assertGreater(frame[85, 121, 0], .75)
            self.assertEqual(ctx.error, "GL_NO_ERROR")
            return frame[85, 88:107]

    def test_passing_a_tree_reveals_sky_beside_a_narrow_tower(self):
        gap = self._pass_tree(wall=False)
        self.assertGreater(gap[:, 2].min(), .95)
        self.assertLess(gap[:, 3].max(), .0001)

    def test_passing_a_tree_in_front_of_a_wall_does_not_expose_sky(self):
        gap = self._pass_tree(wall=True)
        self.assertGreater(gap[:, 0].min(), .9)
        self.assertLess(gap[:, 2].max(), .05)

    def test_walk_shifts_the_distant_bank_independently_of_the_sky(self):
        ctx, target, pixels = self._station()
        width, height = target.size
        world = SimpleNamespace(focal=700, look=direction(0, 0))

        def draw(look):
            rays = pixels @ ray_basis(look, world.focal)
            distance = 24. / np.maximum(.0001, rays[:, :, 1])
            bank = (distance < 100.) & (rays[:, :, 2] < 0.)
            landmark = bank & (abs(rays[:, :, 0] * distance) < 1.5)
            depth = np.where(bank, distance, 240000.)
            target.use()
            target.depth_attachment.write((np.log1p(depth) / np.log(240001.)).astype("f4"))
            colour = np.dstack((landmark, bank, ~bank, np.ones_like(bank)))
            target.color_attachments[0].write(colour.astype("f4"))

        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            station.capture(world, draw)
            view = DepthReprojection(station, resources, shader)
            for dx in (0., 5., -4., 0.):
                view.project(world.look, world.focal, np.array([dx, 0., 0.]))
                frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(height, width, 4)
                columns = np.flatnonzero(frame[height // 4, :, 0] > .5)
                expected = (width - 1) / 2 - dx / 24 * world.focal * width / 1280
                self.assertAlmostEqual(columns.mean(), expected, delta=1.)
                self.assertGreater(frame[height // 2 + 3:, :, 2].min(), .98)
                self.assertGreater(frame[:height // 2 - 3, :, 1].min(), .98)
                self.assertLess(frame[height // 2 + 3:, :, 3].max(), .001)
                np.testing.assert_allclose(frame[height // 4, :, 3], 1. / 24., atol=.001)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_approaching_an_oblique_wall_covers_the_screen_before_hole_filling(self):
        ctx, target, pixels = self._station()
        world = SimpleNamespace(focal=700, look=direction(0, 0))

        def draw(look):
            rays = pixels @ ray_basis(look, world.focal)
            distance = 32. / np.maximum(.0001, rays[:, :, 1] + rays[:, :, 0])
            target.use()
            target.clear(1., 1., 1., 1.)
            target.depth_attachment.write((np.log1p(distance) / np.log(240001.)).astype("f4"))

        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            station.capture(world, draw)
            view = DepthReprojection(station, resources, shader)
            view.project(world.look, world.focal, np.array([9., 11., 0.]))
            samples = np.frombuffer(view.samples.read(), "f2").reshape(*target.size[::-1], 4)
            self.assertTrue(np.all(samples[5:-5, 46:-46, 3] > 0.))
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_reflection_stays_upright_while_the_shore_moves(self):
        ctx, target, pixels = self._station()
        world = SimpleNamespace(focal=700, look=direction(0, 0))

        def draw(look):
            rays = pixels @ ray_basis(look, world.focal)
            distance = 1.7 / np.maximum(.0001, -rays[:, :, 2])
            water = distance < 1000.
            reflected = water & (abs(rays[:, :, 0]) < .12 * rays[:, :, 1])
            depth = np.where(water, distance, 240000.)
            target.use()
            target.depth_attachment.write((np.log1p(depth) / np.log(240001.)).astype("f4"))
            colour = np.dstack((reflected, water, ~water, np.where(water, -1., 1.)))
            target.color_attachments[0].write(colour.astype("f4"))

        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            station.capture(world, draw)
            view = DepthReprojection(station, resources, shader)
            for dx in (-4., 4.):
                view.project(world.look, world.focal, np.array([dx, 0., 0.]))
                frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(*target.size[::-1], 4)
                for row in (46, 49):
                    reflection = np.nonzero(frame[row, :, 0] > .5)[0]
                    self.assertGreater(len(reflection), 20)
                    self.assertAlmostEqual(reflection.mean(), 95.5, delta=2.)

    def test_an_isolated_blade_over_water_does_not_expand_into_a_solid_patch(self):
        ctx, target, _ = self._station()
        width, height = target.size
        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            atlas = np.empty((*station.atlas.size[::-1], 4), dtype="f2")
            atlas[:] = (0., 0., 1., -1. / 75.)
            atlas[35, 97] = (1., 0., 0., 1. / 24.)
            atlas[28:42, 116:134] = (0., 1., 0., 1. / 24.)
            station.atlas.write(atlas)
            view = DepthReprojection(station, resources, shader)
            view.project(PANEL_LOOKS[0], 700., np.array([5., 0., 0.]))
            frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(height, width, 4)
            self.assertLess(frame[:, :, 0].max(), .01)
            # The solid 18 by 14 bank must still dominate its projected
            # footprint, even where water samples project behind it.
            area = 18 * 14 * (700. / PANEL_FOCAL) ** 2
            self.assertGreater(np.count_nonzero(frame[:, :, 1] > .5), .75 * area)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_walk_sees_the_room_through_one_pane_without_tinting_the_foreground(self):
        from outshine.materials.glazing import (
            GLASS_IOR,
            PANE_TRANSMISSION,
            WINDOW_GLAZING,
        )

        ctx, target, _ = self._station()
        world = SimpleNamespace(eye=np.zeros(3), focal=700., look=direction(0, 0))
        program = ctx.program(
            vertex_shader=shader(SHADERS / "reference.vert"),
            fragment_shader="#version 410 core\nout vec4 colour; void main(){colour=vec4(1.);}",
        )
        self.addCleanup(program.release)

        def panel(name, y, edge):
            batch = upload(ctx, program, name, [(-9, y, -8), (edge, y, -8), (edge, y, 8), (-9, y, 8)],
                           [(0, 1, 2), (0, 2, 3)], [(0, 0, 0, 0, 1)])
            self.addCleanup(batch.release)
            return batch

        batches = [panel(WINDOW_GLAZING, 6., 9.), panel("wall", 2., 0.), panel(WINDOW_GLAZING, 3., 9.)]
        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            trip = Travel(station, resources, world, 24., batches, {}, shader)
            trip.view = SimpleNamespace(project=lambda *_: (0, 0))
            trip.background.clear(1., 0., 0., 0.)
            trip.shadow = trip.distant.atlas = ctx.texture((128, 128), 4, bytes((0, 255, 0, 0)) * 128**2)
            resources.callback(trip.shadow.release)
            interface = ((GLASS_IOR - 1.) / (GLASS_IOR + 1.))**2
            amount = 2. * interface / (1. + interface)
            for x in (.5, -.5, .5):
                world.eye[0] = x
                trip.project(world, projection(world)[0], world.eye - trip.origin, nullcontext)
                pixel = np.frombuffer(target.read(viewport=(96, 54, 1, 1), components=3, dtype="f4"), "f4")
                expected = [(1. - amount) * PANE_TRANSMISSION[0], amount, 0.] if x > 0. else [0.] * 3
                np.testing.assert_allclose(pixel, expected, atol=.001)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_rounding_a_bank_exposes_water_without_painting_over_the_far_shore(self):
        ctx, target, _ = self._station()
        world = SimpleNamespace(eye=np.array([0., 0., 1.7]), focal=700., look=direction(0, 0))
        program = ctx.program(
            vertex_shader=shader(SHADERS / "reference.vert"),
            fragment_shader="#version 410 core\nout vec4 colour; void main(){colour=vec4(1.);}",
        )
        self.addCleanup(program.release)
        water = upload(
            ctx, program, "water", [(-5., 30., 0.), (5., 30., 0.), (5., 70., 0.), (-5., 70., 0.)],
            [(0, 1, 2), (0, 2, 3)], [(0., 0., 0., 0., 1.)],
        )
        self.addCleanup(water.release)
        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            trip = Travel(station, resources, world, 24., [water], {}, shader)
            trip.bed = ctx.texture((1, 1), 4, bytes(4))
            resources.callback(trip.bed.release)
            trip.shadow = trip.bed
            trip.program["waterIor"].value = 1.333
            trip.program["waterWaveFilter"].value = (.5, 1., .01, 1. / world.focal)
            trip.program["sun"].value = (0., 0., 1.)
            trip.program["directSunRadiance"].value = (10., 10., 10.)
            for distance in (240000., 26.):
                depth = np.log1p(distance) / np.log(240001.)
                trip.distant.capture(world, lambda _, z=depth: target.clear(1., 0., 0., 1., depth=z))
                trip.view = DepthReprojection(trip.distant, resources, shader, target=trip.background)
                world.eye[0] = 3.
                trip.project(world, projection(world)[0], world.eye - trip.origin, nullcontext)
                frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(*target.size[::-1], 4)
                if distance > 70.:
                    self.assertGreater(frame[49, 96, 2], .01)
                else:
                    np.testing.assert_allclose(frame[49, 96, :3], [1., 0., 0.], atol=.001)
            self.assertEqual(ctx.error, "GL_NO_ERROR")

    def test_walk_moves_a_near_post_over_a_distant_wall_and_back(self):
        ctx, target, pixels = self._station()
        width, height = target.size
        world = SimpleNamespace(focal=700, look=direction(0, 0))

        def draw(look):
            rays = pixels @ ray_basis(look, world.focal)
            forward = rays[:, :, 1]
            post = (forward > 0) & (abs(rays[:, :, 0]) * 4 < .8 * forward)
            depth = np.where(post, 4., 12.) / np.maximum(.001, forward)
            target.use()
            target.depth_attachment.write((np.log1p(depth) / np.log(240001.)).astype("f4"))
            colour = np.dstack((post * 2., ~post, np.zeros_like(post), np.ones_like(post)))
            target.color_attachments[0].write(colour.astype("f4"))

        with ExitStack() as resources:
            station = StationPanorama(ctx, target, resources)
            station.capture(world, draw)
            view = DepthReprojection(station, resources, shader)
            frames = []
            for dx in (0., .6, -.6, 0.):
                samples, upload = view.project(world.look, world.focal, np.array([dx, 0., 0.]))
                self.assertLess(samples, station.atlas.width * station.atlas.height)
                self.assertLess(upload, view.buffer.size)
                frame = np.frombuffer(target.color_attachments[0].read(), "f4").reshape(height, width, 4)
                frames.append(frame)
                centre = np.nonzero(frame[height // 2, :, 0] > 1.)[0].mean()
                expected = (width - 1) / 2 - dx / 4 * world.focal * width / 1280
                self.assertAlmostEqual(centre, expected, delta=2.)
                self.assertGreater((frame[:, :, 0] * .5 + frame[:, :, 1]).min(), .98)
            np.testing.assert_array_equal(frames[0], frames[-1])
            self.assertEqual(ctx.error, "GL_NO_ERROR")
