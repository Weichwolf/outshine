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
from .screen import SCREEN

GROUND = frozenset((
    *SOIL_MATERIALS, *ROUTE_MATERIALS, *NATIVE_SOIL_ROADS, OPEN_SOIL_FOOTPATH, MOSS_MAT, BANK_MOSS, "bridge deck",
))


def _ground(name):
    return name in GROUND or surface_properties(name)[0] in GROUND


def tall_occluder(name):
    """Keep the stem in front of the background it can reveal along its full height."""
    return name.endswith(" bark")


def _material(name):
    _, rgb, _ = surface_properties(name)
    family = 1
    if name in WATER_MATERIALS:
        family = 0
    elif tall_occluder(name):
        family = 2
    elif _ground(name):
        family = 3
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

    def __init__(self, station, resources, world, reach, batches, meshes, shader):
        self.ctx = ctx = station.ctx
        self.station = station
        self.origin = world.eye.copy()
        self.reach = reach
        # Coarse radiance starts behind the near overlap. Keep the centre
        # inside it even with a 3x magnification of the closest far samples.
        self.aperture = .9 * reach
        self.radius = 2 * self.aperture / 3
        # A continuous silhouette leaves a wide hole. Limit the displacement
        # to a quarter of its range before handing it to the distant field.
        self.solid_reach = 4 * self.radius / .9
        self.cutout_squared = self.aperture**2, (.9 * self.solid_reach)**2
        self.span = 2 * (reach + self.radius)
        self.near = getattr(world, "clip_near_m", DEFAULT_CLIP_NEAR_M)
        self.far = self.solid_reach + self.radius
        size = station.target.size

        def own(obj):
            resources.callback(obj.release)
            return obj

        self.surface = own(ctx.program(
            vertex_shader=shader(SHADERS / "near_surface.vert"),
            fragment_shader=shader(SHADERS / "near_surface.frag"),
        ))
        local, solids = [], []
        for batch in batches:
            (solids if tall_occluder(batch.name) else local).append(batch)
        self.geometry = NearGeometry(
            ctx, resources, self.surface, local, meshes, _material, self.origin, reach, self.radius,
        )
        self.solids = NearGeometry(
            ctx, resources, self.surface, solids, meshes, _material, self.origin, self.solid_reach, 0.,
        )
        self.paint = own(ctx.texture(size, 4))
        self.shade = own(ctx.texture(size, 4))
        self.depth = own(ctx.depth_texture(size))
        self.depth.compare_func = ""
        self.surfaces = own(ctx.framebuffer([self.paint, self.shade], self.depth))
        self.backdrop = own(ctx.texture(size, 4, dtype="f2"))
        self.background = own(ctx.framebuffer([self.backdrop]))
        fragment = shader(SHADERS / "near_lighting.frag").replace("PANEL_COUNT", str(len(station.bases)))
        self.program = p = own(ctx.program(vertex_shader=SCREEN, fragment_shader=fragment))
        self.quad = own(ctx.vertex_array(p, []))
        for unit, name in enumerate(("field", "backdrop", "paint", "shade", "surfaceDepth", "shadowDepth", "ground")):
            p[name].value = unit
        p["grid"].value = station.grid
        p["lookup"].write(np.linalg.inv(station.bases).astype("f4"))
        p["reach"].value = reach
        p["solidReach"].value = self.solid_reach
        p["groundSpan"].value = self.span
        p["clipRange"].value = self.near, self.far
        self.distant = StationPanorama(ctx, station.target, resources)
        # Give each near diameter the same sample count as the colour pass.
        side = round(size[0] * self.span / (2 * reach))
        self.ground = own(ctx.texture((side, side), 4, dtype="f2"))
        self.bytes = self.geometry.bytes + self.solids.bytes + self.distant.bytes + size[0] * size[1] * 20
        self.bytes += side**2 * 8 * 4 // 3

    def capture(self, world, draw, resources, program, shadow, batches, materials, sky, veil):
        start = perf_counter()
        self.distant.capture(world, draw)
        self.view = DepthReprojection(self.distant, resources, self.near, backdrop=True)
        self.bytes += self.view.bytes
        p = self.program
        p["skyIrradiance"].write(sky)
        for key in ("sun", "directSunRadiance"):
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
            samples, upload = self.view.project(world.look, world.focal, delta, target=self.background)
        with measure("near_geometry"):
            clip[2] = clip[3] * ((self.far + self.near) / (self.far - self.near))
            clip[2, 3] -= 2 * self.near * self.far / (self.far - self.near)
            self.surfaces.use()
            ctx.enable(gl.DEPTH_TEST)
            self.surfaces.clear(depth=1.)
            self.surface["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
            self.surface["eye"].value = tuple(world.eye)
            calls, triangles = self.geometry.submit(clip, world.eye)
            solid_calls, solid_triangles = self.solids.submit(clip, self.origin)
        with measure("near_lighting"):
            self.station.target.use()
            ctx.disable(gl.DEPTH_TEST)
            for unit, tex in enumerate((
                self.station.atlas, self.backdrop, self.paint, self.shade, self.depth, self.shadow, self.ground,
            )):
                tex.use(unit)
            self.program["eye"].value = tuple(world.eye)
            self.program["travel"].value = tuple(delta)
            self.program["camera"].write(ray_basis(world.look, world.focal).astype("f4"))
            self.quad.render(vertices=3)
        return samples, upload, calls + solid_calls, triangles + solid_triangles
