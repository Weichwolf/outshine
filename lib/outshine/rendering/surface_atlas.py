"""Pack reference textures and their own mip chains into one sampler."""

from dataclasses import dataclass
from enum import IntEnum
from math import ceil, isqrt

import moderngl
import numpy as np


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
DTYPES = {"f1": np.uint8, "f2": np.float16, "f4": np.float32}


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


def upload_surface_atlas(ctx, prog, maps, unit, *, repeat=()):
    """Keep the driver-generated mip texels and filter them within padded regions."""
    wrapped = {maps[role] for role in repeat}
    chains = {}
    levels = [(None, 0, (1, 1))]
    for texture in maps.values():
        if texture not in chains:
            sizes = mip_sizes(texture)
            # An omitted map still samples the common zero texel.
            chains[texture] = (0, 1) if isinstance(texture, ReservedMipChain) else (len(levels), len(sizes))
            levels.extend((texture, level, size) for level, size in enumerate(sizes))
    (width, height), rects = pack_regions(
        [size for _, _, size in levels], ctx.info["GL_MAX_TEXTURE_SIZE"]
    )
    atlas = ctx.texture((width, height), 4, dtype="f4")
    atlas.repeat_x = atlas.repeat_y = False
    atlas.filter = (moderngl.LINEAR, moderngl.LINEAR)
    x, y, _, _ = rects[0]
    atlas.write(np.zeros((3, 3, 4), dtype="f4"), viewport=(x - 1, y - 1, 3, 3))
    for (texture, level, (w, h)), (x, y, _, _) in zip(
        levels[1:], rects[1:], strict=True
    ):
        if isinstance(texture, ReservedMipChain):
            continue
        image = np.frombuffer(
            texture.read(level=level, alignment=1), DTYPES[texture.dtype]
        )
        region = np.zeros((h + 2, w + 2, 4), dtype="f4")
        data = image.reshape(h, w, texture.components)
        destination = region[1:-1, 1:-1]
        destination[..., : texture.components] = data
        if texture.dtype == "f1":
            destination[..., : texture.components] /= 255.0
        if texture.components < 4:
            destination[..., 3] = 1.0
        first, last = (-2, 1) if texture in wrapped else (1, -2)
        region[1:-1, 0] = region[1:-1, first]
        region[1:-1, -1] = region[1:-1, last]
        region[0] = region[first]
        region[-1] = region[last]
        atlas.write(region, viewport=(x - 1, y - 1, w + 2, h + 2))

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
