"""Sample resident levels of lossless Terrarium rasters in the offscreen GL context."""

from contextlib import ExitStack, contextmanager
from itertools import islice

import moderngl
import numpy as np

from outshine.rendering.compute import compute_program, supports_compute
from outshine.sources.elevation import COMPUTE_BLOCK, terrarium_kernel

MAX_TILES = 64
MAX_BYTES = 128 << 20


@contextmanager
def elevation_compute(ctx):
    """Keep one bounded, immutable raster set resident across vegetation probes."""
    if not supports_compute(ctx):
        yield
        return

    with ExitStack() as resources, ExitStack() as level:
        program = atlas = sites = result = zooms = None
        resident = []

        def sample(world, levels, rasters, output, *, width=1, used_zoom=None):
            nonlocal program, atlas, sites, result, zooms
            zoom, finest = levels[0]
            if len(finest) > MAX_TILES or world.dtype != np.float64 or not world.flags.c_contiguous:
                return False
            first = rasters.get((zoom, *finest[0]))
            if first is None or first.dtype != np.float32 or first.flags.writeable:
                return False
            capacity = min(MAX_TILES, MAX_BYTES // first.nbytes)
            if len(finest) > capacity:
                return False
            # A prefix of the finest-first directory never skips a declared
            # higher-resolution tile. Missing slots force the ordinary search.
            keys = ((z, x, y) for z, tiles in levels for x, y in tiles)
            keys = tuple(islice(keys, capacity))
            if program is None:
                program = compute_program(ctx, resources, "terrarium.comp")
                sites = ctx.buffer(reserve=COMPUTE_BLOCK * 16)
                resources.callback(sites.release)
                result = ctx.buffer(reserve=COMPUTE_BLOCK * 8)
                resources.callback(result.release)
                zooms = ctx.buffer(reserve=COMPUTE_BLOCK * 4)
                resources.callback(zooms.release)
            size = len(keys) * first.nbytes
            if atlas is None or atlas.size < size or resident[0].shape != first.shape:
                level.close()
                atlas = ctx.buffer(reserve=size)
                level.callback(atlas.release)
                resident[:] = [None] * len(keys)
            directory = np.zeros((MAX_TILES, 4), dtype="i4")
            for i, key in enumerate(keys):
                z, x, y = key
                raster = rasters.get(key)
                start = -1
                if (
                    raster is not None and not raster.flags.writeable
                    and raster.shape == first.shape and raster.dtype == np.float32
                ):
                    start = i * first.size
                    if resident[i] is not raster:
                        atlas.write(np.ascontiguousarray(raster), offset=i * first.nbytes)
                else:
                    raster = None
                resident[i] = raster
                directory[i] = x, y, 1 << z, start
            program["dims"].value = first.shape[::-1]
            # A single level has a known zoom. Packed probes only need heights.
            report = used_zoom is not None and len(keys) > len(finest)
            program["reportZoom"].value = report
            program["count"].value = len(keys)
            program["width"].value = width
            program["tiles"].write(directory)
            atlas.bind_to_storage_buffer(0)
            sites.write(world)
            sites.bind_to_storage_buffer(1, size=world.nbytes)
            result.bind_to_storage_buffer(2)
            zooms.bind_to_storage_buffer(3)
            program.run((output.size + 127) // 128)
            ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            result.read_into(output, size=output.nbytes)
            if report:
                used_zoom[:] = np.frombuffer(zooms.read(4 * output.size), dtype=np.int32)
            elif used_zoom is not None:
                used_zoom.fill(zoom)
            return True

        token = terrarium_kernel.set(sample)
        resources.callback(terrarium_kernel.reset, token)
        yield
