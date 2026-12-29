"""Render generated reference geometry with the shared Outshine GLSL on the hardware GPU."""

import dataclasses
import json
import re
import struct
import weakref
from contextlib import ExitStack, contextmanager, nullcontext
from copy import copy
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain, compress
from math import ceil, cos, radians, sin, sqrt, tan
from pathlib import Path
from time import perf_counter

import moderngl
import numpy as np
from PIL import Image
from PIL.PngImagePlugin import PngInfo
from shapely.geometry import Point

from outshine.geometry.normals import vertex_normals
from outshine.materials.aeolian_sand import BEACH_SAND_SURFACES, SAND_RUT_BASES
from outshine.materials.canopy_material import (
    CANOPY_DETAIL,
    CANOPY_LIGHT_HEIGHT_M,
    CANOPY_SHARED_PATH_COS,
    CANOPY_TILE_M,
    CANOPY_WARP_STRETCH,
    WOODLAND_LUMA_SCALE,
    canopy_lighting_tile,
    canopy_transfer_texture,
    rooted_lighting,
)
from outshine.materials.channel_bank import (
    CHANNEL_BANK,
    SOIL_WET_ALBEDO_FACTOR,
    SOIL_WET_ROUGHNESS,
)
from outshine.materials.detail_coordinates import (
    METRES_PER_DEGREE,
    UNWARPED_DETAILS,
    VARIED_DETAILS,
    WARP_METRES,
    WAVE_STRETCH,
    WAVES,
)
from outshine.materials.evaporite_mat import EVAPORITE_MAT_BED
from outshine.materials.glazing import (
    GLASS_IOR,
    PANE_ROUGHNESS,
    PANE_SPREAD,
    PANE_TRANSMISSION,
    WINDOW_GLAZING,
)
from outshine.materials.ground_detail import (
    BARK_BOX_BLEND,
    BEDROCK_DETAIL,
    FINE_DETAIL_FADE_M,
    MEADOW_DETAIL,
    PLANAR_DETAILS,
    SMOOTH_HEIGHT_DETAILS,
    SURFACE_DETAIL,
    detail_response,
    detail_scale,
    ground_detail,
    surface_detail_scale,
    surface_detail_tint,
    sward_tint,
)
from outshine.materials.leaf_litter import (
    LEAF_LITTER_DETAIL,
    WOODLAND_RELIEF,
    WOODLAND_RELIEF_SPAN_M,
)
from outshine.materials.meadow_material import (
    SWARD_RELIEF_FADE_M,
    SWARD_TINT_FADE_M,
    sward_shadow_tile,
)
from outshine.materials.mineral_finishes import (
    ASPHALT_POLISH,
    REGIONAL_WAVE_WEIGHTS,
    WALK_JOINT,
    aggregate_tint_slope,
    regional_variation,
    regional_waves,
)
from outshine.materials.palette import (
    BACKFACE_REFLECTANCE,
    DIFFUSE_TRANSMISSION,
    GROUND_BLENDS,
    LANDSCAPE_BLEND,
    LANDSCAPE_SUBSTRATES,
    METALLIC,
    SECONDARY_GROUND_BLENDS,
    SPECULAR_WEIGHT,
    STONE_MOSS_RGB,
    SURFACES,
    WALK_COVER,
    WALK_DUST_FALLOFF,
    WATER_IOR,
    WATER_MATERIALS,
    surface_emission,
    surface_properties,
)
from outshine.materials.pavement_rain import PAVEMENT_DRY, wet_pavement_roughness
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.rendering import portal_irradiance
from outshine.rendering.aurora import visible_aurora
from outshine.rendering.compute import compute_program
from outshine.rendering.display import (
    DAYLIGHT_BANDS,
    DISPLAY_EXPOSURE_EV,
    DISPLAY_LUT,
    DISPLAY_LUT_SIDE,
    daylight_weight,
    display_parameters,
)
from outshine.rendering.glazing import composite_glazing
from outshine.rendering.glsl_stars import StarLayer
from outshine.rendering.lunar import (
    direct_moonlight,
    lunar_irradiance,
    reflected_moon_parameters,
    visible_lunar_image,
)
from outshine.rendering.material_block import MATERIAL_BINDING, MaterialBlock
from outshine.rendering.near_geometry import blade_material, cluster_leaves
from outshine.rendering.pane_reflection import (
    MIN_SCREEN_FRACTION,
    PANE_TRAVEL_M,
    PaneBank,
    PaneIndex,
    pane_candidate,
)
from outshine.rendering.panorama import StationPanorama, panorama_available
from outshine.rendering.refracted_bed import (
    BED_BUFFER_BYTES,
    BED_DECLARATIONS,
    BED_SAMPLE,
    bed_parameters,
    refracted_sun,
)
from outshine.rendering.render_metadata import record_render, render_parameters
from outshine.rendering.resident_frames import ResidentFrames
from outshine.rendering.screen import SCREEN, display_size
from outshine.rendering.shadow_instances import ShadowInstances
from outshine.rendering.shoot_impostors import ShootLevels
from outshine.rendering.sky_environment import (
    AIRGLOW_TWILIGHT_START,
    CLOUD_ENVIRONMENT_SIZE,
    REFERENCE_SOLAR_IRRADIANCE,
    SKY_ENVIRONMENT_SIZE,
    V_LUMA,
    cloud_veil_radiance,
    diffuse_coefficients,
    environment_path,
    load_environment,
    sample_radiance,
    save_environment,
    scene_sky_radiance,
    sky_brightness_radiance,
)
from outshine.rendering.sky_groups import SkyGroups, sky_bounds
from outshine.rendering.snow import (
    SNOW_COLOUR,
    SNOW_ROUGHNESS,
    SNOW_SLOPE,
    ground_snow,
    snow_radiance,
    visible_snow,
)
from outshine.rendering.spotlight_grid import spotlight_grid
from outshine.rendering.surface_atlas import (
    ReservedMipChain,
    SurfaceMap,
    atlas_defines,
    ground_windows,
    upload_surface_atlas,
)
from outshine.rendering.timing import CPU_SCOPE, cpu_time
from outshine.rendering.track_visibility import (
    near_clip_bounds,
    track_groups,
    track_probe,
)
from outshine.rendering.travel import EMITTERS, Travel, is_ground
from outshine.rendering.view_instances import (
    MIN_PART_INDICES,
    ViewInstances,
    placed_bounds,
)
from outshine.rendering.water_plant_compute import plant_face_filter
from outshine.rendering.water_reflection import (
    LEVEL_TOLERANCE_M,
    ReflectionReceivers,
    camera_axes,
    reflection_axes,
    reflection_planes,
)
from outshine.rendering.water_transmission import (
    APERTURE_BORDER_FRAGMENT,
    CAPTURE_FRAGMENT,
    CAPTURE_SIZE,
    CAPTURE_VERTEX,
    CAUSTIC_SAMPLE,
    CAUSTIC_UNIFORMS,
    MAX_WARP_UV,
    BedDraw,
    PlantDraw,
    TransmissionGeometry,
    aperture_geometry,
    transmission_axes,
)
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.horizon_cover import (
    REGIONAL_MATERIALS,
    REGIONAL_MIP_SPAN,
    REGIONAL_TEXEL_M,
    RegionalWindow,
)
from outshine.terrain.native_tracks import NATIVE_ROAD, NATIVE_SOIL_ROADS
from outshine.terrain.natural_substrate import SUBSTRATE_SURFACES
from outshine.terrain.sandstone import (
    BEDDED_SANDSTONE_DETAILS,
    BEDDING_AMPLITUDE_M,
    BEDDING_ANGULAR,
    KORBOUS_FRACTURE_DETAIL,
    SANDSTONE_BLENDS,
    WADI_FRACTURE_DETAIL,
    bedding_phase,
    bedding_projection,
)
from outshine.terrain.stone_cover import (
    COLONIZATION_MATERIALS,
    RETAINING_RUNOFF_SURFACE,
    RUNOFF_DROP_M,
    RUNOFF_WARP_M,
    RUNOFF_WAVE_M,
    RUNOFF_WIDTH_M,
    WALL_DEPOSIT_RGB,
    WALL_RUNOFF,
    wall_runoff_drop,
)
from outshine.terrain.volcanic import VOLCANIC_TRACK_BLENDS
from outshine.vegetation.bryophytes import BANK_MOSS, BARK_MOSS, MOSS_MAT
from outshine.vegetation.open_ground import small_shoot
from outshine.vegetation.plant_materials import SMOOTH_PLANT_SURFACES
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.regional_canopy import crown_batches
from outshine.vegetation.woodland import PROBE_SPRAYS
from outshine.vegetation.woodland_herbs import probe_herb_faces
from outshine.vegetation.woodland_stem import probe_stem_faces
from outshine.water.bed_outcrops import OUTCROP_BED_MATERIAL
from outshine.water.coastal_surf import FOAM_UNDERSIDE
from outshine.water.optics import (
    BED_ALBEDO,
    BED_MATERIAL,
    SKY_WINDOW_HORIZON,
    SKY_WINDOW_ZENITH,
    caustic_decay,
    daylight,
)
from outshine.water.shore_substrate import (
    CRUST_GRAIN,
    MINERAL_CRUST,
    MINERAL_GRAVEL,
    MINERAL_WET,
)
from outshine.water.surveyed_reef import REEF_BED_MATERIALS
from outshine.water.swash import FILM_REFLECTION_TOLERANCE_M, FOAM_SURFACE
from outshine.water.waves import (
    FILTER_END,
    FILTER_START,
    GRAVITY_WAVE_START,
    GRAZING_COSINE,
    MAX_REFLECTION_SHIFT,
    WAVELENGTHS_M,
    filter_water_sky,
)
from outshine.weather.air_profile import EARTH_RADIUS_KM
from outshine.weather.cloud_profile import SUN_MAP_RADIUS_KM, SUN_MAP_SIZE, cloud_noise
from outshine.weather.solar import solar_disk_transport
from outshine.world.view import (
    CAMERA_CLIP_FAR_M,
    DEFAULT_CLIP_NEAR_M,
    SupportWindow,
    resident_eye,
)

HERE = Path(__file__).with_name("shaders")

REFLECTION_SIZE = (640, 360)
REGIONAL_SHADOW_SPAN = (4800.0, 18000.0)
REGIONAL_SHADOW_RESOLUTION = 4096
MID_SHADOW_WIDTH = 384.0
LOCAL_SHADOW_SPAN = (96.0, 1024.0)
LOCAL_SHADOW_RESOLUTION = 2048
NEAR_SHADOW_WIDTH = 18.0
NEAR_SHADOW_RESOLUTION = 2048
SHADOW_CELLS = 64
NEAR_SHADOW_CELLS = 8
NEAR_SHADOW_OFFSET = NEAR_SHADOW_WIDTH * 0.375
REGIONAL_SHADOW_OFFSET = 1000.
MID_SHADOW_OFFSET = 48.
LOCAL_SHADOW_OFFSET = 12.
SKYLIGHT_SHADOW_SPAN = (96.0, 256.0)
SKYLIGHT_TILE = 512
SKYLIGHT_ATLAS_TILES = (8, 4)
SKYLIGHT_TRAVEL_TAPS = 8
SHADOW_TEXTURE_UNIT = 3
SURFACE_ATLAS_TEXTURE_UNIT = 4
SHORE_TEXTURE_UNIT = 16
TRANSMISSION_TEXTURE_UNIT = 17
WOODLAND_RELIEF_TEXTURE_UNIT = 19
SPOTLIGHT_TEXTURE_UNIT = 20
SPOTLIGHT_DEPTH_UNIT = 21
REFLECTION_TEXTURE_UNIT = 22
SURFACE_DEPOSIT_TEXTURE_UNIT = 27
OPAQUE_DEPTH_UNIT = 31
SPOTLIGHT_SHADOW_SIZE = 512
HORIZON_COVER = 1
LANDSCAPE_COVER = 2
SHORE_SUBSTRATE = 3
LANDSCAPE_DETAIL = 4
GROUND_TRANSITION = 5
GROUND_TRANSITION_DETAIL = 6
HABITAT_COVER = 7
HABITAT_DETAIL = 8
HABITAT_ROUGHNESS = 9
SHORE_DAMPNESS = 10
DISTANT_VEGETATION = 11
DISTANT_VEGETATION_ROUGHNESS = 12
UNDERSTORY_COVER = 13
UNDERSTORY_ROUGHNESS = 14
LANDSCAPE_INTERMEDIATE = 15
ATLAS_COVER_MAPS = {
    HORIZON_COVER: SurfaceMap.HORIZON,
    LANDSCAPE_COVER: SurfaceMap.LANDSCAPE,
    LANDSCAPE_DETAIL: SurfaceMap.LANDSCAPE_DETAIL,
    LANDSCAPE_INTERMEDIATE: SurfaceMap.LANDSCAPE_INTERMEDIATE,
    GROUND_TRANSITION: SurfaceMap.GROUND_TRANSITION,
    GROUND_TRANSITION_DETAIL: SurfaceMap.GROUND_TRANSITION_DETAIL,
    HABITAT_COVER: SurfaceMap.HABITAT,
    HABITAT_DETAIL: SurfaceMap.HABITAT_DETAIL,
    HABITAT_ROUGHNESS: SurfaceMap.HABITAT_ROUGHNESS,
    SHORE_DAMPNESS: SurfaceMap.SHORE_DAMPNESS,
    DISTANT_VEGETATION: SurfaceMap.DISTANT_VEGETATION,
    DISTANT_VEGETATION_ROUGHNESS: SurfaceMap.DISTANT_VEGETATION_ROUGHNESS,
    UNDERSTORY_COVER: SurfaceMap.UNDERSTORY,
    UNDERSTORY_ROUGHNESS: SurfaceMap.UNDERSTORY_ROUGHNESS,
}


def shader(path, *, material_block=None, directives=()):
    src = path.read_text()
    if path.name == "near_lighting.frag":
        columns, rows = SKYLIGHT_ATLAS_TILES
        src = src.replace("EMITTER_COUNT", str(len(EMITTERS)))
        src = src.replace("SKY_SAMPLES", str(columns * rows)).replace("SKY_TAPS", str(SKYLIGHT_TRAVEL_TAPS))
    if path.name == "local_skylight.glsl":
        columns, rows = SKYLIGHT_ATLAS_TILES
        return (
            f"const int skySamples = {columns * rows};\n"
            f"const int skyWindowSize = {SKYLIGHT_TILE};\n" + src
        )
    if path.name == "water_waves.glsl":
        return (
            f"#define WATER_WAVE_COUNT {len(WAVELENGTHS_M)}\n"
            f"#define GRAVITY_WAVE_START {GRAVITY_WAVE_START}\n"
        ) + src
    if path.name == "reference.frag":
        version = "#version 410 core\n"
        surface_maps = "\n".join(atlas_defines()) + "\n"
        src = src.replace(
            version, version + surface_maps + CAUSTIC_UNIFORMS + CAUSTIC_SAMPLE, 1
        )

    if directives:
        version = "#version 410 core"
        src = src.replace(version, "\n".join([version, *directives]), 1)

    def include(m):
        if material_block is not None and m[1] == "surface_parameters.glsl":
            return material_block.declaration
        return shader(HERE / m[1])

    return re.sub(r'^#include "([^"]+)"', include, src, flags=re.MULTILINE)


def surface_fragment(ctx, defines, *, material_block=None):
    directives = [f"#define {name}" for name in defines]
    # Unrolling the surface loops costs about a second on a cold RTX
    # launch. Leave the driver defaults for resident, repeated draws.
    if material_block is None and "NVIDIA" in ctx.info["GL_VENDOR"]:
        directives.append("#pragma optionNV(unroll none)")
    return shader(HERE / "reference.frag", material_block=material_block, directives=directives)


def atmospheric_eye_km(world):
    # Match the native atmosphere's 10 m ground lift at the model boundary.
    return EARTH_RADIUS_KM + max(10.0, float(world.eye[2] + world.frame.datum)) * 0.001


def atmosphere(
    ctx,
    target,
    world,
    right,
    up,
    *,
    environment=False,
    archive=None,
    lighting_target=None,
    airlight_target=None,
    solar_cloud_transmission=0.0,
    lunar_flux=0.0,
    sky_floor=0.0,
    lunar=None,
    stars=None,
    aurora=None,
    fog_airlight=None,
    background=None,
):
    # Only the environment export marches cloud volumes. Camera draws
    # sample the finished archive, even when the sky is overcast.
    clouds = world.clouds
    directives = ("#define OUTSHINE_CLOUD_VOLUME",) if environment and clouds else ()
    fragment = shader(HERE / "atmosphere.frag", directives=directives)
    prog = ctx.program(vertex_shader=SCREEN, fragment_shader=fragment)
    quad = ctx.vertex_array(prog, [])
    if fog_airlight is not None:
        eye_m = world.eye[2] + world.frame.datum
        prog["fogLayer"].value = world.ground_fog.parameters(eye_m)
        prog["fogAirlight"].value = fog_airlight
    water = world.submerged
    prog["submergedBackground"].value = water is not None
    if water is not None:
        prog["waterBackground"].value = tuple(
            np.exp(-water.depth * np.asarray(water.optics.diffuse_extinction))
            * water.scatter_radiance(world.sun[2])
        )
    for key, value in {
        "eyeKm": atmospheric_eye_km(world),
        "aerosolExtinction": world.aerosol_extinction,
        "sun": tuple(world.sun),
        "sunHalfAngleRad": world.celestial.sun.angular_radius_rad,
        "solarIrradianceScale": world.celestial.solar_irradiance_scale,
        "lunarSkyScale": lunar_flux / REFERENCE_SOLAR_IRRADIANCE,
        "skyBrightnessFloor": sky_floor,
        "rightRay": tuple(right),
        "upRay": tuple(up),
        "forward": tuple(world.look),
    }.items():
        prog[key].value = value
    placeholder = ctx.texture(
        (1, 1), 4, dtype="f4", data=np.zeros(4, dtype="f4").tobytes()
    )
    overlays = {}

    def project_overlays(lunar, stars, aurora):
        if lunar is not None:
            prog["moon"].value = tuple(lunar.direction)
            prog["moonRight"].value = tuple(lunar.right)
            prog["moonUp"].value = tuple(lunar.up)
        for unit, name, layer in ((5, "Moon", lunar), (6, "Stars", stars), (7, "Aurora", aurora)):
            prog["draw" + name].value = layer is not None
            if layer is None:
                placeholder.use(unit)
                continue
            if isinstance(layer, moderngl.Texture):
                layer.use(unit)
                continue
            size = layer.radiance.shape[1::-1]
            if unit in overlays and overlays[unit].size != size:
                overlays.pop(unit).release()
            if unit == 5 and unit in overlays:
                overlays[unit].use(unit)
                continue
            if unit not in overlays:
                texture = overlays[unit] = ctx.texture(size, 3, dtype="f4")
                texture.repeat_x = texture.repeat_y = False
            overlays[unit].write(layer.radiance.tobytes())
            overlays[unit].use(unit)

    prog["moonSurface"].value = 5
    prog["starSurface"].value = 6
    prog["auroraSurface"].value = 7
    project_overlays(lunar, stars, aurora)
    for unit, key in enumerate(("transmittance", "multiScatter", "skyView")):
        placeholder.use(unit)
        prog[key].value = unit
    prog["solarDiskTransmission"].value = solar_cloud_transmission if clouds else 1.0
    solar = getattr(world, "solar_disk", None)
    if solar is None:
        solar = solar_disk_transport(
            world.sun,
            world.celestial.sun.angular_radius_rad,
            world.eye[2] + world.frame.datum,
            world.aerosol_extinction,
        )
    solar_texture = placeholder
    prog["solarProfile"].value = 9
    prog["solarHorizon"].value = solar.horizon
    prog["solarProfileCoordinate"].value = solar.texture_coordinate
    if not environment and solar.profile is not None:
        solar_texture = ctx.texture(
            (len(solar.profile), 1), 3, solar.profile.tobytes(), dtype="f4"
        )
        solar_texture.repeat_x = solar_texture.repeat_y = False
        solar_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
    solar_texture.use(9)
    prog["skyArchive"].value = 4
    prog["useSkyArchive"].value = archive is not None
    (archive or placeholder).use(4)
    prog["lunarSkyView"].value = 8
    placeholder.use(8)
    prog["lutLightVertical"].value = world.sun[2]
    shape_texture = None
    if environment and clouds:
        volume = cloud_noise(clouds.seed)
        shape_texture = ctx.texture3d(volume.shape[2::-1], 3, volume.tobytes(), dtype="f4")
        shape_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        shape_texture.use(3)
        prog["cloudKind"].value = clouds.kind
        prog["cloudNoise"].value = 3
        layers = np.zeros((3, 4), dtype="f4")
        mixes = [0.0] * 3
        for index, band in enumerate(clouds.bands):
            layers[index] = band[:4]
            mixes[index] = band.overcast_mix
        prog["cloudLayers"].write(layers.tobytes())
        prog["cloudOriginKm"].value = clouds.origin_km
        prog["cloudOvercastMix"].value = tuple(mixes)

    def render_lut(stage, unit, size):
        tex = ctx.texture(size, 4, dtype="f4")
        tex.repeat_x = tex.repeat_y = False
        dest = ctx.framebuffer([tex])
        dest.use()
        prog["stage"].value = stage
        prog["extent"].value = size
        quad.render(vertices=3)
        target.use()
        dest.release()
        tex.use(unit)
        return tex

    veil = render_lut(0, 0, (512, 64))
    multi_scatter = render_lut(1, 1, (32, 32))
    sky_view = render_lut(2, 2, (192, 108))
    lunar_sky_view = None
    if lunar_flux > 0:
        direction = tuple(world.celestial.moon.direction)
        prog["moon"].value = direction
        prog["lutLightVertical"].value = direction[2]
        lunar_sky_view = render_lut(2, 8, sky_view.size)
    target.use()
    prog["stage"].value = 4 if environment else 3
    prog["extent"].value = target.size
    quad.render(vertices=3)
    if lighting_target is not None:
        lighting_target.use()
        prog["stage"].value = 4
        prog["extent"].value = lighting_target.size
        quad.render(vertices=3)
    if airlight_target is not None:
        airlight_target.use()
        prog["stage"].value = 7
        prog["extent"].value = airlight_target.size
        quad.render(vertices=3)
    cloud_sun, cloud_moon, sun_map = 1.0, 1.0, None
    if environment and clouds:
        probe = ctx.simple_framebuffer((1, 1), components=4, dtype="f4")
        probe.use()
        prog["stage"].value = 5
        prog["cloudLightDirection"].value = solar.beam_direction
        quad.render(vertices=3)
        sun_bands = np.frombuffer(probe.read(components=3, dtype="f4"), dtype="f4")
        channels = len(clouds.bands)
        cloud_sun = float(np.prod(sun_bands[:channels], dtype=float))
        prog["cloudLightDirection"].value = tuple(world.celestial.moon.direction)
        quad.render(vertices=3)
        moon_bands = np.frombuffer(probe.read(components=3, dtype="f4"), dtype="f4")
        cloud_moon = float(np.prod(moon_bands[:channels], dtype=float))
        target.use()
        probe.release()
        sun_map_target = ctx.simple_framebuffer(
            (SUN_MAP_SIZE, SUN_MAP_SIZE), channels, dtype="f4"
        )
        sun_map_target.use()
        prog["stage"].value = 6
        prog["sun"].value = solar.beam_direction
        prog["extent"].value = sun_map_target.size
        prog["cloudSunMapRadiusKm"].value = SUN_MAP_RADIUS_KM
        origin_m = (
            clouds.sun_map_origin(world.eye, world.frame.datum)[2] + world.frame.datum
        )
        prog["cloudSunMapOriginKm"].value = EARTH_RADIUS_KM + origin_m * 0.001
        prog["cloudObserverSun"].value = tuple(sun_bands)
        quad.render(vertices=3)
        sun_map = np.frombuffer(
            sun_map_target.read(components=channels, dtype="f4"), dtype="f4"
        ).reshape((SUN_MAP_SIZE, SUN_MAP_SIZE) + (() if channels == 1 else (channels,)))
        target.use()
        sun_map_target.release()
    elif lighting_target is not None or airlight_target is not None:
        target.use()

    def release():
        if shape_texture is not None:
            shape_texture.release()
        for texture in overlays.values():
            texture.release()
        if solar_texture is not placeholder:
            solar_texture.release()
        placeholder.release()
        quad.release()
        prog.release()
        multi_scatter.release()

    if background is None:
        release()
    else:
        def redraw(right, up, layers):
            target.use()
            target.clear(depth=1)
            ctx.disable(moderngl.DEPTH_TEST)
            prog["stage"].value = 3
            prog["extent"].value = target.size
            prog["rightRay"].value = tuple(right)
            prog["upRay"].value = tuple(up)
            prog["forward"].value = tuple(world.look)
            prog["eyeKm"].value = atmospheric_eye_km(world)
            if fog_airlight is not None:
                prog["fogLayer"].value = world.ground_fog.parameters(world.eye[2] + world.frame.datum)
            for unit, texture in enumerate((veil, multi_scatter, sky_view, shape_texture, archive or placeholder)):
                if texture is not None:
                    texture.use(unit)
            project_overlays(*layers)
            (lunar_sky_view or placeholder).use(8)
            solar_texture.use(9)
            quad.render(vertices=3)

        background(redraw, release)
    return veil, sky_view, cloud_sun, sun_map, cloud_moon, lunar_sky_view


def export_sky(ctx, world, place, out):
    # ModernGL restores the bound framebuffer after a read. It must still exist.
    previous = ctx.fbo or ctx.detect_framebuffer(0)
    _, right, up = projection(world)
    size = CLOUD_ENVIRONMENT_SIZE if world.clouds else SKY_ENVIRONMENT_SIZE
    target = ctx.simple_framebuffer(size, components=4, dtype="f4")
    airlight_target = ctx.simple_framebuffer(SKY_ENVIRONMENT_SIZE, components=4, dtype="f4")
    ctx.disable(moderngl.DEPTH_TEST)
    lunar_flux = lunar_irradiance(world.celestial)
    veil, sky, cloud_sun, sun_map, cloud_moon, lunar_sky = atmosphere(
        ctx, target, world, right, up,
        environment=True, airlight_target=airlight_target, lunar_flux=lunar_flux,
    )
    width, height = target.size
    rgba = np.frombuffer(target.read(components=4, dtype="f4"), dtype="f4").reshape(
        height, width, 4
    )
    opacity = rgba[height // 2 :, :, 3]
    elevation = (np.arange(len(opacity)) + 0.5) * (0.5 * np.pi / len(opacity))
    cloud_cover = float(
        np.average((opacity >= 0.5).mean(axis=1), weights=np.cos(elevation))
    )
    path = environment_path(out, place)
    eye_m = world.eye[2] + world.frame.datum
    airlight = np.frombuffer(airlight_target.read(components=3, dtype="f4"), dtype="f4")
    airlight = airlight.reshape((*SKY_ENVIRONMENT_SIZE[::-1], 3))
    save_environment(
        path,
        rgba[..., :3].copy(),
        world.sun,
        eye_m,
        aerosol=world.aerosol_extinction,
        clouds=world.clouds,
        cloud_sun=cloud_sun,
        cloud_sun_map=sun_map,
        moon=world.celestial.moon.direction,
        cloud_moon=cloud_moon,
        lunar_irradiance=lunar_flux,
        cloud_transmission=np.clip(1 - rgba[..., 3:], 0, 1) if world.clouds else None,
        airlight_radiance=airlight,
    )
    previous.use()
    for resource in (veil, sky, target, airlight_target):
        resource.release()
    if lunar_sky is not None:
        lunar_sky.release()
    print(
        json.dumps(
            {
                "place": place["id"],
                "weather": world.weather,
                "sky": str(path),
                "cloud_sun": cloud_sun,
                "cloud_moon": cloud_moon,
                "cloud_cover": cloud_cover,
                "cloud_layer_km": world.clouds.layer[:2] if world.clouds else None,
                "cloud_bands_km": [band[:2] for band in world.clouds.bands]
                if world.clouds
                else [],
                "cloud_recipe_version": world.clouds.archive_key[0]
                if world.clouds
                else None,
                "eye_m": eye_m,
            }
        ),
        flush=True,
    )


def sky_radiance_texture(ctx, radiance):
    source = ctx.texture(radiance.shape[1::-1], 3, radiance.tobytes(), dtype="f4")
    source.repeat_x = True
    source.repeat_y = False
    source.filter = (moderngl.LINEAR, moderngl.LINEAR)
    return source


def sky_specular_atlas(ctx, source):
    previous = ctx.fbo or ctx.detect_framebuffer(0)
    layout = HERE / "EnvironmentSpecularValues.inc"
    values = dict(re.findall(r"ENV_INT\((\w+), (\d+)\)", layout.read_text()))
    span = int(values["kEnvironmentSide"]) + 2 * int(values["kEnvironmentBorder"])
    source.use(0)
    prog = ctx.program(
        vertex_shader=SCREEN, fragment_shader=shader(HERE / "sky_specular.frag")
    )
    prog["skyRadiance"].value = 0
    quad = ctx.vertex_array(prog, [])
    atlas = ctx.texture((span, span * int(values["kEnvironmentLevels"])), 4, dtype="f2")
    atlas.repeat_x = atlas.repeat_y = False
    atlas.filter = (moderngl.LINEAR, moderngl.LINEAR)
    target = ctx.framebuffer([atlas])
    target.use()
    quad.render(vertices=3)
    previous.use()
    for resource in (target, quad, prog):
        resource.release()
    return atlas


def projection(world):
    forward = world.look
    right, up = camera_axes(forward)
    view = np.eye(4)
    view[:3, :3] = np.array([right, up, -forward])
    view[:3, 3] = -view[:3, :3] @ world.eye
    t = 360 / world.focal
    near = getattr(world, "clip_near_m", DEFAULT_CLIP_NEAR_M)
    far = CAMERA_CLIP_FAR_M
    clip = np.array(
        [
            [720 / (1280 * t), 0, 0, 0],
            [0, 1 / t, 0, 0],
            [0, 0, -(far + near) / (far - near), -2 * far * near / (far - near)],
            [0, 0, -1, 0],
        ]
    )
    return clip @ view, right * t * 1280 / 720, up * t


@dataclass(frozen=True, slots=True)
class DrawBatch:
    name: str
    vao: moderngl.VertexArray
    points: moderngl.Buffer
    indices: moderngl.Buffer
    placements: np.ndarray
    bounds: tuple[np.ndarray, np.ndarray] | None
    instances: moderngl.Buffer
    attributes: tuple[tuple[moderngl.Buffer, str, str], ...]
    spheres: np.ndarray | None
    pavement_response: tuple[float, float] = PAVEMENT_DRY
    has_support_normals: bool = False
    world_detail: bool = False
    fixed_box: np.ndarray | None = None
    sky_bounds: np.ndarray | None = None
    borrowed_geometry: bool = False

    # Depth probes and colour passes share a projection. Own the compact
    # instance buffers only for this mesh and the life of this frame.
    views: dict[bytes, "DrawBatch | None"] = dataclasses.field(
        default_factory=dict, init=False, compare=False, repr=False,
    )

    @property
    def vertex_buffers(self):
        return tuple(buffer for buffer, _, _ in self.attributes)

    def release_views(self):
        for view in self.views.values():
            if view is not None:
                view.vao.release()
                view.instances.release()
        self.views.clear()

    def release(self):
        self.release_views()
        self.vao.release()
        if not self.borrowed_geometry:
            self.points.release()
            self.indices.release()
        self.instances.release()
        for buffer in self.vertex_buffers:
            buffer.release()


@dataclass(frozen=True)
class SkylightVolume:
    centre: np.ndarray
    span: tuple[float, float]
    fade: tuple[float, float]
    forward_offset: float = 0.0


def skylight_volume(world, street_sky):
    fade = (36.0, 48.0)
    if not street_sky and world.submerged is None and world.local is not None:
        glazing = world.local.get(WINDOW_GLAZING)
        if glazing is not None and len(glazing[0]):
            offset = np.asarray(glazing[0]) - world.eye
            street_sky = np.any(np.einsum("ij,ij->i", offset, offset) < fade[1] ** 2)
    if street_sky:
        return SkylightVolume(world.eye, SKYLIGHT_SHADOW_SPAN, fade, 10.0)
    floor = world.woodland_floor
    if world.submerged is not None or floor is None or floor.is_empty:
        return None
    height = max(0., world.eye_height_m)
    forward = np.clip(height / max(0.24, -world.look[2]), 10., 220.)
    centre = world.eye + forward * world.look
    centre[2] = world.eye[2] - height + 5.
    width = float(np.clip(96. + 3.4 * height, 128., 416.))
    if not floor.dwithin(Point(*centre[:2]), 0.75 * width):
        return None
    return SkylightVolume(centre, (width, 2.5 * width), (0.33 * width, 0.49 * width))


def skylight_capture(volume, eye, anchor):
    """Hold nearby sky maps around the eye and follow distant woodland."""
    # The outer tenth of each map fades out. Keep nearby receivers in
    # the central region across turns, then ease back to the full offset
    # for aerial views. The continuous lighting fade still follows the view.
    centre = volume.centre.copy()
    offset = centre[:2] - eye[:2]
    radius = 0.1 * volume.span[0]
    distance = np.linalg.norm(offset)
    if distance <= radius:
        centre[:2] = eye[:2]
    elif distance < 2 * radius:
        centre[:2] -= offset * (2 - distance / radius)
    step = 8 * volume.span[0] / SKYLIGHT_TILE
    snapped = anchor + np.rint((centre - anchor) / step) * step
    return replace(volume, centre=snapped, forward_offset=0.)


def sky_layout(padded):
    """Pack 32 captures beside the local and near sunlight tiles."""
    if padded:
        return 7, 5, SKYLIGHT_TILE * 5 // 4
    return *SKYLIGHT_ATLAS_TILES, SKYLIGHT_TILE


def sky_depth_volume(window, anchor):
    width, depth = window.span
    return replace(window, centre=anchor, span=(width * sky_layout(True)[2] / SKYLIGHT_TILE, depth))


def clear_sun_tiles(target, tiles):
    """Preserve the neighbouring sky atlas in the shared depth texture."""
    for x, y, side in tiles.values():
        target.clear(depth=1, viewport=(x, y, side, side))


def world_caster_bounds(vertices, placements):
    coordinates = vertices.T
    lower = np.array([axis.min() for axis in coordinates])
    upper = np.array([axis.max() for axis in coordinates])
    return placed_bounds(lower, upper, placements)


def shadow_caster_mask(projection, centres, half_axes, *, extent=None):
    """Project oriented bounds into the orthographic shadow clip volume."""
    transform = projection[:3, :3].T
    # Allow for float32 differences between CPU bounds and the vertex shader.
    limit = 1.0001
    centre = np.abs(centres @ transform + projection[:3, 3])
    if len(centre) < 128:
        half_size = np.abs(half_axes @ transform).sum(axis=1)
        return (centre <= limit + half_size).all(axis=1)

    # Each projected half axis is bounded by its largest component times
    # the plane normal's L1 norm. Sum three such bounds with rounding slack.
    # Only boxes centred outside but within reach need all nine dot products.
    if extent is None:
        extent = np.abs(half_axes).max()
    reach = 3.001 * extent * np.abs(transform).sum(axis=0).max()
    x, y, z = centre.T
    farthest = np.maximum(np.maximum(x, y), z)
    keep = farthest <= limit
    edge = np.flatnonzero(~keep & (farthest <= limit + reach))
    if len(edge):
        half_size = np.abs(half_axes[edge] @ transform).sum(axis=1)
        keep[edge] = (centre[edge] <= limit + half_size).all(axis=1)
    return keep


def surface_vao(ctx, program, points, indices, instances, attributes):
    content = [
        (points, "3f", "position"),
        (instances, "4f 1f /i", "offsetAngle", "scale"),
        *attributes,
    ]
    return ctx.vertex_array(program, content, indices)


def upload(
    ctx,
    program,
    name,
    vertices,
    faces,
    placements,
    *,
    ground_blend=None,
    pavement_response=PAVEMENT_DRY,
    shading_normals=None,
    world_detail=False,
    templates=None,
    motion_meshes=None,
):
    # Woodland batches can share immutable crown arrays across stem variants
    # and sky passes. Verify identity without retaining the source geometry.
    cluster = motion_meshes is not None and name == "foliage" and ground_blend is None and shading_normals is None
    shared = None
    if templates is not None and isinstance(vertices, np.ndarray) and isinstance(faces, np.ndarray):
        key = id(vertices), id(faces), cluster
        saved = templates.get(key)
        if saved is not None and saved[0]() is vertices and saved[1]() is faces:
            shared = saved[2]
        else:
            source = weakref.ref(vertices), weakref.ref(faces)
    else:
        templates = None
    faces = np.asarray(faces, dtype="i4")
    if not faces.size:
        return
    if faces.shape[1] == 4:
        faces = terrain_triangles(faces)
    vertices = np.asarray(vertices, dtype="f4")
    placements = np.asarray(placements, dtype="f4")
    if shared is None:
        if cluster:
            vertices = cluster_leaves(vertices, faces)
        points = ctx.buffer(np.ascontiguousarray(vertices))
        idx = ctx.buffer(np.ascontiguousarray(faces))
        if templates is not None:
            templates[key] = (*source, (points, idx))
    else:
        points, idx = shared
    if motion_meshes is not None and (faces.size >= MIN_PART_INDICES or blade_material(name)):
        motion_meshes.setdefault(idx, (vertices, faces))
    instances = ctx.buffer(np.ascontiguousarray(placements))
    attributes = []
    if ground_blend is not None:
        ground_blend = np.asarray(ground_blend, dtype="f4")
        blend = ctx.buffer(np.ascontiguousarray(ground_blend))
        layout = "1f" if ground_blend.ndim == 1 else f"{ground_blend.shape[1]}f"
        attributes.append((blend, layout, "groundBlend"))
    if name == RETAINING_RUNOFF_SURFACE:
        fall = ctx.buffer(wall_runoff_drop(vertices, faces).tobytes())
        attributes.append((fall, "1f", "runoffDrop"))
    has_support_normals = shading_normals is not None
    if shading_normals is None and (
        name in (
            BED_MATERIAL, EVAPORITE_MAT_BED, MATTE_BED, OUTCROP_BED_MATERIAL, MOSS_MAT,
            BANK_MOSS, BARK_MOSS, nitida.ROOT, *REEF_BED_MATERIALS,
        )
        or name in NATIVE_SOIL_ROADS
        or name in VOLCANIC_TRACK_BLENDS
        or name in SAND_RUT_BASES
        or name in BEACH_SAND_SURFACES
        or name in SANDSTONE_BLENDS
        or name in SMOOTH_PLANT_SURFACES
        or name.endswith((" bark", " crown", " rock"))
        or name.startswith("giant kelp ")
    ):
        shading_normals = vertex_normals(
            vertices, faces, area_floor=np.finfo(vertices.dtype).tiny
        )
    if shading_normals is not None:
        shaded = ctx.buffer(np.ascontiguousarray(shading_normals, dtype="f4"))
        attributes.append((shaded, "3f", "vertexNormal"))
    vao = surface_vao(ctx, program, points, idx, instances, attributes)
    # Fixed world meshes share one vectorized clip test per projection.
    fixed_box = None
    if len(placements) == 1 and tuple(placements[0]) == (0, 0, 0, 0, 1):
        fixed_box = np.array([(axis.min(), axis.max()) for axis in vertices.T])
    bounded = len(placements) > 1 or (fixed_box is None and len(faces) >= 1024)
    bounds = world_caster_bounds(vertices, placements) if bounded else None
    spheres = None
    if len(placements) > 1:
        # The three half axes are orthogonal. Their combined norm reaches
        # every corner, including rotated, scaled and offset templates.
        centres, axes = bounds
        spheres = np.column_stack((centres, np.linalg.norm(axes, axis=(1, 2))))
    return DrawBatch(
        name,
        vao,
        points,
        idx,
        placements,
        bounds,
        instances,
        tuple(attributes),
        spheres,
        pavement_response,
        has_support_normals,
        world_detail,
        fixed_box,
        sky_bounds(vertices, faces, placements, bounds),
        borrowed_geometry=shared is not None,
    )


def _probe_tree_meshes(ctx, prog, resources, families):
    """Borrow coarser resident foliage and scaffold buffers at the same placements."""
    probes = {}
    for family in families.values():
        _, coarse, vertices, faces = max(family, key=lambda item: item[0])
        indices = coarse.indices
        if faces is not None and (coarse.name.endswith(" bark") or coarse.name in PROBE_SPRAYS):
            reduce_faces = PROBE_SPRAYS.get(coarse.name, probe_stem_faces)
            reduced = reduce_faces(vertices, faces)
            if 0 < len(reduced) < len(faces):
                indices = ctx.buffer(np.ascontiguousarray(reduced, dtype="i4"))
                resources.callback(indices.release)
        for _, batch, _, _ in family:
            if batch.indices.size <= indices.size:
                continue
            vao = surface_vao(ctx, prog, coarse.points, indices, batch.instances, coarse.attributes)
            resources.callback(vao.release)
            if batch is coarse:
                probes[id(batch)] = replace(batch, vao=vao, indices=indices)
                continue
            bounds = world_caster_bounds(np.asarray(vertices, dtype="f4"), batch.placements)
            centres, axes = bounds
            spheres = np.column_stack((centres, np.linalg.norm(axes, axis=(1, 2))))
            probes[id(batch)] = replace(
                coarse, vao=vao, indices=indices, placements=batch.placements, instances=batch.instances,
                bounds=bounds, spheres=spheres, fixed_box=None, sky_bounds=None,
            )
    return probes


def shadow_projection(world, span, forward_offset, *, resolution=None, direction=None, centre=None):
    direction = np.asarray(world.sun if direction is None else direction)
    right = np.cross([0.0, 0.0, 1.0], direction)
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0.0, 0.0])
    right /= np.linalg.norm(right)
    up = np.cross(direction, right)
    center = (world.eye if centre is None else centre) + forward_offset * world.look
    width, depth = span
    light = np.eye(4)
    light[:3, :3] = np.array(
        [2 * right / width, 2 * up / width, -2 * direction / depth]
    )
    light[:3, 3] = -light[:3, :3] @ center
    if resolution is not None:
        step = 2.0 / resolution
        light[:2, 3] = np.rint(light[:2, 3] / step) * step
    return light


def clip_planes(matrix):
    return np.concatenate((matrix[3] + matrix[:3], matrix[3] - matrix[:3]))


class _SceneBatches:
    """Keep the ordered mesh list and its fixed bounds together across views."""

    def __init__(self, draws):
        self.draws = tuple(draws)
        self.fixed = _fixed_bounds(self.draws)

    def __iter__(self):
        return iter(self.draws)


def _clip_fixed_meshes(draws, matrix, *, shadow=False, probe_size=None):
    """Clip fixed boxes to the frustum and optionally to a single-sample probe grid."""
    scene = draws if isinstance(draws, _SceneBatches) else _SceneBatches(draws)
    if scene.fixed is None:
        return scene.draws
    return compress(scene.draws, _fixed_visibility(len(scene.draws), scene.fixed, matrix, shadow, probe_size))


def _fixed_bounds(draws):
    rows = []
    boxes = []
    for i, batch in enumerate(draws):
        if (box := getattr(batch, "fixed_box", None)) is not None:
            rows.append(i)
            boxes.append(box)
    if not rows:
        return None
    lo, hi = np.asarray(boxes, dtype=float).transpose(2, 0, 1)
    return np.asarray(rows), lo, hi, np.maximum(abs(lo), abs(hi))


def _between_samples(lo, hi, projection, error, size):
    """Reject boxes that fit entirely between two sample rows or columns."""
    half = (hi - lo) * .5
    clip = (lo + half) @ projection[:, :3].T + projection[:, 3]
    w = clip[:, 3]
    near = w - half @ np.abs(projection[3, :3]) - error
    safe_w = np.where(near > 0., w, 1.)
    skip = np.zeros(len(w), dtype=bool)
    for axis, length in enumerate(size):
        # With q = Xc/Wc at the box centre, the displacement of X/W is
        # (dX - q*dW) / W. Bound the numerator along the three half axes
        # together so perspective does not inflate thin, distant surfaces.
        q = clip[:, axis] / safe_w
        gradient = projection[axis, :3] - q[:, None] * projection[3, :3]
        radius = np.einsum("ij,ij->i", half, np.abs(gradient)) + (1. + np.abs(q)) * error
        # Pixel centres lie at half integers. Reserve one subpixel at
        # four bits of raster precision. Keep all boxes crossing the eye.
        scale = .5 * length
        pixel = (q + 1.) * scale
        gap = .5 - 1. / 16. - np.abs(pixel - np.rint(pixel))
        skip |= (near > 0.) & (radius * scale < near * gap)
    return skip


def _fixed_visibility(count, fixed, matrix, shadow, probe_size=None):
    rows, lo, hi, extent = fixed
    # Use the matrix rounded for GL, then evaluate the extreme corners in
    # double precision. The colour pass uses logarithmic depth.
    projection = np.asarray(matrix, dtype="f4").astype(float)
    planes = clip_planes(projection)
    if not shadow:
        planes = planes[[0, 1, 3, 4]]
    normal = planes[:, :3].T
    maximum = hi @ np.maximum(normal, 0) + lo @ np.minimum(normal, 0) + planes[:, 3]
    # Bound shader rounding even when the translation cancels the position.
    scale = np.abs(projection).sum(axis=0)
    error = 32 * np.finfo("f4").eps * (1 + scale[3] + extent @ scale[:3])
    visible = np.ones(count, dtype=bool)
    hidden = np.any(maximum < -error[:, None], axis=1)
    if probe_size is not None:
        hidden |= _between_samples(lo, hi, projection, error, probe_size)
    visible[rows] = ~hidden
    return visible


def casts_opaque_shadow(batch):
    return batch.name not in WATER_MATERIALS and batch.name != WINDOW_GLAZING


def shadow_vao(ctx, program, batch, instances):
    return surface_vao(ctx, program, batch.points, batch.indices, instances, ())


def spotlight_caster_mask(planes, centres, half_axes, spheres):
    """Project oriented bounds only where a sphere crosses a light plane."""
    normals = planes[:, :3].T
    if spheres is None or len(centres) < 128:
        radius = np.abs(half_axes @ normals).sum(axis=1)
        return (centres @ normals + planes[:, 3] + radius >= -1e-4).all(axis=1)

    # Orthogonal half axes fit inside the sphere. Leave rounding slack
    # on both sides so grazing boxes get the exact six-plane test.
    distance = normals.T @ centres.T + planes[:, 3, None]
    reach = np.linalg.norm(normals, axis=0)[:, None] * (1.001 * spheres[:, 3])
    keep = (distance >= 0).all(axis=0)
    edge = np.flatnonzero(~keep & (distance + reach >= -1.01e-4).all(axis=0))
    if len(edge):
        radius = np.abs(half_axes[edge] @ normals).sum(axis=1)
        keep[edge] = (centres[edge] @ normals + planes[:, 3] + radius >= -1e-4).all(axis=1)
    return keep


def shadow_casters(ctx, prog, draws, projection, *, perspective=False):
    planes = clip_planes(projection) if perspective else None
    casters, filtered = [], []
    for batch in _clip_fixed_meshes(draws, projection, shadow=True):
        if not casts_opaque_shadow(batch):
            continue
        if batch.bounds is None:
            casters.append((len(batch.placements), batch.vao))
            continue
        if perspective:
            keep = spotlight_caster_mask(planes, *batch.bounds, batch.spheres)
        else:
            keep = shadow_caster_mask(projection, *batch.bounds)
        _append_shadow_instances(ctx, prog, batch, keep, casters, filtered)
    return casters, filtered


def _append_shadow_instances(ctx, prog, batch, keep, casters, filtered):
    count = np.count_nonzero(keep)
    if not count:
        return
    vao = batch.vao
    if count != len(batch.placements):
        instances = ctx.buffer(batch.placements[keep])
        vao = shadow_vao(ctx, prog, batch, instances)
        filtered.extend((vao, instances))
    casters.append((count, vao))


def draw_shadow_depth(ctx, prog, casters, projection, tile):
    x, y, side = tile
    ctx.viewport = (x, y, side, side)
    prog["viewProjection"].write(projection.T.astype("f4").tobytes())
    for count, vao in casters:
        vao.render(instances=count)


def travel_light_width(padded):
    """Use the union of centred panels or the common area of moving windows."""
    offset = LOCAL_SHADOW_OFFSET if padded else -LOCAL_SHADOW_OFFSET
    return LOCAL_SHADOW_SPAN[0] + 2 * offset


def shadow_atlas_layout(*, resident=False, direct=True, skylight=True):
    """Pack the active celestial and sky maps in one depth sampler."""
    side = REGIONAL_SHADOW_RESOLUTION
    local = LOCAL_SHADOW_RESOLUTION
    near = NEAR_SHADOW_RESOLUTION
    columns, rows, tile = sky_layout(resident)
    sky_width, sky_height = (columns * tile, rows * tile) if skylight else (0, 0)
    if not direct:
        # Keep the sampler complete even when only local lights cast shadows.
        return (max(1, sky_width), max(1, sky_height)), 0, {}

    def padded(size, span, offset, count=SHADOW_CELLS):
        if not resident:
            return size
        # Each edge needs the forward reach and one cell for independent
        # rounding of the sample window and the eye-centred capture.
        cells = ceil(count * offset / span) + 1
        return size + 2 * cells * ceil(size / count)

    regional = padded(side, REGIONAL_SHADOW_SPAN[0], REGIONAL_SHADOW_OFFSET)
    mid = padded(side, MID_SHADOW_WIDTH, MID_SHADOW_OFFSET)
    local = padded(local, LOCAL_SHADOW_SPAN[0], LOCAL_SHADOW_OFFSET)
    near = padded(near, NEAR_SHADOW_WIDTH, NEAR_SHADOW_OFFSET, NEAR_SHADOW_CELLS)
    width = max(regional + mid, sky_width + near + local)
    height = max(regional + max(sky_height, local), mid + near)
    tiles = {
        "regionalShadowTile": (0, 0, regional),
        "midShadowTile": (regional, 0, mid),
        "localShadowTile": (sky_width, regional, local),
        "nearShadowTile": (width - near, mid, near) if resident else (sky_width + local, side, near),
    }
    return (width, height), regional, tiles


def shadow_program(ctx, resources):
    depth = ctx.program(
        vertex_shader=shader(HERE / "reference.vert"), fragment_shader=shader(HERE / "shadow.frag")
    )
    resources.callback(depth.release)
    return depth


def depth_batch(ctx, depth, batch, resources):
    """Borrow position, index and instance buffers for the depth shader."""
    vao = shadow_vao(ctx, depth, batch, batch.instances)
    resources.callback(vao.release)
    return replace(batch, vao=vao)


def shadow_passes(world, direction):
    regional = shadow_projection(world, REGIONAL_SHADOW_SPAN, REGIONAL_SHADOW_OFFSET, direction=direction)
    mid = shadow_projection(
        world, (MID_SHADOW_WIDTH, LOCAL_SHADOW_SPAN[1]), MID_SHADOW_OFFSET,
        resolution=REGIONAL_SHADOW_RESOLUTION, direction=direction,
    )
    local = shadow_projection(
        world, LOCAL_SHADOW_SPAN, LOCAL_SHADOW_OFFSET,
        resolution=LOCAL_SHADOW_RESOLUTION, direction=direction
    )
    near = shadow_projection(
        world,
        (NEAR_SHADOW_WIDTH, LOCAL_SHADOW_SPAN[1]),
        NEAR_SHADOW_OFFSET,
        resolution=NEAR_SHADOW_RESOLUTION,
        direction=direction,
    )
    # All three detail levels share the plane used to test regional casters.
    near[2] = mid[2] = local[2]
    return (
        ("shadowMatrix", "regionalShadowTile", regional),
        ("midShadowMatrix", "midShadowTile", mid),
        ("localShadowMatrix", "localShadowTile", local),
        ("nearShadowMatrix", "nearShadowTile", near),
    )


class ShadowTiles:
    """Retain direct-light depth in the fixed scene's shared atlas."""

    def __init__(self, world, direction, target, *, station_width=None):
        self.eye = world.eye.copy()
        self.station_width = station_width
        self.anchors = {tile: matrix[:3, 3].copy() for _, tile, matrix in shadow_passes(world, direction)}
        self.target = target
        self.valid = {}
        self.updated = ()

    def capture(self, sample, tile, bounds, centre):
        x, y, side = bounds
        if tile == "nearShadowTile":
            if self.station_width is not None:
                # All panorama panels and walking views sample one fixed
                # light field. Use the complete padded tile, including on return.
                sample[:2, :3] *= NEAR_SHADOW_WIDTH / self.station_width
                sample[:2, 3] = -sample[:2, :3] @ self.eye
                return sample, bounds
            base = NEAR_SHADOW_RESOLUTION
        elif tile == "localShadowTile":
            base = LOCAL_SHADOW_RESOLUTION
        else:
            base = REGIONAL_SHADOW_RESOLUTION
        # Preserve the original texel phase even for regional shadows,
        # which have no absolute texel snap. Anchor rounding avoids drift
        # when the view moves and the capture stays fixed.
        origin = self.anchors[tile][:2]
        centre = origin + np.rint((centre - origin) * (base / 2)) * (2. / base)
        shift = np.rint((centre - sample[:2, 3]) * (base / 2)).astype(int)
        offset = (side - base) // 2 + shift
        matrix = sample.copy()
        matrix[:2, 3] = centre
        matrix[:2] *= base / side
        if self.station_width is not None and tile == "localShadowTile":
            # Travel reuses the light around the eye, not the forward
            # subwindow of whichever panorama panel happened to draw last.
            sample[:] = matrix
            return matrix, bounds
        return matrix, (x + int(offset[0]), y + int(offset[1]), base)

    def select(self, passes, tiles, eye):
        # A sample window moves with the view, even on frames that reuse
        # the entire depth atlas. Only the capture controls invalidation.
        step = 2. / SHADOW_CELLS
        padded = tiles["regionalShadowTile"][2] > REGIONAL_SHADOW_RESOLUTION
        windows = tiles.copy()
        returning = np.array_equal(eye, self.eye)
        changed = []
        for uniform, tile, sample in passes:
            anchor = self.anchors[tile]
            near = tile == "nearShadowTile"
            # Keep near contacts on their single-texel grid. All three
            # detail levels still use the same plane along the light ray.
            start = 2 if near else 0
            position = sample[start:3, 3]
            origin = anchor[start:]
            position[:] = origin + step * np.rint((position - origin) / step)
            matrix = sample
            if padded:
                # Start travel cells at the initial eye, independent of
                # where the initial view falls inside a capture cell.
                axes = sample[:3, :3]
                # The near sampling window follows every texel. Reuse its
                # capture across wider XY cells while keeping the shared Z.
                pitch = np.array([2. / NEAR_SHADOW_CELLS, 2. / NEAR_SHADOW_CELLS, step]) if near else step
                centre = -axes @ self.eye + pitch * np.rint((axes @ (self.eye - eye)) / pitch)
                sample[2, 3] = centre[2]
                matrix, windows[tile] = self.capture(sample, tile, tiles[tile], centre[:2])
            old = self.valid.get(tile)
            if np.array_equal(old, matrix):
                continue
            # The padding for turns can also absorb travel. Only shift whole
            # texels on the same light plane, with the full filter window
            # inside this tile. Restore the original capture on return.
            if padded and not returning and old is not None and np.array_equal(old[2], matrix[2]):
                x, y, side = tiles[tile]
                u, v, base = windows[tile]
                dx, dy = np.rint((old[:2, 3] - matrix[:2, 3]) * (side / 2)).astype(int)
                u, v = u + int(dx), v + int(dy)
                if x <= u <= x + side - base and y <= v <= y + side - base:
                    windows[tile] = u, v, base
                    continue
            changed.append((uniform, tile, matrix))
            self.valid.pop(tile, None)
        self.updated = tuple(tile for _, tile, _ in changed)
        clear_sun_tiles(self.target, {tile: tiles[tile] for tile in self.updated})
        return changed, windows


def render_shadows(ctx, prog, draws, world, tiles, direction=None, *, depth, instances=None, retained=None):
    passes = shadow_passes(world, direction)
    samples = passes
    windows = tiles
    if retained is not None:
        passes, windows = retained.select(samples, tiles, world.eye)
    for matrix, tile_uniform, projection in samples:
        prog[matrix].write(projection.T.astype("f4").tobytes())
        prog[tile_uniform].value = windows[tile_uniform]
    if not passes:
        return None
    prog["regionalShadowSpan"].value = REGIONAL_SHADOW_SPAN
    width, length = LOCAL_SHADOW_SPAN
    prog["localShadowSpan"].value = width * windows["localShadowTile"][2] / LOCAL_SHADOW_RESOLUTION, length
    prog["midShadowWidth"].value = MID_SHADOW_WIDTH
    width = retained.station_width if retained is not None else None
    prog["nearShadowWidth"].value = width or NEAR_SHADOW_WIDTH
    caster_lists = [
        shadow_casters(ctx, depth, draws, matrix) for _, _, matrix in passes
    ]
    query = ctx.query(time=True)
    with query:
        for (_, tile_uniform, matrix), (casters, _) in zip(
            passes, caster_lists, strict=True
        ):
            draw_shadow_depth(ctx, depth, casters, matrix, tiles[tile_uniform])
            if instances is not None:
                instances.draw(depth, matrix, tiles[tile_uniform][2])
    for _, resources in caster_lists:
        for resource in resources:
            resource.release()
    if retained is not None:
        retained.valid.update((tile, matrix) for _, tile, matrix in passes)
    return query


def spotlight_projection(spotlight, position):
    # Heading fixes the transverse axis even for a vertical beam.
    heading = radians(spotlight.heading_deg)
    forward = np.asarray(spotlight.direction)
    right = (cos(heading), -sin(heading), 0.0)
    up = (
        right[1] * forward[2],
        -right[0] * forward[2],
        cos(radians(spotlight.pitch_deg)),
    )
    view = np.eye(4)
    view[:3, :3] = (right, up, -forward)
    view[:3, 3] = -view[:3, :3] @ position
    far = spotlight.reach_m
    near = min(0.05, spotlight.radius_m * 0.5)
    focal = 1.0 / tan(radians(spotlight.beam_deg / 2))
    clip = np.array(
        [
            [focal, 0, 0, 0],
            [0, focal, 0, 0],
            [0, 0, -(far + near) / (far - near), -2 * far * near / (far - near)],
            [0, 0, -1, 0],
        ]
    )
    return clip @ view


def spotlights_in_views(world, views):
    """Keep the entire reach of a light for every pass that samples the atlas."""
    if not views or not world.spotlights:
        return world.spotlights
    centres = np.asarray([light.position(world.frame) for light in world.spotlights])
    radii = np.asarray([light.reach_m for light in world.spotlights])[:, None]
    keep = np.zeros(len(centres), dtype=bool)
    for view in views:
        planes = clip_planes(view)
        normals = planes[:, :3].T
        distance = centres @ normals + planes[:, 3]
        keep |= (distance + radii * np.linalg.norm(normals, axis=0) >= -1e-4).all(
            axis=1
        )
    return tuple(
        light for light, hit in zip(world.spotlights, keep, strict=True) if hit
    )


def draw_spotlight_depth(ctx, draws, projections, columns, size):
    """Borrow the mesh buffers for the atlas. Only the depth bindings are temporary."""
    with ExitStack() as stack:
        depth = ctx.program(
            vertex_shader=shader(HERE / "reference.vert"),
            fragment_shader="#version 410 core\nvoid main() {}",
        )
        stack.callback(depth.release)
        batches = _SceneBatches(depth_batch(ctx, depth, b, stack) for b in draws if casts_opaque_shadow(b))
        for i, projection in enumerate(projections):
            tile = (i % columns * size, i // columns * size, size)
            casters, filtered = shadow_casters(
                ctx, depth, batches, projection, perspective=True
            )
            try:
                draw_shadow_depth(ctx, depth, casters, projection, tile)
            finally:
                for resource in filtered:
                    resource.release()


def resident_spotlights(ctx, prog, draws, world, resources):
    """Keep camera-independent light projections and casters for the scene lifetime."""
    if not world.spotlights:
        return ()
    # Limit persistent depth storage to 256 MiB. Larger scenes use view culling.
    limit = min(8192, ctx.info["GL_MAX_TEXTURE_SIZE"])
    if len(world.spotlights) > (limit // SPOTLIGHT_SHADOW_SIZE) ** 2:
        return ()
    textures = render_spotlight_shadows(ctx, prog, draws, world)
    for texture in textures:
        resources.callback(texture.release)
    return textures


def render_spotlight_shadows(ctx, prog, draws, world, views=()):
    lights = spotlights_in_views(world, views)
    count = len(lights)
    if not count:
        prog["spotlightCount"].value = 0
        return ()
    columns = ceil(sqrt(count))
    rows = (count + columns - 1) // columns
    size = SPOTLIGHT_SHADOW_SIZE
    atlas_size = (columns * size, rows * size)
    if max(*atlas_size, count) > ctx.info["GL_MAX_TEXTURE_SIZE"]:
        raise ValueError("spotlights exceed the GLSL shadow atlas capacity")
    table = np.zeros((count, 8, 4), dtype="f4")
    projections = []
    for i, light in enumerate(lights):
        position = light.position(world.frame)
        projection = spotlight_projection(light, position)
        projections.append(projection)
        outer_cos, inner_cos = light.beam_cosines
        table[i, 0] = (*position, light.radius_m)
        table[i, 1] = (*light.direction, outer_cos)
        table[i, 2] = (*light.reference_intensity, inner_cos)
        table[i, 3, 0] = light.reach_m
        table[i, 4:] = projection.T
    table, origin, cells = spotlight_grid(table, ctx.info["GL_MAX_TEXTURE_SIZE"])
    data = ctx.texture((table.shape[1], len(table)), 4, table, dtype="f4")
    data.use(SPOTLIGHT_TEXTURE_UNIT)
    prog["spotlightCount"].value = count
    prog["spotlightGrid"].value = origin
    prog["spotlightCells"].value = cells
    prog["spotlightShadowColumns"].value = columns

    atlas = ctx.depth_texture(atlas_size)
    atlas.repeat_x = atlas.repeat_y = False
    atlas.filter = (moderngl.LINEAR, moderngl.LINEAR)
    target = ctx.framebuffer(depth_attachment=atlas)
    target.use()
    target.clear(depth=1)
    try:
        draw_spotlight_depth(ctx, draws, projections, columns, size)
    finally:
        target.release()
    atlas.use(SPOTLIGHT_DEPTH_UNIT)
    return data, atlas


def skylight_candidates(centre, span, centres, half_axes):
    """Conservative union of all rotated skylight clip volumes."""
    width, depth = span
    # Shadow projections snap the transverse centre by up to half a texel.
    # Include that shift and the clip tolerance used by shadow_caster_mask.
    half = width * (0.50005 + 0.5 / SKYLIGHT_TILE)
    radius = sqrt(2 * half**2 + (0.50005 * depth)**2)
    # A box projects by at most the sum of its half-axis lengths on each
    # light axis. The diagonal bounds all three independent plane tests.
    reach = np.linalg.norm(half_axes, axis=2).sum(axis=1)
    offset = centres - centre
    return np.einsum("ij,ij->i", offset, offset) <= (radius + sqrt(3) * reach + 1e-3)**2


def skylight_batches(ctx, prog, draws, centre, span, resources):
    """Compact distant instances once for all sky directions, retaining draw order."""
    for batch in draws:
        if not casts_opaque_shadow(batch):
            continue
        if batch.bounds is None:
            yield batch
            continue
        # A box with its centre inside the inscribed sphere intersects every
        # sky projection, even after the transverse half-texel snap.
        width, depth = span
        radius = 0.5 * min(width * (1 - 1 / SKYLIGHT_TILE), depth)
        offset = batch.bounds[0] - centre
        if (np.einsum("ij,ij->i", offset, offset) <= radius**2).all():
            yield replace(batch, bounds=None)
            continue
        keep = skylight_candidates(centre, span, *batch.bounds)
        if not keep.any():
            continue
        if keep.all():
            yield batch
            continue
        placements = batch.placements[keep]
        instances = ctx.buffer(placements)
        resources.callback(instances.release)
        vao = shadow_vao(ctx, prog, batch, instances)
        resources.callback(vao.release)
        yield replace(
            batch, vao=vao, instances=instances, placements=placements,
            bounds=tuple(values[keep] for values in batch.bounds),
        )


class SkylightCasters:
    """Pack the same casters once for all sky directions, in transmission order."""

    def __init__(self, groups):
        self.draws = list(chain.from_iterable(groups.values()))
        self.fixed = _fixed_bounds(self.draws)
        self.groups = []
        pieces = []
        offset = 0
        index = 0
        for transmission, batches in groups.items():
            entries = []
            for batch in batches:
                section = None
                if batch.bounds is not None:
                    pieces.append(batch.bounds)
                    end = offset + len(batch.placements)
                    section = slice(offset, end)
                    offset = end
                entries.append((index, batch, section))
                index += 1
            if entries:
                self.groups.append((transmission, entries))
        self.instances = None
        if pieces:
            centres, axes = (np.concatenate(parts) for parts in zip(*pieces, strict=True))
            # One large canopy must not inflate the edge band for every grass blade.
            self.instances = centres, axes, np.abs(axes).max(axis=(1, 2))

    def project(self, ctx, prog, matrix):
        visible = None
        if self.fixed is not None:
            visible = _fixed_visibility(len(self.draws), self.fixed, matrix, True)
        if self.instances is not None:
            centres, axes, extent = self.instances
            mask = shadow_caster_mask(matrix, centres, axes, extent=extent)
        for transmission, entries in self.groups:
            casters, filtered = [], []
            for index, batch, section in entries:
                if visible is not None and not visible[index]:
                    continue
                if section is None:
                    casters.append((len(batch.placements), batch.vao))
                else:
                    _append_shadow_instances(ctx, prog, batch, mask[section], casters, filtered)
            if casters:
                yield transmission, casters, filtered


def sky_transmission(batch):
    diffuse = DIFFUSE_TRANSMISSION.get(batch.name, 0.0)
    if not diffuse:
        return 0.0
    _, colour, _ = surface_properties(batch.name)
    return float(np.clip(diffuse * np.dot(colour, V_LUMA), 0, 1))


def _skylight_directions(count):
    strata = np.arange(count) + 0.5
    vertical = strata / count
    azimuth = strata * np.pi * (3 - np.sqrt(5))
    radius = np.sqrt(1 - vertical**2)
    return np.column_stack((radius * np.cos(azimuth), radius * np.sin(azimuth), vertical))


class SkylightMaps:
    """Sample moving windows of a fixed set of orthographic depth maps."""

    def __init__(self, world, volume, origin_y, padded):
        columns, _, self.side = sky_layout(padded)
        self.volume = volume
        self.window_key = None
        self.origin_y = origin_y
        self.columns = columns
        self.directions = _skylight_directions(np.prod(SKYLIGHT_ATLAS_TILES))
        self.projections = np.array([
            shadow_projection(
                world,
                volume.span,
                volume.forward_offset,
                resolution=self.side,
                direction=direction,
                centre=volume.centre,
            )
            for direction in self.directions
        ])
        self.centre = volume.centre
        self.origins = self.projections[:, :3, 3].copy()
        self.cells = np.zeros_like(self.origins)

    def move_window(self, centre):
        """Recenter only light directions whose padded tile no longer fits."""
        if np.array_equal(centre, self.centre):
            return ()
        self.centre = centre
        width, depth = self.volume.span
        stride = self.side - SKYLIGHT_TILE
        scale = np.array([self.side, self.side, self.side * depth / width]) * .5
        # Snap in each light's own coordinates. Integer transverse offsets
        # preserve both the receiver grid and the stochastic foliage cells.
        target = (self.projections[:, :3, :3] * scale[:, None]) @ -centre
        target[:, :2] = np.rint(target[:, :2])
        cells = np.rint((target - self.origins * scale) / stride)
        changed = np.flatnonzero(np.any(cells != self.cells, axis=1))
        self.cells = cells
        self.projections[:, :3, 3] = self.origins + cells * stride / scale
        return tuple(map(int, changed))

    def matches(self, volume):
        return volume.span == self.volume.span and np.array_equal(volume.centre, self.volume.centre)

    def tile(self, i):
        return i % self.columns * self.side, self.origin_y + i // self.columns * self.side, self.side

    def sample_offset(self, i):
        # Keep the same random cell for transmitting leaves after padding.
        translation = np.rint(self.projections[i][:2, 3] * (self.side / 2)).astype(int)
        return translation + self.tile(i)[:2] + (self.side - SKYLIGHT_TILE) // 2

    def windows(self, centre=None):
        matrices = np.array(self.projections)
        tiles = np.array([self.tile(i) for i in range(len(matrices))], dtype="i4")
        if centre is not None and self.side != SKYLIGHT_TILE:
            # Keep depth and the stochastic transmission grid in capture
            # coordinates. Translate only the two receiver axes by whole texels.
            axes = matrices[:, :2, :3] * (self.side / 2)
            origins = np.rint(matrices[:, :2, 3] * (self.side / 2))
            sample = np.rint(axes @ -centre)
            tiles[:, :2] += ((self.side - SKYLIGHT_TILE) // 2 + origins - sample).astype("i4")
            tiles[:, 2] = SKYLIGHT_TILE
            matrices[:, :2, :3] = axes * (2 / SKYLIGHT_TILE)
            matrices[:, :2, 3] = sample * (2 / SKYLIGHT_TILE)
        # Both shading paths use the spare row for the incident direction.
        matrices[:, 3, :3] = self.directions
        return matrices, tiles

    @property
    def travel_fade(self):
        """Fade between the edge and corner of the full square, including padding."""
        radius = self.volume.fade[1] * self.side / SKYLIGHT_TILE
        return radius, sqrt(2.) * radius

    def bind_travel(self, prog):
        """Put the sparse hemisphere first. Smooth facades use the remaining directions too."""
        directions = _skylight_directions(SKYLIGHT_TRAVEL_TAPS)
        sparse = np.argmax(directions @ self.directions.T, axis=1)
        ids = np.concatenate((sparse, np.setdiff1d(np.arange(len(self.directions)), sparse)))
        matrices, tiles = self.windows()
        prog["skyFrame"].write(np.ascontiguousarray(matrices[ids].transpose(0, 2, 1), dtype="f4"))
        prog["skyTile"].write(tiles[ids])
        prog["skyCentre"].value = tuple(self.centre)
        prog["skyFade"].value = self.travel_fade
        width, depth = self.volume.span
        prog["skyTexelDepth"].value = width / (self.side * depth)

    def bind(self, prog, centre, volume):
        # The coverage fade follows the continuous camera between grid updates.
        prog["skylightCentre"].value = tuple(volume.centre)
        prog["skylightFade"].value = volume.fade
        key = tuple(centre)
        if self.window_key == key:
            return
        self.window_key = key
        matrices, tiles = self.windows(centre)
        prog["skylightShadowTile"].write(tiles.tobytes())
        prog["skylightFrame"].write(matrices.transpose(0, 2, 1).astype("f4").tobytes())


def render_skylight(ctx, prog, draws, world, radiance, maps, *, depth, groups=None, instances=None, tiles=None):
    volume = maps.volume
    side = maps.side
    if tiles is None:
        tiles = range(len(maps.projections))
    by_transmission = {}
    for batch in draws:
        by_transmission.setdefault(sky_transmission(batch), []).append(batch)
    with ExitStack() as shared:
        centre = maps.centre + volume.forward_offset * world.look
        span = volume.span
        if side > SKYLIGHT_TILE:
            # Enclose every independently snapped capture, including rounding.
            pad = (side - SKYLIGHT_TILE + 2) * span[0] / side
            span = (span[0] + pad, span[1] + pad)
        for transmission, batches in by_transmission.items():
            by_transmission[transmission] = list(skylight_batches(ctx, depth, batches, centre, span, shared))
        packed = SkylightCasters(by_transmission)
        query = ctx.query(time=True)
        with query:
            for i in tiles:
                matrix, direction = maps.projections[i], maps.directions[i]
                tile = maps.tile(i)
                offset = maps.sample_offset(i)
                depth["skylightSampleOffset"].value = tuple(offset)
                depth["skylightSampleDirection"].value = tuple(direction)
                if groups is not None:
                    ctx.viewport = (*tile[:2], side, side)
                    groups.draw(matrix, offset, direction, sky_transmission)
                if instances is not None:
                    instances.draw(depth, matrix, side, skylight=True)
                for transmission, casters, resources in packed.project(ctx, depth, matrix):
                    depth["skylightShadowTransmission"].value = transmission
                    draw_shadow_depth(ctx, depth, casters, matrix, tile)
                    for resource in resources:
                        resource.release()
    depth["skylightShadowTransmission"].value = 0.0
    prog["skylightRadiance"].write(
        sample_radiance(radiance, maps.directions).astype("f4").tobytes()
    )
    prog["skylightInverseDepth"].value = 1. / volume.span[1]
    return query


def detail_texture(ctx, textures, detail):
    if detail not in textures:
        pixels = ground_detail(detail)
        texture = ctx.texture(pixels.shape[:2], 4, np.ascontiguousarray(pixels), dtype="f4")
        texture.build_mipmaps()
        # Keep aggregate visible across a foreshortened walk without
        # sharpening the unresolved direction along the line of sight.
        if detail == "sidewalk concrete" and ctx.max_anisotropy > 1:
            texture.anisotropy = min(4, ctx.max_anisotropy)
        textures[detail] = texture
    return textures[detail]


def cover_texture(ctx, cover):
    dtype = "f4" if cover.pixels.dtype == np.float32 else "f1"
    texture = ctx.texture(cover.pixels.shape[1::-1], 4, np.ascontiguousarray(cover.pixels), dtype=dtype)
    texture.repeat_x = texture.repeat_y = False
    texture.build_mipmaps()
    return texture, cover.transform


def cover_pair(ctx, prog, cover, prefix):
    if cover is None:
        return None
    coarse, transform = cover_texture(ctx, cover)
    detail = cover.detail
    fine, fine_transform = (
        cover_texture(ctx, detail) if detail is not None else (coarse, transform)
    )
    prog[f"{prefix}Transform"].value = transform
    prog[f"{prefix}DetailTransform"].value = fine_transform
    prog[f"{prefix}DetailFade"].value = detail.fade_m if detail is not None else (0, 1)
    return (coarse, transform, cover.materials), (fine, fine_transform)


def view_batches(ctx, prog, draws, matrix, *, indirect=None, depth=None, probe_size=None, mask=None):
    """Keep instances touching this view, borrowing the original mesh and material buffers."""
    # Test the exact matrix sent to GL. Use only the four side planes to
    # avoid cancellation between the depth and W rows at the far clip.
    projection = np.asarray(matrix, dtype="f4")
    key = projection.tobytes()
    planes = clip_planes(projection)[[0, 1, 3, 4]]
    support = np.column_stack((planes[:, :3], np.linalg.norm(planes[:, :3], axis=1)))
    # Allow for float32 vertex rotation, translation and projection even
    # when large camera and instance offsets almost cancel.
    slack = 32 * np.finfo("f4").eps * np.abs(projection).sum(axis=0)
    slope = slack[:3].sum()
    # Consume the fixed terrain and buildings first. At the first indirect
    # draw their completed depth is available without a separate prepass.
    pending = indirect is not None
    for batch in _clip_fixed_meshes(draws, projection, probe_size=probe_size):
        if pending and id(batch) in indirect.jobs:
            indirect.select(
                support, planes[:, 3], slack[3], slope, projection, depth, probe=probe_size is not None, mask=mask,
            )
            pending = False
        spheres = batch.spheres
        if spheres is None or (indirect is not None and id(batch) in indirect.jobs):
            yield batch
            continue
        if key in batch.views:
            if (view := batch.views[key]) is not None:
                yield view
            continue
        extent = max(np.abs(spheres).max(), np.abs(batch.placements).max())
        limits = -planes[:, 3] - (slack[3] + slope * (1 + extent))
        keep = ~np.any(support @ spheres.T < limits[:, None], axis=0)
        if not keep.any():
            batch.views[key] = None
            continue
        if keep.all():
            yield batch
            continue
        placements = batch.placements[keep]
        instances = ctx.buffer(placements)
        try:
            vao = surface_vao(ctx, prog, batch.points, batch.indices, instances, batch.attributes)
        except Exception:
            instances.release()
            raise
        view = replace(batch, vao=vao, instances=instances, placements=placements, bounds=None, spheres=None)
        batch.views[key] = view
        yield view


def _bind_detail_frame(prog, frame):
    prog["detailFrameScale"].value = tuple(frame.scale)
    prog["detailWaves"].write(WAVES.astype("f4").tobytes())
    prog["broadWaveStretch"].value = WAVE_STRETCH[1]
    prog["fineWavePhase"].value = tuple(frame.phase(WAVE_STRETCH[0]))
    prog["broadWavePhase"].value = tuple(frame.phase(WAVE_STRETCH[1]))
    prog["barkBoxBlend"].value = BARK_BOX_BLEND
    mineral_waves, mineral_phase = regional_waves(frame, METRES_PER_DEGREE)
    prog["mineralWaveEast"].value = tuple(mineral_waves[:, 0])
    prog["mineralWaveNorth"].value = tuple(mineral_waves[:, 1])
    prog["mineralWavePhase"].value = tuple(mineral_phase)
    prog["mineralWaveWeights"].value = REGIONAL_WAVE_WEIGHTS


def _detail_fields(detail, base, rough, frame):
    values = {
        "detailTint": surface_detail_tint(detail, base) or (1, 1, 1),
        "detailVaried": detail in VARIED_DETAILS,
        "detailRegionalVariation": regional_variation(detail),
        "asphaltPolish": ASPHALT_POLISH if detail == "asphalt" else (0, 0),
        "waveMetres": tuple(WARP_METRES) if detail not in UNWARPED_DETAILS else (0, 0, 0),
    }
    if detail is not None:
        values["detailScale"] = surface_detail_scale(detail, base)
        values["detailResponse"] = detail_response(detail, rough)
        values["detailAggregate"] = aggregate_tint_slope(detail)
        if detail in VARIED_DETAILS:
            fine, broad, _ = detail_scale(detail)
            values["detailFineOffset"] = tuple(frame.offset(fine))
            values["detailBroadOffset"] = tuple(frame.offset(broad))
    return values


def _surface_parameters(
    resolve_detail, terrain, frame, bed_map, snow_depth_m, exterior_entrance_light_level, batch,
):
    """Resolve one material variant without changing the current draw state."""
    values = {}
    bindings = {}
    name = batch.name
    water = name in WATER_MATERIALS
    transition = terrain.get(GROUND_TRANSITION)
    habitat = terrain.get(HABITAT_COVER)
    understory = terrain.get(UNDERSTORY_COVER)
    dampness = terrain.get(SHORE_DAMPNESS)
    vegetation = terrain.get(DISTANT_VEGETATION)
    values["hasSupportNormals"] = batch.has_support_normals
    values["worldDetail"] = batch.world_detail
    base, rgb, rough = surface_properties(name)
    values["hasGroundTransition"] = transition is not None and base in transition[2]
    values["hasHabitatCover"] = habitat is not None and base in habitat[2]
    values["hasUnderstoryCover"] = understory is not None and base in understory[2]
    values["hasShoreDampness"] = dampness is not None and base in dampness[2]
    values["hasDistantVegetation"] = vegetation is not None and base in vegetation[2]
    values["surface"] = (*rgb, rough)
    values["surfaceEmission"] = surface_emission(
        name, exterior_entrance_light_level
    )
    values["surfaceMoisture"] = (
        (SOIL_WET_ALBEDO_FACTOR, 1, SOIL_WET_ROUGHNESS, 1)
        if name == CHANNEL_BANK
        else (*batch.pavement_response, wet_pavement_roughness(name), 0)
    )
    values["backfaceReflectance"] = BACKFACE_REFLECTANCE.get(base, rgb)
    values["metalness"] = METALLIC.get(name, 0.0)
    values["specularWeight"] = SPECULAR_WEIGHT.get(base, 1.0)
    values["diffuseTransmission"] = DIFFUSE_TRANSMISSION.get(name, 0.0)
    values["waterSurface"] = water
    values["snowCover"] = ground_snow(base, snow_depth_m)
    if base == "distant terrain":
        mode = HORIZON_COVER
    elif LANDSCAPE_COVER in terrain and base in terrain[LANDSCAPE_COVER][2]:
        mode = LANDSCAPE_COVER
    else:
        mode = 0
    values["terrainCoverMode"] = mode
    if mode:
        values["terrainTransform"] = terrain[mode][1]
    values["landscapeBlend"] = LANDSCAPE_BLEND.get(base, (0, 1))
    values["landscapeSubstrate"] = base in LANDSCAPE_SUBSTRATES
    values["glassIor"] = GLASS_IOR if base == "glass" else 1.0
    detail = SURFACE_DETAIL.get(base)
    values.update(_detail_fields(detail, base, rough, frame))
    target = GROUND_BLENDS.get(name, GROUND_BLENDS.get(base))
    overlay = SURFACE_DETAIL.get(target)
    values["overlayRegionalVariation"] = regional_variation(overlay)
    secondary = SECONDARY_GROUND_BLENDS.get(name)
    secondary_detail = None
    values["secondaryGroundMode"] = secondary[1] if secondary else 0
    if secondary:
        material, _ = secondary
        secondary_detail = SURFACE_DETAIL[material]
        fine, broad, height = surface_detail_scale(secondary_detail, material)
        values["secondaryGroundScale"] = fine, broad, height
        values["secondaryGroundColour"] = SURFACES[material][0]
        values["secondaryGroundTint"] = (
            surface_detail_tint(secondary_detail, material) or (1.0, 1.0, 1.0)
        )
        values["secondaryFineOffset"] = tuple(frame.offset(fine))
        values["secondaryBroadOffset"] = tuple(frame.offset(broad))
        # Secondary blends and shore substrate use separate draws.
        bindings[SHORE_TEXTURE_UNIT] = resolve_detail(secondary_detail)
    values["beddedDetail"] = detail in BEDDED_SANDSTONE_DETAILS
    values["beddedOverlay"] = overlay in BEDDED_SANDSTONE_DETAILS
    for layer, material in (("detail", detail), ("overlay", overlay)):
        if material not in BEDDED_SANDSTONE_DETAILS:
            continue
        gradient, datum = bedding_projection(material, frame.origin, frame.scale)
        fine, broad, _ = detail_scale(material)
        values[f"{layer}Bedding"] = tuple(gradient)
        values[f"{layer}BeddingPhase"] = (
            datum % fine, datum % broad, *bedding_phase(datum)
        )
    runoff = name == RETAINING_RUNOFF_SURFACE
    litter = name == SUBSTRATE_SURFACES["ground"]
    shore = (
        not runoff
        and secondary is None
        and SHORE_SUBSTRATE in terrain
        and base in terrain[SHORE_SUBSTRATE][2]
    )
    values["hasShoreSubstrate"] = shore
    values["hasGroundBlend"] = target is not None
    values["concreteJoint"] = WALK_JOINT if name == "sidewalk" else (0, 0, 0, 0)
    values["surfaceColonization"] = target in COLONIZATION_MATERIALS
    values["hasWallRunoff"] = runoff
    values["hasWoodlandLitter"] = litter
    if runoff:
        bindings[SURFACE_DEPOSIT_TEXTURE_UNIT] = resolve_detail(WALL_RUNOFF)
    if litter:
        bindings[SURFACE_DEPOSIT_TEXTURE_UNIT] = resolve_detail(LEAF_LITTER_DETAIL)
    woodland_relief = (
        float(litter or detail == LEAF_LITTER_DETAIL),
        float(overlay == LEAF_LITTER_DETAIL),
        float(secondary_detail == LEAF_LITTER_DETAIL),
    )
    if any(woodland_relief):
        bindings[WOODLAND_RELIEF_TEXTURE_UNIT] = resolve_detail(WOODLAND_RELIEF)
    values["woodlandReliefLayers"] = woodland_relief
    values["hasDetail"] = detail is not None
    values["smoothBedRelief"] = (
        detail in SMOOTH_HEIGHT_DETAILS, overlay in SMOOTH_HEIGHT_DETAILS,
    )
    values["detailFadeM"] = FINE_DETAIL_FADE_M.get(detail, 0.0)
    values["blendDetailAxes"] = base.endswith(" bark") or detail in (
        "granodiorite",
        BEDROCK_DETAIL,
        "summit granite",
        WADI_FRACTURE_DETAIL,
        KORBOUS_FRACTURE_DETAIL,
    )
    values["planarDetail"] = 2 if detail == CANOPY_DETAIL else int(detail in PLANAR_DETAILS)
    if water:
        bindings[2] = bed_map
    elif detail is not None:
        bindings[2] = resolve_detail(detail)
    if target is not None:
        values["overlayFadeM"] = FINE_DETAIL_FADE_M.get(overlay, 0.0)
        values["overlayScale"] = surface_detail_scale(overlay, target)
        overlay_colour, overlay_roughness = SURFACES[target]
        values["overlayResponse"] = detail_response(overlay, overlay_roughness)
        values["walkDustFalloff"] = WALK_DUST_FALLOFF if base in WALK_COVER else (0, 0, 0, 0)
        values["overlayAggregate"] = aggregate_tint_slope(overlay)
        values["overlayColour"] = overlay_colour
        values["overlayRoughness"] = overlay_roughness
        values["overlayTint"] = (
            STONE_MOSS_RGB
            if target in COLONIZATION_MATERIALS
            else surface_detail_tint(overlay, target) or (1, 1, 1)
        )
        values["overlayVaried"] = overlay in VARIED_DETAILS
        values["overlayBlendAxes"] = target.endswith(" bark") or overlay == BEDROCK_DETAIL
        if overlay in VARIED_DETAILS:
            fine, broad, _ = detail_scale(overlay)
            values["overlayFineOffset"] = tuple(frame.offset(fine))
            values["overlayBroadOffset"] = tuple(frame.offset(broad))
        bindings[12] = resolve_detail(overlay)
    if shore:
        texture, transform, _ = terrain[SHORE_SUBSTRATE]
        bindings[SHORE_TEXTURE_UNIT] = texture
        values["shoreTransform"] = transform
    return values, bindings


class SurfaceMaterials:
    """Own packed material parameters for a single fitted scene and shader."""

    def __init__(self, ctx, prog, textures, terrain, world, bed_map, block=None):
        self.block = block
        self.pane = None
        self.binds = 0
        if block is not None:
            block.bind_program(prog)
            self.pane = block.upload({"surface": (*PANE_TRANSMISSION, PANE_ROUGHNESS), "glassIor": GLASS_IOR})
        self.prog = prog
        self.texture = partial(detail_texture, ctx, textures)
        self.inputs = (
            terrain, world.detail_frame, bed_map,
            world.weather_state.snow_depth_m if world.weather_state else 0.0,
            world.exterior_entrance_light_level,
        )
        self.variants = {}
        self.transitions = {}
        self.writes = 0
        self.indirect = None
        self.camera_depth = None
        self.depth_arrays = {}

    def travel_detail(self, base):
        """Reuse the direct material's texture and metric relief on exposed surfaces."""
        detail = SURFACE_DETAIL.get(base)
        if detail is None:
            return None
        values = _detail_fields(detail, base, surface_properties(base)[2], self.inputs[1])
        return self.texture(detail), tuple(values.items())

    def prepare_depth(self, ctx, draws, buffers):
        """Borrow only position, indices and the same placement stream as colour."""
        self.camera_depth = buffers.own(ctx.program(
            vertex_shader=shader(HERE / "reference.vert"),
            fragment_shader=shader(HERE / "camera_depth.frag"),
        ))
        for batch in draws:
            if batch.name == WINDOW_GLAZING:
                continue
            instances = batch.instances
            if self.indirect is not None and id(batch) in self.indirect.jobs:
                instances = self.indirect.stream
            self.depth_arrays[id(batch)] = buffers.own(shadow_vao(ctx, self.camera_depth, batch, instances))

    def water_samples(self, ctx, target, receivers, matrix):
        """Count potential water samples before sky and shadow submission."""
        self.camera_depth["viewProjection"].write(matrix.T.astype("f4").tobytes())
        # The prepass target has the exact camera sample grid. Ignore old
        # depth and leave it untouched, even when returning from another view.
        target.use()
        ctx.disable(moderngl.DEPTH_TEST)
        with ctx.query(samples=True) as query:
            for batch in _clip_fixed_meshes(receivers, matrix):
                self.depth_arrays[id(batch)].render(instances=1)
        return query

    @staticmethod
    def _key(batch):
        return batch.name, batch.has_support_normals, batch.world_detail, batch.pavement_response

    def prepare_turn(self, draws):
        """Bake missing detail on the CPU while the opening view is in flight."""
        seen = set(self.variants)
        for batch in draws:
            if batch.name == WINDOW_GLAZING:
                continue
            key = self._key(batch)
            if key not in seen:
                # ground_detail caches the pixels. Creating textures or uniform
                # buffers here can stall until queued draws have finished.
                _surface_parameters(ground_detail, *self.inputs, batch)
                seen.add(key)

    def _prepare(self, batch):
        values, bindings = _surface_parameters(self.texture, *self.inputs, batch)
        if self.block is not None:
            return self.block.upload(values), tuple(bindings.items())
        packed = {}
        for name, value in values.items():
            uniform = self.prog[name]
            # All surface fields are scalars or single vectors. Compare the
            # actual GPU bytes, including signed zero and float32 rounding.
            data = struct.pack(uniform.fmt, value) if uniform.dimension == 1 else struct.pack(uniform.fmt, *value)
            packed[uniform] = data
        return packed, tuple(bindings.items())

    @staticmethod
    def _submit(batch, indirect, depth_array=None):
        if indirect is not None and (job := indirect.jobs.get(id(batch))) is not None:
            array, first, count = job
            (depth_array or array).render_indirect(indirect.commands, count=count, first=first)
        else:
            (depth_array or batch.vao).render(instances=len(batch.placements))

    def draw_view(
        self, ctx, draws, matrix, *, capture=False, prepass=None, probe=False, mask=None, measure=nullcontext,
    ):
        indirect = self.indirect
        target = ctx.fbo
        depth = (prepass or target).depth_attachment if indirect is not None else None
        visible = view_batches(
            ctx, self.prog, draws, matrix, indirect=indirect, depth=depth,
            probe_size=target.size if probe else None, mask=mask,
        )
        if self.camera_depth is not None and (probe or prepass is not None):
            self.camera_depth["viewProjection"].write(matrix.T.astype("f4").tobytes())
        if prepass is not None:
            with measure("camera_depth"):
                # Stream fixed surfaces first so indirect selection sees their depth.
                # Keep batch order for colour, including draws with depth ties.
                prepass.use()
                prepass.clear(depth=1.)
                # CPU-compacted views own temporary arrays. Their colour program
                # retains the depth-only branch for the lifetime of that view.
                self.pane.bind_to_uniform_block(MATERIAL_BINDING)
                self.prog["glazingPass"].value = 1
                selected = []
                for batch in visible:
                    selected.append(batch)
                    if batch.name != WINDOW_GLAZING:
                        self._submit(batch, indirect, self.depth_arrays.get(id(batch)))
                visible = selected
                self.prog["glazingPass"].value = 0
                target.use()
                prepass.depth_attachment.use(OPAQUE_DEPTH_UNIT)
                self.prog["rejectHidden"].value = True
                if indirect is not None and any(id(batch) in indirect.jobs for batch in selected):
                    indirect.refine_depth()
        with measure("camera_colour"):
            glazing = self.draw(visible, capture=capture, indirect=indirect, probe=probe)
            if prepass is not None:
                self.prog["rejectHidden"].value = False
            if indirect is not None:
                indirect.finish()
        return glazing

    def draw(self, draws, *, capture=False, indirect=None, probe=False, ranges=None):
        # Other passes can change both textures and uniforms. Start each
        # pass with unknown bindings and preserve the original depth order.
        active = {}
        bound = {}
        previous = None
        glazing = []
        for batch in draws:
            if batch.name == WINDOW_GLAZING:
                glazing.append(batch)
                continue
            if (capture or probe) and batch.name in WATER_MATERIALS:
                if capture:
                    continue
                # Preserve ordered depth and erase any emitter behind water.
                if (array := self.depth_arrays.get(id(batch))) is not None:
                    self._submit(batch, indirect, array)
                    continue
            key = self._key(batch)
            if key != previous:
                variant = self.variants.get(key)
                if variant is None:
                    variant = self.variants[key] = self._prepare(batch)
                uniforms, bindings = variant
                if self.block is not None:
                    uniforms.bind_to_uniform_block(MATERIAL_BINDING)
                    self.binds += 1
                else:
                    # Repeated material pairs need only test fields that the
                    # preceding variant did not already set to the same bytes.
                    # Optional fields may still be active from an earlier draw.
                    pair = previous, key
                    changes = self.transitions.get(pair)
                    if changes is None:
                        changes = uniforms.items()
                        if previous is not None and len(self.transitions) < 2048:
                            before = self.variants[previous][0]
                            changes = tuple((u, data) for u, data in changes if before.get(u) != data)
                            self.transitions[pair] = changes
                    for uniform, data in changes:
                        if active.get(uniform) != data:
                            uniform.write(data)
                            active[uniform] = data
                            self.writes += 1
                for unit, texture in bindings:
                    if bound.get(unit) is not texture:
                        texture.use(unit)
                        bound[unit] = texture
                previous = key
            if ranges is not None and (span := ranges.get(id(batch))) is not None:
                array, first, count = span
                array.render(first=first, vertices=count)
            else:
                self._submit(batch, indirect)
        return glazing


def draw_glazing(ctx, target, prog, draws, *, pane=None):
    glazing = [batch for batch in draws if batch.name == WINDOW_GLAZING]
    if not glazing:
        return
    if pane is not None:
        pane.bind_to_uniform_block(MATERIAL_BINDING)

    def draw():
        for batch in glazing:
            batch.vao.render(instances=len(batch.placements))

    composite_glazing(ctx, target, prog, draw, material_block=pane is not None)


def set_visibility_layers(program, world, eye_m):
    layers = [layer.parameters(eye_m) for layer in world.visibility_layers]
    uniform = program["visibilityLayers"]
    uniform.value = layers + [(0.0, 0.0, 0.0)] * (uniform.array_length - len(layers))


def bind_surface_defaults(ctx, program):
    """Keep optional samplers complete from the first shadow draw onward."""
    fallback = ctx.texture((1, 1), 4, data=b"\0" * 4)
    for name, unit in (
        ("detailMap", 2),
        ("overlayMap", 12),
        ("woodlandReliefMap", WOODLAND_RELIEF_TEXTURE_UNIT),
        ("surfaceDepositMap", SURFACE_DEPOSIT_TEXTURE_UNIT),
        ("shoreMap", SHORE_TEXTURE_UNIT),
        ("shadowDepth", SHADOW_TEXTURE_UNIT),
        ("reflectionMap", REFLECTION_TEXTURE_UNIT),
        ("transmissionMap", TRANSMISSION_TEXTURE_UNIT),
    ):
        program[name].value = unit
        fallback.use(unit)
    if "opaqueDepth" in program:
        program["opaqueDepth"].value = OPAQUE_DEPTH_UNIT
        fallback.use(OPAQUE_DEPTH_UNIT)
    if "spotlightDepth" not in program:
        return (fallback,)
    program["spotlightData"].value = SPOTLIGHT_TEXTURE_UNIT
    fallback.use(SPOTLIGHT_TEXTURE_UNIT)
    program["spotlightDepth"].value = SPOTLIGHT_DEPTH_UNIT
    depth = ctx.depth_texture((1, 1))
    depth.use(SPOTLIGHT_DEPTH_UNIT)
    return fallback, depth


def filter_pane_reflection(atlas, height, focal):
    diameter = PANE_SPREAD * focal
    # Stop before a mip would average two neighbouring reflection slices.
    limit = (height & -height).bit_length() - 1
    level = min(limit, np.log2(max(1.0, diameter)))
    if level > 0:
        atlas.build_mipmaps(max_level=ceil(level))
        atlas.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
    return float(level)


def cover_demand(
    ctx, prog, target, draws, camera, wide, rear, mirrors, pane, eye, *, hidden=None, bounds_only=False,
):
    """Find cover demand and leave only fully occluded draws in hidden."""
    if hidden is None:
        hidden = {}
    horizon, solid, regional = [], [], []
    horizon_visible = False
    # Each larger window contains the preceding one, including all earlier
    # camera, indirect and reflected views. Unknown demand uses the full map.
    windows = iter((
        RegionalWindow(512., REGIONAL_MIP_SPAN // 2),
        RegionalWindow(1024., REGIONAL_MIP_SPAN),
        RegionalWindow(1024., 2 * REGIONAL_MIP_SPAN),
    ))
    window = next(windows)
    for batch in draws:
        if batch is None or batch.name == WINDOW_GLAZING:
            continue
        base = surface_properties(batch.name)[0]
        if base in REGIONAL_MATERIALS or base == NATIVE_ROAD:
            regional.append(batch)
        if base == "distant terrain":
            horizon.append(batch)
        else:
            solid.append(batch)
    if not horizon and not regional and not hidden:
        return False, None

    views = [(camera, None, target.size)]
    for matrix in (wide, rear):
        if matrix is not None:
            views.append((matrix, None, tuple(side // 4 for side in target.size)))
    views.extend((camera @ plane.mirror(), plane, REFLECTION_SIZE) for plane in mirrors)

    # Use the actual vertex shader, reflection clip and logarithmic depth.
    # The depth-only branch needs no atlas data, but the block must be bound.
    block = prog["SurfaceAtlasLayout"]
    layout = ctx.buffer(reserve=block.size)
    layout.bind_to_uniform_block(block.binding)
    prog["glazingPass"].value = 1
    ctx.enable(moderngl.DEPTH_TEST)
    # A depth tie can depend on draw order. Count every such sample as visible.
    ctx.depth_func = "<="
    try:
        for matrix, plane, size in views:
            with ExitStack() as resources:
                depth = ctx.depth_renderbuffer(size)
                resources.callback(depth.release)
                # A depth-only pass can lose helper samples on Apple GL.
                # Regional demand reads derivatives even at a one-pixel silhouette.
                colours = []
                if regional and not bounds_only and window is not None:
                    scratch = ctx.renderbuffer(size, components=1)
                    resources.callback(scratch.release)
                    colours.append(scratch)
                frame = ctx.framebuffer(colours, depth)
                resources.callback(frame.release)
                frame.use()
                frame.clear(depth=1)
                prog["viewProjection"].write(matrix.T.astype("f4").tobytes())
                prog["reflectionCapture"].value = plane is not None
                if plane is not None:
                    prog["reflectionClip"].value = reflection_clip(plane, pane)
                for batch in view_batches(ctx, prog, solid, matrix):
                    if plane is None or batch.name not in WATER_MATERIALS:
                        batch.vao.render(instances=len(batch.placements))
                with ctx.query(samples=True) as query:
                    for batch in horizon:
                        batch.vao.render(instances=len(batch.placements))
                # Submit all probes before reading results. A single tied
                # sample in any colour view still needs the full material.
                frame.depth_mask = False
                if bounds_only:
                    # Bounds are probes, never occluders. Keep their front faces
                    # even if a mirror clips through the middle of a box.
                    prog["reflectionCapture"].value = False
                queries = []
                for batch in hidden.values():
                    if plane is not None and batch.name in WATER_MATERIALS:
                        continue
                    with ctx.query(samples=True) as probe:
                        batch.vao.render(instances=len(batch.placements))
                    queries.append((batch, probe))
                for batch, probe in queries:
                    if probe.samples:
                        del hidden[id(batch)]
                if bounds_only:
                    if not hidden:
                        break
                    continue
                if query.samples:
                    horizon_visible = True
                    window = None
                if horizon_visible and not hidden:
                    return True, None
                if regional and window is not None:
                    if plane is not None:
                        prog["eye"].value = tuple((plane.mirror() @ np.r_[eye, 1.])[:3])
                    while window is not None:
                        # Stay below the mip boundary since both levels are filtered.
                        footprint = .98 * window.mip_span * REGIONAL_TEXEL_M
                        prog["regionalLimits"].value = window.radius_m, footprint
                        with ctx.query(samples=True) as outside:
                            for batch in regional:
                                batch.vao.render(instances=len(batch.placements))
                        if not outside.samples:
                            break
                        window = next(windows, None)
                    prog["regionalLimits"].value = 0., 0.
        return horizon_visible, window if regional else None
    finally:
        prog["eye"].value = tuple(eye)
        prog["regionalLimits"].value = 0., 0.
        target.use()
        layout.release()
        ctx.depth_func = "<"
        prog["glazingPass"].value = 0
        prog["reflectionCapture"].value = False
        prog["viewProjection"].write(camera.T.astype("f4").tobytes())


def finish_tracks(ctx, prog, target, draws, tracks, views, *, view_parts=None):
    """Leave hidden wear on the original shadow planes and refine visible panels in place."""
    hidden = {}
    if views is not None:
        camera, wide, rear, mirrors, _, _ = views
        near_planes = near_clip_bounds(camera, wide, rear, mirrors)
        with ExitStack() as resources:
            probes, owners = {}, {}
            for key, (vertices, faces, _) in tracks.items():
                for rows in track_groups(vertices, faces):
                    bounds = track_probe(vertices, faces[rows], near_planes)
                    if bounds is not None:
                        probe = upload(ctx, prog, "unpaved road", *bounds, [(0, 0, 0, 0, 1)])
                        resources.callback(probe.release)
                        probes[id(probe)] = probe
                        owners[id(probe)] = key, rows
            if probes:
                solid = [batch for batch in draws if id(batch) not in tracks]
                cover_demand(ctx, prog, target, solid, *views, hidden=probes, bounds_only=True)
                for probe in probes:
                    key, rows = owners[probe]
                    if key not in hidden:
                        hidden[key] = np.zeros(len(tracks[key][1]), dtype=bool)
                    hidden[key][rows] = True
    visible = None
    if hidden:
        visible = []
        for key, (vertices, faces, _) in tracks.items():
            if key in hidden:
                faces = faces[~hidden[key]]
            if len(faces):
                visible.append((vertices, faces))
    result = []
    for batch in draws:
        mask = hidden.get(id(batch))
        if id(batch) not in tracks or (mask is not None and mask.all()):
            result.append(batch)
            continue
        _, _, build = tracks[id(batch)]
        for name, vertices, faces, blend in build(visible=visible, hidden=mask):
            detail = upload(ctx, prog, name, vertices, faces, batch.placements, ground_blend=blend)
            if detail is not None:
                result.append(detail)
                if view_parts is not None:
                    view_parts[detail.indices] = vertices, faces
        batch.release()
    return result


def bind_visible_floor(ctx, prog, draws, pending, hidden, sample):
    """Attach mineral and litter attributes only where a colour pass can read them."""
    visible = {
        i: pending[id(batch)] for i, batch in enumerate(draws)
        if id(batch) in pending and id(batch) not in hidden
    }
    if not visible:
        return
    for i, weights in sample(visible):
        batch = draws[i]
        blend = ctx.buffer(np.ascontiguousarray(weights, dtype="f4"))
        batch.vao.bind(prog["groundBlend"].location, "f", blend, "3f", stride=12)
        batch.release_views()
        draws[i] = replace(batch, attributes=(*batch.attributes, (blend, "3f", "groundBlend")))


def needs_water_capture(draws, *, known_views, submerged, shore):
    """Only skip transmission and water mirrors when no receiver can sample them."""
    if not known_views or submerged is not None or (shore is not None and shore.has_film):
        return True
    return any(batch.name in WATER_MATERIALS for batch in draws)


def reflection_clip(plane, pane):
    return *plane.normal, plane.offset + (-0.01 if plane is pane else LEVEL_TOLERANCE_M / 2)


class _ReflectionMask:
    """Seed mirror depth outside all possible water taps before instance selection."""

    def __init__(self, ctx, buffers, prepass, receivers):
        self.prepass = prepass
        self.receivers = receivers
        self.coverage = buffers.own(ctx.buffer(reserve=18 * 1024 * 4))
        self.reduce = compute_program(ctx, buffers, "water_rows.comp")
        self.rows = buffers.own(ctx.buffer(reserve=18 * 4))
        self.program = buffers.own(ctx.program(
            vertex_shader=shader(HERE / "reference.vert"),
            fragment_shader=shader(HERE / "water_coverage.frag"),
        ))
        self.arrays = {
            id(batch): buffers.own(shadow_vao(ctx, self.program, batch, batch.instances))
            for batch in receivers
        }
        mask, self.quad = buffers.screen("reflection_mask.frag")
        size = np.asarray(REFLECTION_SIZE)
        cell = size / (32, 18)
        mask["cellSize"].value = tuple(cell)
        # Wave displacement plus the largest blur tap and bilinear footprint.
        self.pad = tuple(np.ceil((MAX_REFLECTION_SHIFT * size + 15) / cell).astype(int))
        mask["pad"].value = self.pad

    def draw(self, ctx, capture, matrix, plane):
        ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
        self.coverage.clear()
        self.coverage.bind_to_storage_buffer(0)
        self.rows.bind_to_storage_buffer(1)
        self.program["viewProjection"].write(matrix.T.astype("f4").tobytes())
        self.program["plane"].value = plane.coefficients()
        self.prepass.use()
        ctx.disable(moderngl.DEPTH_TEST)
        for batch in _clip_fixed_meshes(self.receivers, matrix):
            self.arrays[id(batch)].render(instances=1)
        ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
        self.reduce.run(18)
        ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
        capture.use()
        ctx.enable(moderngl.DEPTH_TEST)
        self.quad.render(vertices=3)


def capture_reflections(
    ctx, prog, draws, materials, world, projection_matrix, planes, pane, buffers, mask=None
):
    prog["reflectionTolerance"].value = LEVEL_TOLERANCE_M
    reaches = np.zeros(2)
    for i in range(2):
        plane = planes[i] if i < len(planes) else None
        prog[f"reflectionPlane{i}"].value = plane.coefficients() if plane else (0.0,) * 4
        prog[f"reflectionCurvature{i}"].value = plane.curvature if plane else (0.0, 0.0)
        if plane is not None:
            reaches[i] = plane.reach_m
    prog["reflectionRanges"].value = tuple(reaches)
    prog["reflectionCount"].value = len(planes)
    prog["panePlane"].value = pane.coefficients() if pane else (0.,) * 4
    if pane is not None:
        planes = (*planes, pane)
    if not planes:
        return None, None
    width, height = REFLECTION_SIZE
    capture = buffers.reflections((width, height * len(planes)))
    atlas = capture.color_attachments[0]
    atlas.filter = (moderngl.LINEAR, moderngl.LINEAR)
    capture.use()
    capture.clear(0, 0, 0, 0, depth=1)
    prog["reflectionCapture"].value = True
    query = ctx.query(time=True)
    with query:
        if len(planes) != 1 or pane is not None:
            mask = None
        if mask is not None:
            mask.draw(ctx, capture, projection_matrix, planes[0])
        for slot, plane in enumerate(planes):
            ctx.viewport = (0, slot * height, width, height)
            mirror = plane.mirror()
            matrix = projection_matrix @ mirror
            prog["viewProjection"].write(matrix.T.astype("f4").tobytes())
            reflected_eye = (mirror @ np.r_[world.eye, 1.0])[:3]
            prog["eye"].value = tuple(reflected_eye)
            if world.visibility_layers:
                altitude = reflected_eye[2] + world.frame.datum
                prog["eyeKm"].value = EARTH_RADIUS_KM + altitude * 0.001
                set_visibility_layers(prog, world, altitude)
            prog["reflectionClip"].value = reflection_clip(plane, pane)
            glazing = materials.draw_view(ctx, draws, matrix, capture=True, mask=mask)
            draw_glazing(ctx, capture, prog, glazing, pane=materials.pane)
    prog["reflectionCapture"].value = False
    prog["eye"].value = tuple(world.eye)
    if world.visibility_layers:
        altitude = world.eye[2] + world.frame.datum
        prog["eyeKm"].value = EARTH_RADIUS_KM + altitude * 0.001
        set_visibility_layers(prog, world, altitude)
    if pane is not None:
        prog["paneReflectionLod"].value = filter_pane_reflection(
            atlas, height, world.focal * height / 720
        )
    return atlas, query


def bind_caustics(ctx, program, field):
    program["transmissionMap"].value = TRANSMISSION_TEXTURE_UNIT
    program["hasCaustics"].value = int(field is not None)
    if field is None:
        return None
    pixels = field.pixels
    image = ctx.texture(pixels.shape[::-1], 1, pixels.tobytes(), dtype="f2")
    image.repeat_x = image.repeat_y = False
    image.filter = (moderngl.LINEAR, moderngl.LINEAR)
    image.use(TRANSMISSION_TEXTURE_UNIT)
    program["causticTransform"].value = field.transform
    program["causticSlope"].value = field.flat_slope
    return image


def _border_pass(ctx, size, resources):
    padded = ctx.texture(size, 4, dtype="f2")
    padded.repeat_x = padded.repeat_y = False
    target = ctx.framebuffer([padded])
    program = ctx.program(
        vertex_shader=SCREEN,
        fragment_shader="""#version 410 core
uniform sampler2D apertureImage;
out vec4 fragColor;
""" + APERTURE_BORDER_FRAGMENT,
    )
    resources.callback(target.release)
    resources.callback(program.release)
    quad = ctx.vertex_array(program, [])
    resources.callback(quad.release)
    program["apertureImage"].value = TRANSMISSION_TEXTURE_UNIT
    return target, quad


def aperture_border(ctx, image, *, buffers=None):
    """Fill the aperture fringe. A standalone caller owns the returned texture."""
    with ExitStack() as temporary:
        if buffers is None:
            target, quad = _border_pass(ctx, image.size, temporary)
        else:
            if "aperture" not in buffers.targets:
                target, quad = _border_pass(ctx, image.size, buffers)
                buffers.own(target.color_attachments[0])
                buffers.targets["aperture"] = target, quad
            target, quad = buffers.targets["aperture"]
        target.use()
        image.use(TRANSMISSION_TEXTURE_UNIT)
        quad.render(moderngl.TRIANGLES, vertices=3)
        return target.color_attachments[0]


def _visible_receivers(ctx, clip, faces):
    """Rasterize face IDs at capture resolution before evaluating underwater light."""
    # One-based IDs reserve zero for the background. A float target represents
    # all consecutive integers through 2**24 exactly.
    if len(faces) > 1 << 24:
        return faces
    with ExitStack() as resources:
        def keep(resource):
            resources.callback(resource.release)
            return resource

        program = keep(ctx.program(
            vertex_shader="""#version 410 core
in vec4 aperture;
void main() { gl_Position = aperture; }
""",
            fragment_shader="""#version 410 core
out float face;
void main() { face = float(gl_PrimitiveID + 1); }
""",
        ))
        image = keep(ctx.texture(CAPTURE_SIZE, 1, dtype="f4"))
        depth = keep(ctx.depth_renderbuffer(CAPTURE_SIZE))
        target = keep(ctx.framebuffer([image], depth))
        vertices = keep(ctx.buffer(clip))
        indices = keep(ctx.buffer(np.ascontiguousarray(faces, dtype="i4")))
        array = keep(ctx.vertex_array(program, [(vertices, "4f", "aperture")], indices))
        scope = keep(ctx.scope(framebuffer=target, enable_only=moderngl.DEPTH_TEST))
        with scope:
            target.clear(depth=1)
            array.render(moderngl.TRIANGLES)
            ids = np.frombuffer(image.read(), dtype="f4").astype(np.int32)
    # The colour pass has identical clip coordinates and depth tests, no
    # blending or discard. Retain draw order for depth ties and preserve
    # the presence of a transmission map even if the pass covers no pixels.
    used = np.zeros(len(faces) + 1, dtype=bool)
    used[ids] = True
    return faces[used[1:]] if used[1:].any() else faces


def _transmission_geometry(ctx, world, direct_sun, prepared=None):
    with plant_face_filter(ctx) as select:
        # A completely empty capture changes how the water is shaded. Only
        # trim plants once an earlier batch guarantees a transmission map.
        started = False

        def plant_faces(*args):
            return select(*args) if started and select is not None else None

        for batch in aperture_geometry(
            world, direct_sun, visible_faces=lambda clip, faces: _visible_receivers(ctx, clip, faces),
            plant_faces=plant_faces, prepared=prepared, instanced=True,
        ):
            started = True
            yield batch


class TransmissionPass(ExitStack):
    """Own the refraction resources until this GL session closes."""

    def __init__(self, ctx, *, rotating=False):
        super().__init__()
        self.ctx = ctx
        self.geometry = TransmissionGeometry() if rotating else None
        self.templates = {}
        self.plant_program = None
        self.bed_program = None
        self.patches = {}
        self.beds = {}
        self.program = None

    def _capture_program(self, vertex, *, patch=False):
        fragment = """#version 410 core
    in vec4 radiance, sunlight, scattered;
    in vec3 receiver;
    out vec4 fragColor;
    """ + CAUSTIC_UNIFORMS + BED_DECLARATIONS + CAUSTIC_SAMPLE + BED_SAMPLE
        if patch:
            fragment += "#define OUTSHINE_BED_PATCH\n"
        program = self.ctx.program(vertex_shader=vertex, fragment_shader=fragment + CAPTURE_FRAGMENT)
        self.callback(program.release)
        program["bedBaseMap"].value = 2
        program["bedCoverMap"].value = 12
        return program

    def _prepare(self, field):
        program = self._capture_program("""#version 410 core
    in vec4 aperture, light, beam, veil;
    in vec3 bedPoint;
    out vec4 radiance, sunlight, scattered;
    out vec3 receiver;
    """ + CAPTURE_VERTEX)
        caustics = bind_caustics(self.ctx, program, field)
        if caustics is not None:
            self.callback(caustics.release)
        fallback = self.ctx.texture((1, 1), 4, bytes(4))
        self.callback(fallback.release)
        parameters = self.ctx.buffer(reserve=BED_BUFFER_BYTES)
        self.callback(parameters.release)
        image = self.ctx.texture(CAPTURE_SIZE, 4, dtype="f2")
        image.repeat_x = image.repeat_y = False
        depth = self.ctx.depth_renderbuffer(CAPTURE_SIZE)
        capture = self.ctx.framebuffer([image], depth)
        self.callback(image.release)
        self.callback(depth.release)
        self.callback(capture.release)
        self.program = program
        self.parameters = parameters
        self.fallback = fallback
        self.caustics = caustics
        self.capture = capture

    def begin(self, field):
        self.plant_uniforms = None
        if self.program is None:
            self._prepare(field)
        for unit in (2, 12):
            self.fallback.use(unit)
        (self.caustics or self.fallback).use(TRANSMISSION_TEXTURE_UNIT)
        self.parameters.bind_to_uniform_block(self.program["BedParameters"].binding)
        self.capture.use()
        self.capture.clear(0, 0, 0, 0, depth=1)

    def patch_array(self, batch, field, eye):
        if self.bed_program is None:
            self.bed_program = self._capture_program(shader(HERE / "water_bed.vert"), patch=True)
        program = self.bed_program
        program["eyeXY"].value = tuple(eye[:2] - batch.origin[:2])
        self.parameters.bind_to_uniform_block(program["BedParameters"].binding)
        self._optics(program, batch.uniforms, field, batch.origin)
        patch = batch.patch
        key = id(patch)
        if key not in self.patches:
            values = np.empty((len(patch.vertices), 4), dtype="f4")
            values[:, :3] = patch.vertices - batch.origin
            values[:, 3] = patch.cosine
            vertices = self.ctx.buffer(values)
            self.callback(vertices.release)
            indices = self.ctx.buffer(np.ascontiguousarray(patch.children))
            self.callback(indices.release)
            array = self.ctx.vertex_array(program, [(vertices, "4f", "pointCosine")], indices)
            self.callback(array.release)
            self.patches[key] = array
        return program, self.patches[key]

    @staticmethod
    def _optics(program, uniforms, field, anchor):
        program["transmissionMap"].value = TRANSMISSION_TEXTURE_UNIT
        program["hasCaustics"].value = int(field is not None)
        if field is not None:
            x, y, sx, sy = field.transform
            program["causticTransform"].value = (x - anchor[0], y - anchor[1], sx, sy)
            program["causticSlope"].value = field.flat_slope
        for name, value in uniforms.items():
            program[name].value = value

    def draw_plants(self, batch, field, eye):
        if self.plant_program is None:
            program = self.ctx.program(
                vertex_shader=shader(HERE / "water_plants.vert"),
                fragment_shader="""#version 410 core
in vec4 radiance, sunlight, scattered;
in vec3 receiver;
out vec4 fragColor;
""" + CAUSTIC_UNIFORMS + CAUSTIC_SAMPLE + """
void main() {
    if (radiance.a <= 0.) discard;
    vec3 direct = sunlight.rgb * (1. + causticChange(receiver));
    fragColor = vec4((radiance.rgb + direct + scattered.rgb) * radiance.a, radiance.a);
}
""",
            )
            self.callback(program.release)
            self.plant_program = program
        program = self.plant_program
        if self.plant_uniforms is not batch.uniforms:
            self._optics(program, batch.uniforms, field, eye)
            self.plant_uniforms = batch.uniforms
        program["albedo"].value = batch.albedo

        # Retain the source mesh so later water bodies cannot reuse its id.
        key = id(batch.mesh)
        if key not in self.templates:
            points, faces = batch.mesh
            vertices = self.ctx.buffer(np.column_stack((points, vertex_normals(points, faces))).astype("f4", order="C"))
            self.callback(vertices.release)
            indices = self.ctx.buffer(np.ascontiguousarray(faces, dtype="i4"))
            self.callback(indices.release)
            placements = self.ctx.buffer(reserve=batch.placements.nbytes, dynamic=True)
            self.callback(placements.release)
            array = self.ctx.vertex_array(program, [
                (vertices, "3f 3f", "point", "normal"),
                (placements, "3f 1f 2f 3f /i", "anchor", "scale", "turn", "sun"),
            ], indices)
            self.callback(array.release)
            self.templates[key] = batch.mesh, placements, array
        _, placements, array = self.templates[key]
        if batch.placements.nbytes > placements.size:
            placements.orphan(batch.placements.nbytes)
        placements.write(batch.placements)
        array.render(moderngl.TRIANGLES, instances=len(batch.placements))

    def streams(self, batch, field, resources):
        if batch.resident and id(batch.light) in self.beds:
            return self.beds[id(batch.light)]
        receivers, anchor, transform = batch.local_receivers(field)
        content = []
        for name, values in (
            ("light", batch.light), ("beam", batch.beam),
            ("veil", batch.scatter_and_cover), ("bedPoint", receivers),
        ):
            buffer = self.ctx.buffer(np.ascontiguousarray(values, dtype="f4"))
            (self if batch.resident else resources).callback(buffer.release)
            content.append((buffer, f"{values.shape[1]}f", name))
        if batch.resident:
            self.beds[id(batch.light)] = content, anchor, transform
        return content, anchor, transform


def capture_transmission(ctx, world, direct_sun, textures, *, session=None, buffers=None):
    if session is None:
        with TransmissionPass(ctx) as temporary:
            return capture_transmission(ctx, world, direct_sun, textures, session=temporary, buffers=buffers)
    geometry = _transmission_geometry(ctx, world, direct_sun, session.geometry)
    first = next(geometry, None)
    if first is None:
        return None
    field = world.caustics if np.any(np.asarray(direct_sun) > 0) else None
    session.begin(field)
    for batch in chain((first,), geometry):
        if isinstance(batch, PlantDraw):
            session.draw_plants(batch, field, world.eye)
            continue
        with ExitStack() as resources:
            if isinstance(batch, BedDraw):
                program, array = session.patch_array(batch, field, world.eye)
                anchor = np.array([*batch.origin[:2], 0.])
            else:
                program = session.program
                content, anchor, transform = session.streams(batch, field, resources)
                if transform is not None:
                    program["causticTransform"].value = transform
                program["causticDecay"].value = batch.caustic_decay
                clip = ctx.buffer(batch.clip)
                resources.callback(clip.release)
                indices = ctx.buffer(np.ascontiguousarray(batch.faces, dtype="i4"))
                resources.callback(indices.release)
                array = ctx.vertex_array(program, [(clip, "4f", "aperture"), *content], indices)
                resources.callback(array.release)
            mode = 0
            if bed := batch.bed:
                mode = 1
                detail_texture(ctx, textures, bed.base.recipe).use(2)
                if bed.cover is not None:
                    mode = 2
                    detail_texture(ctx, textures, bed.cover.recipe).use(12)
                data = bed_parameters(world.detail_frame, bed, world.sun, anchor)
                session.parameters.write(data.tobytes())
            program["bedMode"].value = mode
            array.render(moderngl.TRIANGLES)
    return aperture_border(ctx, session.capture.color_attachments[0], buffers=buffers)


def save_view(ctx, target, path, *, linear, exposure_ev, daylight=0.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    width, height = target.size
    if linear:
        data = target.read(components=3, dtype="f4", alignment=1)
        rgb = np.frombuffer(data, dtype="f4").reshape(height // 2, 2, width // 2, 2, 3)
        with path.open("wb") as file:
            np.save(file, rgb.mean(axis=(1, 3))[::-1])
        return
    with display_pass(ctx, target, exposure_ev, daylight) as resolve:
        save_display(resolve(), path)


def save_display(display, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.frombytes("RGB", display.size, display.read(components=3, alignment=1))
    profile = PngInfo()
    profile.add(b"sRGB", b"\x00")
    image.transpose(Image.Transpose.FLIP_TOP_BOTTOM).save(path, pnginfo=profile)


@contextmanager
def display_pass(ctx, target, exposure_ev, daylight, *, resident=False):
    size = display_size(target.size, resident=resident)
    with FrameBuffers(ctx) as buffers:
        # The full-screen resolve needs no depth. Keep only a colour target per slot.
        displays = []
        for _ in range(ResidentFrames.SLOTS if resident else 1):
            colour = buffers.own(ctx.renderbuffer(size, components=4))
            displays.append(buffers.own(ctx.framebuffer([colour])))
        lut = buffers.own(ctx.texture(
            (DISPLAY_LUT_SIDE, DISPLAY_LUT_SIDE), 4, DISPLAY_LUT.read_bytes(), dtype="f2"
        ))
        program, quad = buffers.screen("display.frag")
        program["sceneColour"].value = 0
        program["resident"].value = resident
        program["displayLut"].value = 1
        program["exposure"].value = 2.0**exposure_ev
        program["luma"].value = tuple(V_LUMA)
        program["daylightBands"].value = tuple(
            value for gain, knee in DAYLIGHT_BANDS for value in (daylight * gain, knee)
        )

        def resolve(index=0):
            display = displays[index]
            display.use()
            ctx.disable(moderngl.DEPTH_TEST)
            target.color_attachments[0].use(0)
            lut.use(1)
            quad.render(moderngl.TRIANGLES, vertices=3)
            return display

        yield resolve


BOUNCE_STEPS_UNIT = 28
BOUNCE_HITS_UNIT = 29
BOUNCE_UNITS = (
    2,
    12,
    SHORE_TEXTURE_UNIT,
    WOODLAND_RELIEF_TEXTURE_UNIT,
    SURFACE_DEPOSIT_TEXTURE_UNIT,
    5,
    6,
)


def reverse_projection(matrix, eye):
    """Turn around the camera up axis while retaining the depth range."""
    rear = matrix.copy()
    rear[0] *= -1
    rear[2:, :3] *= -1
    rear[2:, 3] += 2 * (matrix[2:, :3] @ eye)
    return rear


@dataclass(frozen=True, slots=True)
class _RearProbe:
    """Rear diffuse light anchored to the eye that captured it."""

    eye: np.ndarray
    projection: np.ndarray
    support: str | None
    fields: tuple

    @classmethod
    def acquire(cls, previous, world, projection, origin, capture):
        # Keep the original eye through every reuse. Advancing it with
        # the viewer would allow an unlimited chain of short steps.
        if previous is not None and previous.matches(world.eye, projection, world.support, origin):
            return previous
        return cls(world.eye.copy(), projection, world.support, capture())

    def matches(self, eye, projection, support, origin):
        if support != self.support or not np.array_equal(projection[:, :3], self.projection[:, :3]):
            return False
        # Keep the starting view reproducible on return. At the resident
        # probe's 270 rows, 8 cm spans one central texel at 5.4 m.
        return np.array_equal(eye, self.eye) or (
            not np.array_equal(eye, origin) and float(np.linalg.norm(eye - self.eye)) <= .08
        )


def _view_depth(ctx, size, readable):
    if not readable:
        return ctx.depth_renderbuffer(size)
    depth = ctx.depth_texture(size)
    depth.compare_func = ""
    return depth


class FrameBuffers(ExitStack):
    """Bounded by pass slots for one fixed render resolution."""

    def __init__(self, ctx, *, readable_depth=False):
        super().__init__()
        self.ctx = ctx
        self.readable_depth = readable_depth
        self.probe_scratch = {}
        self.programs = {}
        self.targets = {}

    def own(self, resource):
        self.callback(resource.release)
        return resource

    def screen(self, name, *, defines=()):
        key = name, defines
        if key not in self.programs:
            source = shader(HERE / name)
            if defines:
                version, body = source.split("\n", 1)
                flags = "".join(f"#define {flag} {value}\n" for flag, value in defines)
                source = f"{version}\n{flags}{body}"
            program = self.own(self.ctx.program(vertex_shader=SCREEN, fragment_shader=source))
            self.programs[key] = program, self.own(self.ctx.vertex_array(program, []))
        return self.programs[key]

    def reflections(self, size):
        # At most two water levels and one pane share the mirror atlas.
        if size not in self.targets:
            atlas = self.own(self.ctx.texture(size, 4, dtype="f2"))
            atlas.repeat_x = atlas.repeat_y = False
            depth = self.own(_view_depth(self.ctx, size, self.readable_depth))
            self.targets[size] = self.own(self.ctx.framebuffer([atlas], depth))
        return self.targets[size]

    def bounce(self, slot, size):
        if slot not in self.targets:
            result = self.own(self.ctx.texture(size, 4, dtype="f4"))
            self.targets[slot] = self.own(self.ctx.framebuffer([result]))
        return self.targets[slot]

    def diffuse_hits(self, light, normals):
        """Share axial depth and byte normals across both centre gathers and filters."""
        if "hits" not in self.targets:
            hit = self.own(self.ctx.texture(light.size, 2, dtype="u4"))
            self.targets["hits"] = self.own(self.ctx.framebuffer([hit]))
        target = self.targets["hits"]
        target.use()
        program, quad = self.screen("diffuse_hits.frag")
        for unit, name, texture in zip(BOUNCE_UNITS[:2], ("directLight", "normals"), (light, normals), strict=True):
            program[name].value = unit
            texture.use(unit)
        quad.render(vertices=3)
        return target.color_attachments[0]

    def record_steps(self, light):
        # Only the first centre gather writes visibility. Additional room
        # lighting must draw to the original single-attachment framebuffer.
        if "record" not in self.targets:
            steps = self.own(self.ctx.texture(light.size, 2, dtype="u4"))
            self.targets["record"] = self.own(self.ctx.framebuffer([light, steps]))
        return self.targets["record"]

    def surroundings(self, slot, extent, matrix, draw, *, eye=None):
        if slot not in self.targets:
            # Captures run in sequence. Only the light transport inputs
            # survive the draw, so equal-sized views can share depth and
            # the placeholder for the camera colour output.
            if extent not in self.probe_scratch:
                self.probe_scratch[extent] = (
                    self.own(_view_depth(self.ctx, extent, self.readable_depth)),
                    self.own(self.ctx.renderbuffer(extent, components=1)),
                )
            depth, unused = self.probe_scratch[extent]
            outputs = [unused, self.own(self.ctx.texture(extent, 4, dtype="f4"))]
            # Portal integration reads radiance and axial depth only.
            # Rear emitters also need normals. Only the wide view receives
            # a diffuse bounce and therefore needs albedo.
            if slot != "portal":
                outputs.append(self.own(self.ctx.texture(extent, 3)))
            if slot == "wide":
                outputs.append(self.own(self.ctx.texture(extent, 4)))
            self.targets[slot] = self.own(self.ctx.framebuffer(outputs, depth))
        capture = self.targets[slot]
        capture.use()
        capture.clear(alpha=0.0, depth=1.0)
        draw(matrix, eye)
        return capture.color_attachments[1:]


def capture_portal(buffers, world, right, up, surroundings, draw, weight):
    if not weight:
        return None
    wide = surroundings[0]
    depth = np.frombuffer(wide.read(), "f4").reshape(*wide.size[::-1], 4)[..., 3]
    height = world.eye_height_m
    normals = np.frombuffer(surroundings[1].read(), "u1").reshape(*depth.shape, 3)
    anchor = portal_irradiance.floor_anchor(depth, normals, world.look, up, height)
    if anchor is None:
        return None
    radius = 2 * height
    offset = anchor + [0, 0, height * 0.2]
    matrix = portal_irradiance.upward_projection(world.eye + offset)
    side = portal_irradiance.SIDE
    maps = buffers.surroundings("portal", (side, side), matrix, draw, eye=world.eye + offset)
    light = np.frombuffer(maps[0].read(), "f4").reshape(side, side, 4)
    irradiance = portal_irradiance.hidden_irradiance(
        light, offset, radius, depth, world.look, right, up
    )
    return anchor, radius, weight * irradiance


def prepare_room_daylight(ctx, fields, world, camera, right, up, sunlight, shadow_program):
    from outshine.rendering.room_daylight import room_floors

    sun_up = world.solar_disk.beam_direction[2]
    if sun_up <= 0 or not np.any(sunlight):
        return
    shadow = np.array(shadow_program["nearShadowMatrix"].value).reshape(4, 4).T
    rooms = list(room_floors(world.local, world.eye, camera, shadow))
    if not rooms:
        return
    _, colour, _ = surface_properties("interior floor")
    radiance = np.asarray(colour) * sunlight * sun_up / np.pi

    def draw():
        with ExitStack() as resources:
            program = ctx.program(
                vertex_shader=SCREEN, fragment_shader=shader(HERE / "room_daylight.frag")
            )
            resources.callback(program.release)
            quad = ctx.vertex_array(program, [])
            resources.callback(quad.release)
            for unit, name in zip(BOUNCE_UNITS[:3], ("sceneDepth", "normals", "albedo"), strict=True):
                program[name].value = unit
            program["shadowDepth"].value = SHADOW_TEXTURE_UNIT
            program["tile"].value = shadow_program["nearShadowTile"].value
            program["lightProjection"].write(shadow.T.astype("f4").tobytes())
            program["camera"].write(camera.T.astype("f4").tobytes())
            program["eye"].value = tuple(world.eye)
            program["forward"].value = tuple(world.look)
            program["right"].value = tuple(right)
            program["up"].value = tuple(up)
            program["floorRadiance"].value = tuple(radiance)
            texel = shadow_program["nearShadowWidth"].value / shadow_program["nearShadowTile"].value[2]
            program["bias"].value = texel / (sun_up * LOCAL_SHADOW_SPAN[1])
            ctx.blend_func = (moderngl.ONE, moderngl.ONE)
            ctx.enable(moderngl.BLEND)
            resources.callback(ctx.disable, moderngl.BLEND)
            resources.callback(setattr, ctx, "scissor", None)
            extent = np.asarray(fields[0].size)
            for corner, u, v, height, lo, hi in rooms:
                start = np.floor((lo + 1) * .5 * extent).astype(int)
                stop = np.ceil((hi + 1) * .5 * extent).astype(int)
                ctx.scissor = tuple(map(int, (*start, *(stop - start))))
                program["corner"].value = tuple(corner)
                program["axisU"].value = tuple(u)
                program["axisV"].value = tuple(v)
                program["height"].value = height
                quad.render(vertices=3)

    return draw


def diffuse_transfer(
    ctx, target, fields, forward, right, up, scale=1.0, *,
    floor_probe=None, rear=(), rear_weight=1.0, room_light=None, buffers=None, interleave=False,
    measure=nullcontext,
):
    """Gather two visible diffuse bounces before snow and transparent glazing."""
    if buffers is None:
        with FrameBuffers(ctx) as temporary:
            return diffuse_transfer(
                ctx, target, fields, forward, right, up, scale, floor_probe=floor_probe,
                rear=rear, rear_weight=rear_weight, room_light=room_light, buffers=temporary, interleave=interleave,
                measure=measure,
            )
    def gather(slot, inputs, wide, magnification, supplement=None):
        second = slot == "transfer"
        defines = (("SECOND_BOUNCE", str(int(second))), ("INTERLEAVE", str(interleave).lower()))
        packed = hits is not None and slot != "outer"
        if packed:
            defines += (("PACKED_HITS", "1"),)
            # Room supplements draw directly into camera-space rectangles
            # between the two gathers. Leave those frames in raster order.
            if room_light is None:
                defines += (("GROUP_LANES", "1"),)
        program, quad = buffers.screen("diffuse_transfer.frag", defines=defines)
        if packed:
            program["hitMap"].value = BOUNCE_HITS_UNIT
            hits.use(BOUNCE_HITS_UNIT)
        names = ("outgoing", "normals", "albedo", "surroundLight", "surroundNormals")
        samples = (*inputs, *wide[:2])
        if not second:
            names += ("rearLight", "rearNormals")
            samples += tuple((rear or wide)[:2])
            program["rearWeight"].value = rear_weight if rear else 0.0
            program["floorProbe"].value = (0, 0, 0, 0)
            if floor_probe is not None:
                anchor, radius, irradiance = floor_probe
                program["floorProbe"].value = (*anchor, radius)
                program["floorIrradiance"].value = tuple(irradiance)
        elif interleave:
            program["bounceSteps"].value = BOUNCE_STEPS_UNIT
            buffers.record_steps(inputs[0]).color_attachments[1].use(BOUNCE_STEPS_UNIT)
        program["forward"].value = tuple(forward)
        buffer = buffers.bounce(slot, inputs[0].size)
        program["right"].value = tuple(np.asarray(right) * magnification)
        program["up"].value = tuple(np.asarray(up) * magnification)
        program["surroundScale"].value = scale / magnification
        for unit, name, texture in zip(BOUNCE_UNITS[:len(names)], names, samples, strict=True):
            program[name].value = unit
            texture.use(unit)
        if interleave and slot == "first":
            buffers.record_steps(buffer.color_attachments[0]).use()
        else:
            buffer.use()
        quad.render(vertices=3)
        if supplement is not None:
            buffer.use()
            supplement()
        return buffer.color_attachments[0]

    ctx.disable(moderngl.DEPTH_TEST)
    with ExitStack() as resources:
        resources.callback(ctx.enable, moderngl.DEPTH_TEST)
        centre = fields[:3]
        wide = fields[3:] or centre
        with measure("diffuse_prepare"):
            hits = buffers.diffuse_hits(*centre[:2]) if interleave and centre[1].dtype == "f1" else None
            outer = gather("outer", wide, wide, scale) if scale > 1.0 else None
        with measure("diffuse_first"):
            first = gather("first", centre, wide, 1.0, room_light)
        with measure("diffuse_second"):
            transfer = gather("transfer", (first, *centre[1:]), (outer or first, wide[1]), 1.0)
        with measure("diffuse_resolve"):
            # Reuse the first bounce buffer for the intermediate wavelet scale.
            resolve_diffuse(ctx, target, centre, transfer, first, forward, right, up, buffers=buffers, hits=hits)


def resolve_diffuse(ctx, target, centre, transfer, scratch, forward, right, up, *, buffers=None, hits=None):
    """Denoise diffuse irradiance before restoring material colour and sky loss."""
    with ExitStack() as resources:
        if buffers is None:
            buffers = resources.enter_context(FrameBuffers(ctx))
        defines = (("PACKED_HITS", "1"),) if hits is not None else ()
        resolve, filter_quad = buffers.screen("diffuse_resolve.frag", defines=defines)
        if hits is not None:
            resolve["hitMap"].value = BOUNCE_HITS_UNIT
            hits.use(BOUNCE_HITS_UNIT)
        resolve["right"].value = tuple(right)
        resolve["up"].value = tuple(up)
        resolve["forward"].value = tuple(forward)
        for name, unit, texture in zip(
            ("transfer", "directLight", "normals", "albedo"),
            BOUNCE_UNITS[:4], (transfer, *centre), strict=True,
        ):
            resolve[name].value = unit
            texture.use(unit)
        # The first gather is finished. Reuse its single attachment target
        # unless the caller provided an independent scratch texture.
        temporary = buffers.targets.get("first")
        if temporary is None or temporary.color_attachments[0] is not scratch:
            temporary = ctx.framebuffer([scratch])
            resources.callback(temporary.release)
        temporary.use()
        resolve["stride"].value = 1
        filter_quad.render(vertices=3)
        target.use()
        scratch.use(BOUNCE_UNITS[0])
        resolve["stride"].value = 2
        ctx.blend_func = (moderngl.ONE, moderngl.ONE)
        ctx.enable(moderngl.BLEND)
        resources.callback(ctx.disable, moderngl.BLEND)
        filter_quad.render(vertices=3)


def draw_snow(ctx, world, matrix, radiance, seed):
    mesh = visible_snow(world, seed)
    if mesh is None:
        return 0
    points, faces = mesh
    program = ctx.program(
        vertex_shader=shader(HERE / "snow.vert"),
        fragment_shader=shader(HERE / "snow.frag"),
    )
    program["viewProjection"].write(matrix.T.astype("f4").tobytes())
    program["snowRadiance"].value = snow_radiance(cloud_veil_radiance(radiance))
    vertices = ctx.buffer(points.astype("f4").tobytes())
    triangles = ctx.buffer(faces[:, (0, 1, 2, 0, 2, 3)].astype("i4").tobytes())
    geometry = ctx.vertex_array(program, [(vertices, "3f", "snowPosition")], triangles)
    geometry.render(moderngl.TRIANGLES)
    for resource in (geometry, triangles, vertices, program):
        resource.release()
    return len(faces)


def _submission_times(start, cpu_start):
    return {
        f"{CPU_SCOPE}_cpu_ms": (cpu_time() - cpu_start) * 1000,
        "submit_ms": (perf_counter() - start) * 1000,
        "drain_ms": 0.,
    }


@contextmanager
def prepared_frames(
    ctx, world, place, config, *, sky_dir=None, street_sky=False, rotating=True, stages=None, panorama=False,
):
    """Keep fitted scene geometry resident for turns and local camera steps."""
    with ExitStack() as resources:
        yield _prepare_frames(ctx, world, place, config, sky_dir, street_sky, rotating, resources, stages, panorama)


def _prepare_frames(ctx, world, place, config, sky_dir, street_sky, rotating, resources, stages, panorama):
    def finish_stage(name):
        if stages is not None:
            stages.finish(name)

    def keep_background(draw, release):
        nonlocal redraw
        redraw = draw
        resources.callback(release)

    redraw = None
    lunar_flux = lunar_irradiance(world.celestial)
    sky_path = environment_path(sky_dir, place) if sky_dir is not None else None
    if world.clouds and sky_path is None:
        raise ValueError(f"{place['id']}: export its cloud sky and specify --sky-dir")
    environment = (
        load_environment(
            sky_path,
            world.sun,
            world.eye[2] + world.frame.datum,
            aerosol=world.aerosol_extinction,
            clouds=world.clouds,
            moon=world.celestial.moon.direction,
            lunar_irradiance=lunar_flux,
        )
        if sky_path is not None
        else None
    )
    if environment is not None:
        lunar_flux = environment.lunar_irradiance or 0.0
    sky_floor = sky_brightness_radiance(config.get("sky_brightness_mag_arcsec2"))
    radiance = scene_sky_radiance(environment, world, config) if environment else None
    source = sky_radiance_texture(ctx, radiance) if radiance is not None else None
    scene_colour = ctx.texture((1920, 1080) if rotating else (2560, 1440), 4, dtype="f4")
    scene_depth = _view_depth(ctx, scene_colour.size, rotating)
    target = ctx.framebuffer(color_attachments=[scene_colour], depth_attachment=scene_depth)
    capturing = rotating and panorama and panorama_available(ctx, target, world)
    target.use()
    target.clear(depth=1)
    ctx.disable(moderngl.DEPTH_TEST)
    m, right, up = projection(world)
    lighting_target = (
        ctx.simple_framebuffer(SKY_ENVIRONMENT_SIZE, components=3, dtype="f4")
        if environment is None
        else None
    )
    # The lunar disk is in world coordinates. Project it once, including
    # when it starts behind the camera and comes into view later.
    lunar = visible_lunar_image(
        world, config["source_cache"], environment.cloud_moon if environment else 1.0,
        all_directions=rotating,
    )
    star_layer = resources.enter_context(StarLayer(ctx, world.celestial))
    stars = star_layer.project(world, environment)
    aurora = visible_aurora(world, environment)
    veil, sky, _, _, _, lunar_sky = atmosphere(
        ctx,
        target,
        world,
        right,
        up,
        archive=source
        if world.clouds
        or (
            environment
            and (
                environment.lunar_irradiance is not None
                or sky_floor > 0
                or (
                    world.sun[2] < AIRGLOW_TWILIGHT_START
                    and config.get("airglow_scale", 1.0) > 0
                )
            )
        )
        else None,
        lighting_target=lighting_target,
        background=keep_background if rotating else None,
        solar_cloud_transmission=environment.cloud_sun if environment else 1.0,
        lunar_flux=lunar_flux,
        sky_floor=sky_floor,
        lunar=lunar,
        stars=stars,
        aurora=aurora,
        fog_airlight=cloud_veil_radiance(radiance)
        if world.ground_fog is not None
        else None,
    )
    if lighting_target is not None:
        radiance = np.frombuffer(
            lighting_target.read(components=3, dtype="f4"), dtype="f4"
        ).reshape(*SKY_ENVIRONMENT_SIZE[::-1], 3)
        lighting_target.release()
        source = sky_radiance_texture(ctx, radiance)
    block = MaterialBlock(ctx, resources, shader(HERE / "surface_parameters.glsl")) if rotating else None
    vertex = shader(HERE / "reference.vert", material_block=block)
    sky_volume = skylight_volume(world, street_sky)
    # The woodland probe follows the viewing direction. Its shader may be
    # needed later even when the initial heading faces away from the trees.
    allow_skylight = sky_volume is not None or (
        rotating and world.submerged is None and world.woodland_floor is not None
        and not world.woodland_floor.is_empty
    )
    # The full variant uses 16 fragment samplers. Binding indices address
    # the combined texture units, independently of the per-stage count.
    use_prepass = rotating and allow_skylight
    defines = ["OUTSHINE_DIFFUSE_PROBES"] if rotating else []
    if capturing:
        defines.append("OUTSHINE_TRAVEL")
    if world.spotlights:
        defines.append("OUTSHINE_SPOTLIGHTS")
    if use_prepass:
        defines.append("OUTSHINE_OPAQUE_DEPTH")
    if allow_skylight:
        defines.append("OUTSHINE_LOCAL_SKYLIGHT")
        if rotating:
            defines.append("OUTSHINE_SHARED_SKY_FILTER")
    fragment = surface_fragment(ctx, defines, material_block=block)
    prog = ctx.program(
        vertex_shader=vertex,
        fragment_shader=fragment,
    )
    prog["viewProjection"].write(m.T.astype("f4").tobytes())
    prog["eye"].value = tuple(world.eye)
    beam = world.solar_disk.beam_direction
    prog["sun"].value = beam
    prog["skySun"].value = tuple(world.sun)
    prog["sunHalfAngleRad"].value = world.celestial.sun.angular_radius_rad
    prog["solarIrradianceScale"].value = world.celestial.solar_irradiance_scale
    cloud_sun = environment.cloud_sun if environment else 1.0
    cloud_map = environment.cloud_sun_map if environment and beam[2] > 0 else None
    direct_sun = (
        REFERENCE_SOLAR_IRRADIANCE
        * world.celestial.solar_irradiance_scale
        * np.asarray(world.solar_disk.transmission)
        * (cloud_sun if cloud_map is None else 1.0)
    )
    prog["directSunRadiance"].value = tuple(direct_sun)
    moon = world.celestial.moon
    moonlight = direct_moonlight(world, environment.cloud_moon if environment else 1.0)
    observer_sun = direct_sun * (cloud_sun if cloud_map is not None else 1.0)
    shadow_moon = bool(np.max(moonlight) > np.max(observer_sun))
    prog["moonDirection"].value = tuple(moon.direction)
    prog["directMoonRadiance"].value = tuple(moonlight)
    prog["moonHalfAngleRad"].value = moon.angular_radius_rad
    prog["shadowMoon"].value = shadow_moon
    moon_edge, moon_reflection = reflected_moon_parameters(moon, world.focal, moonlight)
    prog["moonReflectionEdge"].value = moon_edge
    prog["moonReflectionRadiance"].value = tuple(moon_reflection)
    prog["cloudSunMapScale"].value = (
        0 if cloud_map is None else 1e-3 / (2 * SUN_MAP_RADIUS_KM)
    )
    bounds = (
        world.clouds.shadow_bounds(world.frame.datum) if cloud_map is not None else ()
    )
    prog["cloudSunMapBounds"].value = bounds + ((0, 0),) * (3 - len(bounds))
    prog["cloudSunMapBands"].value = len(bounds)
    prog["cloudSunMapOrigin"].value = (
        tuple(world.clouds.sun_map_origin(world.eye, world.frame.datum))
        if cloud_map is not None
        else (0, 0, 0)
    )
    prog["cloudSunMap"].value = 11
    set_visibility_layers(prog, world, world.eye[2] + world.frame.datum)
    prog["visibilityAirlight"].value = (
        cloud_veil_radiance(radiance) if world.visibility_layers else (0, 0, 0)
    )
    prog["snowSurface"].value = (*SNOW_COLOUR, SNOW_ROUGHNESS)
    prog["snowSlope"].value = SNOW_SLOPE
    sun_map_texture = None
    if cloud_map is not None:
        sun_map_texture = ctx.texture(
            cloud_map.shape[1::-1], len(bounds), cloud_map.tobytes(), dtype="f4"
        )
        sun_map_texture.filter = (moderngl.LINEAR, moderngl.LINEAR)
        sun_map_texture.repeat_x = sun_map_texture.repeat_y = False
    (sun_map_texture or sky).use(11)
    sky_irradiance = diffuse_coefficients(radiance).tobytes()
    prog["skyIrradiance"].write(sky_irradiance)
    atlas = sky_specular_atlas(ctx, source)
    atlas.use(7)
    sky_for_water = (
        (radiance, filter_water_sky(radiance, world.water_waves))
        if world.water_plan and not world.submerged
        else np.zeros((2, 1, 1, 3), dtype="f4")
    )
    water_sky = np.ascontiguousarray(sky_for_water, dtype="f4")
    depth, height, width, channels = water_sky.shape
    water_environment = ctx.texture_array(
        (width, height, depth), channels, water_sky, dtype="f4"
    )
    water_environment.repeat_y = False
    water_environment.filter = (moderngl.LINEAR, moderngl.LINEAR)
    water_environment.use(10)
    prog["skySpecularMap"].value = 7
    prog["waterSky"].value = 10
    prog["lunarSkyScale"].value = lunar_flux / REFERENCE_SOLAR_IRRADIANCE
    defaults = bind_surface_defaults(ctx, prog)
    frame = world.detail_frame
    prog["woodlandReliefSpan"].value = WOODLAND_RELIEF_SPAN_M
    prog["woodlandReliefOffset"].value = tuple(frame.offset(WOODLAND_RELIEF_SPAN_M))
    litter_scale = surface_detail_scale(LEAF_LITTER_DETAIL, "forest floor")
    prog["litterScale"].value = litter_scale
    prog["litterColour"].value = SURFACES["forest floor"][0]
    prog["litterTint"].value = surface_detail_tint(LEAF_LITTER_DETAIL, "forest floor")
    prog["litterFineOffset"].value = tuple(frame.offset(litter_scale[0]))
    prog["litterBroadOffset"].value = tuple(frame.offset(litter_scale[1]))
    prog["wallDepositColour"].value = WALL_DEPOSIT_RGB
    prog["wallRunoffSpan"].value = (RUNOFF_WIDTH_M, RUNOFF_DROP_M)
    prog["wallRunoffOffset"].value = tuple(world.detail_frame.offset(RUNOFF_WIDTH_M)[:2])
    prog["wallRunoffWave"].value = (RUNOFF_WAVE_M, RUNOFF_WARP_M)
    prog["wallRunoffPhase"].value = tuple(
        np.remainder(world.detail_frame.origin[:2] / RUNOFF_WAVE_M, 2 * np.pi)
    )
    _bind_detail_frame(prog, frame)
    prog["canopyWaveStretch"].value = CANOPY_WARP_STRETCH
    prog["canopyWavePhase"].value = tuple(frame.phase(CANOPY_WARP_STRETCH))
    prog["canopyLightOffset"].value = tuple(frame.offset(CANOPY_TILE_M))
    prog["canopyLightSpan"].value = (CANOPY_TILE_M, CANOPY_LIGHT_HEIGHT_M)
    prog["beddingAngular"].value = tuple(BEDDING_ANGULAR)
    prog["beddingAmplitude"].value = tuple(BEDDING_AMPLITUDE_M)
    bed = world.water_bed
    transmission = bed.packed if bed is not None else np.zeros((1, 1, 4))
    bed_map = ctx.texture(
        transmission.shape[1::-1], 4, np.ascontiguousarray(transmission, dtype="f2"), dtype="f2"
    )
    bed_map.repeat_x = bed_map.repeat_y = False
    surf = world.coastal_surf
    surf_pixels = surf.pixels if surf is not None else np.zeros((1, 1, 3))
    surf_map = ctx.texture(
        surf_pixels.shape[1::-1], 3, np.ascontiguousarray(surf_pixels, dtype="f2"), dtype="f2"
    )
    surf_map.repeat_x = surf_map.repeat_y = False
    if surf is not None:
        surf_map.build_mipmaps()
    prog["coastalSurfTransform"].value = surf.transform if surf is not None else (0, 0, 1, 1)
    prog["coastalFoamUnderside"].value = tuple(daylight(world.sun[2]) * np.asarray(FOAM_UNDERSIDE))
    panes = []
    draws = []
    deferred_floor = {}
    deferred_tracks, tracks = {}, {}
    finish_stage("sky_and_programs")
    surfaces = world.take_surface_draws(
        deferred_floor=deferred_floor, deferred_tracks=deferred_tracks,
    )
    finish_stage("surface_meshes")
    # Floor attributes can replace a draw record. Keep the CPU mesh
    # attached to the original index buffer through those replacements.
    view_parts = {}
    for n, v, f, blend, rain, normals in surfaces:
        if world.submerged is None and n in (WINDOW_GLAZING, "glass"):
            panes.append((v, f))
        draws.append(
            upload(
                ctx,
                prog,
                n,
                v,
                f,
                [(0, 0, 0, 0, 1)],
                ground_blend=blend,
                pavement_response=rain,
                shading_normals=normals,
            )
        )
        if n == "unpaved road" and (finish := deferred_tracks.pop(id(f), None)) is not None:
            tracks[id(draws[-1])] = v, f, finish
        if capturing and draws[-1] is not None and (
            draws[-1].indices.size // 4 >= MIN_PART_INDICES or is_ground(n) or blade_material(n)
        ):
            view_parts[draws[-1].indices] = v, f
    finish_stage("surface_upload")
    herb_proxies = {}
    travel_variants = {}
    for name, vertices, faces, placements in world.understory_batches():
        batch = upload(ctx, prog, name, vertices, faces, placements, world_detail=True)
        draws.append(batch)
        if rotating and batch is not None:
            # A scattered patch can span the whole view. Cull contiguous
            # ranges while keeping the fitted vertex positions and draw order.
            if (batch.fixed_box is not None and batch.indices.size // 4 >= MIN_PART_INDICES) or (
                capturing and blade_material(name)
            ):
                view_parts[batch.indices] = vertices, faces
            reduced = probe_herb_faces(name, vertices, faces)
            if capturing and (small := small_shoot(name, vertices, faces)):
                # Preserve resolvable detail even on the largest shoot in a batch.
                scale = world.focal * np.max(np.abs(batch.placements[:, 4]))
                travel_variants[id(batch)] = ShootLevels.from_template(vertices, small, scale)
            if reduced is not faces:
                indices = ctx.buffer(reduced)
                resources.callback(indices.release)
                vao = surface_vao(ctx, prog, batch.points, indices, batch.instances, batch.attributes)
                resources.callback(vao.release)
                herb_proxies[id(batch)] = replace(batch, vao=vao, indices=indices)
    finish_stage("understory_and_upload")
    skylight_foliage = {}
    probe_families = {}
    templates = {}
    for _, group, meshes, plants in world.woody_plants(config["seed"], skylight=allow_skylight):
        grouped = getattr(meshes, "skylight_foliage", None) if allow_skylight else None
        family = getattr(meshes, "probe_family", None) if rotating else None
        blends = getattr(meshes, "surface_blends", {})
        for name, (vertices, faces) in meshes.items():
            batch = upload(
                ctx, prog, name, vertices, faces, plants, ground_blend=blends.get(name), templates=templates,
                motion_meshes=view_parts if capturing else None,
            )
            draws.append(batch)
            if rotating and not capturing and batch is not None and batch.indices.size // 4 >= MIN_PART_INDICES:
                view_parts[batch.indices] = vertices, faces
            if batch is not None and grouped is not None and name == grouped[0]:
                caster = upload(ctx, prog, name, *grouped[1], plants, templates=templates)
                if caster is not None:
                    skylight_foliage[id(batch)] = caster
            if batch is not None and family is not None and (
                name == "foliage" or name.endswith(" bark") or name in PROBE_SPRAYS
            ):
                parts = None if name == "foliage" else faces
                probe_families.setdefault((family, name), []).append((group, batch, vertices, parts))
    templates.clear()
    crown_sites = world.rendered_crown_sites
    for _, meshes, plants in chain(
        crown_batches(crown_sites, deciduous_leaf_area=world.deciduous_leaf_area),
        world.aquatic.aquatic_plants(), world.paramo_tufts,
    ):
        family = getattr(meshes, "probe_family", None) if rotating else None
        blends = getattr(meshes, "surface_blends", {})
        for name, (vertices, faces) in meshes.items():
            batch = upload(
                ctx, prog, name, vertices, faces, plants, ground_blend=blends.get(name),
                motion_meshes=view_parts if capturing else None,
            )
            draws.append(batch)
            if batch is not None and family is not None and name == "foliage":
                probe_families.setdefault((family, name), []).append((meshes.probe_step, batch, vertices, None))
            if rotating and batch is not None and (name.endswith(" bark") or name in PROBE_SPRAYS):
                # Regional stems retain their own crown and scaffold.
                probe_families[object(), name] = [(0, batch, vertices, faces)]
    probe_plants = herb_proxies | _probe_tree_meshes(ctx, prog, resources, probe_families)
    probe_families.clear()
    finish_stage("woody_and_aquatic_plants_and_upload")
    pending = {id(draws[i]): patch for i, patch in deferred_floor.items()}
    deferred_floor.clear()
    draws = [batch for batch in draws if batch is not None]
    shore = world.shore_appearance

    support_window = SupportWindow()
    origin_eye = world.eye
    origin_support = world.support
    receiver_index = ReflectionReceivers(world) if rotating else None
    pane_indices = [PaneIndex.prepare(v, f) for v, f in panes if len(f)] if rotating else ()
    banks = []
    bank_eye = None

    def camera_views(m, up, volume):
        nonlocal banks, bank_eye
        pane = None
        best = MIN_SCREEN_FRACTION
        bounded = rotating and bool(panes) and abs(np.dot(world.look, world.look) - 1.) < 1e-8
        if bounded and (bank_eye is None or np.linalg.norm(world.eye - bank_eye) > PANE_TRAVEL_M):
            bank_eye = world.eye.copy()
            banks = [
                PaneBank.prepare(index.vertices, selected, bank_eye) for index in pane_indices
                if len(selected := index.significant(bank_eye, world.focal))
            ]
        candidates = (
            (bank.candidate(world.eye, m) for bank in banks)
            if bounded else (pane_candidate(v, f, world.eye, m) for v, f in panes)
        )
        for score, candidate in candidates:
            if score > best:
                best, pane = score, candidate
        planes = reflection_planes(world, receivers=receiver_index)
        scale = max(1.0, 2.0 / np.linalg.norm(up))
        wide = m.copy()
        wide[:2] /= scale
        capture_wide = world.submerged is None and scale > 1.0
        portal_weight = portal_irradiance.portal_weight(world) if capture_wide else 0.0
        rear_weight = 1.0 - portal_weight if capture_wide and volume is not None else 0.0
        rear_view = reverse_projection(wide, world.eye) if rear_weight else None
        mirrors = (*planes, pane) if pane is not None else planes
        views = m, wide if capture_wide else None, rear_view, mirrors, pane, world.eye
        known_views = not (portal_weight or (mirrors and shore is not None and shore.has_film))
        return views, scale, portal_weight, rear_weight, planes, best, known_views

    include_horizon, regional_window = True, None
    hidden = {}
    initial = camera_views(m, up, sky_volume)
    views, *_, known_views = initial
    # Resolve deferred surfaces for every direction before a turn.
    if rotating:
        known_views = False
    if tracks:
        draws = finish_tracks(
            ctx, prog, target, draws, tracks, views if known_views else None,
            view_parts=view_parts if capturing else None,
        )
        tracks.clear()
    if known_views:
        # Glazing has a separate blended pass. Other surfaces all use
        # the same projected geometry and log depth as the probes.
        hidden = {id(batch): batch for batch in draws if batch.name != WINDOW_GLAZING}
        include_horizon, regional_window = cover_demand(ctx, prog, target, draws, *views, hidden=hidden)
    if pending:
        bind_visible_floor(ctx, prog, draws, pending, hidden, world.visible_floor_weights)
    pending.clear()
    finish_stage("visibility_and_deferred_surfaces")
    horizon_cover = world.build_terrain_cover(include_horizon=include_horizon, regional_window=regional_window)
    reserved = horizon_cover.reserved_size
    terrain_maps = {
        HORIZON_COVER: cover_texture(ctx, horizon_cover) if reserved is None
        else (ReservedMipChain((reserved, reserved)), horizon_cover.transform),
    }
    vegetation = horizon_cover.regional
    if vegetation is not None:
        terrain_maps[DISTANT_VEGETATION] = (
            *cover_texture(ctx, vegetation), vegetation.materials,
        )
        roughness = vegetation.roughness
        texture = ctx.texture(roughness.shape[::-1], 1, np.ascontiguousarray(roughness))
        texture.repeat_x = texture.repeat_y = False
        texture.build_mipmaps()
        terrain_maps[DISTANT_VEGETATION_ROUGHNESS] = (texture,)
        prog["distantVegetationTransform"].value = vegetation.transform
    prog["hasHorizonLandscape"].value = False
    prog["hasLandscapeIntermediate"].value = False
    prog["hasLandscapeDetail"].value = False
    prog["hasBasalSward"].value = False
    prog["hasSwardShadows"].value = False
    sward_shadow_maps = {}
    textures = {}
    if pair := cover_pair(ctx, prog, world.ground_transition, "groundTransition"):
        terrain_maps[GROUND_TRANSITION], terrain_maps[GROUND_TRANSITION_DETAIL] = pair
    habitat = world.habitat_cover
    if pair := cover_pair(ctx, prog, habitat, "habitatCover"):
        terrain_maps[HABITAT_COVER], terrain_maps[HABITAT_DETAIL] = pair
    roughness = habitat.roughness if habitat is not None else None
    prog["hasHabitatRoughness"].value = roughness is not None
    if roughness is not None:
        texture = ctx.texture(roughness.shape[::-1], 1, np.ascontiguousarray(roughness))
        texture.repeat_x = texture.repeat_y = False
        texture.build_mipmaps()
        terrain_maps[HABITAT_ROUGHNESS] = (texture,)
    if cover := world.landscape_cover:
        terrain_maps[LANDSCAPE_COVER] = (*cover_texture(ctx, cover), cover.materials)
        if cover.basal_sward:
            fine_span, broad_span, height_span = detail_scale(MEADOW_DETAIL)
            prog["hasBasalSward"].value = True
            prog["swardScale"].value = (fine_span, broad_span, height_span)
            prog["swardFineOffset"].value = tuple(frame.offset(fine_span))
            prog["swardBroadOffset"].value = tuple(frame.offset(broad_span))
            prog["swardReliefFade"].value = SWARD_RELIEF_FADE_M
            prog["swardTintFade"].value = SWARD_TINT_FADE_M
            prog["swardTint"].value = sward_tint()
            if cover.sward_shadows is not None and beam[2] > 0:
                shadows = cover.sward_shadows
                for role, field in (
                    (SurfaceMap.SWARD_SHADOW_FIELD, shadows),
                    (SurfaceMap.SWARD_SHADOW_INTERMEDIATE, shadows.intermediate),
                    (SurfaceMap.SWARD_SHADOW_DETAIL, shadows.detail),
                ):
                    sward_shadow_maps[role], _ = cover_texture(ctx, field)
                pixels = sward_shadow_tile(beam)
                tile = ctx.texture(pixels.shape[1::-1], 4, np.ascontiguousarray(pixels), dtype="f4")
                tile.build_mipmaps()
                sward_shadow_maps[SurfaceMap.SWARD_SHADOW_TILE] = tile
                prog["hasSwardShadows"].value = True
        if "distant terrain" in cover.materials:
            _, transform, _ = terrain_maps[LANDSCAPE_COVER]
            prog["hasHorizonLandscape"].value = True
            prog["horizonLandscapeTransform"].value = transform
        if cover.detail is not None:
            prog["landscapeDetailCentre"].value = cover.detail.centre
        for level, mode, suffix in (
            (cover.intermediate, LANDSCAPE_INTERMEDIATE, "Intermediate"),
            (cover.detail, LANDSCAPE_DETAIL, "Detail"),
        ):
            if level is not None:
                terrain_maps[mode] = cover_texture(ctx, level)
                prog[f"hasLandscape{suffix}"].value = True
                prog[f"landscape{suffix}Transform"].value = level.transform
                prog[f"landscape{suffix}Fade"].value = level.fade_m
    if understory := world.understory_cover:
        terrain_maps[UNDERSTORY_COVER] = (*cover_texture(ctx, understory), understory.materials)
        roughness = understory.roughness
        texture = ctx.texture(roughness.shape[::-1], 1, np.ascontiguousarray(roughness))
        texture.repeat_x = texture.repeat_y = False
        texture.build_mipmaps()
        terrain_maps[UNDERSTORY_ROUGHNESS] = (texture,)
        prog["understoryCoverTransform"].value = understory.transform
    if damp := world.shore_dampness:
        terrain_maps[SHORE_DAMPNESS] = (*cover_texture(ctx, damp), damp.materials)
        prog["shoreDampnessTransform"].value = damp.transform
        prog["dampSurfaceFactor"].value = (*damp.wet[0], damp.wet[1])
    cover_maps = {ATLAS_COVER_MAPS[mode]: row[0] for mode, row in terrain_maps.items()}
    detail_maps = {}
    for role, cover in (
        (SurfaceMap.HORIZON_WOODLAND, horizon_cover), (SurfaceMap.REGIONAL_WOODLAND, vegetation),
    ):
        if role == SurfaceMap.HORIZON_WOODLAND and reserved is not None:
            cover_maps[role] = ReservedMipChain((reserved, reserved))
        elif cover is not None and (profile := cover.woodland_profile) is not None:
            texture = ctx.texture(profile.shape[1::-1], 4, np.ascontiguousarray(profile))
            texture.build_mipmaps()
            cover_maps[role] = texture
    has_canopy_light = any(
        role in cover_maps for role in (SurfaceMap.HORIZON_WOODLAND, SurfaceMap.REGIONAL_WOODLAND)
    )
    prog["hasCanopyLight"].value = has_canopy_light
    envelope = horizon_cover.crown_envelope
    prog["hasRootedCanopyLight"].value = has_canopy_light and envelope is not None
    prog["hasRootedFloorLight"].value = False
    prog["canopyTransferParams"].value = (WOODLAND_LUMA_SCALE, CANOPY_SHARED_PATH_COS)
    if has_canopy_light:
        packed_height = ground_detail(CANOPY_DETAIL)[..., 2]
        forest_beam = moon.direction if shadow_moon else beam
        light = canopy_lighting_tile(packed_height, forest_beam)
        texture = ctx.texture(light.shape[1::-1], 4, np.ascontiguousarray(light), dtype="f4")
        texture.build_mipmaps()
        detail_maps[SurfaceMap.CANOPY_LIGHT] = texture
        transfer = canopy_transfer_texture(forest_beam[2], side_ratio=horizon_cover.crown_side_ratio)
        cover_maps[SurfaceMap.CANOPY_TRANSFER] = ctx.texture(
            transfer.shape[1::-1], 4, np.ascontiguousarray(transfer), dtype="f4"
        )
        if envelope is not None:
            rooted, floor = rooted_lighting(
                envelope, forest_beam, horizon_cover.crown_side_ratio, source=world.source,
                receiver_radius=regional_window.lighting_radius_m if regional_window else None,
            )
            texture = ctx.texture(rooted.shape[1::-1], 4, np.ascontiguousarray(rooted), dtype="f4")
            texture.build_mipmaps()
            cover_maps[SurfaceMap.ROOTED_CANOPY_LIGHT] = texture
            prog["rootedCanopyTransform"].value = envelope.transform
            if floor is not None:
                texture = ctx.texture(floor.shape[1::-1], 4, np.ascontiguousarray(floor), dtype="f4")
                texture.build_mipmaps()
                cover_maps[SurfaceMap.ROOTED_FLOOR_LIGHT] = texture
                prog["hasRootedFloorLight"].value = True
    if prog["hasBasalSward"].value:
        detail_maps[SurfaceMap.SWARD_DETAIL] = detail_texture(ctx, textures, MEADOW_DETAIL)
    repeat = (*detail_maps, *(role for role in sward_shadow_maps if role == SurfaceMap.SWARD_SHADOW_TILE))
    finish_stage("cover_and_material_maps")
    maps = {
        **cover_maps,
        SurfaceMap.SOLAR_SKY: sky,
        SurfaceMap.LUNAR_SKY: lunar_sky or sky,
        SurfaceMap.COASTAL_SURF: surf_map,
        **detail_maps,
        **sward_shadow_maps,
    }
    # A cloud over the observer can still leave nearby receivers in sunlight.
    cast_direct = bool(direct_sun.any() or moonlight.any())
    shadow_size, sky_origin_y, shadow_tiles = shadow_atlas_layout(
        resident=rotating, direct=cast_direct, skylight=allow_skylight,
    )
    padded_sky = rotating and max(shadow_size) <= ctx.info["GL_MAX_TEXTURE_SIZE"]
    if rotating and not padded_sky:
        shadow_size, sky_origin_y, shadow_tiles = shadow_atlas_layout(direct=cast_direct, skylight=allow_skylight)
    light_width = travel_light_width(padded_sky)
    travel_reach = Travel.reach_for(light_width)
    if capturing:
        transforms = {ATLAS_COVER_MAPS[k]: row[1] for k, row in terrain_maps.items() if len(row) > 1}
        if envelope is not None:
            transforms[SurfaceMap.ROOTED_CANOPY_LIGHT] = envelope.transform
        if surf is not None:
            transforms[SurfaceMap.COASTAL_SURF] = surf.transform
        windows = ground_windows(maps, transforms, origin_eye[:2], travel_reach)
        ground_atlas, ground_layout = upload_surface_atlas(
            ctx, prog, maps, SURFACE_ATLAS_TEXTURE_UNIT, repeat=repeat, windows=windows,
        )
        resources.callback(ground_atlas.release)
        resources.callback(ground_layout.release)
    # Match the panoramic HDR target. Direct reference views and close
    # ground pages keep full precision for material evaluation.
    surface_atlas, atlas_layout = upload_surface_atlas(
        ctx, prog, maps, SURFACE_ATLAS_TEXTURE_UNIT, repeat=repeat, dtype="f2" if capturing else "f4",
    )
    atlas_bytes = surface_atlas.width * surface_atlas.height * (8 if capturing else 16) + atlas_layout.size
    for texture in dict.fromkeys((*cover_maps.values(), *sward_shadow_maps.values())):
        if not isinstance(texture, ReservedMipChain):
            texture.release()
    if has_canopy_light:
        detail_maps[SurfaceMap.CANOPY_LIGHT].release()
    surf_map.release()
    if shore is not None:
        terrain_maps[SHORE_SUBSTRATE] = (*cover_texture(ctx, shore), shore.materials)
    prog["hasSwashFilm"].value = shore is not None and shore.has_film
    prog["hasSwashFoam"].value = shore is not None and shore.has_foam
    prog["swashReflectionTolerance"].value = FILM_REFLECTION_TOLERANCE_M
    for name, (colour, roughness) in (
        ("wetMineral", shore.wet if shore is not None else MINERAL_WET),
        ("crustMineral", MINERAL_CRUST),
        ("gravelMineral", MINERAL_GRAVEL),
        ("swashFoam", FOAM_SURFACE),
    ):
        prog[name].value = (*colour, roughness)
    prog["crustGrain"].value = CRUST_GRAIN
    prog["waterBedTransform"].value = bed.transform if bed is not None else (0, 0, 1, 1)
    prog["bedAlbedo"].value = BED_ALBEDO
    prog["waterIor"].value = WATER_IOR
    prog["waterWaves"].write(world.water_waves.astype("f4").tobytes())
    prog["waterWhitecaps"].value = world.water_whitecaps
    prog["waterWaveFilter"].value = (
        FILTER_START,
        FILTER_END,
        GRAZING_COSINE,
        1 / world.focal,
    )
    prog["maxReflectionShift"].value = MAX_REFLECTION_SHIFT
    water = world.submerged
    prog["submergedView"].value = water is not None
    if water is not None:
        sun_up = world.sun[2]
        prog["waterExtinction"].value = water.optics.extinction
        prog["waterDownwelling"].value = water.optics.diffuse_extinction
        prog["causticDecay"].value = caustic_decay(water.optics, refracted_sun(world.sun)[2])
        prog["waterEyeDepth"].value = water.depth
        prog["waterSurfaceSlope"].value = water.surface_slope
        prog["waterScatter"].value = water.scatter_radiance(sun_up)
        prog["waterHorizon"].value = tuple(
            daylight(sun_up) * c for c in SKY_WINDOW_HORIZON
        )
        prog["waterZenith"].value = tuple(
            daylight(sun_up) * c for c in SKY_WINDOW_ZENITH
        )
    veil.use(1)
    prog["veil"].value = 1
    prog["eyeKm"].value = atmospheric_eye_km(world)
    ctx.enable(moderngl.DEPTH_TEST)
    shadow_atlas = ctx.depth_texture(shadow_size)
    shadow_atlas.compare_func = ""
    shadow_atlas.repeat_x = shadow_atlas.repeat_y = False
    shadow_target = ctx.framebuffer(depth_attachment=shadow_atlas)
    fields = ()
    if world.submerged is None:
        fields = (
            ctx.texture(target.size, 4, dtype="f4"),
            ctx.texture(target.size, 3),
            ctx.texture(target.size, 4),
        )
        empty = ctx.framebuffer([fields[0]])
        geometry = ctx.framebuffer([scene_colour, *fields], scene_depth)
    materials = SurfaceMaterials(ctx, prog, textures, terrain_maps, world, bed_map, block)
    transmission = resources.enter_context(TransmissionPass(ctx, rotating=rotating))
    buffers = resources.enter_context(FrameBuffers(ctx, readable_depth=rotating))
    prepass = None
    if use_prepass:
        depth_texture = buffers.own(_view_depth(ctx, target.size, True))
        prepass = buffers.own(ctx.framebuffer(depth_attachment=depth_texture))
    attachments = fields
    response = daylight_weight(world.sun[2])
    if rotating:
        resolve = resources.enter_context(display_pass(ctx, target, world.exposure_ev, response, resident=True))
    original = world.look

    @resources.callback
    def close():
        world.look = original
        world.eye, world.support = origin_eye, origin_support
        if attachments:
            geometry.release()
            empty.release()
            for field in attachments:
                field.release()
        shadow_target.release()
        shadow_atlas.release()
        for batch in skylight_foliage.values():
            batch.release()
        for batch in draws:
            batch.release()
        for texture in textures.values():
            texture.release()
        for texture in defaults:
            texture.release()
        bed_map.release()
        if shore is not None:
            terrain_maps[SHORE_SUBSTRATE][0].release()
        surface_atlas.release()
        atlas_layout.release()
        if sun_map_texture is not None:
            sun_map_texture.release()
        target.release()
        scene_depth.release()
        scene_colour.release()
        prog.release()
        veil.release()
        sky.release()
        if lunar_sky is not None:
            lunar_sky.release()
        for texture in (atlas, source, water_environment):
            texture.release()

    original_indices = {id(batch.indices) for batch in draws} if probe_plants else set()
    probe_indices = {
        id(batch.indices): batch.indices.size for batch in probe_plants.values()
        if id(batch.indices) not in original_indices
    }
    mesh_bytes = sum(probe_indices.values()) + sum(
        batch.instances.size + sum(buffer.size for buffer in batch.vertex_buffers)
        + (0 if batch.borrowed_geometry else batch.points.size + batch.indices.size)
        for batch in chain(draws, skylight_foliage.values())
    )

    light_meshes = skylight_foliage | probe_plants
    if rotating:
        def bind_view(batch, stream):
            return surface_vao(ctx, prog, batch.points, batch.indices, stream, batch.attributes)

        candidates = chain(draws, light_meshes.values())
        selector = ViewInstances(ctx, resources, candidates, bind_view, view_parts, substitutes=light_meshes)
        if selector.jobs:
            materials.indirect = selector

    depth = shadow_program(ctx, resources)
    sun_draws, sky_draws = [], []
    for batch in draws if cast_direct or allow_skylight else ():
        if not casts_opaque_shadow(batch):
            continue
        caster = depth_batch(ctx, depth, batch, resources) if cast_direct else None
        if caster is not None:
            sun_draws.append(caster)
        if allow_skylight:
            foliage = skylight_foliage.get(id(batch), batch)
            if caster is None or foliage is not batch:
                caster = depth_batch(ctx, depth, foliage, resources)
            sky_draws.append(caster)

    sky_columns, sky_rows, sky_side = sky_layout(padded_sky)
    groups = SkyGroups(ctx, resources, sky_draws, sky_side) if allow_skylight else None

    def bind_shadow(batch, rows):
        return shadow_vao(ctx, depth, batch, rows)

    sky_draws = [b for b in sky_draws if groups is not None and id(b) not in groups.skip]
    shadow_instances = ShadowInstances(ctx, resources, sun_draws, sky_draws, bind_shadow, sky_transmission)
    sun_draws = _SceneBatches(b for b in sun_draws if id(b) not in shadow_instances.skip)
    sky_draws = [b for b in sky_draws if id(b) not in shadow_instances.skip]

    sky_anchor = origin_eye.copy()
    if sky_volume is not None:
        sky_anchor[2] = sky_volume.centre[2]
    sky_maps = None
    shadow_direction = moon.direction if shadow_moon else beam

    colour_draws = _SceneBatches(batch for batch in draws if id(batch) not in hidden)
    water_receivers = None
    reflection_mask = None
    if prepass is not None:
        materials.prepare_depth(ctx, colour_draws, buffers)
        # Diffuse probes use water only for depth and mirrors omit it.
        # A shore film can sample transmission outside the water triangles.
        if water is None and not (shore is not None and shore.has_film):
            receivers = [batch for batch in colour_draws if batch.name in WATER_MATERIALS]
            if receivers and all(batch.fixed_box is not None for batch in receivers):
                water_receivers = _SceneBatches(receivers)
                if materials.indirect is not None:
                    reflection_mask = _ReflectionMask(ctx, buffers, prepass, water_receivers)
    # Only low-resolution diffuse captures use reduced plant meshes.
    # Camera, mirrors and direct shadows keep their own geometry.
    light_draws = colour_draws
    if rotating and light_meshes:
        light_draws = _SceneBatches(light_meshes.get(id(batch), batch) for batch in colour_draws)

    fixed_lights = resident_spotlights(ctx, prog, draws, world, resources) if rotating else ()
    prepare_turn = rotating
    rear_probe = None
    station = None
    travel = None
    capturing_backdrop = False
    if capturing:
        field = StationPanorama(ctx, target, resources)
        # Let the walking view select its own mesh detail. A light probe can
        # merge neighbouring sprays into a solid that fails in silhouette.
        travel = Travel(
            field, resources, world, travel_reach, colour_draws, view_parts, shader, variants=travel_variants,
            travel_detail=materials.travel_detail, spotlights=bool(fixed_lights),
        )
        _bind_detail_frame(travel.surface, frame)
        travel.bytes += ground_atlas.width * ground_atlas.height * 16 + ground_layout.size
    view_parts.clear()
    direct_tiles = None
    if rotating and cast_direct:
        # Keep the inner cascade at twice the linear density of a single
        # full-width capture. The outer cascade covers the rest of the walk.
        width = .5 * light_width if travel is not None and padded_sky else None
        direct_tiles = ShadowTiles(world, shadow_direction, shadow_target, station_width=width)

    def bind_surfaces(shadow, surfaces=surface_atlas, layout=atlas_layout):
        defaults[0].use(2)
        defaults[0].use(REFLECTION_TEXTURE_UNIT)
        shadow.use(SHADOW_TEXTURE_UNIT)
        atlas.use(7)
        veil.use(1)
        surfaces.use(SURFACE_ATLAS_TEXTURE_UNIT)
        layout.bind_to_uniform_block(1)

    def update_shadows(view, volume):
        nonlocal sky_maps
        shadow_target.use()
        window = skylight_capture(volume, view.eye, sky_anchor) if rotating and volume is not None else volume
        capture = sky_depth_volume(window, sky_anchor) if padded_sky and window is not None else window
        refresh = ()
        if capture is not None:
            if not rotating or sky_maps is None or not sky_maps.matches(capture):
                sky_maps = SkylightMaps(view, capture, sky_origin_y, padded_sky)
                if padded_sky:
                    sky_maps.move_window(window.centre)
                refresh = tuple(range(len(sky_maps.projections)))
            elif padded_sky:
                refresh = sky_maps.move_window(window.centre)
        reuse_sky = capture is not None and not refresh
        if not rotating:
            shadow_target.clear(depth=1)
        elif refresh and len(refresh) == len(sky_maps.projections):
            width, height = sky_columns * sky_side, sky_rows * sky_side
            shadow_target.clear(depth=1, viewport=(0, sky_origin_y, width, height))
        else:
            for i in refresh:
                x, y, size = sky_maps.tile(i)
                shadow_target.clear(depth=1, viewport=(x, y, size, size))
        shadow_time = None
        if cast_direct:
            shadow_time = render_shadows(
                ctx, prog, sun_draws, view, shadow_tiles, shadow_direction,
                depth=depth, instances=shadow_instances, retained=direct_tiles,
            )
        skylight_time = None
        if volume is not None:
            if not reuse_sky:
                skylight_time = render_skylight(
                    ctx, prog, sky_draws, view, radiance, sky_maps,
                    depth=depth, groups=groups, instances=shadow_instances, tiles=refresh,
                )
            sky_maps.bind(prog, window.centre, volume)
        elif allow_skylight:
            sky_maps = None
            # All nonnegative distances are outside this fade interval.
            prog["skylightFade"].value = (-2., -1.)
        shadow_atlas.use(SHADOW_TEXTURE_UNIT)
        return shadow_time, skylight_time, reuse_sky, refresh

    restore_station = False

    def draw_frame(look, *, offset_east_north_m=None, frame=None):
        nonlocal restore_station, prepare_turn, rear_probe
        # A skipped or ineligible rear pass invalidates the capture.
        previous_rear, rear_probe = rear_probe, None
        start = perf_counter()
        cpu_start = cpu_time()
        before = len(textures)
        materials.writes = 0
        materials.binds = 0
        measure = frame.begin() if frame is not None else nullcontext

        if offset_east_north_m is not None:
            if not rotating:
                raise ValueError("Camera steps require a resident scene")
            if np.array_equal(offset_east_north_m, origin_eye[:2]):
                world.eye, world.support = origin_eye, origin_support
            elif not np.array_equal(offset_east_north_m, world.eye[:2]):
                world.eye, world.support = resident_eye(
                    world, place, offset_east_north_m, support_window.heights,
                )
            prog["eye"].value = tuple(world.eye)
            prog["eyeKm"].value = atmospheric_eye_km(world)
            set_visibility_layers(prog, world, world.eye[2] + world.frame.datum)
        world.look = look
        delta = world.eye - origin_eye if station is not None else None
        distance = np.linalg.norm(delta) if station is not None else None
        if station is not None and distance <= travel.radius:
            if world.eye is origin_eye:
                representation = "panorama"
                samples = tile_bytes = calls = triangles = 0
                with measure(representation):
                    station.project(look, world.focal)
            else:
                representation = "travel"
                if restore_station:
                    # A full view can move both shared atlases out of the walking area.
                    ctx.enable(moderngl.DEPTH_TEST)
                    direct, sky, _, _ = update_shadows(station_view, sky_volume)
                    ctx.disable(moderngl.DEPTH_TEST)
                    travel.bind_shadows(prog, sky_maps)
                    if direct is not None:
                        frame.active["shadow"] = direct
                    if sky is not None:
                        frame.active["skylight"] = sky
                    restore_station = False
                samples, tile_bytes, calls, triangles = travel.project(world, projection(world)[0], delta, measure)
            with measure("display"):
                display = resolve(frame.index)
            return display, {
                **_submission_times(start, cpu_start),
                "eye_m": world.eye.tolist(),
                "support": world.support,
                "place": place["id"],
                "weather": world.weather,
                "device": ctx.info["GL_RENDERER"],
                "representation": representation,
                "panorama_bytes": station.bytes,
                "surface_atlas_bytes": atlas_bytes,
                "panorama_capture_s": station.capture_s,
                "reprojection_samples": samples,
                "reprojection_tile_bytes": tile_bytes,
                "travel_bytes": travel.bytes,
                "travel_capture_s": travel.capture_s,
                "travel_radius_m": travel.radius,
                "ground_page_writes": travel.page_writes if representation == "travel" else 0,
                "ground_index_bytes": travel.page_bytes if representation == "travel" else 0,
                "ground_pages_pending": len(travel.pages.window.missing) if travel.pages else 0,
                "near_draws": calls,
                "near_triangles": triangles,
                "static_mesh_bytes": mesh_bytes,
                "view_instance_bytes": 0,
                "new_details": 0,
                "new_detail_bytes": 0,
            }
        m, right, up = projection(world)
        volume = sky_volume
        if rotating and allow_skylight and (volume is None or not volume.forward_offset):
            volume = skylight_volume(world, street_sky)
        if volume is not None and volume.forward_offset and world.eye is not origin_eye:
            volume = replace(volume, centre=world.eye)
        camera = camera_views(m, up, volume) if rotating else initial
        views, scale, portal_weight, rear_weight, planes, best, known_views = camera
        _, wide, rear_view, mirrors, pane, _ = views
        capture_wide = wide is not None
        if not capture_wide:
            wide = m
        water_query = None
        if water_receivers is not None and known_views and not planes:
            # A selected reflection plane already suggests visible water.
            water_query = materials.water_samples(ctx, prepass, water_receivers, m)
        if rotating:
            with measure("sky"):
                stars = star_layer.project(world, environment)
                redraw(right, up, (lunar, stars, visible_aurora(world, environment)))
            bind_surfaces(defaults[0])
            ctx.enable(moderngl.DEPTH_TEST)
        prog["viewProjection"].write(m.T.astype("f4").tobytes())
        right_axis, up_axis = reflection_axes(world.look, world.focal)
        prog["reflectionRight"].value = tuple(right_axis)
        prog["reflectionUp"].value = tuple(up_axis)
        shadow_time, skylight_time, reuse_sky, refresh = update_shadows(world, volume)
        restore_station = station is not None
        shadow_maps = ()
        if fixed_lights:
            fixed_lights[0].use(SPOTLIGHT_TEXTURE_UNIT)
            fixed_lights[1].use(SPOTLIGHT_DEPTH_UNIT)
        elif world.spotlights:
            views = (wide, *(m @ plane.mirror() for plane in mirrors))
            if rear_view is not None:
                views += (rear_view,)
            # An upward portal probe depends on a later depth readback.
            if portal_weight:
                views = ()
            shadow_maps += render_spotlight_shadows(ctx, prog, draws, world, views)
        water_visible = bool(water_query.samples) if water_query is not None else needs_water_capture(
            colour_draws, known_views=known_views, submerged=world.submerged, shore=shore,
        )
        # Pane filtering depends on its position in the reflection atlas.
        if not water_visible and pane is None:
            planes = ()
        reflection, reflection_time = capture_reflections(
            ctx, prog, colour_draws, materials, world, m, planes, pane, buffers,
            reflection_mask if known_views else None,
        )
        if reflection is not None:
            reflection.use(REFLECTION_TEXTURE_UNIT)
        refraction_start = perf_counter()
        refraction = capture_transmission(
            ctx, world, observer_sun, textures, session=transmission, buffers=buffers,
        ) if water_visible else None
        refraction_s = perf_counter() - refraction_start
        (refraction or bed_map).use(TRANSMISSION_TEXTURE_UNIT)
        caustic_start = perf_counter()
        caustics = bind_caustics(
            ctx, prog, world.caustics if water is not None and direct_sun.any() else None
        )
        caustic_s = perf_counter() - caustic_start if caustics is not None else 0.0
        prog["hasTransmission"].value = refraction is not None
        for uniform, axis in zip(
            ("transmissionRight", "transmissionUp"),
            transmission_axes(world.look, world.focal),
            strict=True,
        ):
            prog[uniform].value = tuple(axis)
        prog["maxTransmissionShift"].value = MAX_WARP_UV

        def draw_opaque(matrix, eye=None, *, primary=False, wide_probe=False):
            prog["eye"].value = tuple(world.eye if eye is None else eye)
            prog["viewProjection"].write(matrix.T.astype("f4").tobytes())
            if rotating and allow_skylight:
                prog["skylightStride"].value = 2 if primary else 4
            if rotating:
                # Only the wide probe receives a second bounce and needs albedo.
                prog["diffuseProbe"].value = 0 if primary else (1 if wide_probe else 2)
            clear = capturing_backdrop and primary
            if clear:
                prog["apertureSquared"].value = travel.aperture**2
            glazing = materials.draw_view(
                ctx, colour_draws if primary else light_draws, matrix,
                prepass=prepass if primary and not clear and volume is not None else None, probe=not primary,
                measure=measure if primary else nullcontext,
            )
            if clear:
                prog["apertureSquared"].value = 0.
            return glazing

        surroundings = rear = ()
        reuse_rear = False
        floor_probe = None
        if capture_wide:
            with measure("probe_wide"):
                extent = tuple(side // 4 for side in target.size)
                surroundings = buffers.surroundings("wide", extent, wide, partial(draw_opaque, wide_probe=True))
            if rear_view is not None:
                def capture_rear():
                    with measure("probe_rear"):
                        return buffers.surroundings("rear", extent, rear_view, draw_opaque)

                if rotating and not portal_weight and not world.spotlights:
                    if not reuse_sky or (direct_tiles is not None and direct_tiles.updated):
                        previous_rear = None
                    rear_probe = _RearProbe.acquire(previous_rear, world, rear_view, origin_eye, capture_rear)
                    reuse_rear = rear_probe is previous_rear
                    rear = rear_probe.fields
                else:
                    rear = capture_rear()
            if portal_weight:
                with measure("probe_portal"):
                    floor_probe = capture_portal(
                        buffers, world, right * scale, up * scale, surroundings, draw_opaque, portal_weight
                    )
        fields = attachments
        if fields:
            empty.clear(alpha=0.0)
            geometry.use()
        else:
            target.use()
        if prepass is not None:
            defaults[0].use(OPAQUE_DEPTH_UNIT)
        glazing = draw_opaque(m, primary=True)
        if rotating and allow_skylight:
            # Restore full skylight sampling for the next mirror capture.
            prog["skylightStride"].value = 1
        if fields:
            fields += surroundings
            room_light = prepare_room_daylight(ctx, fields, world, m, right, up, observer_sun, prog)
            diffuse_transfer(
                ctx, target, fields, world.look, right, up, scale,
                floor_probe=floor_probe, rear=rear, rear_weight=rear_weight, buffers=buffers,
                interleave=rotating, room_light=room_light, measure=measure,
            )
            (refraction or bed_map).use(TRANSMISSION_TEXTURE_UNIT)
            for unit in BOUNCE_UNITS:
                defaults[0].use(unit)
        with measure("overlay"):
            snowflakes = draw_snow(ctx, world, m, radiance, config["seed"])
            draw_glazing(ctx, target, prog, glazing, pane=materials.pane)
        for shadow in shadow_maps:
            shadow.release()
        if caustics is not None:
            caustics.release()
        view_bytes = sum(
            view.instances.size for batch in draws for view in batch.views.values() if view is not None
        )
        if rotating:
            for batch in draws:
                batch.release_views()
            for batch in light_meshes.values():
                batch.release_views()
        with measure("display"):
            display = resolve(frame.index) if frame is not None else target
        # Use the first display pass's outstanding GPU time for material
        # variants outside the opening view. Single PNGs stay demand driven.
        if prepare_turn:
            materials.prepare_turn(colour_draws)
            prepare_turn = False
        if capturing:
            ctx.finish()
            return
        metrics = {
            "eye_m": world.eye.tolist(),
            "support": world.support,
            **_submission_times(start, cpu_start),
            "representation": "geometry",
            "surface_uniform_writes": materials.writes,
            "surface_block_binds": materials.binds,
            "surface_variants": len(materials.variants),
            "static_mesh_bytes": mesh_bytes,
            "view_instance_bytes": view_bytes,
            "view_storage_bytes": materials.indirect.storage_bytes if materials.indirect else 0,
            "surface_atlas_bytes": atlas_bytes,
            "new_details": len(textures) - before,
            "new_detail_bytes": sum(
                texture.width * texture.height * 16 for texture in tuple(textures.values())[before:]
            ),
            "batches": len(draws),
            "skylight_visibility": volume is not None,
            "skylight_reused": reuse_sky,
            "skylight_tiles_updated": refresh,
            "rear_probe_reused": reuse_rear,
            "place": place["id"],
            "weather": world.weather,
            **({"snowflake_quads": snowflakes} if snowflakes else {}),
            "device": ctx.info["GL_RENDERER"],
            "horizon_material_built": reserved is None,
            "regional_crown_instances": sum(len(sites) for _, sites in crown_sites),
            "cloud_sun": cloud_sun,
            "spatial_cloud_sun": cloud_map is not None,
            "submerged_depth_m": round(water.depth, 3)
            if water is not None
            else None,
            "sky_radiance": str(sky_path) if sky_path is not None else "computed",
            "shadow_gpu_ms": round(shadow_time.elapsed * 1e-6, 2) if shadow_time is not None else 0.,
            "spotlight_count": len(world.spotlights),
            "spotlight_atlas_reused": bool(fixed_lights),
            "shadow_atlas_size": shadow_size,
            "shadow_tiles_updated": direct_tiles.updated if direct_tiles is not None else tuple(shadow_tiles),
            **(
                {"skylight_gpu_ms": round(skylight_time.elapsed * 1e-6, 2)}
                if skylight_time is not None
                else {}
            ),
            "reflection_levels_m": [round(plane.height, 3) for plane in planes],
            "pane_reflection_fraction": round(float(best), 4) if pane else 0.,
            "reflection_gpu_ms": round(reflection_time.elapsed * 1e-6, 2) if reflection_time else 0.,
            "transmission_prepare_s": round(refraction_s, 3),
            "water_capture_skipped_by_query": water_query is not None and not water_visible,
            "submerged_caustic_s": round(caustic_s, 3),
        }
        return display, metrics

    finish_stage("atlas_and_pass_setup")
    if capturing:
        station_view = copy(world)
        field.capture(world, draw_frame)
        capturing_backdrop = True
        origin_km = atmospheric_eye_km(world)

        def bind_ground():
            bind_surfaces(shadow_atlas, ground_atlas, ground_layout)
            bed_map.use(TRANSMISSION_TEXTURE_UNIT)
            if sky_maps is not None:
                prog["skylightFade"].value = sky_maps.travel_fade
            prog["eyeKm"].value = origin_km
            set_visibility_layers(prog, world, origin_eye[2] + world.frame.datum)

        travel.capture(
            world, draw_frame, resources, prog, shadow_atlas, surface_vao, materials, sky_irradiance, bind_ground, bed_map, source,
        )
        travel.bind_shadows(prog, sky_maps)
        travel.project(world, projection(world)[0], np.zeros(3), nullcontext)
        capturing_backdrop = False
        station = field
        capturing = False
        rear_probe = None
    return ResidentFrames(ctx, draw_frame) if rotating else draw_frame


def render(
    ctx, world, place, config, output, *,
    prepare_seconds, sky_dir=None, linear=False, street_sky=False, stages=None,
):
    start = perf_counter()
    response = daylight_weight(world.sun[2])
    sky_path = environment_path(sky_dir, place) if sky_dir is not None else None
    with prepared_frames(
        ctx, world, place, config, sky_dir=sky_dir, street_sky=street_sky, rotating=False, stages=stages,
    ) as draw:
        target, metrics = draw(world.look)
        if stages is not None:
            stages.finish("draw")
        save_view(ctx, target, Path(output), linear=linear, exposure_ev=world.exposure_ev, daylight=response)
    parameters = render_parameters(
        world, place, config,
        renderer={
            "backend": "glsl",
            "graphics_api": "OpenGL",
            "device": ctx.info["GL_RENDERER"],
            "street_sky": street_sky,
            "skylight_visibility": metrics["skylight_visibility"],
        },
        sky_path=sky_path,
    )
    if not linear:
        parameters["display"] = display_parameters(
            world.exposure_ev + DISPLAY_EXPOSURE_EV, lookup=True, daylight=response
        )
    record_render(output, parameters, linear=linear)
    if stages is not None:
        stages.finish("readback_and_export")
        metrics["host_stages"] = stages.values
    metrics["build_and_npy_s" if linear else "build_and_png_s"] = round(
        prepare_seconds + perf_counter() - start, 2
    )
    print(json.dumps(metrics), flush=True)
