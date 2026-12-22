"""Sample a resident level of lossless Terrarium rasters in the offscreen GL context."""

from contextlib import ExitStack, contextmanager

import moderngl
import numpy as np

from outshine.rendering.compute import compute_program, supports_compute
from outshine.sources.elevation import COMPUTE_BLOCK, terrarium_kernel

MAX_TILES = 16
MAX_BYTES = 128 << 20


@contextmanager
def elevation_compute(ctx):
    """Keep one bounded, immutable raster set resident across vegetation probes."""
    if not supports_compute(ctx):
        yield
        return

    with ExitStack() as resources, ExitStack() as level:
        program = atlas = sites = result = None
        resident = ()

        def sample(world, zoom, tiles, rasters, output, *, width=1):
            nonlocal program, atlas, resident, sites, result
            if len(tiles) > MAX_TILES or world.dtype != np.float64 or not world.flags.c_contiguous:
                return False
            arrays = tuple(rasters.get((zoom, x, y)) for x, y in tiles)
            if len(arrays) != len(resident) or any(a is not b for a, b in zip(arrays, resident, strict=True)):
                # Never fetch tiles speculatively or reuse mutable height fields.
                if any(a is None or a.flags.writeable or a.dtype != np.float64 for a in arrays):
                    return False
                shape = arrays[0].shape
                size = len(arrays) * arrays[0].nbytes
                if size > MAX_BYTES or any(a.shape != shape for a in arrays):
                    return False
                if program is None:
                    program = compute_program(ctx, resources, "terrarium.comp")
                    sites = ctx.buffer(reserve=COMPUTE_BLOCK * 16)
                    resources.callback(sites.release)
                    result = ctx.buffer(reserve=COMPUTE_BLOCK * 8)
                    resources.callback(result.release)
                level.close()
                atlas = ctx.buffer(reserve=size)
                level.callback(atlas.release)
                for i, raster in enumerate(arrays):
                    atlas.write(np.ascontiguousarray(raster), offset=i * raster.nbytes)
                resident = arrays
            program["dims"].value = arrays[0].shape[::-1]
            program["side"].value = 1 << zoom
            program["count"].value = len(tiles)
            program["width"].value = width
            directory = np.zeros((MAX_TILES, 2), dtype="i4")
            directory[:len(tiles)] = tiles
            program["tiles"].write(directory)
            atlas.bind_to_storage_buffer(0)
            sites.write(world)
            sites.bind_to_storage_buffer(1, size=world.nbytes)
            result.bind_to_storage_buffer(2)
            program.run((output.size + 127) // 128)
            ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            result.read_into(output, size=output.nbytes)
            return True

        token = terrarium_kernel.set(sample)
        resources.callback(terrarium_kernel.reset, token)
        yield
