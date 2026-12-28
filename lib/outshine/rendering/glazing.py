"""Depth-tested thin glass for direct views and travel through the same rooms."""

import moderngl as gl
import numpy as np

from outshine.materials.glazing import (
    GLASS_IOR,
    PANE_ROUGHNESS,
    PANE_SPREAD,
    PANE_TRANSMISSION,
)

from .near_geometry import NearGeometry
from .panorama import SHADERS


def composite_glazing(ctx, target, prog, draw, *, material_block=False):
    """Shade only the nearest pane, keeping the room and opaque foreground intact."""
    colour_mask = target.color_mask
    depth_mask = target.depth_mask
    target.color_mask = (False, False, False, False)
    target.depth_mask = True
    target.use()
    prog["glazingPass"].value = 1
    try:
        draw()
        target.color_mask = colour_mask
        target.depth_mask = False
        target.use()
        ctx.depth_func = "=="
        ctx.enable(gl.BLEND)
        # Tint only the transmitted image before adding the pane reflection.
        ctx.blend_func = (
            gl.ZERO,
            gl.SRC_COLOR,
            gl.ZERO,
            gl.ONE,
        )
        if not material_block:
            prog["surface"].value = (*PANE_TRANSMISSION, PANE_ROUGHNESS)
        prog["glazingPass"].value = 3
        draw()
        ctx.blend_func = (gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
        if not material_block:
            prog["glassIor"].value = GLASS_IOR
        prog["glazingPass"].value = 2
        draw()
    finally:
        prog["glazingPass"].value = 0
        ctx.disable(gl.BLEND)
        ctx.depth_func = "<"
        target.depth_mask = depth_mask
        target.color_mask = colour_mask
        target.use()


def bind_reflections(program, travel):
    station = travel.station
    program["lookup"].write(np.linalg.inv(station.bases).astype("f4"))
    program["grid"].value = station.grid
    program["reach"].value = travel.reach
    program["shellReach"].value = travel.shell_reach
    program["waterReach"].value = travel.water_reach
    program["groundSpan"].value = travel.span
    program["glassIor"].value = GLASS_IOR
    program["paneSpread"].value = PANE_SPREAD
    program["backdrop"].value = 1
    program["ground"].value = 6
    program["surroundings"].value = 8


class TravelPanes:
    """Composite over the lit room using the existing opaque depth and colour attachments."""

    def __init__(self, travel, resources, batches, meshes):
        ctx, shader, station = travel.ctx, travel.shader, travel.station
        self.ctx = ctx
        self.origin = travel.origin
        fragment = shader(SHADERS / "near_pane.frag").replace("PANEL_COUNT", str(len(station.bases)))
        self.program = ctx.program(vertex_shader=shader(SHADERS / "near_surface.vert"), fragment_shader=fragment)
        resources.callback(self.program.release)
        bind_reflections(self.program, travel)
        self.program["inverseSize"].value = tuple(1. / n for n in station.target.size)
        self.geometry = NearGeometry(
            ctx, resources, self.program, batches, meshes, None, self.origin, travel.shell_reach, 0.,
        )
        self.target = ctx.framebuffer([station.target.color_attachments[0]], travel.depth)
        resources.callback(self.target.release)

    def project(self, eye, clip, delta):
        visible = self.geometry.visible(clip, self.origin)
        if not len(visible):
            return 0, 0
        self.program["viewProjection"].write(np.ascontiguousarray(clip.T, dtype="f4"))
        self.program["eye"].value = tuple(eye)
        self.program["travel"].value = tuple(delta)
        calls = triangles = 0

        def draw():
            nonlocal calls, triangles
            count, faces = self.geometry.submit(clip, self.origin, selected=visible)
            calls += count
            triangles += faces

        self.ctx.enable(gl.DEPTH_TEST)
        try:
            composite_glazing(self.ctx, self.target, self.program, draw)
        finally:
            self.ctx.disable(gl.DEPTH_TEST)
        return calls, triangles
