from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
from outshine.materials.aeolian_sand import SAND_BED_MATERIALS, SAND_PROFILES
from outshine.materials.detail_coordinates import DetailFrame
from outshine.materials.evaporite_mat import EVAPORITE_MAT, EVAPORITE_MAT_BED
from outshine.materials.ground_detail import ground_detail
from outshine.materials.palette import WATER_IOR
from outshine.rendering.image import gl_context
from outshine.rendering.refracted_bed import bed_appearance
from outshine.rendering.water_transmission import (
    CAUSTIC_SAMPLE,
    CAUSTIC_UNIFORMS,
    ApertureBatch,
    BedBoundary,
    BedPatch,
    TransmissionGeometry,
    TransmissionPlants,
    _bed_candidates,
    _clip_coordinates,
    _clip_rock_footprint,
    _clip_submerged,
    _flat_aperture,
    _moving_plant_mask,
    _pack_aperture,
    _plant_mesh,
    _project_aperture,
    _refined_bed,
    _travel_patch,
    aperture_faces,
    aperture_geometry,
    capture_meshes,
    flat_aperture,
    transmitted_light,
    vertex_normals,
)
from outshine.terrain.ground_surface import surface_elevations
from outshine.terrain.substrates.sediment.carbonate import (
    MICRITE,
    MICRITE_BED,
    MICRITE_DETAIL_SCALE,
    MICRITE_SURFACE,
)
from outshine.water.benthic_cover import benthic_covers
from outshine.water.caustics import ATLAS_SIDE, SIDE_TEXELS, WaterCaustics
from outshine.water.optics import (
    BED_MATERIAL,
    DEFAULT_OPTICS,
    body_optics,
    caustic_decay,
    optics_profiles,
    water_path_terms,
)
from outshine.water.scene_detail import AquaticView
from outshine.water.shore_grade import shore_grade
from outshine.water.shore_substrate import (
    BedDeposit,
    mineral_bed_deposits,
    mineral_shore,
)
from outshine.water.surveyed_reef import CARBONATE_REEF_BED, REEF_STONE_MATERIAL
from outshine.water.swash import ShoreSwash, SwashProfile
from outshine.water.water_bed import shallow_still_water_weight
from outshine.water.water_surface import WaterBody
from outshine.world.view import direction
from shapely import Point, box, intersects_xy, polygons, union_all


def subdivide(triangles):
    a, b, c = triangles.transpose(1, 0, 2)
    ab, bc, ca = (a + b) * 0.5, (b + c) * 0.5, (c + a) * 0.5
    return np.concatenate(
        [
            np.stack(corners, axis=1)
            for corners in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))
        ]
    )


class WaterTransmissionTest(TestCase):
    def test_refracted_direct_beam_preserves_projected_surface_flux(self):
        at_surface = np.zeros(3)
        sun_up = 1 / np.sqrt(1 + WATER_IOR**2)
        cosine_water = WATER_IOR * sun_up
        # At the Brewster angle the p-polarized reflection vanishes.
        reflected = 0.5 * ((1 - WATER_IOR**2) / (1 + WATER_IOR**2))**2
        _, beam, _ = transmitted_light(
            at_surface, at_surface, sun_up, (1., 1., 1.), DEFAULT_OPTICS, 1.,
        )
        np.testing.assert_allclose(beam * cosine_water * np.pi, (1 - reflected) * sun_up)
        _, dark, _ = transmitted_light(
            at_surface, at_surface, 0., (1., 1., 1.), DEFAULT_OPTICS, 1.,
        )
        np.testing.assert_array_equal(dark, 0.)

    def test_saturated_sand_crosses_a_mapped_deposit_edge_at_the_waterline(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
        extent = box(-25, -25, 25, 10)
        body = WaterBody(box(-20, -20, 20, 0), 0, water_class="lake", source_id="lake")
        grade = shore_grade((body,), extent, box(4, -2, 7, 2))
        profile = SAND_PROFILES["granitic-shore"]
        shore = mineral_shore(grade, {}, sand=profile, sand_area=box(-15, 0, 11, 4))
        deposit = BedDeposit(box(-16, -14, 11, 0), SAND_BED_MATERIALS[profile.sand], 3)
        aquatic = AquaticView(
            source=source, domain=extent, water_plan=(body,), mapped_lagoons={}, surface=None,
            shore_exclusion=grade.protection.footprint, plant_exclusion=None,
            mineral_shore=shore, coastal_survey=None, aquatic_profiles={}, rocky_habitats={},
            water_optics={}, eye=np.array([0., 2., 1.7]), focal=700, submerged=None,
            canopy_seed=0, bed_deposits={("lake", "lake"): deposit},
        )
        xy = np.array([[-11, 0], [-11, -0.25], [-11, -0.25], [-11, -0.25], [-11, -8], [5, 0]])
        depth = np.array([0, 0.14, 0.40, 0.8, 1.2, 0])
        vertices = np.column_stack((xy, body.heights(source, xy) - depth))
        aquatic.water_beds = [(body, (vertices, np.empty((0, 3), dtype=int)))]
        material, weights = aquatic.bed_material(vertices)
        self.assertEqual(material, deposit.material)
        np.testing.assert_allclose(
            weights, [1, 1, 0.5, deposit.weights(source, body, vertices)[3], 1, 0],
            atol=1e-6,
        )

    def test_mineral_deposit_uses_the_same_bed_and_detail_with_default_optics(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
        body = WaterBody(box(-10, -10, 10, 10), 0, water_class="river", source_id="42")
        footprint = np.asarray(box(-5, -5, 5, 5).exterior.coords) / source.metres
        deposits = mineral_bed_deposits(source, [{
            "water_class": "river",
            "source_id": "42",
            "sediment": "carbonate-mud",
            "lon_lat": footprint,
            "transition_m": 2.0,
            "shore_depth_m": [0.05, 0.50],
        }])
        deposit = deposits["river", "42"]
        points = np.array([[0, 0, -0.05], [0, 0, -0.275], [0, 0, -0.50]])
        np.testing.assert_allclose(deposit.weights(source, body, points), [0, 0.5, 1])
        for level, submerged in ((0.65, None), (-0.1, SimpleNamespace())):
            aquatic = AquaticView(
                source=source, domain=box(-15, -15, 15, 15), water_plan=(body,),
                mapped_lagoons={}, surface=None, shore_exclusion=box(0, 0, 0, 0),
                plant_exclusion=None, mineral_shore=None, coastal_survey=None,
                aquatic_profiles={}, rocky_habitats={}, water_optics={},
                eye=np.array([0., 0., level]), focal=700, submerged=submerged,
                canopy_seed=0, bed_deposits=deposits,
            )
            ((_, (vertices, _)),) = aquatic.water_beds
            material, weights = aquatic.bed_material(vertices)
            self.assertEqual(material, MICRITE_BED)
            self.assertEqual(weights.max(), 1)
            self.assertTrue(((weights > 0) & (weights < 1)).any())
            self.assertTrue((weights[np.abs(vertices[:, 0]) >= 5] == 0).all())
            if submerged is None:
                world = SimpleNamespace(
                    aquatic=aquatic, frame=source, eye=aquatic.eye, focal=aquatic.focal,
                    look=direction(90, -65), sun=np.array([0., 0., 1.]),
                    submerged=None, water_optics={}, rocky_habitats={},
                )
                batch, = aperture_geometry(world, (1, 1, 1))
                self.assertEqual(batch.bed.cover, bed_appearance(material, 0, True).cover)
                self.assertEqual(batch.bed.cover.recipe, MICRITE_SURFACE)
                self.assertEqual(batch.bed.cover.colour, MICRITE.reflectance)
                self.assertEqual(batch.bed.cover.scale, MICRITE_DETAIL_SCALE)
                np.testing.assert_allclose(batch.light[:, 3], batch.scatter_and_cover[:, 3])

        detail = ground_detail(MICRITE_SURFACE)
        self.assertTrue(((0 < detail[..., 2]) & (detail[..., 2] < 1)).all())
        self.assertGreater(np.ptp(detail[..., 2]) * MICRITE_DETAIL_SCALE[2], 0.002)

    def test_observed_benthic_cover_tapers_without_crossing_intervening_land(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
        footprint = box(-10, -10, 10, 10).difference(box(3, -1, 4, 1))
        body = WaterBody(footprint, 0, water_class="lake", source_id="42")
        cover, = benthic_covers([{
            "water_class": "lake", "source_id": "42", "material": EVAPORITE_MAT,
            "lon_lat": [0, 0], "radius_m": [2, 8], "depth_m": [0.14, 0.40],
        }])["lake", "42"]
        bed = np.array([
            [0, 0, -0.10], [0, 5, -0.10], [5, 0, -0.10], [0, 0, -0.27],
            [0, 0, 0.10], [0, 9, -0.10], [0, 0, -0.41],
        ])
        np.testing.assert_allclose(cover.weights(source, body, bed), [1, .5, 0, .5, 0, 0, 0])
        self.assertEqual(cover.material, EVAPORITE_MAT_BED)
        appearance = bed_appearance(cover.material, 0, True)
        self.assertEqual(appearance.base.recipe, BED_MATERIAL)
        self.assertEqual(appearance.cover.recipe, EVAPORITE_MAT)

    def test_magnified_sediment_height_has_continuous_slopes_at_a_repeated_texel(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx:
            fragment = glsl.shader(glsl.HERE / "reference.frag").rsplit("void main()", 1)[0]
            fragment += """
              uniform float uvStep;
              void main() {
                vec2 uv = vec2(.125 + (gl_FragCoord.x - 8.) * uvStep, .5);
                float height = smoothDetailHeight(detailMap, uv, texture(detailMap, uv).b);
                colour = vec4(height);
              }
            """
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            strip = ctx.vertex_array(program, [])
            target = ctx.simple_framebuffer((16, 1), components=1, dtype="f4")
            texels = np.zeros((4, 4, 4), "f4")
            texels[:, 0, 2] = 1
            detail = ctx.texture((4, 4), 4, texels.tobytes(), dtype="f4")
            try:
                detail.build_mipmaps()
                detail.use(0)
                program["detailMap"].value = 0
                target.use()
                program["uvStep"].value = 1 / 128
                strip.render(vertices=3)
                height = np.frombuffer(target.read(components=1, dtype="f4"), "f4")
                np.testing.assert_allclose(height, height[::-1], atol=1e-6)
                self.assertAlmostEqual(float(height[7]), 2 / 3, delta=0.0003)
                self.assertLess(abs(float(height[6] - 2 * height[7] + height[8])), 0.003)
                program["uvStep"].value = 1
                strip.render(vertices=3)
                np.testing.assert_allclose(
                    np.frombuffer(target.read(components=1, dtype="f4"), "f4"), 0.25,
                )
            finally:
                detail.release()
                target.release()
                strip.release()
                program.release()

    def test_coloured_water_profile_is_local_to_the_mapped_body(self):
        body = WaterBody(box(0, 0, 2, 3), 0, water_class="lake", source_id="42")
        recipe = {
            "water_class": "lake",
            "source_id": "42",
            "beam_extinction_rgb_m_inv": [0.86, 2.10, 5.20],
            "scatter_rgb": [0.052, 0.031, 0.014],
        }
        profiles = optics_profiles([recipe])
        optics = body_optics(body, profiles)
        self.assertEqual(optics.scatter, tuple(recipe["scatter_rgb"]))
        self.assertIs(body_optics(replace(body, source_id="43"), profiles), DEFAULT_OPTICS)
        tx, _, _ = water_path_terms(0.75, 0.14, 0.40, optics)
        self.assertGreater(tx[0], tx[1])
        self.assertGreater(tx[1], tx[2])
        with self.assertRaises(ValueError):
            optics_profiles([recipe | {"scatter_rgb": [0.052, -0.01, 0.014]}])

    def test_surveyed_coast_uses_the_same_bed_without_optics_observations(self):
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
        body = WaterBody(box(0, -40, 48, 40), 0, water_class="ocean", source_id="42")
        survey = SimpleNamespace(
            key=("ocean", "42"),
            recipe={}, dead_matte=None, substrate=None,
            bottom=SimpleNamespace(
                sample=lambda source, xy: (np.full(len(xy), 0.55), np.ones(len(xy)))
            ),
        )
        for submerged, level in ((None, 0.65), (SimpleNamespace(), -0.1)):
            with self.subTest(level=level):
                aquatic = AquaticView(
                    source=source, domain=box(-50, -50, 50, 50), water_plan=(body,),
                    mapped_lagoons={}, surface=None, shore_exclusion=box(0, 0, 0, 0),
                    plant_exclusion=None, mineral_shore=None, coastal_survey=survey,
                    aquatic_profiles={}, rocky_habitats={}, water_optics={},
                    eye=np.array([8.0, 0.0, level]), focal=700, submerged=submerged,
                    canopy_seed=0,
                )
                ((selected, bed),) = aquatic.water_beds
                self.assertIs(selected, body)
                np.testing.assert_allclose(
                    surface_elevations(bed, np.array([[0, 0], [8, 0]])),
                    [0, -0.55],
                    atol=1e-5,
                )
                world = SimpleNamespace(
                    aquatic=aquatic, frame=source, eye=aquatic.eye, focal=aquatic.focal,
                    look=direction(90, -65), sun=np.array([0., 0., 1.]),
                    submerged=submerged, water_optics={}, rocky_habitats={},
                )
                batches = list(aperture_geometry(world, (1, 1, 1)))
                self.assertEqual(bool(batches), submerged is None)

    def test_caustic_contrast_uses_the_refracted_beam_path(self):
        depth = 0.9
        cosine = 0.75
        diffuse = np.asarray(DEFAULT_OPTICS.diffuse_extinction)
        residual = np.asarray(caustic_decay(DEFAULT_OPTICS, cosine))
        np.testing.assert_allclose(
            np.exp(-depth * (diffuse + residual)),
            np.exp(-depth * np.asarray(DEFAULT_OPTICS.extinction) / cosine),
        )
        self.assertTrue(np.all(residual > caustic_decay(DEFAULT_OPTICS, 1.0)))
        steep_diffuse = replace(DEFAULT_OPTICS, downwelling=(2.0, 2.0, 2.0))
        np.testing.assert_array_equal(caustic_decay(steep_diffuse, cosine), (0, 0, 0))

    def test_swash_aperture_carries_the_same_sand_and_light_across_the_contact(self):
        sea = WaterBody(box(0, -10, 10, 10), 0, water_class="ocean", source_id="shore")
        sand = box(-5, -3, 0, 3).difference(box(-2, -2, -1, -1))
        contact = sea.footprint.boundary.intersection(sand)
        swash = ShoreSwash(
            SwashProfile(0.3, 5, 9), sea, contact, sand, lambda xy: np.zeros(len(xy)), 0,
        )
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        ground = np.array([[-5, -3, 0], [0, -3, 0], [0, 3, 0], [-5, 3, 0]])
        bed = np.array([[0, -3, 0], [8, -3, 0], [8, 3, 0], [0, 3, 0]])
        material = SAND_BED_MATERIALS["quartz beach sand"]
        source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
        world = SimpleNamespace(
            eye=np.array([-4., 0., 1.7]), frame=source, sun=np.array([0., 0., 1.]),
            local={"ground": (ground, faces)}, look=direction(90, -24), focal=700,
            shore_appearance=SimpleNamespace(has_film=True), swashes=(swash,),
            mineral_shore=SimpleNamespace(sand_material="quartz beach sand"),
            submerged=None, water_optics={}, rocky_habitats={},
            aquatic=SimpleNamespace(
                water_beds=((sea, (bed, faces)),), mapped_lagoons={}, bed_rock_geometry={},
                coastal_survey=SimpleNamespace(key=("ocean", "shore")), waterline_geometry={},
                bed_material=lambda vertices: (material, np.ones(len(vertices))),
                bed_plants=lambda *_: (), floating_roots=lambda _: (),
            ),
        )
        film, wet = aperture_geometry(world, (1, 1, 1))
        self.assertEqual(film.bed, wet.bed)
        self.assertTrue((film.receiver[:, 0] <= 0).all())
        film_area = union_all(polygons(film.receiver[film.faces, :2]))
        self.assertTrue(intersects_xy(film_area, -1.5, -0.9))
        self.assertFalse(intersects_xy(film_area, -1.5, -1.5))
        dry_at_edge = np.flatnonzero((film.receiver[:, :2] == [0, -3]).all(axis=1))[0]
        wet_at_edge = np.flatnonzero((wet.receiver[:, :2] == [0, -3]).all(axis=1))[0]
        np.testing.assert_allclose(
            film.clip[dry_at_edge, [0, 1, 3]], wet.clip[wet_at_edge, [0, 1, 3]], atol=3e-6,
        )
        film_order = film.clip[film.clip[:, 3] > 0, 2] / film.clip[film.clip[:, 3] > 0, 3]
        self.assertGreater(film_order.min(), wet.clip[wet_at_edge, 2] / wet.clip[wet_at_edge, 3])
        self.assertGreater(np.ptp(film_order), 0)
        np.testing.assert_allclose(film.light[dry_at_edge], wet.light[wet_at_edge])
        np.testing.assert_allclose(film.beam[dry_at_edge], wet.beam[wet_at_edge])
        np.testing.assert_array_equal(film.scatter_and_cover[dry_at_edge], wet.scatter_and_cover[wet_at_edge])
        world.shore_appearance.has_film = False
        (wet_only,) = aperture_geometry(world, (1, 1, 1))
        np.testing.assert_array_equal(wet_only.clip, wet.clip)

    def test_caustic_texture_interpolates_depth_and_returns_neutral_outside(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")
        with context as ctx:
            fragment = "#version 410 core\n" + CAUSTIC_UNIFORMS + CAUSTIC_SAMPLE + """
out vec4 colour;
void main() {
  vec3 points[6] = vec3[](vec3(.5,.5,0.), vec3(.5,.5,.1), vec3(.5,.5,.2),
                         vec3(.5,.5,.7), vec3(.5,.5,3.), vec3(1.1,.5,.3));
  colour = vec4(1. + causticChange(points[int(gl_FragCoord.x)]), 1.);
}
"""
            program = ctx.program(vertex_shader=glsl.SCREEN, fragment_shader=fragment)
            quad = ctx.vertex_array(program, [])
            view = ctx.simple_framebuffer((6, 1), components=4, dtype="f4")
            codes = 1 + np.arange(ATLAS_SIDE**2, dtype="f2").reshape(ATLAS_SIDE, ATLAS_SIDE)
            pixels = codes.repeat(SIDE_TEXELS, axis=0).repeat(SIDE_TEXELS, axis=1)
            field = WaterCaustics(pixels, (0, 0, 1, 1), (0, 0))
            texture = glsl.bind_caustics(ctx, program, field)
            view.use()
            quad.render(vertices=3)
            raw = np.array([1, 1.5, 2, 4.5, 1, 1])
            samples = np.frombuffer(view.read(components=3, dtype="f4"), dtype="f4").reshape(6, 3)
            np.testing.assert_allclose(samples, np.repeat(raw[:, None], 3, axis=1), atol=1e-6)

            depths = np.array([0., 0.1, 0.2, 0.7, 3., 0.3])
            decay = (2.0, 1.0, 0.5)
            program["causticDecay"].value = decay
            quad.render(vertices=3)
            samples = np.frombuffer(view.read(components=3, dtype="f4"), dtype="f4").reshape(6, 3)
            expected = 1 + (raw[:, None] - 1) * np.exp(-depths[:, None] * decay)
            np.testing.assert_allclose(samples, expected, atol=1e-6)

            glsl.bind_caustics(ctx, program, None)
            quad.render(vertices=3)
            samples = np.frombuffer(view.read(components=3, dtype="f4"), dtype="f4")
            np.testing.assert_array_equal(samples, np.ones(18))
            for resource in (texture, view, quad, program):
                resource.release()

    def test_shallow_still_water_refracts_the_inferred_bed_without_a_survey(self):
        for water_class in ("lake", "pond"):
            with self.subTest(water_class=water_class):
                body = WaterBody(box(0, -40, 48, 40), 0, water_class=water_class)
                source = SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0)
                world = SimpleNamespace(
                    eye=np.array([4.0, 0.0, 0.65]),
                    frame=source,
                    look=direction(90, -65),
                    sun=np.array([0.0, 0.0, 1.0]),
                    focal=700,
                    submerged=None,
                    coastal_survey=None,
                    canopy_seed=0,
                    aquatic_profiles={},
                    water_optics={},
                    rocky_habitats={},
                    water_plan=(body,),
                    aquatic=AquaticView(
                        source=source,
                        domain=box(-250, -250, 250, 250),
                        water_plan=(body,),
                        mapped_lagoons={},
                        surface=None,
                        shore_exclusion=box(-250, -250, -249, -249),
                        plant_exclusion=None,
                        mineral_shore=None,
                        coastal_survey=None,
                        aquatic_profiles={},
                        rocky_habitats={},
                        water_optics={},
                        eye=np.array([4.0, 0.0, 0.65]),
                        focal=700,
                        submerged=None,
                        canopy_seed=0,
                    ),
                )
                self.assertEqual(len(world.aquatic.water_beds), 1)
                self.assertIs(world.aquatic.water_beds[0][0], body)
                capture = list(aperture_geometry(world, (1, 1, 1)))
                self.assertTrue(capture)
                batch = capture[0]
                faces = batch.faces
                self.assertTrue(faces.size)
                self.assertAlmostEqual(batch.light[faces, 3].max(), 1)
                self.assertGreater(batch.beam[faces, :3].max(), 0)
                self.assertGreater(batch.receiver[faces, 2].max(), 0)
                self.assertAlmostEqual(batch.bed.level, 0, places=5)
                self.assertIsNone(batch.bed.cover)

                world.eye[0] = 24
                world.aquatic.eye[0] = 24
                del world.aquatic.water_beds
                self.assertFalse(world.aquatic.water_beds)
                self.assertFalse(list(aperture_geometry(world, (1, 1, 1))))

    def test_aperture_border_preserves_fade_and_fills_only_adjacent_empty_texels(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")
        pixels = np.zeros((6, 7, 4), dtype="f2")
        pixels[2, 2] = (0.25, 0, 0, 0.5)
        pixels[3, 3] = (0, 0.5, 0, 1)
        with context as ctx:
            image = ctx.texture((7, 6), 4, pixels.tobytes(), dtype="f2")
            padded = glsl.aperture_border(ctx, image)
            actual = np.frombuffer(padded.read(), dtype="f2").reshape(pixels.shape)
            with glsl.FrameBuffers(ctx) as buffers:
                cached = glsl.aperture_border(ctx, image, buffers=buffers)
                self.assertEqual(cached.read(), padded.read())
                image.write(np.zeros_like(pixels))
                empty = glsl.aperture_border(ctx, image, buffers=buffers)
                self.assertIs(empty, cached)
                self.assertFalse(any(empty.read()))
                image.write(pixels)
                restored = glsl.aperture_border(ctx, image, buffers=buffers)
                self.assertEqual(restored.read(), padded.read())
            image.release()
            padded.release()
        occupied = pixels[..., 3] > 0
        np.testing.assert_array_equal(actual[occupied], pixels[occupied])
        np.testing.assert_array_equal(actual[1, 1], pixels[2, 2])
        np.testing.assert_array_equal(actual[2, 3], (pixels[2, 2] + pixels[3, 3]) / 2)
        np.testing.assert_array_equal(actual[[0, 5]], 0)
        np.testing.assert_array_equal(actual[:, [0, 5, 6]], 0)

    def test_aperture_preserves_bed_relief_mapped_cover_and_the_water_veil(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext can raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")
        world = SimpleNamespace(
            caustics=None,
            detail_frame=DetailFrame(np.array([87.0, -118.0, 36.0]), np.ones(3)),
            sun=np.array([0.8, 0.0, 0.6]),
        )
        sides = np.array([[-1, -1], [1, -1], [-1, 1], [1, 1]], dtype="f4")
        bed = bed_appearance(BED_MATERIAL, 0.0, False)
        neutral_bed = replace(bed, base=replace(bed.base, colour=(1, 1, 1)))
        scatter_and_cover = np.zeros((4, 4), "f4")
        scatter_and_cover[:, :3] = 0.125
        batch = ApertureBatch(
            clip=np.column_stack((sides, np.zeros(4, "f4"), np.ones(4, "f4"))),
            light=np.tile(np.array([0.05, 0.05, 0.05, 1], "f4"), (4, 1)),
            beam=np.tile(np.array([0.20, 0.20, 0.20, 0.8], "f4"), (4, 1)),
            scatter_and_cover=scatter_and_cover,
            receiver=np.column_stack((sides * 0.5, np.ones(4, "f4"))),
            faces=np.array([[0, 1, 2], [2, 1, 3]]),
            bed=neutral_bed,
            caustic_decay=(0.0, 0.0, 0.0),
        )
        with context as ctx:
            textures = {}

            def capture(batch, *, session=None):
                with patch.object(glsl, "aperture_geometry", return_value=iter([batch])):
                    image = glsl.capture_transmission(ctx, world, np.ones(3), textures, session=session)
                pixels = np.frombuffer(image.read(), dtype="f2").reshape(720, 1280, 4)
                image.release()
                return pixels[180:540, 320:960].astype("f4")

            plain_beam = batch.beam.copy()
            plain_beam[:, :3] *= plain_beam[:, 3:]
            plain = capture(replace(batch, beam=plain_beam, bed=None))
            np.testing.assert_allclose(plain[..., :3], 0.335, atol=0.0003)
            structured = capture(batch)
            with glsl.TransmissionPass(ctx, rotating=True) as session:
                resident = replace(batch, resident=True)
                np.testing.assert_array_equal(capture(resident, session=session), structured)
                cached = session.beds[id(resident.light)]
                moved = resident.clip.copy()
                moved[:, 0] += 3
                np.testing.assert_array_equal(capture(replace(resident, clip=moved), session=session), 0)
                np.testing.assert_array_equal(capture(resident, session=session), structured)
                self.assertIs(session.beds[id(resident.light)], cached)
            self.assertGreater(float(structured[..., 0].std()), 0.009)
            np.testing.assert_array_equal(structured[..., 3], 1)
            frame = world.detail_frame
            shift = np.array([32, -16, 4], dtype="f4")
            world.detail_frame = replace(frame, origin=frame.origin + shift)
            horizontal_shift = shift * np.array([1, 1, 0], dtype="f4")
            recentered = capture(
                replace(
                    batch,
                    receiver=batch.receiver - horizontal_shift,
                    bed=replace(neutral_bed, level=-float(shift[2])),
                )
            )
            world.detail_frame = frame
            np.testing.assert_array_equal(recentered, structured)

            side = ATLAS_SIDE * SIDE_TEXELS
            tiles = np.full((side, side), 1.5, dtype="f2")
            world.caustics = WaterCaustics(tiles, (-0.5, -0.5, 1, 1), (0, 0))
            focused = capture(batch)
            self.assertGreater(focused[180, 320, 0], structured[180, 320, 0])
            world.caustics = WaterCaustics(tiles, (-32.5, 15.5, 1, 1), (0, 0))
            world.detail_frame = replace(frame, origin=frame.origin + horizontal_shift)
            shifted = capture(replace(batch, receiver=batch.receiver - horizontal_shift))
            np.testing.assert_array_equal(shifted, focused)
            world.detail_frame = frame
            world.caustics = None
            unlit = batch.light.copy()
            unlit[:, :3] = 0
            veil = capture(replace(batch, light=unlit, beam=batch.beam * 0))
            np.testing.assert_array_equal(veil[..., :3], 0.125)
            textures.pop(BED_MATERIAL).release()
            relief_only = glsl.ground_detail(BED_MATERIAL).copy()
            relief_only[..., [0, 3]] = 0.5
            with patch.object(glsl, "ground_detail", return_value=relief_only):
                relief = capture(batch)
            self.assertGreater(float(relief[..., 0].std()), 0.002)
            textures.pop(BED_MATERIAL).release()

            reef = bed_appearance(CARBONATE_REEF_BED, 0.0, True)
            self.assertEqual(reef.base.recipe, BED_MATERIAL)
            self.assertEqual(reef.cover.recipe, REEF_STONE_MATERIAL)
            cover_texels = np.full((8, 8, 4), 0.5, "f4")
            cover_texels[..., 3] = 0.75
            neutral_texels = np.full_like(cover_texels, 0.5)

            def detail(recipe):
                return neutral_texels if recipe == BED_MATERIAL else cover_texels

            base = np.asarray(reef.base.colour) * (0.5 + 0.5 * np.asarray(reef.base.tint))
            cover = np.asarray(reef.cover.colour) * 1.08 * (
                0.25 + 0.75 * np.asarray(reef.cover.tint)
            )
            weights = (0.0, 0.5, 1.0)
            with patch.object(glsl, "ground_detail", side_effect=detail):
                for weight in weights:
                    scatter_and_cover[:, 3] = weight
                    result = capture(replace(batch, bed=reef))
                    albedo = base + (cover - base) * weight**0.825
                    np.testing.assert_allclose(
                        result[120, 160, :3], 0.21 * albedo + 0.125, atol=0.0003
                    )
                    np.testing.assert_array_equal(result[..., 3], 1)
            for texture in textures.values():
                texture.release()

    def test_shallow_bed_fades_with_distance_and_respects_controlled_water(self):
        body = WaterBody(box(0, -40, 48, 40), 0, water_class="lake")
        weight = [shallow_still_water_weight(body, Point(x, 0)) for x in (10, 15, 20)]
        np.testing.assert_allclose(weight, (1, 0.5, 0))
        for variant in (
            replace(body, water_class="river"),
            replace(body, control=object()),
            replace(body, profile=object()),
        ):
            self.assertEqual(shallow_still_water_weight(variant, Point(2, 0)), 0)

    def test_surface_plane_keeps_the_wet_fraction_of_both_shore_faces(self):
        pavement = np.array([[0, 0, -0.5], [1, 0, 0.5], [1, 1, 0.5], [0, 1, -0.5]])
        faces = np.array([[0, 1, 2], [0, 2, 3]])
        points, faces = _clip_submerged(pavement, faces, np.zeros(4))
        triangles = points[faces]
        self.assertTrue((triangles[:, :, 2] <= 0).all())
        self.assertEqual(triangles[:, :, 0].max(), 0.5)
        a, b, c = triangles.transpose(1, 0, 2)
        area = np.cross(b - a, c - a)[:, 2] / 2
        self.assertTrue((area > 0).all())
        self.assertAlmostEqual(area.sum(), 0.5)

    def test_rock_footprint_keeps_submerged_corners_past_a_dry_centroid(self):
        vertices = np.array([
            [-2, 0, -1, 0], [1, 0, -0.25, 0.6], [-2, 1, -1, 0],
            [-2, 2, -1, 0], [1, 2, -0.25, 0.6], [-2, 2, -2, 0],
        ])
        faces = np.array([[0, 2, 1], [3, 4, 5]])
        footprint = box(0, -1, 2, 3)
        self.assertFalse(intersects_xy(footprint, *vertices[faces, :2].mean(axis=1).T).any())
        points, faces = _clip_rock_footprint(vertices, faces, footprint)
        self.assertTrue(intersects_xy(footprint, *points[:, :2].T).all())
        a, b, c = points[faces, :3].transpose(1, 0, 2)
        areas = np.cross(b - a, c - a) / 2
        np.testing.assert_allclose(areas.sum(axis=0), [1 / 24, 1 / 6, -1 / 6])
        np.testing.assert_allclose(points[:, 3], 0.2 * (points[:, 0] + 2))

    def test_plant_filter_waits_for_a_transmission_map(self):
        from contextlib import nullcontext

        from outshine.rendering import glsl

        def batches(world, sun, *, visible_faces, plant_faces, prepared, instanced):
            self.assertTrue(instanced)
            self.assertIsNone(plant_faces())
            yield "bed"
            self.assertEqual(plant_faces(), "filtered")

        with (
            patch.object(glsl, "aperture_geometry", side_effect=batches),
            patch.object(glsl, "plant_face_filter", return_value=nullcontext(lambda: "filtered")),
        ):
            self.assertEqual(list(glsl._transmission_geometry(None, None, None)), ["bed"])
        with glsl.plant_face_filter(SimpleNamespace(version_code=410)) as select:
            self.assertIsNone(select)

    def test_instanced_shoots_match_refracted_capture_and_reuse_template(self):
        from outshine.rendering import glsl
        from outshine.vegetation.periphyton import ALGAL_FILAMENTS

        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        self.addCleanup(ctx.release)
        ctx.enable(glsl.moderngl.DEPTH_TEST)
        body = WaterBody(box(-10, -10, 10, 10), 0, water_class="lake", source_id="plants")
        triangle = np.array([[0, 1, 2]])
        bed = np.array([[-2., 2., -2.], [-1., 2., -2.], [-1., 3., -2.]]), triangle
        shoot = np.array([[-.3, 0., 0.], [.3, 0., 0.], [0., .1, .7]], order="F"), triangle
        sites = np.array([[-.4, 2., -.9, .3, .9], [.4, 2., -1., -.5, 1.2]])
        aquatic = SimpleNamespace(
            water_beds=((body, bed),), mapped_lagoons={}, bed_rock_geometry={}, waterline_geometry={},
            coastal_survey=SimpleNamespace(key=("lake", "plants")),
            bed_material=lambda _: (ALGAL_FILAMENTS, None),
            bed_plants=lambda *_: [("shoots", {ALGAL_FILAMENTS: shoot}, sites)], floating_roots=lambda _: (),
        )
        world = SimpleNamespace(
            eye=np.array([0., 0., 1.]), frame=SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0),
            sun=np.array([.6, 0., .8]), focal=700, submerged=None, caustics=None, look=direction(0, -35),
            water_optics={}, rocky_habitats={}, aquatic=aquatic,
        )

        def capture(session):
            texture = glsl.capture_transmission(ctx, world, (1., .8, .7), {}, session=session)
            try:
                return np.frombuffer(texture.read(), dtype="f2").reshape(720, 1280, 4).astype(float)
            finally:
                texture.release()

        with glsl.TransmissionPass(ctx, rotating=True) as session:
            for x in (0., .2, 0.):
                world.eye[0] = x
                cpu = aperture_geometry(world, (1., .8, .7))
                with patch.object(glsl, "aperture_geometry", return_value=cpu):
                    reference = capture(None)
                actual = capture(session)
                np.testing.assert_array_equal(capture(None), actual)
                self.assertEqual(len(session.templates), 1)
                self.assertGreater(np.count_nonzero(actual[:, 500:800, 3]), 1000)
                self.assertLess(np.count_nonzero(abs(actual - reference) > .002), 80)

    def test_plant_stream_grows_and_shares_only_body_optics(self):
        from outshine.rendering import glsl

        ctx = Mock()
        stream = Mock(size=36)
        ctx.buffer.side_effect = [Mock(), Mock(), stream]
        program = {"albedo": Mock()}
        mesh = np.eye(3), np.array([[0, 1, 2]])
        first = glsl.PlantDraw(mesh, np.zeros((1, 9), dtype="f4"), {}, (.3, .2, .1))
        more = replace(first, placements=np.zeros((3, 9), dtype="f4"), albedo=(.1, .5, .2))
        eye = np.zeros(3)
        with glsl.TransmissionPass(ctx, rotating=True) as session:
            session.plant_program = program
            session.program = {"BedParameters": Mock()}
            session.parameters = session.capture = session.fallback = Mock()
            session.caustics = None
            with patch.object(session, "_optics") as optics:
                session.begin(None)
                session.draw_plants(first, None, eye)
                session.draw_plants(more, None, eye)
                self.assertEqual(program["albedo"].value, more.albedo)
                optics.assert_called_once()
                other = replace(first, uniforms={})
                session.draw_plants(other, None, eye)
                self.assertEqual(optics.call_count, 2)
                session.begin(None)
                session.draw_plants(other, None, eye)
                self.assertEqual(optics.call_count, 3)
            ctx.vertex_array.assert_called_once()
            stream.orphan.assert_called_once_with(more.placements.nbytes)
            self.assertEqual(stream.write.call_count, 4)
            ctx.vertex_array.return_value.render.assert_called_with(glsl.moderngl.TRIANGLES, instances=1)
            stream.release.assert_not_called()
        stream.release.assert_called_once()
        ctx.vertex_array.return_value.release.assert_called_once()

    def test_moving_eye_refracts_plant_groups_together_in_source_order(self):
        from outshine.rendering import water_transmission

        sites = np.array([[.3, 3., -.7, .4, 1.], [0., -3., -1., 1., .8], [-2., 1., -2., 0., 1.]])
        groups = [("shoots", {}, rows) for rows in (sites[:1], sites[:0], sites[1:])]
        aquatic = SimpleNamespace(bed_plants=lambda *_: groups, floating_roots=lambda _: ())
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        plants = TransmissionPlants()
        args = world, object(), None, 0., np.array([.4, .2, .8])
        plants.for_body(*args)
        world.eye = np.array([.5, 1., 1.5])
        with patch.object(water_transmission, "flat_aperture", wraps=flat_aperture) as trace:
            moved = plants.for_body(*args)
            self.assertIs(plants.for_body(*args), moved)
            trace.assert_called_once()
        for group, (_, _, rows) in zip(moved, groups, strict=True):
            self.assertIs(group.instances, rows)
            entry, _ = flat_aperture(world.eye, 0., rows[:, :3])
            np.testing.assert_array_equal(group.entries, entry - world.eye)

    def test_plant_aperture_bounds_match_full_refraction_across_depths_and_headings(self):
        anchors = np.random.default_rng(49).uniform((-30, -30, -12), (30, 30, 1), (4096, 3))
        # Include points on both sides of a strict clip tie at the surface.
        anchors[:3] = [[2.55 + d, 2., 0.] for d in (-1e-10, 0., 1e-10)]
        north = np.array([[1., 0., 0.], [0., 0., 1.], [0., 1., 0.]])
        for height in (.011, 1., 9.):
            eye = np.array([0., 0., height])
            entries = flat_aperture(eye, 0., anchors)[0] - eye
            for basis in (north, -north, np.diag([1.2, 2., -1.])):
                x, y, z = (entries @ basis.T).T
                expected = (z > -.55) & (abs(x) < z + .55) & (abs(y) < z + .55)
                np.testing.assert_array_equal(_moving_plant_mask(anchors, eye, 0., basis), expected)

    def test_dense_shoots_trace_only_uncertain_rays_then_reuse_a_stationary_turn(self):
        from outshine.rendering import water_transmission

        sites = np.zeros((600, 5))
        sites[:, 1] = np.linspace(-20., 20., len(sites))
        sites[:, 2] = -1.
        groups = [("shoots", {}, rows) for rows in (sites[:200], sites[:0], sites[200:])]
        aquatic = SimpleNamespace(bed_plants=lambda *_: groups, floating_roots=lambda _: ())
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        plants = TransmissionPlants()
        args = world, object(), None, 0., np.array([.4, .2, .8])
        north = np.array([[1., 0., 0.], [0., 0., 1.], [0., 1., 0.]])
        list(plants.visible(*args, north))
        world.eye[1] += .1
        with patch.object(water_transmission, "flat_aperture", wraps=flat_aperture) as trace:
            for basis in (north, -north, north):
                masks = [keep for _, keep in plants.visible(*args, basis)]
                self.assertEqual(list(map(len, masks)), [200, 0, 400])
                entries = flat_aperture(world.eye, 0., sites[:, :3])[0] - world.eye
                x, y, z = (entries @ basis.T).T
                np.testing.assert_array_equal(np.concatenate(masks), np.maximum(abs(x), abs(y)) < z + .55)
            partial, full = trace.call_args_list
            self.assertLess(len(partial.args[2]), len(sites))
            self.assertEqual(len(full.args[2]), len(sites))

    def test_turn_reuses_plant_sites_and_reselects_each_heading(self):
        mesh = np.array([[0., 0., 0.], [.1, 0., 0.], [0., 0., .2]]), np.array([[0, 1, 2]])
        instances = np.array([[0., 3., -1., .4, 1.], [0., -3., -1., 1., .8]])
        stand = ("shoots", {"leaves": mesh}, instances)
        aquatic = SimpleNamespace(
            bed_rock_geometry={}, waterline_geometry={},
            bed_plants=Mock(side_effect=lambda *_: iter([stand])), floating_roots=Mock(return_value=()),
        )
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        body = SimpleNamespace(water_class="lake")
        bed = np.empty((0, 3)), np.empty((0, 3), dtype=int)
        plants = TransmissionPlants()
        sun = np.array([.4, .2, .8])
        north = np.array([[1., 0., 0.], [0., 0., 1.], [0., 1., 0.]])
        for basis, station in ((north, 0), (-north, 1), (north, 0)):
            batch, = capture_meshes(world, body, bed, 0., basis, sun, plants=plants)
            np.testing.assert_array_equal(batch[1][0], instances[station, :3])
        aquatic.bed_plants.assert_called_once_with(body, bed)
        aquatic.floating_roots.assert_called_once_with(body)
        # A new eye must trace its own interface crossings.
        world.eye = np.array([0., 1., 2.])
        fresh = TransmissionPlants()
        moved = fresh.for_body(world, body, bed, 0., sun)[0]
        self.assertFalse(np.array_equal(moved.entries, plants.groups[id(body)][0].entries))
        original = plants.groups[id(body)][0]
        updated, = plants.for_body(world, body, bed, 0., sun)
        self.assertIs(updated.instances, original.instances)
        np.testing.assert_array_equal(updated.entries, moved.entries)
        world.eye = np.array([0., 0., 1.])
        returned, = plants.for_body(world, body, bed, 0., sun)
        np.testing.assert_array_equal(returned.entries, original.entries)
        self.assertEqual(aquatic.bed_plants.call_count, 2)

    def test_plant_filter_rejects_empty_corner_but_preserves_edge_samples(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        # Each projected box contains exactly the same one pixel centre.
        # The diagonal misses it, touches it, then passes beyond it.
        offsets = np.array([
            [(-.4, -.4), (end, -.4), (-.4, end)] for end in (.1, .4, .7)
        ]).reshape(-1, 2)
        x, y = ((offsets + .5) / (640, 360)).T
        distance = 1 / (1 - y)
        points = np.column_stack((x * distance, distance, np.zeros_like(y)))
        faces = np.arange(9).reshape(-1, 3)
        mesh = points, np.tile(np.vstack((faces, faces[:, ::-1])), (64, 1))
        anchors = np.zeros((100, 3))
        turns = np.tile([1., 0.], (len(anchors), 1))
        basis = np.array([[1., 0., 0.], [0., 1., 1.], [0., 1., 0.]])
        with context as ctx, glsl.plant_face_filter(ctx) as select:
            if select is None:
                self.skipTest("Compute unavailable")
            rows = select(mesh, anchors, turns, np.ones(len(anchors)), np.array([0., 0., 1.]), 0., basis)
            np.testing.assert_array_equal(rows, np.flatnonzero(np.arange(len(anchors) * len(mesh[1])) % 3))

    def test_plant_filter_keeps_refracted_samples_and_the_first_anchor(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        rng = np.random.default_rng(712)
        centres = rng.uniform(-.3, .3, (512, 1, 3))
        offsets = rng.uniform(-1., 1., (512, 3, 3))
        offsets[:480] *= .0006
        offsets[480:] *= .025
        mesh = (centres + offsets).reshape(-1, 3), np.arange(1536).reshape(-1, 3)
        anchors = rng.uniform([-1., 3., -1.5], [1., 6., -.5], (70, 3))
        anchors[0] = [10, 5, -1]
        yaw = rng.uniform(-np.pi, np.pi, len(anchors))
        turns = np.column_stack((np.cos(yaw), np.sin(yaw)))
        scales = rng.uniform(.7, 1.3, len(anchors))
        light = rng.uniform(-1., 1., anchors.shape)
        eye = np.array([0., 0., 1.])
        basis = np.array([[1., 0., 0.], [0., .5, 1.], [0., 1., -.5]])
        args = mesh, anchors, yaw, scales, turns, light
        vertices, faces, cosine = _plant_mesh(*args, None)
        screen, _, lengths = _project_aperture(eye, 0., vertices, basis)
        clip = np.empty((len(vertices), 4), "f4")
        _clip_coordinates(clip, screen, lengths)
        with context as ctx, glsl.plant_face_filter(ctx) as select:
            if select is None:
                self.skipTest("Compute unavailable")
            rows = select(mesh, anchors, turns, scales, eye, 0., basis)
            self.assertLess(len(rows), len(faces) // 2)
            self.assertGreater(rows[0], len(mesh[1]) - 1)
            # Reuse all three vertices in a reverse-facing triangle. This
            # switches from direct projection to the shared vertex pass.
            paired = mesh[0], np.stack((mesh[1], mesh[1][:, ::-1]), axis=1).reshape(-1, 3)
            shared = select(paired, anchors, turns, scales, eye, 0., basis)
            np.testing.assert_array_equal(shared, (2 * rows[:, None] + [0, 1]).ravel())
            behind = select(paired, anchors, turns, scales, eye, 0., -basis)
            np.testing.assert_array_equal(behind, np.arange(2 * len(faces)))
            seen = glsl._visible_receivers(ctx, clip, faces)
            self.assertLess(len(seen), len(rows))
            np.testing.assert_array_equal(glsl._visible_receivers(ctx, clip, faces[rows]), seen)
            # Faces behind or straddling the eye plane must stay on the CPU.
            back = select(mesh, anchors, turns, scales, eye, 0., -basis)
            np.testing.assert_array_equal(back, np.arange(len(faces)))
            self.assertIsNone(select(mesh, anchors, turns, scales, eye, 0., basis * 100))
            self.assertEqual(ctx.error, "GL_NO_ERROR")
        reduced, indices, values = _plant_mesh(*args, rows)
        np.testing.assert_array_equal(reduced[0], vertices[0])
        np.testing.assert_array_equal(reduced[indices], vertices[faces[rows]])
        np.testing.assert_allclose(values[indices], cosine[faces[rows]], rtol=0., atol=1e-15)

    def test_receiver_prepass_keeps_visible_faces_in_draw_order_at_capture_resolution(self):
        try:
            from outshine.rendering import glsl

            context = gl_context()
        except Exception as error:  # noqa: BLE001 - glcontext may raise a plain Exception.
            self.skipTest(f"GLSL context unavailable: {error}")
        # The second triangle occludes the first, ties the third, and
        # covers part of the fourth. The fifth misses every sample.
        triangle = np.array([[-.9, -.9, .5, 1], [0, -.9, .5, 1], [-.9, .9, .5, 1]], "f4")
        front = triangle.copy()
        front[:, 2] = 0
        partial = triangle.copy()
        partial[:, 0] += .25
        tiny = triangle.copy()
        tiny[:, :2] *= 1e-5
        clip = np.vstack((triangle, front, front, partial, tiny))
        faces = np.arange(len(clip)).reshape(-1, 3)
        with context as ctx:
            actual = glsl._visible_receivers(ctx, clip, faces)
            np.testing.assert_array_equal(actual, faces[[1, 3]])
            # An empty capture still supplies the transparent transmission map.
            np.testing.assert_array_equal(glsl._visible_receivers(ctx, clip, faces[-1:]), faces[-1:])

    def test_aperture_masks_match_individual_clip_planes_and_visibility(self):
        rng = np.random.default_rng(47)
        x, y, forward = rng.uniform(-2, 2, (3, 250))
        visible = forward > 0.05
        triangles = rng.integers(len(x), size=(1000, 3))
        keep = visible[triangles].any(axis=1)
        margin = forward + 1e-4 * np.maximum(1, np.abs(forward))
        for axis in (x, -x, y, -y):
            keep &= (axis[triangles] <= margin[triangles]).any(axis=1)
        np.testing.assert_array_equal(aperture_faces(triangles, x, y, forward, visible), triangles[keep])

    def test_aperture_keeps_a_crossing_face_and_uses_neighbouring_normals(self):
        triangles = np.array([[0, 1, 2], [1, 3, 4], [3, 4, 5]])
        x = np.array([-2.0, 2.0, 0.0, 2.1, 2.3, 2.5])
        y = np.array([0.0, 0.0, 0.5, 0.2, -0.2, 0.3])
        forward = np.ones(len(x))
        faces = aperture_faces(triangles, x, y, forward, np.ones(len(x), dtype=bool))
        np.testing.assert_array_equal(faces, triangles[:1])
        vertices = np.column_stack((x, y, [0.0, 0.0, 0.1, 0.3, -0.4, 0.0]))
        used = np.zeros(len(vertices), dtype=bool)
        used[faces] = True
        np.testing.assert_array_equal(
            vertex_normals(vertices, triangles, used=used),
            vertex_normals(vertices, triangles)[used],
        )

    def test_aperture_obeys_snell_at_nadir_and_grazing_angles(self):
        level = 3.21
        eye = np.array([5.2, -8.7, level + 0.16])
        points = np.array(
            [
                [5.2, -8.7, level - 1.8],
                [5.7, -8.6, level - 0.3],
                [-4.8, 2.2, level - 2.7],
                [42.0, -67.0, level - 6.9],
                [15.0, -24.0, level],
            ]
        )
        entry, length = flat_aperture(eye, level, points)
        incoming = entry - eye
        incoming /= np.linalg.norm(incoming, axis=1, keepdims=True)
        refracted = incoming[:, :2] / WATER_IOR
        direction = np.column_stack(
            (refracted, -np.sqrt(1 - np.sum(refracted**2, axis=1)))
        )
        self.assertTrue((entry[:, 2] == level).all())
        np.testing.assert_allclose(
            entry + length[:, None] * direction, points, atol=2e-5, rtol=0
        )

    def test_refinement_retains_first_blend_and_face_order_across_shared_edges(self):
        rng = np.random.default_rng(19)
        for dtype in (np.float32, np.float64):
            triangles = rng.normal(size=(13, 3, 4)).astype(dtype)
            triangles[1, :2, :3] = triangles[0, 2:0:-1, :3]
            triangles[3, :, :3] = triangles[0, ::-1, :3]
            expanded = triangles
            for levels in (1, 2, 3):
                expanded = subdivide(expanded)
                points = expanded.reshape(-1, 4)
                _, first, inverse = np.unique(points[:, :3], axis=0, return_index=True, return_inverse=True)
                for width in (3, 4):
                    actual, faces = _refined_bed(triangles[:, :, :width], levels)
                    np.testing.assert_array_equal(actual, points[first, :width], strict=True)
                    np.testing.assert_array_equal(faces, inverse.reshape(-1, 3))

    def test_stable_and_grazing_rays_match_eight_newton_steps(self):
        rng = np.random.default_rng(283)
        points = rng.uniform((-25., -25., -4.), (25., 25., 0.), (16389, 3))
        points[:32, :2] *= .01
        radius = np.linalg.norm(points[:, :2], axis=1)
        depth = -points[:, 2]
        n2 = WATER_IOR**2
        for air in (.011, .16, 1.7, 10.):
            tangent = np.maximum(0, (radius - depth / np.sqrt(n2 - 1)) / air)
            for _ in range(8):
                divisor = np.sqrt(n2 + (n2 - 1) * tangent**2)
                residual = (air + depth / divisor) * tangent - radius
                tangent -= residual / (air + depth * n2 / divisor**3)
            entry, distance = flat_aperture(np.array([0., 0., air]), 0., points)
            expected = (air * tangent / radius)[:, None] * points[:, :2]
            np.testing.assert_array_equal(entry[:, :2], expected)
            np.testing.assert_array_equal(distance, np.hypot(radius - air * tangent, depth))

    def test_receiver_blocks_preserve_light_and_alpha_channels(self):
        count = 16389
        rng = np.random.default_rng(721)
        points = rng.random((2 * count, 3))
        screen = rng.normal(size=points.shape)
        opacity, blend, distance = rng.random((3, len(points)))
        rows = np.arange(0, len(points), 2)
        cosine = rng.random(count)
        direct = (.8, .7, .65)
        batch = _pack_aperture(
            MICRITE_BED, screen, points, np.empty((0, 3), int), cosine,
            blend, opacity, distance, level=.75, sun_up=.6, direct_sun=direct,
            optics=DEFAULT_OPTICS, decay=(0., 0., 0.), rows=rows,
        )
        depth = np.maximum(0, .75 - points[rows, 2])
        x, y, forward = screen[rows].T
        z = 1 - 2 / (1 + distance[rows] / 2)
        light, beam, veil = transmitted_light(depth, distance[rows], .6, direct, DEFAULT_OPTICS, 1.)
        for actual, expected in (
            (batch.clip, np.column_stack((x, y, z * forward, forward))),
            (batch.light, np.column_stack((light, opacity[rows]))),
            (batch.beam, np.column_stack((beam, cosine))),
            (batch.scatter_and_cover, np.column_stack((veil, blend[rows]))),
            (batch.receiver, np.column_stack((points[rows, :2], depth))),
        ):
            np.testing.assert_array_equal(actual, expected.astype("f4"), strict=True)

    def test_batched_water_entries_keep_all_samples(self):
        eye = np.array([0., 0., 2.])
        vertices = np.random.default_rng(93).uniform(-30, 0, (32771, 3))
        expected = _flat_aperture(eye, 0., vertices)
        for actual, full in zip(flat_aperture(eye, 0., vertices), expected, strict=True):
            np.testing.assert_array_equal(actual, full)

    def test_projected_water_entries_preserve_a_single_trailing_ray(self):
        rng = np.random.default_rng(510)
        eye = np.array([2.8, 6., 2.3])
        basis = rng.random((3, 3))
        for dtype in (np.float32, np.float64):
            vertices = rng.uniform([-24, -13, -5], [24, 20, 0.4], (16385, 3)).astype(dtype)
            entries, distance = flat_aperture(eye, 0.15, vertices)
            screen, radius, lengths = _project_aperture(eye, 0.15, vertices, basis)
            np.testing.assert_array_equal(screen, (entries - eye) @ basis.T)
            np.testing.assert_array_equal(radius, np.linalg.norm(entries[:, :2] - eye[:2], axis=1))
            np.testing.assert_array_equal(lengths, distance)

    def test_turn_keeps_bed_anchor_optics_depth_and_triangle_order(self):
        y, x = np.indices((17, 17), dtype=float) - 8
        vertices = np.column_stack((x.ravel(), y.ravel(), (-1 + .4 * np.sin(x + y)).ravel()))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = np.vstack([starts[:, None] + corners for corners in ([0, 1, 18], [0, 18, 17])])
        body = WaterBody(box(-10, -10, 10, 10), 0, water_class="lake", source_id="bed")
        aquatic = SimpleNamespace(
            water_beds=((body, (vertices, faces)),), mapped_lagoons={}, bed_rock_geometry={},
            coastal_survey=SimpleNamespace(key=("lake", "bed")), waterline_geometry={},
            bed_material=Mock(return_value=(MICRITE_BED, np.linspace(0., 1., len(vertices)))),
            bed_plants=lambda *_: (), floating_roots=lambda _: (),
        )
        world = SimpleNamespace(
            eye=np.array([.13, .22, 1.2]), frame=SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0),
            sun=np.array([.6, 0., .8]), focal=700, submerged=None,
            water_optics={}, rocky_habitats={}, aquatic=aquatic,
        )
        sun = (1., .8, .7)
        prepared = TransmissionGeometry()
        first = None
        for heading in (0, 120, 250, 0):
            world.look = direction(heading, -35)
            reference, = aperture_geometry(world, sun)
            actual, = aperture_geometry(world, sun, prepared=prepared)
            self.assertTrue(actual.resident)
            if first is None:
                first = actual
            self.assertIs(first.light, actual.light)
            np.testing.assert_array_equal(reference.receiver[0], actual.receiver[0])
            for field in ("clip", "light", "beam", "scatter_and_cover", "receiver"):
                np.testing.assert_array_equal(
                    getattr(actual, field)[actual.faces], getattr(reference, field)[reference.faces],
                )
        self.assertEqual(aquatic.bed_material.call_count, 5)
        self.assertIsNone(prepared.patch(body, world.eye))
        origin = world.eye
        world.eye = origin + [.5, .1, .2]
        moved, = aperture_geometry(world, sun, prepared=prepared)
        reference, = aperture_geometry(world, sun)
        self.assertFalse(moved.resident)
        for field in ("faces", "clip", "light", "beam", "scatter_and_cover", "receiver"):
            np.testing.assert_array_equal(getattr(moved, field), getattr(reference, field))
        world.eye = origin
        returned, = aperture_geometry(world, sun, prepared=prepared)
        self.assertIs(returned.light, first.light)
        world.look = direction(0, 90 - .1)
        self.assertFalse(list(aperture_geometry(world, sun, prepared=prepared)))
        world.look = direction(0, -35)
        limited = TransmissionGeometry()
        limited.remaining = 0
        fallback, = aperture_geometry(world, sun, prepared=limited)
        self.assertFalse(fallback.resident)
        np.testing.assert_array_equal(fallback.clip[fallback.faces], first.clip[first.faces])

    def test_bed_travel_stops_before_the_first_omitted_parent(self):
        ranges = np.array([12., 6., 4., 12., 17., 11.])
        # Equal distances at the budget boundary must stay together.
        rows, margin = _travel_patch(ranges, 8., 4)
        np.testing.assert_array_equal(ranges[rows], [6., 4., 11.])
        self.assertEqual(margin, 4.)
        for distance in (0., 2., 3.99):
            self.assertTrue(np.all(ranges[~rows] - distance >= 8.))
        rows, margin = _travel_patch(ranges, 8., len(ranges))
        np.testing.assert_array_equal(ranges[rows], ranges)
        self.assertEqual(margin, np.inf)

    def test_bed_boundary_keeps_ties_at_the_index_limit_conservative(self):
        ranges = np.array([4., 6., 18., 19., 16., 18.])
        boundary = BedBoundary.prepare(ranges, ranges < 10., 10.)
        np.testing.assert_array_equal(boundary.margins, [6., 8., 8.])
        self.assertEqual(len(boundary.rows), 2)
        self.assertFalse(boundary.covered(None, np.array([0., 0., 1.]), 8., 0., 10.))

    def test_bed_boundary_accounts_for_refraction_and_the_nearest_corner(self):
        boundary = BedBoundary.prepare(np.array([1., 12.]), np.array([True, False]), 10.)
        points = np.array([[-.2, 11., -1.], [.2, 11., -1.], [0., 12., -1.]])
        bed = points, np.array([[0, 1, 2], [0, 1, 2]])
        for height, safe in ((.1, False), (5., True)):
            eye = np.array([0., 0., height])
            self.assertEqual(boundary.covered(bed, eye, 3., 0., 10.), safe)
            entries, _ = flat_aperture(eye, 0., points)
            self.assertEqual(np.all(np.linalg.norm(entries[:, :2], axis=1) > 10.), safe)
        points[2, 1] = 9.
        self.assertFalse(boundary.covered(bed, eye, 3., 0., 10.))

    def test_resident_bed_respects_shared_budget_and_rechecks_travel_on_return(self):
        # Eight local parents, then one at each of 1, 3 and 5 m beyond
        # the optical cutoff including the nine metre neighbour allowance.
        centres = np.array([*range(1, 9), 20., 22., 24.])
        points = np.tile([[-.3, -.1, -1.], [.3, -.1, -1.], [0., .2, -1.]], (len(centres), 1))
        points[:, 1] += np.repeat(centres, 3)
        bed = points, np.arange(len(points)).reshape(-1, 3)
        aquatic = SimpleNamespace(bed_material=lambda _: (BED_MATERIAL, None))
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        for budget, limit in ((9, 3.), (10, 5.)):
            prepared = TransmissionGeometry()
            prepared.remaining = 64 * budget
            body = object()
            resident = prepared.bed(
                world, body, bed, 0., np.array([0., 0., 1.]), 10., None, None, None, project_on_gpu=True,
            )
            self.assertIsInstance(resident, BedPatch)
            self.assertEqual(len(resident.source[1]), budget)
            self.assertGreaterEqual(prepared.remaining, 0)
            self.assertIs(prepared.patch(body, world.eye + [0., limit - .01, 0.]), resident)
            self.assertIsNone(prepared.patch(body, world.eye + [0., limit, 0.]))
            self.assertIs(prepared.patch(body, world.eye), resident)
            for north, expected in ((-14., resident), (14., None), (0., resident)):
                moved = SimpleNamespace(eye=world.eye + [0., north, 0.])
                self.assertIs(prepared.bed(
                    moved, body, bed, 0., None, 10., None, None, None, project_on_gpu=True,
                ), expected)

    def test_shallow_gpu_bed_keeps_normal_neighbours_and_checks_level_on_travel(self):
        # The middle face is below the fade but shares the sloped edge.
        vertices = np.array([
            [0., 1., -2.], [1., 1., -3.2], [0., 2., -3.2], [1., 2., -4.],
            [1., 3., -5.], [2., 3., -5.], [0., 60., -1.], [1., 60., -1.], [0., 61., -1.],
        ])
        faces = np.array([[0, 1, 2], [1, 3, 2], [3, 5, 4], [6, 7, 8]])
        bed = vertices, faces
        sun = np.array([0., 0., 1.])
        body = object()
        aquatic = SimpleNamespace(bed_material=lambda _: (BED_MATERIAL, None))
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        prepared = TransmissionGeometry()
        prepared.remaining = 3 * 64
        resident = prepared.bed(world, body, bed, 0., sun, 10., 1., None, None, project_on_gpu=True)
        np.testing.assert_array_equal(resident.source[1], faces[[0, 1, 3]])
        self.assertEqual(prepared.remaining, 0)
        full = BedPatch.prepare(BED_MATERIAL, vertices, faces, sun)
        np.testing.assert_allclose(resident.cosine[resident.children[:, 0]], full.cosine[full.children[:, 0]])
        world.eye = np.array([0., 59., 1.])
        self.assertIs(prepared.patch(body, world.eye, -.001), resident)
        self.assertIsNone(prepared.patch(body, world.eye, -2.))
        self.assertIsNone(prepared.bed(world, body, bed, -2., sun, 10., 1., None, None, project_on_gpu=True))
        # An oversized local mesh can still fit after removing fully faded faces.
        world.eye = np.array([0., 0., 1.])
        for budget, expected in ((2, None), (3, BedPatch)):
            prepared = TransmissionGeometry()
            prepared.remaining = budget * 64
            result = prepared.bed(world, body, bed, 0., sun, 80., 1., None, None, project_on_gpu=True)
            self.assertIs(type(result) if result is not None else None, expected)
            self.assertGreaterEqual(prepared.remaining, 0)

    def test_configured_optics_keep_deep_parents_when_the_complete_bed_fits(self):
        triangle = np.array([[0., 0., -5.], [1., 0., -5.], [0., 1., -5.]])
        vertices = np.vstack([triangle + [0., y, 0.] for y in (1., 4., 60.)])
        vertices[:3, 2] = -1.
        bed = vertices, np.arange(9).reshape(-1, 3)
        body = object()
        aquatic = SimpleNamespace(bed_material=lambda _: (BED_MATERIAL, None))
        world = SimpleNamespace(eye=np.array([0., 0., 1.]), aquatic=aquatic)
        for budget in (2, 3):
            prepared = TransmissionGeometry()
            prepared.remaining = budget * 64
            resident = prepared.bed(
                world, body, bed, 0., np.array([0., 0., 1.]), 10., None, None, None, project_on_gpu=True,
            )
            np.testing.assert_array_equal(resident.source[1], bed[1][:budget])
            self.assertEqual(prepared.remaining, 0)
            self.assertIs(prepared.patch(body, world.eye + [0., 59., 0.]), resident if budget == 3 else None)

    def test_textured_patch_traces_steps_on_gpu_and_preserves_empty_views(self):
        from outshine.rendering import glsl

        try:
            ctx = gl_context()
        except Exception as error:  # noqa: BLE001
            self.skipTest(f"GLSL context unavailable: {error}")
        self.addCleanup(ctx.release)
        ctx.enable(glsl.moderngl.DEPTH_TEST)
        y, x = np.indices((15, 17), dtype=float)
        x -= 8
        y += 1
        vertices = np.column_stack((x.ravel(), y.ravel(), (-1.5 + .3 * np.sin(x + y)).ravel()))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = np.vstack([starts[:, None] + offsets for offsets in ([0, 1, 18], [0, 18, 17])])
        body = WaterBody(box(-10, 0, 10, 16), 0, water_class="lake", source_id="bed")
        aquatic = SimpleNamespace(
            water_beds=((body, (vertices, faces)),), mapped_lagoons={}, bed_rock_geometry={},
            coastal_survey=SimpleNamespace(key=("lake", "bed")), waterline_geometry={},
            bed_material=lambda _: (BED_MATERIAL, None), bed_plants=lambda *_: (), floating_roots=lambda _: (),
        )
        world = SimpleNamespace(
            frame=SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0),
            detail_frame=DetailFrame(np.array([87., -118., 36.]), np.ones(3)), caustics=None,
            sun=np.array([.6, 0., .8]), focal=700, submerged=None, water_optics={}, rocky_habitats={}, aquatic=aquatic,
        )
        textures = {}

        def capture(session):
            texture = glsl.capture_transmission(ctx, world, (1., .8, .7), textures, session=session)
            if texture is None:
                return None
            try:
                return np.frombuffer(texture.read(), dtype="f2").reshape(720, 1280, 4).astype("f4")
            finally:
                texture.release()

        with (
            glsl.TransmissionPass(ctx, rotating=True) as session,
            patch.object(session, "patch_array", wraps=session.patch_array) as draw_patch,
        ):
            original = None
            for east, heading in ((0, 0), (.7, 24), (0, 180), (2.1, 10), (0, 0)):
                draw_patch.reset_mock()
                world.eye = np.array([east, 0., 1.2 + east * .1])
                world.look = direction(heading, -30)
                expected = capture(None)
                actual = capture(session)
                # The entire source fits, including the step beyond two metres.
                self.assertEqual(draw_patch.call_count, int(heading != 180))
                self.assertEqual(len(session.patches), 1)
                if heading == 180:
                    self.assertIsNone(expected)
                    self.assertIsNone(actual)
                    continue
                self.assertGreater(np.count_nonzero(expected[..., 3]), 10000)
                self.assertLess(np.mean(abs(actual - expected)), .0001)
                if not east:
                    if original is not None:
                        np.testing.assert_array_equal(actual, original)
                    original = actual
            for texture in textures.values():
                texture.release()

    def test_steps_reuse_subdivision_but_reselect_and_relight_the_bed(self):
        y, x = np.indices((41, 41), dtype=float) * 2 - 40
        vertices = np.column_stack((x.ravel(), y.ravel(), (-2 + .6 * np.sin(x + y)).ravel()))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = np.vstack([starts[:, None] + corners for corners in ([0, 1, 42], [0, 42, 41])])
        body = WaterBody(box(-50, -50, 50, 50), 0, water_class="lake", source_id="bed")
        aquatic = SimpleNamespace(
            water_beds=((body, (vertices, faces)),), mapped_lagoons={}, bed_rock_geometry={},
            coastal_survey=SimpleNamespace(key=("lake", "bed")), waterline_geometry={},
            bed_material=Mock(return_value=(MICRITE_BED, None)),
            bed_plants=lambda *_: (), floating_roots=lambda _: (),
        )
        world = SimpleNamespace(
            eye=np.array([0., 0., 1.2]), frame=SimpleNamespace(lon=0, lat=0, metres=np.full(2, 111000), datum=0),
            look=direction(0, -35), sun=np.array([.6, 0., .8]), focal=700, submerged=None,
            water_optics={}, rocky_habitats={}, aquatic=aquatic,
        )
        sun = (1., .8, .7)
        prepared = TransmissionGeometry()
        first, = aperture_geometry(world, sun, prepared=prepared)
        self.assertTrue(first.resident)
        self.assertGreaterEqual(prepared.remaining, 0)
        for east, heading in ((.1, 45), (-1.9, 180), (2.1, 15), (.1, 45)):
            world.eye = np.array([east, 0., 1.4])
            world.look = direction(heading, -35)
            reference, = aperture_geometry(world, sun)
            with (
                patch("outshine.rendering.water_transmission._refined_bed", wraps=_refined_bed) as refine,
                patch("outshine.rendering.water_transmission.vertex_normals", wraps=vertex_normals) as normals,
            ):
                actual, = aperture_geometry(world, sun, prepared=prepared)
                self.assertEqual(refine.call_count, int(abs(east) > 2.))
                if abs(east) < 2.:
                    boundary = normals.call_args.kwargs["used"]
                    self.assertLess(np.count_nonzero(boundary), len(actual.receiver))
            for field in ("faces", "clip", "light", "beam", "scatter_and_cover", "receiver"):
                np.testing.assert_array_equal(getattr(actual, field), getattr(reference, field))

    def test_resident_bed_boxes_skip_hidden_faces_and_keep_crossing_edges(self):
        y, x = np.indices((17, 17), dtype=float)
        vertices = np.column_stack((x.ravel() - 8, y.ravel() + 6, -1 - .1 * x.ravel()))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = starts[:, None] + [0, 1, 17]
        eye = np.array([0., 0., 1.7])
        sun = np.array([0., 0., 1.])
        away = np.array([[1., 0., 0.], [0., 0., 1.], [0., -1., 0.]])
        bed = BedPatch.prepare(MICRITE_BED, vertices, faces, sun)
        with patch("outshine.rendering.water_transmission._near_rows") as select:
            self.assertIsNone(bed.mesh(eye, 40., sun, 0., away))
            select.assert_not_called()
        self.assertIsNotNone(bed.mesh(eye, 40., sun, 0., -away))

        # The last triangle's centre stays behind the viewer, but its tip
        # reaches into the aperture. Include the entire source triangle.
        vertices[-1] = (0., -8., -2.)
        faces[-1, 2] = len(vertices) - 1
        crossing = BedPatch.prepare(MICRITE_BED, vertices, faces, sun)
        self.assertIsNotNone(crossing.mesh(eye, 40., sun, 0., away))

    def test_bed_selection_preserves_refracted_faces_normals_and_blend_anchors(self):
        y, x = np.indices((31, 31), dtype=float) - 15
        height = -3 + 2 * np.sin(x) + 1.2 * np.cos(y)
        vertices = np.column_stack((x.ravel(), y.ravel(), height.ravel()))
        starts = np.arange(x.size).reshape(x.shape)[:-1, :-1].ravel()
        faces = np.vstack([starts[:, None] + corners for corners in ([0, 1, 32], [0, 32, 31])])
        # Coincident corners carry different weights on opposite banks of a seam.
        payload = np.column_stack((vertices[faces.ravel()], np.arange(faces.size) % 7))
        faces = np.arange(faces.size).reshape(-1, 3)
        vertices = payload[:, :3]
        for height, angle in ((.011, .08), (1.7, .35), (5., 1.3)):
            eye = np.array([1.3, .2, height])
            c, s = np.cos(angle), np.sin(angle)
            basis = np.array([[1.4, 0, 0], [0, 2.5 * s, 2.5 * c], [0, c, -s]])

            def visible(source, eye=eye, basis=basis):
                points, refined = _refined_bed(payload[source], 2)
                screen, _, _ = _project_aperture(eye, 0., points[:, :3], basis)
                selected = aperture_faces(refined, *screen.T, screen[:, 2] > .05)
                normals = vertex_normals(points[:, :3], refined)
                return points[0], points[selected], normals[selected]

            subset = _bed_candidates(vertices, faces, eye, 0., basis)
            self.assertLess(len(subset), len(faces))
            for full, filtered in zip(visible(faces), visible(subset), strict=True):
                np.testing.assert_array_equal(filtered, full)

    def test_subdivision_tiles_the_same_bed_plane_with_consistent_winding(self):
        original = np.array([[[0.0, 0.0, -0.5], [4.0, 0.0, -1.0], [1.0, 3.0, -1.3]]])
        vertices, faces = _refined_bed(original, 2)
        patches = vertices[faces]
        a, b, c = patches.transpose(1, 0, 2)
        normal = np.cross(
            original[0, 1] - original[0, 0], original[0, 2] - original[0, 0]
        )
        normals = np.cross(b - a, c - a)
        self.assertEqual(len(patches), 16)
        np.testing.assert_allclose(normals, np.broadcast_to(normal / 16, normals.shape))
        np.testing.assert_allclose((patches - original[0, 0]) @ normal, 0, atol=1e-14)
