"""Evaluate growing-season light in the current offscreen GL context."""

from contextlib import ExitStack, contextmanager
from pathlib import Path

import moderngl
import numpy as np

from outshine.vegetation.canopy_light import CROWN_LIGHT_RADIUS, canopy_depth_kernel

# OpenGL 4.3 guarantees 128 MiB per storage block. One dvec4 per position.
MAX_POINTS = (128 << 20) // 32
COMPUTE_EXTENSIONS = ("GL_ARB_compute_shader", "GL_ARB_shader_storage_buffer_object", "GL_ARB_shading_language_420pack")


def supports_compute(ctx):
    # A 4.1 reference context may expose compute and SSBOs via extensions.
    version = getattr(ctx, "version_code", 0)
    return version >= 430 or (version >= 410 and set(COMPUTE_EXTENSIONS).issubset(getattr(ctx, "extensions", ())))


def _positions(xyz):
    points = np.zeros((len(xyz), 4), dtype=np.float64)
    points[:, :xyz.shape[1]] = xyz
    return points


def _grid(stand):
    # Bin along the two widest axes. The shader still measures all three,
    # so oblique ECEF frames and stands spanning the dateline need no seam.
    xyz = stand.positions
    axes = np.argsort(np.ptp(xyz, axis=0))[-2:]
    origin = xyz.min(axis=0)[axes]
    reach = float(CROWN_LIGHT_RADIUS * stand.height.max())
    pitch = reach / 3
    cells = np.floor((xyz[:, axes] - origin) / pitch)
    width, height = (int(last) + 1 for last in cells.max(axis=0))
    if width * height > MAX_POINTS:
        return None
    x, y = cells.astype(np.int32).T
    indices = y * width + x
    order = np.argsort(indices, kind="stable")
    offsets = np.empty(width * height + 1, dtype=np.int32)
    offsets[0] = 0
    np.cumsum(np.bincount(indices, minlength=width * height), out=offsets[1:])
    crowns = _positions(xyz[order])
    crowns[:, 3] = stand.height[order]
    uniforms = {
        "axes": tuple(axes), "origin": tuple(origin), "dims": (width, height), "reach": reach, "pitch": pitch,
    }
    return uniforms, (offsets, crowns, np.asarray(stand.overhead[order], dtype=np.float64))


class CanopyDepth:
    revision = "canopy-grid-v1"

    def __init__(self, ctx, resources):
        self.ctx = ctx
        self.resources = resources
        self.grids = {}
        self.program = None

    def _buffer(self, resources, **kwargs):
        buffer = self.ctx.buffer(**kwargs)
        resources.callback(buffer.release)
        return buffer

    def _upload(self, stand):
        grid = _grid(stand)
        if grid is None:
            return None
        uniforms, arrays = grid
        return uniforms, [self._buffer(self.resources, data=a) for a in arrays]

    def __call__(self, stand, xy):
        if not len(xy) or len(xy) > MAX_POINTS or len(stand.positions) > MAX_POINTS:
            return None
        if stand not in self.grids:
            self.grids[stand] = self._upload(stand)
        grid = self.grids[stand]
        if grid is None:
            return None
        if self.program is None:
            shader = Path(__file__).with_name("shaders") / "canopy_light.comp"
            source = shader.read_text()
            if self.ctx.version_code < 430:
                extensions = "\n".join(f"#extension {name} : require" for name in COMPUTE_EXTENSIONS)
                source = source.replace("#version 430", f"#version 410\n{extensions}")
            self.program = self.ctx.compute_shader(source)
            self.resources.callback(self.program.release)
            self.program["radius"].value = CROWN_LIGHT_RADIUS
        uniforms, buffers = grid
        for name, value in uniforms.items():
            self.program[name].value = value
        for binding, buffer in enumerate(buffers):
            buffer.bind_to_storage_buffer(binding)
        with ExitStack() as batch:
            points = self._buffer(batch, data=_positions(xy))
            result = self._buffer(batch, reserve=8 * len(xy))
            points.bind_to_storage_buffer(3)
            result.bind_to_storage_buffer(4)
            self.program.run((len(xy) + 127) // 128)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            return np.frombuffer(result.read(), dtype=np.float64)


@contextmanager
def canopy_compute(ctx):
    """Keep stand buffers resident across all receiver batches in this view."""
    if not supports_compute(ctx):
        yield
        return
    with ExitStack() as resources:
        token = canopy_depth_kernel.set(CanopyDepth(ctx, resources))
        resources.callback(canopy_depth_kernel.reset, token)
        yield
