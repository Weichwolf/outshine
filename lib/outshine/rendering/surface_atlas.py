"""Pack reference textures and their own mip chains into one sampler."""

from contextlib import ExitStack
from dataclasses import dataclass
from enum import IntEnum
from math import ceil, floor, isqrt
from pathlib import Path

import moderngl
import numpy as np

from outshine.rendering.screen import SCREEN


class SurfaceMap(IntEnum):
    HORIZON = 0
    LANDSCAPE = 1
    LANDSCAPE_DETAIL = 2
    GROUND_TRANSITION = 3
    GROUND_TRANSITION_DETAIL = 4
    HABITAT = 5
    HABITAT_DETAIL = 6
    HABITAT_ROUGHNESS = 7
    COASTAL_SURF = 8
    SOLAR_SKY = 9
    LUNAR_SKY = 10
    SHORE_DAMPNESS = 11
    DISTANT_VEGETATION = 12
    DISTANT_VEGETATION_ROUGHNESS = 13
    UNDERSTORY = 14
    UNDERSTORY_ROUGHNESS = 15
    SWARD_DETAIL = 16
    LANDSCAPE_INTERMEDIATE = 17
    SWARD_SHADOW_FIELD = 18
    SWARD_SHADOW_TILE = 19
    SWARD_SHADOW_INTERMEDIATE = 20
    SWARD_SHADOW_DETAIL = 21
    HORIZON_WOODLAND = 22
    CANOPY_LIGHT = 23
    REGIONAL_WOODLAND = 24
    CANOPY_TRANSFER = 25
    ROOTED_CANOPY_LIGHT = 26
    ROOTED_FLOOR_LIGHT = 27


MAX_LEVELS = 15
WIDTH_ALIGNMENT = 64
PACK_SHADER = Path(__file__).with_name("shaders") / "surface_pack.frag"


def atlas_defines():
    yield f"#define SURFACE_ATLAS_LEVEL_COUNT {MAX_LEVELS}"
    yield f"#define SURFACE_ATLAS_MAP_COUNT {len(SurfaceMap)}"
    for role in SurfaceMap:
        yield f"#define SURFACE_MAP_{role.name} {int(role)}"


@dataclass(frozen=True, eq=False)
class ReservedMipChain:
    """Keep later atlas rectangles stable without producing or transferring this texture."""

    size: tuple[int, int]


def mip_sizes(texture):
    width, height = texture.size
    trilinear = isinstance(texture, ReservedMipChain) or texture.filter[0] == moderngl.LINEAR_MIPMAP_LINEAR
    levels = max(width, height).bit_length() if trilinear else 1
    if levels > MAX_LEVELS:
        raise ValueError("Surface atlas input has too many mip levels")
    return [
        (max(1, width >> level), max(1, height >> level)) for level in range(levels)
    ]


def pack_regions(sizes, limit):
    """Pack one-texel borders with first-fit shelves, tallest regions first."""
    ordered = sorted(range(len(sizes)), key=lambda i: sizes[i][::-1], reverse=True)
    padded = [(w + 2, h + 2) for w, h in sizes]
    width = max(max(w for w, _ in padded), isqrt(sum(w * h for w, h in padded)))
    width = min(limit, ceil(width / WIDTH_ALIGNMENT) * WIDTH_ALIGNMENT)
    while True:
        rects = [None] * len(sizes)
        shelves = []
        height = used_width = 0
        for i in ordered:
            w, h = padded[i]
            if w > width:
                break
            shelf = next((row for row in shelves if row[1] + w <= width), None)
            if shelf is None:
                if height + h > limit:
                    break
                shelf = [height, 0]
                shelves.append(shelf)
                height += h
            y, x = shelf
            rects[i] = (x + 1, y + 1, *sizes[i])
            shelf[1] += w
            used_width = max(used_width, shelf[1])
        else:
            return (used_width, height), rects
        if width == limit:
            raise ValueError(
                "Reference surface maps exceed the OpenGL texture atlas dimensions"
            )
        width = min(limit, width * 2)


def ground_windows(maps, transforms, centre, radius):
    """Normalized footprints of the ground chart in each non-repeating world map."""
    m = SurfaceMap
    parent = {
        m.HORIZON_WOODLAND: m.HORIZON,
        m.REGIONAL_WOODLAND: m.DISTANT_VEGETATION,
        m.DISTANT_VEGETATION_ROUGHNESS: m.DISTANT_VEGETATION,
        m.HABITAT_ROUGHNESS: m.HABITAT,
        m.UNDERSTORY_ROUGHNESS: m.UNDERSTORY,
        m.ROOTED_FLOOR_LIGHT: m.ROOTED_CANOPY_LIGHT,
        m.SWARD_SHADOW_FIELD: m.LANDSCAPE,
        m.SWARD_SHADOW_INTERMEDIATE: m.LANDSCAPE_INTERMEDIATE,
        m.SWARD_SHADOW_DETAIL: m.LANDSCAPE_DETAIL,
    }
    bounds = {}
    for role, texture in maps.items():
        transform = transforms.get(parent.get(role, role))
        if transform is None:
            bounds[texture] = ((0., 1.), (0., 1.))
            continue
        axes = []
        for i, x in enumerate(centre):
            scale = transform[i + 2]
            uv = (x - transform[i]) * scale
            half = radius * abs(scale)
            lo, hi = uv - half, uv + half
            if texture in bounds:
                a, b = bounds[texture][i]
                lo, hi = min(a, lo), max(b, hi)
            axes.append((lo, hi))
        bounds[texture] = tuple(axes)
    return bounds


def _segment(size, limits):
    a, b = limits
    start = max(0, min(floor(size * a), size - 1))
    end = min(size, max(ceil(size * b), start + 1))
    return start, end - start


def _pack_levels(ctx, atlas, levels, rects, wrapped, unit):
    """Copy each mip and its one-texel border without a GPU readback."""
    with ExitStack() as resources:
        frame = ctx.framebuffer([atlas])
        resources.callback(frame.release)
        program = ctx.program(vertex_shader=SCREEN, fragment_shader=PACK_SHADER.read_text())
        resources.callback(program.release)
        triangle = ctx.vertex_array(program, [])
        resources.callback(triangle.release)
        scope = ctx.scope(framebuffer=frame, enable_only=0)
        resources.callback(scope.release)
        resources.enter_context(scope)
        # A host write to the fallback texel can stage the entire float atlas.
        # Clear it and its one-texel border on the same target as the mip copies.
        x, y, _, _ = rects[0]
        frame.clear(0, 0, 0, 0, viewport=(x - 1, y - 1, 3, 3))
        program["sourceMap"].value = unit
        program["normalized"].write(np.arange(256, dtype="f4") / 255)
        for i, (texture, level, size, offset, _) in enumerate(levels[1:], 1):
            x, y, w, h = rects[i]
            # Keep source UVs and the full mip size for derivative filtering.
            origin = x - offset[0], y - offset[1]
            rects[i] = (*origin, *size)
            if isinstance(texture, ReservedMipChain):
                continue
            if level == 0:
                texture.use(unit)
                program["wrapped"].value = texture in wrapped
                program["byteInput"].value = texture.dtype == "f1"
            ctx.viewport = (x - 1, y - 1, w + 2, h + 2)
            program["level"].value = level
            program["origin"].value = origin
            triangle.render(vertices=3)


def upload_surface_atlas(ctx, prog, maps, unit, *, repeat=(), windows=None, dtype="f4"):
    """Keep the driver-generated mip texels and filter them within padded regions."""
    wrapped = {maps[role] for role in repeat}
    chains = {}
    levels = [(None, 0, (1, 1), (0, 0), (1, 1))]
    for texture in maps.values():
        if texture not in chains:
            sizes = mip_sizes(texture)
            # An omitted map still samples the common zero texel.
            chains[texture] = (0, 1) if isinstance(texture, ReservedMipChain) else (len(levels), len(sizes))
            bounds = windows.get(texture) if windows and texture not in wrapped else None
            for level, size in enumerate(sizes):
                offset, extent = (0, 0), size
                if bounds is not None:
                    u, v = bounds
                    x, w = _segment(size[0], u)
                    y, h = _segment(size[1], v)
                    offset, extent = (x, y), (w, h)
                levels.append((texture, level, size, offset, extent))
    (width, height), rects = pack_regions(
        [level[-1] for level in levels], ctx.info["GL_MAX_TEXTURE_SIZE"]
    )
    atlas = ctx.texture((width, height), 4, dtype=dtype)
    atlas.repeat_x = atlas.repeat_y = False
    atlas.filter = (moderngl.LINEAR, moderngl.LINEAR)
    _pack_levels(ctx, atlas, levels, rects, wrapped, unit)

    directory = np.zeros((len(SurfaceMap) * (MAX_LEVELS + 1), 4), dtype="i4")
    for role in SurfaceMap:
        start, count = chains.get(maps.get(role), (0, 1))
        directory[role * MAX_LEVELS : role * MAX_LEVELS + count] = rects[
            start : start + count
        ]
        directory[len(SurfaceMap) * MAX_LEVELS + role, 0] = count - 1
    buffer = ctx.buffer(directory.tobytes())
    block = prog["SurfaceAtlasLayout"]
    block.binding = 1
    buffer.bind_to_uniform_block(block.binding)
    atlas.use(unit)
    prog["surfaceAtlas"].value = unit
    return atlas, buffer
