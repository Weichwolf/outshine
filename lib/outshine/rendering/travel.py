"""Reconstruct the distant field behind depth-tested local meshes during travel."""

from functools import cache
from time import perf_counter

import moderngl as gl
import numpy as np

from outshine.materials.glazing import WINDOW_GLAZING
from outshine.materials.palette import (
    DIFFUSE_TRANSMISSION,
    SURFACE_EMISSION,
    WATER_MATERIALS,
    surface_emission,
    surface_properties,
)
from outshine.materials.pavement_rain import (
    PAVEMENT_DRY,
    PAVEMENT_MATERIALS,
    wet_pavement_roughness,
)
from outshine.materials.roofs import ROOF_SURFACES
from outshine.terrain.forest_roadside import (
    FOREST_ROADSIDE,
    OCHRE_PAVEMENT_MARGIN,
    OCHRE_ROADSIDE,
    PAVEMENT_MARGIN,
)
from outshine.terrain.ground_surface import ROUTE_MATERIALS, SOIL_MATERIALS
from outshine.terrain.native_tracks import NATIVE_SOIL_ROADS
from outshine.terrain.open_trails import OPEN_SOIL_FOOTPATH
from outshine.vegetation.bryophytes import BANK_MOSS, MOSS_MAT
from outshine.world.view import DEFAULT_CLIP_NEAR_M

from .depth_reprojection import DepthReprojection
from .glazing import TravelPanes, bind_reflections
from .ground_pages import GROUND_DETAIL_RADIUS, GroundIndex, GroundLight, GroundPages
from .near_geometry import NearGeometry, NearMaterial
from .panorama import SHADERS, StationPanorama, ray_basis
from .screen import SCREEN, display_size
from .shoot_impostors import ShootImpostors

ROUTES = frozenset((
    *ROUTE_MATERIALS, *NATIVE_SOIL_ROADS, OPEN_SOIL_FOOTPATH, "bridge deck", PAVEMENT_MARGIN, OCHRE_PAVEMENT_MARGIN,
))
GROUND = ROUTES.union(SOIL_MATERIALS, (MOSS_MAT, BANK_MOSS, FOREST_ROADSIDE, OCHRE_ROADSIDE))
BUILDING_SHELL = frozenset((
    *ROOF_SURFACES, "wall", "glass", WINDOW_GLAZING, "frame", "foundation", "street base", "street trim",
    "entrance door", "window sill",
))
# The receiver byte follows the surface families in near_lighting.frag.
EMITTERS = {name: i for i, name in enumerate(SURFACE_EMISSION, 10)}
# Restore the live blades as their projected width grows by 20%.
BLADE_MAGNIFICATION = 1.2
# Start the distant field in the last tenth of the live meshes. Moving
# through 2/3 of that cutout enlarges its closest samples at most 3x.
APERTURE_FRACTION = .9
TRAVEL_FRACTION = APERTURE_FRACTION * (1. - 1. / 3.)


def is_ground(name):
    return name in GROUND or surface_properties(name)[0] in GROUND


def _material(name, travel_detail=None, pavement=PAVEMENT_DRY):
    base, rgb, _ = surface_properties(name)
    family = EMITTERS.get(name, 1)
    if name in WATER_MATERIALS:
        family = 0
    elif name in ROUTES or base in ROUTES:
        family = 3
    elif name in GROUND or base in GROUND:
        family = 2
    elif name.endswith((" blades", " straw")):
        family = 4
    elif base == "glass":
        family = 9
    elif base in BUILDING_SHELL:
        family = 6
    colour = (*rgb, DIFFUSE_TRANSMISSION.get(name, 0.))
    if travel_detail:
        if base.endswith(" bark") and (detail := travel_detail(base)):
            return NearMaterial(colour, 5, detail)
        if family == 6 and (detail := travel_detail(base)):
            return NearMaterial(colour, 8, detail)
        if family == 3 and base in PAVEMENT_MATERIALS and (detail := travel_detail(base)):
            texture, values = detail
            moisture = (*pavement, wet_pavement_roughness(base))
            return NearMaterial(colour, 7, (texture, (*values, ("pavementMoisture", moisture))))
    return NearMaterial(colour, family)


class Travel:
    """One lighting capture and one resident set of spatial batches for a local trip."""

    @staticmethod
    def reach_for(shadow_width):
        """Cover the entire walkable light field, including the last ground page."""
        return (.5 * shadow_width - GROUND_DETAIL_RADIUS) / TRAVEL_FRACTION

    def __init__(
        self, station, resources, world, reach, batches, meshes, shader, *,
        variants=None, travel_detail=None, spotlights=False,
    ):
        self.ctx = ctx = station.ctx
        self.shader = shader
        self.station = station
        self.origin = world.eye.copy()
        self.reach = reach
        self.aperture = APERTURE_FRACTION * reach
        self.radius = TRAVEL_FRACTION * reach
        self.span = 2 * reach
        # A corner can hide a second facade entirely in the original view.
        # Retain the shell through the same overlap as the approach road.
        self.shell_reach = 1.5 * reach
        # Flat water can expose a whole strip behind a bank. Keep the
        # receivers through the local lighting region, without their plants.
        self.water_reach = 2 * reach
        self.near = getattr(world, "clip_near_m", DEFAULT_CLIP_NEAR_M)
        self.far = self.water_reach + self.radius
        size = station.target.size

        def own(obj):
            resources.callback(obj.release)
            return obj

        self.surface = own(ctx.program(
            vertex_shader=shader(SHADERS / "near_surface.vert"),
            fragment_shader=shader(SHADERS / "near_surface.frag"),
        ))
        self.surface["detailMap"].value = 0

        @cache
        def resolve(name, pavement):
            return _material(name, travel_detail, pavement)

        def surface(batch):
            return resolve(batch.name, batch.pavement_response)

        local, water, cover, shells, panes = [], [], [], [], []
        layers = {0: water, 4: cover, 6: shells, 9: shells}
        for batch in batches:
            if batch.name == WINDOW_GLAZING:
                panes.append(batch)
            else:
                layers.get(_material(batch.name).family, local).append(batch)
        self.ground_index = GroundIndex((b for b in local if is_ground(b.name)), meshes, self.origin, self.span)
        impostors = ShootImpostors(ctx, resources, shader) if variants else None
        # A terrain ring can surround the eye without covering any of the
        # overlap, even the extended strip of bank visible across water.
        window = self.origin[:2] - self.water_reach, self.origin[:2] + self.water_reach
        self.geometry = NearGeometry(
            ctx, resources, self.surface, local, meshes, surface, self.origin, reach, 0., variants=variants,
            impostors=impostors, focal=world.focal, window=window,
        )
        self.shells = NearGeometry(
            ctx, resources, self.surface, shells, meshes, surface, self.origin, self.shell_reach, 0., window=window,
        )
        self.water = NearGeometry(
            ctx, resources, self.surface, water, meshes, surface, self.origin, self.water_reach, 0., window=window,
        )
        self.cover = NearGeometry(
            ctx, resources, self.surface, cover, meshes, surface, self.origin, reach, self.radius,
            variants=variants, magnification=BLADE_MAGNIFICATION, impostors=impostors, window=window,
        )
        station.target.use()
        self.paint = own(ctx.texture(size, 4))
        self.shade = own(ctx.texture(size, 4))
        self.depth = own(ctx.depth_texture(size))
        self.depth.compare_func = ""
        self.surfaces = own(ctx.framebuffer([self.paint, self.shade], self.depth))
        output = display_size(size, resident=True)
        self.backdrop = own(ctx.texture(output, 4, dtype="f2"))
        self.backdrop.repeat_x = self.backdrop.repeat_y = False
        self.background = own(ctx.framebuffer([self.backdrop]))
        directives = ("#define OUTSHINE_SPOTLIGHTS",) if spotlights else ()
        fragment = shader(SHADERS / "near_lighting.frag", directives=directives)
        fragment = fragment.replace("PANEL_COUNT", str(len(station.bases)))
        self.program = p = own(ctx.program(vertex_shader=SCREEN, fragment_shader=fragment))
        self.quad = own(ctx.vertex_array(p, []))
        for unit, name in enumerate(("field", "backdrop", "paint", "shade", "surfaceDepth", "shadowDepth")):
            p[name].value = unit
        bind_reflections(p, self)
        level = getattr(world, "exterior_entrance_light_level", 1.)
        p["emission"].write(np.asarray([surface_emission(name, level) for name in EMITTERS], dtype="f4"))
        self.panes = TravelPanes(self, resources, panes, meshes) if panes else None
        p["bladeMagnification"].value = BLADE_MAGNIFICATION
        p["waterBed"].value = 7
        p["clipRange"].value = self.near, self.far
        self.distant = StationPanorama(ctx, station.target, resources)
        # One image width across the coarse field. Pages supply fine detail near the eye.
        side = size[0]
        self.pages = None
        self.page_writes = self.page_bytes = 0
        p["pageGrid"].value = 1., 1., 3., 0.
        self.ground = own(ctx.texture((side, side), 4, dtype="f2"))
        self.bytes = self.geometry.bytes + self.cover.bytes + self.water.bytes + self.shells.bytes
        if self.panes:
            self.bytes += self.panes.geometry.bytes
        if impostors:
            self.bytes += impostors.bytes
        self.bytes += self.distant.bytes + size[0] * size[1] * 12 + output[0] * output[1] * 8
        self.bytes += side**2 * 8 * 4 // 3
        self.bed = None

    def capture(self, world, draw, resources, program, shadow, vertex_array, materials, sky, bind_ground, bed, radiance):
        start = perf_counter()
        self.distant.capture(world, draw)
        self.view = DepthReprojection(
            self.distant, resources, self.shader, self.near, target=self.background, sky=radiance,
        )
        self.bytes += self.view.bytes
        p = self.program
        p["skyIrradiance"].write(sky)
        self.bed = bed
        p["waterWaves"].write(world.water_waves.astype("f4"))
        for key in (
            "sun", "sunHalfAngleRad", "moonHalfAngleRad", "shadowMoon", "directSunRadiance",
            "cloudSunMap", "cloudSunMapScale", "cloudSunMapOrigin",
            "cloudSunMapBounds", "cloudSunMapBands",
            "waterBedTransform", "bedAlbedo", "waterIor", "waterWaveFilter", "waterWhitecaps",
        ):
            p[key].value = program[key].value
        if "spotlightCount" in p:
            for key in (
                "spotlightCount", "spotlightData", "spotlightDepth", "spotlightShadowColumns",
                "spotlightGrid", "spotlightCells",
            ):
                p[key].value = program[key].value
        self.shadow = shadow
        bind_ground()
        self.light = GroundLight(
            self.ctx, resources, self.ground_index, materials, self.origin, self.span, vertex_array,
        )
        self.bytes += self.light.indices.size
        self.light.capture(self.ground)
        if self.ground_index.batches:
            self.pages = GroundPages(resources, self.light, bind_ground, self.program)
            self.bytes += self.pages.nbytes
        self.station.target.use()
        self.ctx.finish()
        self.capture_s = perf_counter() - start

    def bind_shadows(self, program, sky_maps):
        """Track the atlas windows after a full geometry draw moves them."""
        p = self.program
        p["shadowSpan"].value = program["nearShadowWidth"].value, *program["localShadowSpan"].value
        for name in ("near", "local"):
            tile, matrix = name + "ShadowTile", name + "ShadowMatrix"
            p[tile].value = program[tile].value
            p[matrix].write(program[matrix].read())
        if sky_maps is None:
            p["skyFade"].value = (-2., -1.)
        else:
            sky_maps.bind_travel(p)

    def project(self, world, clip, delta, measure):
        ctx = self.ctx
        if self.pages:
            self.page_writes, self.page_bytes = self.pages.update(delta[:2], measure)
        with measure("background"):
            samples, upload = self.view.project(world.look, world.focal, delta)
        with measure("near_geometry"):
            clip[2] = clip[3] * ((self.far + self.near) / (self.far - self.near))
            clip[2, 3] -= 2 * self.near * self.far / (self.far - self.near)
            self.surfaces.use()
            ctx.enable(gl.DEPTH_TEST)
            self.surfaces.clear(depth=1.)
            self.surface["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
            self.surface["eye"].value = tuple(world.eye)
            self.ground.use(0)
            water_calls, water_triangles = self.water.submit(clip, self.origin)
            shell_calls, shell_triangles = self.shells.submit(clip, self.origin)
            calls, triangles = self.geometry.submit(clip, world.eye)
            cover_calls, cover_triangles = self.cover.submit(clip, world.eye)
        with measure("near_lighting"):
            self.station.target.use()
            ctx.disable(gl.DEPTH_TEST)
            for unit, tex in enumerate((
                self.station.atlas, self.backdrop, self.paint, self.shade, self.depth, self.shadow, self.ground,
                self.bed or self.ground, self.distant.atlas, self.pages.texture if self.pages else self.ground,
            )):
                tex.use(unit)
            self.program["eye"].value = tuple(world.eye)
            self.program["travel"].value = tuple(delta)
            self.program["camera"].write(ray_basis(world.look, world.focal).astype("f4"))
            self.quad.render(vertices=3)
            if self.panes:
                pane_calls, pane_triangles = self.panes.project(world.eye, clip, delta)
                calls += pane_calls
                triangles += pane_triangles
                self.station.target.use()
        return (
            samples, upload, calls + water_calls + shell_calls + cover_calls,
            triangles + water_triangles + shell_triangles + cover_triangles,
        )
