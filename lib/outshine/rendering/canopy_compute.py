"""Evaluate plant water, woodland density and growing-season light in the current offscreen GL context."""

from contextlib import ExitStack, contextmanager

import moderngl
import numpy as np
from scipy.sparse import csc_array

from outshine.colour import V_LUMA
from outshine.geometry.geodesy import ECCENTRICITY_SQUARED, axes, ecef
from outshine.materials.canopy_material import (
    CANOPY_LIGHT_HEIGHT_M,
    CANOPY_RAY_STEPS,
    CANOPY_TRANSMISSION,
    ROOTED_SHADOW_SUBDIVISIONS,
    WOODLAND_LUMA_SCALE,
    crown_sky_kernel,
)
from outshine.materials.far_vegetation import FAR_LAYER_COVER
from outshine.materials.meadow_material import sward_mask_kernel
from outshine.materials.palette import SURFACES
from outshine.rendering.compute import compute_program, supports_compute
from outshine.terrain.horizon_cover import (
    horizon_kernel,
    projection_kernel,
    woodland_pixels_kernel,
)
from outshine.vegetation._cell_streams import (
    cell_digest,
    cell_seed_kernel,
    site_draw_kernel,
)
from outshine.vegetation.bryophytes import MOSS_MAT
from outshine.vegetation.canopy_footprint import _resolved_height, crown_grid_kernel
from outshine.vegetation.canopy_light import CROWN_LIGHT_RADIUS, canopy_depth_kernel
from outshine.vegetation.plant_sites import pattern_kernel
from outshine.vegetation.woodland_habitat import (
    WOODLAND_CLOSED_SCORE,
    WOODLAND_THRESHOLD,
)
from outshine.vegetation.woodland_sites import stem_spacing_kernel
from outshine.weather.climate_normals import (
    MONTH_DAYS,
    TEMPERATURE_LAPSE_C_M,
    climate_normals,
    root_zone_kernel,
    weather_coordinates,
)

# OpenGL 4.3 guarantees 128 MiB per storage block. One dvec4 per position.
MAX_POINTS = (128 << 20) // 32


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


def _sky_rays(directions):
    # std430 RaySample. Round each interpolation weight separately, as in
    # the two float32 passes of rooted_crown_horizon.
    rays = np.empty((len(directions), len(CANOPY_RAY_STEPS)), dtype=[
        ("weights", "f4", 4), ("offset", "i4", 2), ("inverse_step", "f8"),
    ])
    for i, direction in enumerate(directions):
        direction = np.asarray(direction) * ROOTED_SHADOW_SUBDIVISIONS
        for j, step in enumerate(CANOPY_RAY_STEPS):
            position = step * direction
            offset = np.floor(position).astype(int)
            x, y = position - offset
            rays[i, j] = (1 - x, x, 1 - y, y), offset, 1.0 / step
    return rays


class CanopyCompute:
    revision = "canopy-grid-v1"

    def __init__(self, ctx, resources):
        self.ctx = ctx
        self.resources = resources
        self.grids = {}
        self.program = None
        self.woodland = None
        self.projection = None
        self.horizon = None
        self.weather = None
        self.sky = None
        self.grid_program = None
        self.spacing = None
        self.seeds = None
        self.draws = None
        self.draw_fallback = False
        self.seed_fallback = False
        self.pattern = None
        self.sward = None

    def _program(self, name):
        return compute_program(self.ctx, self.resources, name)

    def plant_pattern(self, points, seed, spacing, *, source=None, extra=()):
        """Evaluate large Earth-centred and geographic fields in double precision."""
        count = len(points)
        fields = ((seed, spacing), *extra)
        if (
            not 0 < count <= MAX_POINTS or not isinstance(points, np.ndarray)
            or points.dtype != np.float64
            or points.shape[1:] != (3 if source is None else 2,)
            or len(fields) > 5 or 8 * count * len(fields) > 128 << 20
            or (extra and source is not None)
            or any(not np.isscalar(step) or not 0.01 <= step <= 1e6 for _, step in fields)
            or not (-1e7 <= points.min() and points.max() <= 1e7)
        ):
            return None
        if source is not None:
            origin = np.array([source.lon, source.lat])
            metres = np.asarray(source.metres)
            frequency = np.array([11600., 20000.]) / spacing
            # Keep floor(uv) representable as signed shader integers near the poles.
            if metres.shape != (2,) or not np.all(np.isfinite(metres) & (metres > 0)):
                return None
            if not np.all((np.abs(origin) + 1e7 / metres) * frequency < 2**31):
                return None
        if self.pattern is None:
            self.pattern = self._program("plant_pattern.comp")
        program = self.pattern
        padded = fields + (fields[0],) * (5 - len(fields))
        program["keys"].value = tuple(int(key) & 0xffffffff for key, _ in padded)
        program["spacings"].value = tuple(step for _, step in padded)
        program["geographic"].value = source is not None
        if source is not None:
            program["origin"].value = tuple(origin)
            program["metres"].value = tuple(metres)
            program["frequency"].value = tuple(frequency)
        with ExitStack() as batch:
            self._buffer(batch, data=np.ascontiguousarray(points)).bind_to_storage_buffer(0)
            result = self._buffer(batch, reserve=8 * count * len(fields))
            result.bind_to_storage_buffer(1)
            program.run((count + 127) // 128, len(fields))
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            values = np.empty((len(fields), count) if extra else count)
            result.read_into(values)
            return values

    def cell_seeds(self, prefix, cells, purpose):
        """Pack the existing cell streams without changing NumPy sampling or draw order."""
        count = len(cells)
        if self.seed_fallback or not 1024 <= count <= 65536:
            return None
        if len(prefix) != 25 or len(purpose) != 5:
            return None
        if self.seeds is None:
            try:
                self.seeds = self._program("plant_cells.comp")
            except moderngl.Error:
                self.seed_fallback = True
                return None
        records = np.empty((count, 48), dtype=np.uint8)
        records[:, :25] = np.frombuffer(prefix, dtype=np.uint8)
        records[:, 25:41] = cells.view(np.uint8)
        records[:, 41:] = np.frombuffer(purpose + bytes(2), dtype=np.uint8)
        with ExitStack() as batch:
            self._buffer(batch, data=records).bind_to_storage_buffer(0)
            result = self._buffer(batch, reserve=16 * count)
            result.bind_to_storage_buffer(1)
            self.seeds.run((count + 127) // 128)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            data = result.read()
        # Check both ends against the scalar oracle before using a driver result.
        if (data[:16] != cell_digest(prefix, cells[0], purpose)
                or data[-16:] != cell_digest(prefix, cells[-1], purpose)):
            self.seed_fallback = True
            return None
        return data

    def site_draws(self, state, *, counts=None, threshold=0.):
        """Count sites or fill each cell's final attribute slice in stream order."""
        count = len(state[0])
        if self.seed_fallback or self.draw_fallback or not 1024 <= count <= 65536:
            return None
        if counts is None:
            if not 0 < threshold <= 1:
                return None
        elif threshold or not 0 < counts.sum() <= 1_000_000 or counts.max() > 128:
            return None
        if self.draws is None:
            try:
                self.draws = self._program("plant_draws.comp")
            except moderngl.Error:
                self.draw_fallback = True
                return None
        self.draws["threshold"].value = threshold
        with ExitStack() as batch:
            self._buffer(batch, data=np.column_stack(state)).bind_to_storage_buffer(0)
            if counts is None:
                values = np.empty(count, dtype=np.uint32)
                result = self._buffer(batch, reserve=values.nbytes)
                result.bind_to_storage_buffer(1)
                self._buffer(batch, reserve=8).bind_to_storage_buffer(2)
            else:
                ends = counts.cumsum(dtype=np.uint32)
                self._buffer(batch, data=ends).bind_to_storage_buffer(1)
                values = np.empty((ends[-1], 5))
                result = self._buffer(batch, reserve=values.nbytes)
                result.bind_to_storage_buffer(2)
            self.draws.run((count + 127) // 128)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            result.read_into(values)
            if counts is None:
                return None if values.max() >= 128 else values.astype(np.int64)
            return values

    def stem_spacing(self, earth, lon, lat, rank, spacing):
        """Find better-ranked competitors without materializing pairs of roots."""
        count = len(earth)
        if not 32768 <= count <= MAX_POINTS or not 0.1 <= spacing <= 1024 or not np.isfinite(rank).all():
            return None
        if self.spacing is None:
            self.spacing = self._program("stem_spacing.comp")
        program = self.spacing
        # Drop the most radial axis from the index only. A power-of-two
        # pitch larger than the clearance keeps adjacent cells sufficient.
        program["axes"].value = tuple(np.argsort(abs(earth[0]))[:2])
        program["pitch"].value = 2.0 ** int(np.frexp(spacing)[1])
        program["limitSquared"].value = float(spacing) * float(spacing)
        groups = (count + 127) // 128
        with ExitStack() as batch:
            roots = np.column_stack((earth, rank)).astype(np.float64, copy=False)
            self._buffer(batch, data=roots).bind_to_storage_buffer(0)
            geographic = np.column_stack((lon, lat)).astype(np.float64, copy=False)
            self._buffer(batch, data=geographic).bind_to_storage_buffer(1)
            heads = self._buffer(batch, reserve=4 * (1 << count.bit_length()))
            heads.clear()
            heads.bind_to_storage_buffer(2)
            self._buffer(batch, reserve=4 * count).bind_to_storage_buffer(3)
            result = self._buffer(batch, reserve=4 * count)
            result.bind_to_storage_buffer(4)
            program["insertRoots"].value = True
            program.run(groups)
            self.ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
            program["insertRoots"].value = False
            program.run(groups)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            keep = np.frombuffer(result.read(), dtype=np.int32)
            return None if keep.min() < 0 else keep.astype(bool)

    def crown_grid(
        self, roots, area, origin, first, size, pitch, radius, lower, height, extent, metric, *, resolve=False,
    ):
        """Gather fixed rectangular stencils in root order without a floating-point atomic sum."""
        width = np.ceil(2 * extent / pitch).astype(int)
        span = max(width)
        channels = 1 if height is None else 2
        count = int(size.prod())
        if (
            span > 16 or span < 4 or len(roots) > MAX_POINTS or count <= 0
            or count * channels * 8 > 128 << 20 or max(size) > 8 * 65535
            or max(abs(first)) > 1 << 30 or area.dtype != np.float64
        ):
            return None

        # Each support rectangle touches at most two blocks along either axis.
        # A one-block border absorbs references outside the receiver grid.
        block = 8 if span <= 8 else 16
        cols, rows = (size + block - 1) // block
        stride = int(cols + 2)
        start = np.ceil((roots - lower - extent) / pitch).astype(np.int32)
        if start.min() < -block or (start >= size).any():
            return None
        x, y = (start // block).T
        keys = (y + 1) * stride + x + 1
        bins = (keys[:, None] + np.array([0, 1, stride, stride + 1], dtype=np.int32)).ravel()
        # Each column lists a root's four blocks. Transpose the adjacency
        # into ordered root lists by counting entries, without sorting keys.
        columns = np.arange(0, bins.size + 1, 4, dtype=np.int32)
        blocks = csc_array(
            (np.ones(bins.size, dtype=bool), bins, columns),
            shape=((rows + 2) * stride, len(roots)),
        ).tocsr()
        offsets, indices = blocks.indptr, blocks.indices
        crowns = _positions(roots)
        crowns[:, 2] = area * (3 / (np.pi * radius**2))
        if height is not None:
            crowns[:, 3] = height

        if self.grid_program is None:
            self.grid_program = self._program("crown_grid.comp")
        program = self.grid_program
        program["dims"].value = tuple(size)
        program["first"].value = tuple(first)
        program["origin"].value = tuple(origin)
        program["pitch"].value = pitch
        program["radiusSquared"].value = radius**2
        program["stride"].value = stride
        program["blockSize"].value = block
        program["width"].value = tuple(width)
        program["metric"].value = (1., 0., 0., 1.) if metric is None else tuple(metric.ravel())
        program["withHeight"].value = height is not None
        program["resolveHeight"].value = resolve
        result = np.empty(count + 1, np.float32) if resolve else np.empty((channels, count))
        with ExitStack() as batch:
            for slot, data in enumerate((crowns, offsets[stride + 1:], indices, start)):
                self._buffer(batch, data=data).bind_to_storage_buffer(slot)
            output = self._buffer(batch, reserve=result.nbytes)
            output.bind_to_storage_buffer(5 if resolve else 4)
            if resolve:
                output.write(bytes(4))  # Atomic retry count before the heights.
                retries = np.empty((64, 3))
                sums = self._buffer(batch, reserve=retries.nbytes)
                sums.bind_to_storage_buffer(4)
            program.run(*((size + 7) // 8))
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            output.read_into(result)
            if resolve:
                count = result.view(np.int32)[0]
                if count > len(retries):
                    return None  # Recompute full moments for a pathological tile.
                heights = result[1:]
                if count:
                    sums.read_into(retries, size=int(count) * retries.strides[0])
                    indices, depth, moment = retries[:count].T
                    heights[indices.astype(int)] = _resolved_height(depth, moment)
                return heights if np.isfinite(heights).all() else None
        return result[0], result[1] if height is not None else None

    def crown_sky(self, height, pad, pitch, direction=None, *, receivers=None):
        """Compute sky or direct light. With missing receiver sky, return both fields."""
        rows, cols = np.subtract(height.shape, 2 * pad)
        if (
            min(rows, cols) <= 0 or rows * cols < 4096 or height.dtype != np.float32
            or height.nbytes > 128 << 20 or rows > 8 * 65535 or cols > 16 * 65535
            or pad <= CANOPY_RAY_STEPS[-1] * ROOTED_SHADOW_SUBDIVISIONS
        ):
            return None
        if direction is not None and not np.all(np.abs(direction) <= 1):
            return None
        combined = False
        if receivers is not None:
            sky, weight, slope = receivers
            combined = sky is None
            if (
                direction is None or ROOTED_SHADOW_SUBDIVISIONS != 2 or not np.isfinite(slope)
                or rows % 2 or cols % 2 or cols <= 2
                or weight.shape != (rows, cols) or weight.dtype != np.float32
                or (sky is not None and (sky.shape != (rows, cols) or sky.dtype != np.float32))
            ):
                return None
            if combined and 8 * rows * cols > 128 << 20:
                return None
        if self.sky is None:
            program = self._program("crown_sky.comp")
            program["steps"].value = len(CANOPY_RAY_STEPS)
            angles = np.arange(8) * (np.pi / 4)
            rays = _sky_rays(np.stack((np.cos(angles), np.sin(angles)), axis=1))
            self.sky = program, self._buffer(self.resources, data=rays)
        program, rays = self.sky
        program["dims"].value = cols, rows
        program["pad"].value = pad
        program["inversePitch"].value = 1.0 / pitch
        with ExitStack() as batch:
            self._buffer(batch, data=np.ascontiguousarray(height)).bind_to_storage_buffer(0)
            # The 2×2 reduction emits four floats per pixel, exactly one
            # scalar grid. On a cache miss append it after the diffuse grid.
            result = self._buffer(batch, reserve=(8 if combined else 4) * rows * cols)
            result.bind_to_storage_buffer(1)
            if combined:
                rays.bind_to_storage_buffer(2)
                program["direct"].value = False
                program["resolveLight"].value = False
                program.run((cols + 15) // 16, (rows + 7) // 8)
                self.ctx.memory_barrier(moderngl.SHADER_STORAGE_BARRIER_BIT)
            program["direct"].value = direction is not None
            program["resolveLight"].value = receivers is not None
            if direction is not None:
                rays = self._buffer(batch, data=_sky_rays([direction]))
            if receivers is not None:
                program["solarSlope"].value = slope
                program["transmission"].value = (CANOPY_TRANSMISSION, 1 - CANOPY_TRANSMISSION)
                program["heightScale"].value = CANOPY_LIGHT_HEIGHT_M
                program["lightOffset"].value = rows * cols if combined else 0
                visibility = result if combined else self._buffer(batch, data=np.ascontiguousarray(sky))
                visibility.bind_to_storage_buffer(3)
                self._buffer(batch, data=np.ascontiguousarray(weight)).bind_to_storage_buffer(4)
            rays.bind_to_storage_buffer(2)
            shape = (rows, cols) if receivers is None else (rows // 2, cols // 2, 4)
            program.run((shape[1] + 15) // 16, (shape[0] + 7) // 8)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            field = np.frombuffer(result.read(), dtype=np.float32)
            if combined:
                split = rows * cols
                return field[:split].reshape(rows, cols), field[split:].reshape(shape)
            return field.reshape(shape)

    def root_zone(self, climate, phase, fields):
        """Keep monthly weather resident across terrain and vegetation batches."""
        count = len(fields[0])
        # Annual growth needs no seasonal supply or temperature channels.
        channels = 7 if phase is None else 9
        if count > (128 << 20) // (channels * 8) or climate is not climate_normals():
            return None
        if any(not np.isfinite(a).all() for i, a in enumerate(fields) if i != 3) or np.any(fields[2] < 0):
            return None
        if self.weather is None:
            program = self._program("root_zone.comp")
            program["days"].value = tuple(MONTH_DAYS)
            program["dims"].value = climate.surface_height.shape[::-1]
            program["lapse"].value = TEMPERATURE_LAPSE_C_M
            self.weather = (
                program, self._buffer(self.resources, data=climate.rates),
                self._buffer(self.resources, data=climate.surface_height.astype(np.float32)),
                self._buffer(self.resources, data=climate.annual),
            )
        program, rates, surface, annual = self.weather
        program["growingOnly"].value = phase is None
        if phase is not None:
            program["months"].value = phase[:2]
            program["fraction"].value = phase[2]
        program["count"].value = count
        inputs = np.empty((6 if phase is None else 7, count))
        inputs[:2] = weather_coordinates(*fields[:2])
        inputs[2:] = fields[2:len(inputs)]
        rates.bind_to_storage_buffer(0)
        surface.bind_to_storage_buffer(1)
        annual.bind_to_storage_buffer(4)
        with ExitStack() as batch:
            self._buffer(batch, data=inputs).bind_to_storage_buffer(2)
            result = self._buffer(batch, reserve=channels * 8 * count)
            result.bind_to_storage_buffer(3)
            program.run((count + 127) // 128)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            output = np.empty((channels, count))
            result.read_into(output)
            return output

    def woodland_pixels(self, source, habitat, horizontal, vertical, x, y, seed):
        """Upload the small habitat grid and two axes instead of one ECEF vector per pixel."""
        width, height = len(x), len(y)
        size = width * height
        words = (width + 1) // 2
        if (
            size < 65_536 or words * height > 8 * MAX_POINTS or habitat.score.size > 2 * MAX_POINTS
            or max(width, height) > 8 * 65_535 or not np.little_endian
            or habitat.score.dtype != np.float64 or habitat.conifer_share.dtype != np.float64
        ):
            return None
        if self.woodland is None:
            self.woodland = self._program("woodland.comp")
        program = self.woodland
        east, north, up = axes(source.lat, source.lon)
        origin = ecef(source.lat, source.lon, 0)
        stretch = ECCENTRICITY_SQUARED / (1 - ECCENTRICITY_SQUARED)
        program["metric"].value = (
            1 + stretch * up[2]**2, origin @ up, stretch * up[2], 1 + stretch * north[2]**2,
        )
        for name, vector in (("east", east), ("north", north), ("up", up), ("origin", origin)):
            program[name].value = tuple(vector)
        program["dims"].value = width, height
        program["stride"].value = habitat.score.shape[1]
        program["thresholds"].value = WOODLAND_THRESHOLD, WOODLAND_CLOSED_SCORE
        program["seed"].value = int(seed) & 0xffffffff
        grid = np.stack((habitat.score, habitat.conifer_share), axis=-1)
        samples = np.vstack((np.column_stack((*horizontal[:3], x)), np.column_stack((*vertical[:3], y))))
        with ExitStack() as batch:
            self._buffer(batch, data=np.ascontiguousarray(grid)).bind_to_storage_buffer(0)
            self._buffer(batch, data=samples).bind_to_storage_buffer(1)
            result = self._buffer(batch, reserve=4 * words * height)
            result.bind_to_storage_buffer(2)
            program.run((words + 15) // 16, (height + 7) // 8)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            return np.frombuffer(result.read(), dtype=np.uint8).reshape(height, 2 * words, 2)[:, :width]

    def project_woodland(
        self, labels, density, ground, paths, grid, transfer, codes, optics, soil, moss_suitability, stocked_depth,
    ):
        """Interpolate, shade and reduce four quarters per texel in one dispatch."""
        height, width = transfer.shape
        depth, support = grid
        if (
            not np.little_endian or not 65536 <= transfer.size <= (128 << 20) // 36
            or max(height, width) > 8 * 65535 or ground.shape[2] != 8
            or ground.dtype != np.float32 or paths.dtype != np.float32
            or depth.dtype != np.float64 or support.dtype != np.float32
            or labels.dtype != np.uint8 or density.dtype != np.uint8
            or max(ground.nbytes, paths.nbytes) > 128 << 20
            or not isinstance(moss_suitability, np.float64)
        ):
            return None
        if self.projection is None:
            self.projection = self._program("woodland_projection.comp")
        program = self.projection
        self._projection_inputs(
            program, width, height, ground, paths, codes, optics, soil, moss_suitability, stocked_depth,
        )
        pairs = np.stack((labels, density), axis=-1)
        output = np.empty((height, width, 9), dtype=np.float32)
        with ExitStack() as batch:
            for slot, data in enumerate((pairs, depth, support, ground, paths, transfer)):
                self._buffer(batch, data=np.ascontiguousarray(data)).bind_to_storage_buffer(slot)
            result = self._buffer(batch, reserve=output.nbytes)
            result.bind_to_storage_buffer(6)
            program.run((width + 15) // 16, (height + 7) // 8)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            result.read_into(output)
        return output[..., 0], output[..., 1:5], output[..., 5:]

    def project_horizon(
        self, labels, density, ground, paths, pixels, profile, codes, optics, soil, moss_suitability, stocked_depth,
    ):
        """Update packed RGBA and canopy light directly, without regional float accumulators."""
        height, width = pixels.shape[:2]
        if (
            not np.little_endian or max(height, width) > 8 * 65535
            or ground.shape[2] != 8 or ground.dtype != np.float32 or paths.dtype != np.float32
            or any(a.dtype != np.uint8 for a in (labels, density, pixels, profile))
            or max(ground.nbytes, paths.nbytes, labels.nbytes * 2) > 128 << 20
            or not isinstance(moss_suitability, np.float64)
        ):
            return False
        if self.horizon is None:
            self.horizon = self._program("horizon_projection.comp")
        program = self.horizon
        self._projection_inputs(
            program, width, height, ground, paths, codes, optics, soil, moss_suitability, stocked_depth,
        )
        program["lumaScale"].value = WOODLAND_LUMA_SCALE
        for name, species in zip(("oldConifer", "oldBroadleaf"), optics, strict=True):
            old = species.ground + species.effective_closure(species.closure) * (species.crown - species.ground)
            old[3] **= 0.25
            program[name].value = tuple(old)
        with ExitStack() as batch:
            colour = self._buffer(batch, data=np.ascontiguousarray(pixels))
            crowns = self._buffer(batch, reserve=profile.nbytes)
            colour.bind_to_storage_buffer(1)
            crowns.bind_to_storage_buffer(2)
            pairs = np.stack((labels, density), axis=-1)
            for slot, data in ((0, pairs), (3, ground), (4, paths)):
                self._buffer(batch, data=np.ascontiguousarray(data)).bind_to_storage_buffer(slot)
            program.run((width + 15) // 16, (height + 7) // 8)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            colour.read_into(pixels)
            crowns.read_into(profile)
        return True

    @staticmethod
    def _projection_inputs(
        program, width, height, ground, paths, codes, optics, soil, moss_suitability, stocked_depth,
    ):
        program["dims"].value = width, height
        program["terrainSize"].value = ground.shape[1::-1]
        program["pathSize"].value = paths.shape[1::-1]
        program["codes"].value = tuple(codes)
        program["ratios"].value = tuple(o.area_ratio for o in optics)
        program["crownLight"].value = tuple(o.crown[:3] @ V_LUMA for o in optics)
        program["luma"].value = tuple(V_LUMA)
        program["conifer"].value = tuple(optics[0].crown)
        program["broadleaf"].value = tuple(optics[1].crown)
        program["soil"].value = tuple(soil)
        program["stockedDepth"].value = stocked_depth
        program["mossScale"].value = 0.5 + moss_suitability
        _, shrub_prior, _, moss_prior = FAR_LAYER_COVER["wood"]
        program["shrubPrior"].value = shrub_prior
        program["mossPrior"].value = moss_prior
        program["grassRoughness"].value = SURFACES["grass blades"][1]**4
        moss, roughness = SURFACES[MOSS_MAT]
        program["moss"].value = (*moss, roughness**4)
        leaves, roughness = SURFACES["shrub leaves"]
        program["shrub"].value = (*np.multiply(leaves, 0.70), roughness**4)

    def sward_mask(self, triangles, side, shade=None):
        if (
            not np.little_endian or side % 4 or not 4 <= side <= 4096
            or not 0 < len(triangles) <= 1 << 20 or not np.isfinite(triangles).all()
        ):
            return None
        if self.sward is None:
            self.sward = self._program("sward_mask.comp")
        with ExitStack() as batch:
            vertices = self._buffer(batch, data=np.ascontiguousarray(triangles, dtype="f8"))
            dtype = np.uint8 if shade is None else np.uint32
            pixels = np.empty((side, side), dtype=dtype)
            result = self._buffer(batch, reserve=pixels.nbytes)
            result.clear()
            heights = vertices if shade is None else self._buffer(batch, data=shade.astype("u4"))
            heights.bind_to_storage_buffer(2)
            self.sward["heightMap"].value = shade is not None
            vertices.bind_to_storage_buffer(0)
            result.bind_to_storage_buffer(1)
            self.sward["side"].value = side
            self.sward.run((len(triangles) + 127) // 128)
            self.ctx.memory_barrier(moderngl.BUFFER_UPDATE_BARRIER_BIT)
            result.read_into(pixels)
            return pixels.astype("u1", copy=False)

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
            self.program = self._program("canopy_light.comp")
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
        compute = CanopyCompute(ctx, resources)
        if "GL_ARB_gpu_shader_int64" in getattr(ctx, "extensions", ()):
            draws = site_draw_kernel.set(compute.site_draws)
            resources.callback(site_draw_kernel.reset, draws)
            seeds = cell_seed_kernel.set(compute.cell_seeds)
            resources.callback(cell_seed_kernel.reset, seeds)
        sward = sward_mask_kernel.set(compute.sward_mask)
        resources.callback(sward_mask_kernel.reset, sward)
        patterns = pattern_kernel.set(compute.plant_pattern)
        resources.callback(pattern_kernel.reset, patterns)
        spacing = stem_spacing_kernel.set(compute.stem_spacing)
        resources.callback(stem_spacing_kernel.reset, spacing)
        grid = crown_grid_kernel.set(compute.crown_grid)
        resources.callback(crown_grid_kernel.reset, grid)
        sky = crown_sky_kernel.set(compute.crown_sky)
        resources.callback(crown_sky_kernel.reset, sky)
        climate = root_zone_kernel.set(compute.root_zone)
        resources.callback(root_zone_kernel.reset, climate)
        horizon = horizon_kernel.set(compute.project_horizon)
        resources.callback(horizon_kernel.reset, horizon)
        projection = projection_kernel.set(compute.project_woodland)
        resources.callback(projection_kernel.reset, projection)
        pixels = woodland_pixels_kernel.set(compute.woodland_pixels)
        resources.callback(woodland_pixels_kernel.reset, pixels)
        token = canopy_depth_kernel.set(compute)
        resources.callback(canopy_depth_kernel.reset, token)
        yield
