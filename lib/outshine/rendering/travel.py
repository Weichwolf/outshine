"""Reconstruct the distant field behind depth-tested local meshes during travel."""

from contextlib import ExitStack
from time import perf_counter

import moderngl as gl
import numpy as np

from outshine.materials.palette import (
    DIFFUSE_TRANSMISSION,
    WATER_MATERIALS,
    surface_properties,
)
from outshine.terrain.ground_surface import ROUTE_MATERIALS, SOIL_MATERIALS
from outshine.terrain.native_tracks import NATIVE_SOIL_ROADS
from outshine.terrain.open_trails import OPEN_SOIL_FOOTPATH
from outshine.vegetation.bryophytes import BANK_MOSS, MOSS_MAT
from outshine.world.view import DEFAULT_CLIP_NEAR_M

from .depth_reprojection import DepthReprojection
from .near_geometry import NearGeometry
from .panorama import SHADERS, StationPanorama, ray_basis
from .screen import SCREEN, display_size
from .shoot_impostors import ShootImpostors

ROUTES = frozenset((*ROUTE_MATERIALS, *NATIVE_SOIL_ROADS, OPEN_SOIL_FOOTPATH, "bridge deck"))
GROUND = ROUTES.union(SOIL_MATERIALS, (MOSS_MAT, BANK_MOSS))
# Restore the live blades as their projected width grows by 20%.
BLADE_MAGNIFICATION = 1.2


def _ground(name):
    return name in GROUND or surface_properties(name)[0] in GROUND


def _material(name):
    base, rgb, _ = surface_properties(name)
    family = 1
    if name in WATER_MATERIALS:
        family = 0
    elif name in ROUTES or base in ROUTES:
        family = 3
    elif name in GROUND or base in GROUND:
        family = 2
    elif name.endswith((" blades", " straw")):
        family = 4
    return (*rgb, DIFFUSE_TRANSMISSION.get(name, 0.)), family


def _ground_light(ctx, texture, program, origin, span, batches, materials):
    """Reuse the actual PBR program on a plan view, storing height for overpass rejection."""
    side = texture.width
    clip = np.diag([2 / span, 2 / span, -2 / span, 1.])
    clip[:3, 3] = -clip[:3, :3] @ origin
    program["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
    program["eye"].value = tuple(origin)
    program["diffuseProbe"].value = 0
    program["groundChart"].value = True
    program["glazingPass"].value = 0
    with ExitStack() as stack:
        depth = ctx.depth_renderbuffer((side, side))
        stack.callback(depth.release)
        target = ctx.framebuffer([texture], depth)
        stack.callback(target.release)
        target.use()
        ctx.enable(gl.DEPTH_TEST)
        target.clear(alpha=-span, depth=1.)
        try:
            ground = (batch for batch in batches if _ground(batch.name))
            materials.draw(ground, capture=False, indirect=None, probe=False)
        finally:
            program["groundChart"].value = False
    texture.repeat_x = texture.repeat_y = False
    texture.build_mipmaps()


class Travel:
    """One lighting capture and one resident set of spatial batches for a local trip."""

    def __init__(self, station, resources, world, reach, batches, meshes, shader, *, variants=None):
        self.ctx = ctx = station.ctx
        self.station = station
        self.origin = world.eye.copy()
        self.reach = reach
        # Coarse radiance starts behind the near overlap. Keep the centre
        # inside it even with a 3x magnification of the closest far samples.
        self.aperture = .9 * reach
        self.radius = 2 * self.aperture / 3
        self.span = 2 * reach
        # Flat water can expose a whole strip behind a bank. Keep the
        # receivers through the local lighting region, without their plants.
        self.water_reach = 4 * reach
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
        local, water, cover = [], [], []
        layers = {0: water, 4: cover}
        for batch in batches:
            layers.get(_material(batch.name)[1], local).append(batch)
        impostors = ShootImpostors(ctx, resources, shader) if variants else None
        self.geometry = NearGeometry(
            ctx, resources, self.surface, local, meshes, _material, self.origin, reach, 0., variants=variants,
            impostors=impostors,
        )
        self.water = NearGeometry(
            ctx, resources, self.surface, water, meshes, _material, self.origin, self.water_reach, 0.,
        )
        self.cover = NearGeometry(
            ctx, resources, self.surface, cover, meshes, _material, self.origin, reach, self.radius,
            variants=variants, magnification=BLADE_MAGNIFICATION, impostors=impostors,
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
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", str(len(station.bases)))
        self.program = p = own(ctx.program(vertex_shader=SCREEN, fragment_shader=fragment))
        self.quad = own(ctx.vertex_array(p, []))
        for unit, name in enumerate(("field", "backdrop", "paint", "shade", "surfaceDepth", "shadowDepth", "ground")):
            p[name].value = unit
        p["grid"].value = station.grid
        p["lookup"].write(np.linalg.inv(station.bases).astype("f4"))
        p["reach"].value = reach
        p["bladeMagnification"].value = BLADE_MAGNIFICATION
        p["waterReach"].value = self.water_reach
        p["waterBed"].value = 7
        p["surroundings"].value = 8
        p["groundSpan"].value = self.span
        p["clipRange"].value = self.near, self.far
        self.distant = StationPanorama(ctx, station.target, resources)
        # Reserve one image width per radius across the ground.
        side = 2 * size[0]
        self.ground = own(ctx.texture((side, side), 4, dtype="f2"))
        self.bytes = self.geometry.bytes + self.cover.bytes + self.water.bytes
        if impostors:
            self.bytes += impostors.bytes
        self.bytes += self.distant.bytes + size[0] * size[1] * 12 + output[0] * output[1] * 8
        self.bytes += side**2 * 8 * 4 // 3
        self.bed = None

    def capture(self, world, draw, resources, program, shadow, batches, materials, sky, veil, bed):
        start = perf_counter()
        self.distant.capture(world, draw)
        self.view = DepthReprojection(self.distant, resources, self.near, target=self.background)
        self.bytes += self.view.bytes
        p = self.program
        p["skyIrradiance"].write(sky)
        self.bed = bed
        p["waterWaves"].write(world.water_waves.astype("f4"))
        for key in (
            "sun", "directSunRadiance", "waterBedTransform", "bedAlbedo", "waterIor", "waterWaveFilter", "waterWhitecaps",
        ):
            p[key].value = program[key].value
        width, depth = program["localShadowSpan"].value
        bias = []
        for name, extent in (("near", program["nearShadowWidth"].value), ("local", width)):
            tile, matrix = name + "ShadowTile", name + "ShadowMatrix"
            p[tile].value = program[tile].value
            p[matrix].write(program[matrix].read())
            bias.append(.8 * extent / (program[tile].value[2] * depth))
        p["shadowBias"].value = tuple(bias)
        self.shadow = shadow
        # The panel writer bound the depth texture over atmospheric transmission.
        veil.use(program["veil"].value)
        _ground_light(self.ctx, self.ground, program, self.origin, self.span, batches, materials)
        self.station.target.use()
        self.ctx.finish()
        self.capture_s = perf_counter() - start

    def project(self, world, clip, delta, measure):
        ctx = self.ctx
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
            water_calls, water_triangles = self.water.submit(clip, self.origin)
            calls, triangles = self.geometry.submit(clip, world.eye)
            cover_calls, cover_triangles = self.cover.submit(clip, world.eye)
        with measure("near_lighting"):
            self.station.target.use()
            ctx.disable(gl.DEPTH_TEST)
            for unit, tex in enumerate((
                self.station.atlas, self.backdrop, self.paint, self.shade, self.depth, self.shadow, self.ground,
                self.bed or self.ground, self.distant.atlas,
            )):
                tex.use(unit)
            self.program["eye"].value = tuple(world.eye)
            self.program["travel"].value = tuple(delta)
            self.program["camera"].write(ray_basis(world.look, world.focal).astype("f4"))
            self.quad.render(vertices=3)
        return samples, upload, calls + water_calls + cover_calls, triangles + water_triangles + cover_triangles
