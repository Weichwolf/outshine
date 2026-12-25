"""Metre-scale cupped leaves and folded grass ribbons with analytical normals."""

from dataclasses import dataclass, fields
from functools import lru_cache

import numpy as np

from .curve_frame import arc_frame
from .quadrature import quadrature


@dataclass(frozen=True)
class _BladeSurface:
    length: float = 0.12
    width: float = 0.06
    widest: float = 0.62
    lobes: int = 4
    lobe_depth: float = 0.35
    base_fill: float = 0.03
    bend: float = 0.32
    fold: float = 0.13
    fold_power: int = 2
    twist: float = 0.1
    petiole: float = 0.004

    def width_profile(self, t):
        p = self.widest
        denominator = p + (1 - 2 * p) * t
        warped = (1 - p) * t / denominator
        derivative = p * (1 - p) / denominator**2
        base = (1 - self.base_fill) * np.sin(np.pi * warped) + self.base_fill * (1 - t)
        base = np.where(t == 1, 0.0, base)
        base_derivative = (1 - self.base_fill) * np.pi * np.cos(
            np.pi * warped
        ) * derivative - self.base_fill
        phase = np.pi * self.lobes * (warped - 0.5)
        margin = 1 - self.lobe_depth * np.sin(phase) ** 2
        margin_derivative = (
            -self.lobe_depth * np.pi * self.lobes * np.sin(2 * phase) * derivative
        )
        return self.width / 2 * base * margin, self.width / 2 * (
            base_derivative * margin + base * margin_derivative
        )

    def evaluate(self, t, s, side, petiole_side=False):
        return self.surface_jet(t, s, side, petiole_side)[:3]

    def surface_jet(self, t, s, side, petiole_side=False):
        t, s, side, petiole_side = np.broadcast_arrays(
            np.asarray(t, dtype=np.float64),
            np.asarray(s, dtype=np.float64),
            np.asarray(side),
            np.asarray(petiole_side, dtype=bool),
        )
        if (
            not np.all(np.isfinite(t) & np.isfinite(s))
            or np.any((t < -self.petiole / self.length) | (t > 1))
            or np.any(np.abs(s) > 1)
            or np.any((np.abs(side) != 1) | (s * side < 0))
            or np.any(petiole_side & (t > 0))
        ):
            raise ValueError(
                "valid blade coordinates and one-sided derivatives required"
            )
        petiole = (t < 0) | petiole_side
        positive = np.maximum(t, 0)
        centre, tangent, lateral, normal = arc_frame(
            self.length, self.bend, self.twist, positive
        )
        centre[..., 1] += np.where(petiole, t * self.length, 0)
        width, derivative = self.width_profile(positive)
        derivative = np.where(petiole, 0.0, derivative)
        bend, twist = (
            np.where(petiole, 0.0, self.bend),
            np.where(petiole, 0.0, self.twist),
        )
        dt_lateral = (
            twist[..., None] * normal
            - (bend * np.sin(self.twist * positive))[..., None] * tangent
        )
        dt_normal = (
            -twist[..., None] * lateral
            - (bend * np.cos(self.twist * positive))[..., None] * tangent
        )
        profile = np.abs(s) ** self.fold_power
        slope = self.fold_power * np.abs(s) ** (self.fold_power - 1) * side
        position = (
            centre
            + (s * width)[..., None] * lateral
            + (profile * width * self.fold)[..., None] * normal
        )
        dt = (
            np.asarray(self.length)[..., None] * tangent
            + (s * derivative)[..., None] * lateral
            + (s * width)[..., None] * dt_lateral
        )
        dt += (profile * self.fold * derivative)[..., None] * normal + (
            profile * self.fold * width
        )[..., None] * dt_normal
        ds = lateral + (self.fold * slope)[..., None] * normal
        normals = np.cross(ds, dt)
        magnitude = np.linalg.norm(normals, axis=-1)
        normals /= magnitude[..., None]
        return position, normals, width * magnitude, 2 * width[..., None] * ds, dt


@dataclass(frozen=True)
class Blade(_BladeSurface):
    def __post_init__(self):
        if not all(
            np.isfinite(v)
            for v in (
                self.length,
                self.width,
                self.widest,
                self.lobe_depth,
                self.base_fill,
                self.bend,
                self.fold,
                self.twist,
                self.petiole,
            )
        ):
            raise ValueError("finite blade parameters required")
        if self.length <= 0 or self.width <= 0 or not 0 < self.widest < 1:
            raise ValueError(
                "positive blade dimensions and interior width maximum required"
            )
        if (
            isinstance(self.lobes, (bool, np.bool_))
            or not isinstance(self.lobes, (int, np.integer))
            or not 0 <= self.lobes <= 32
        ):
            raise ValueError("bounded nonnegative integer lobe count required")
        if (
            isinstance(self.fold_power, (bool, np.bool_))
            or not isinstance(self.fold_power, (int, np.integer))
            or self.fold_power not in (1, 2)
        ):
            raise ValueError("linear fold or quadratic cup required")
        if (
            not 0 <= self.lobe_depth < 1
            or not 0 <= self.base_fill <= 1
            or self.petiole < 0
        ):
            raise ValueError("valid margin, base and petiole required")
        if (
            abs(self.bend) > np.pi
            or abs(self.bend) * self.width / 2 * (1 + abs(self.fold)) >= self.length
        ):
            raise ValueError("blade curvature must preserve a regular ribbon")

    def mesh(self, segments=32, across=1):
        """Return owned Float64 positions/parameters/corner normals and Int32 faces.

        X transverse, Y along the blade, Z normal, in metres, right handed.
        This is an open two-sided sheet with hard fold/petiole corner normals.
        Coarse facets inconsistent with the analytic orientation are rejected.
        Parameter samples are nested; subdivision alone is not an LOD error bound.
        """
        _check_grid(segments, across)
        petiole = self.petiole > 0 and self.base_fill > 0
        t, s, side, joint, vertices, faces, corners = _blade_grid(
            int(segments), int(across), petiole, self.base_fill == 0
        )
        if petiole:
            t = t.copy()
            t[t < 0] = -self.petiole / self.length
        positions, normals, _ = self.evaluate(t, s, side, petiole_side=joint)
        result = {
            "vertices": positions[vertices],
            "faces": faces.copy(),
            "normals": normals[corners],
            "parameters": np.column_stack((t[vertices], s[vertices])),
        }
        _validate_mesh(result)
        return result

    def area(self, order=128):
        if (
            isinstance(order, (bool, np.bool_))
            or not isinstance(order, (int, np.integer))
            or not 8 <= order <= 1024
        ):
            raise ValueError("quadrature order between eight and 1024 required")
        nodes, weights = quadrature(order)
        across, across_weights = quadrature(12)
        t = (nodes + 1) / 2
        total = 0.0
        for side in (-1, 1):
            s = side * (across + 1) / 2
            u, v = np.meshgrid(t, s, indexing="ij")
            surface = self.evaluate(u, v, side)[2]
            total += float(
                np.sum(surface * weights[:, None] * across_weights[None, :]) / 4
            )
        if self.petiole > 0 and self.base_fill > 0:
            width = self.width_profile(np.array([0.0]))[0][0]
            slope = self.fold_power * ((across + 1) / 2) ** (self.fold_power - 1)
            cross_length = np.sum(
                across_weights * np.sqrt(1 + (self.fold * slope) ** 2)
            )
            total += width * self.petiole * cross_length
        return total


def blade_mesh_batch(blades, segments):
    """Evaluate petiole-free blades on one grid, in input order."""
    _check_grid(segments, 1)
    if not blades:
        raise ValueError("at least one blade required")
    pointed = blades[0].base_fill == 0
    if any(b.petiole or (b.base_fill == 0) != pointed for b in blades):
        raise ValueError("matching blade bases without petioles required")
    # Each Blade has already validated its parameters. Broadcast per-blade
    # columns against one row of samples, keeping both sides of the fold.
    surface = _BladeSurface(**{
        field.name: np.asarray([getattr(b, field.name) for b in blades])[:, None]
        for field in fields(_BladeSurface)
    })
    t, s, side, joint, vertices, faces, corners = _blade_grid(int(segments), 1, False, pointed)
    positions, normals, _ = surface.evaluate(np.broadcast_to(t, (len(blades), len(t))), s, side, joint)
    offsets = np.arange(len(blades), dtype=np.int32) * len(vertices)
    result = {
        "vertices": positions[:, vertices].reshape(-1, 3),
        "faces": (faces + offsets[:, None, None]).reshape(-1, 3),
        "normals": normals[:, corners].reshape(-1, 3),
        "parameters": np.tile(np.column_stack((t[vertices], s[vertices])), (len(blades), 1)),
    }
    _validate_mesh(result)
    return result


def _check_grid(segments, across):
    if (
        isinstance(segments, (bool, np.bool_))
        or not isinstance(segments, (int, np.integer))
        or not 2 <= segments <= 1024
    ):
        raise ValueError(
            "integer blade segment count between two and 1024 required"
        )
    if (
        isinstance(across, (bool, np.bool_))
        or not isinstance(across, (int, np.integer))
        or not 1 <= across <= 32
    ):
        raise ValueError("transverse segment count between one and 32 required")


@lru_cache(maxsize=16)
def _blade_grid(segments, across, petiole, pointed):
    """Share sampling and connectivity. The petiole row gets its length per blade."""
    t = np.linspace(0, 1, segments + 1)
    if petiole:
        t = np.insert(t, 0, -1.0)
    u, v = np.meshgrid(t, np.linspace(-1, 1, 2 * across + 1), indexing="ij")
    indices = np.arange(u.size).reshape(-1, 2 * across + 1)
    indices[-1] = indices[-1, across]
    if pointed:
        indices[0] = indices[0, across]
    a, b = indices[:-1, :-1], indices[:-1, 1:]
    d, c = indices[1:, :-1], indices[1:, 1:]
    faces = np.stack(
        (np.stack((a, b, c), axis=-1), np.stack((a, c, d), axis=-1)), axis=2
    ).reshape(-1, 3)
    keep = (
        (faces[:, 0] != faces[:, 1])
        & (faces[:, 1] != faces[:, 2])
        & (faces[:, 0] != faces[:, 2])
    )
    column_side = np.where(np.arange(2 * across) < across, -1, 1)
    sides = np.broadcast_to(column_side[None, :, None], (*a.shape, 2)).ravel()[keep]
    faces = faces[keep]
    # Evaluate each distinct one-sided sample once. Corners across the
    # midrib or petiole joint share a position but may need different normals.
    joint = np.any(u.ravel()[faces] < 0, axis=1)
    keys = 4 * faces + (2 * joint + (sides > 0))[:, None]
    samples, corners = np.unique(keys.ravel(), return_inverse=True)
    points = samples // 4
    _, vertices, index = np.unique(points, return_index=True, return_inverse=True)
    faces = index[corners].reshape(-1, 3).astype(np.int32)
    side = 2 * (samples % 2) - 1
    return (
        u.ravel()[points], v.ravel()[points], side, (samples & 2) != 0,
        vertices, faces, corners.astype(np.int32),
    )


def blade_outline_faces(vertices, faces):
    """Keep the base, two pairs of margins and the tip of each intact blade."""
    for segments, across, petiole in ((4, 1, True), (5, 1, True), (3, 1, False), (8, 2, True), (10, 2, True)):
        _, _, _, _, samples, grid, _ = _blade_grid(segments, across, petiole, False)
        count, remainder = divmod(len(vertices), len(samples))
        if remainder or not count or faces.shape != (count * len(grid), 3):
            continue
        offsets = len(samples) * np.arange(count, dtype=np.int32)[:, None, None]
        # Compound leaves and clipped templates can share the same material.
        if not np.array_equal(faces.reshape(count, -1, 3), grid + offsets):
            continue
        stride = 2 * across + 1
        root = stride if petiole else 0
        quarter = round(segments / 4)
        a = root + quarter * stride
        b = root + (segments - quarter) * stride
        c, d = a + 2 * across, b + 2 * across
        outline = np.array((
            (root + across, c, a), (a, c, d), (a, d, b), (b, d, len(samples) - 1),
        ), dtype=np.int32)
        return (outline + offsets).reshape(-1, 3)
    return faces


def _validate_mesh(mesh):
    vertices = mesh["vertices"][mesh["faces"]]
    cross = np.cross(vertices[:, 1] - vertices[:, 0], vertices[:, 2] - vertices[:, 0])
    normals = mesh["normals"].reshape(-1, 3, 3)
    if not all(np.isfinite(v).all() for v in mesh.values()) or np.any(
        np.sum(cross[:, None] * normals, axis=2) <= 0
    ):
        raise ValueError("blade subdivision does not resolve the oriented surface")
