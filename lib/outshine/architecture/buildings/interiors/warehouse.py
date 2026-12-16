"""Back-to-back storage racks between the posts of a deep hall."""

import itertools

import numpy as np
import shapely

from ..entrances import WALK_WIDTH_M
from ..facade_geometry import members
from ..facade_layout import RELIEF_PIXELS

UPRIGHT = "green enamel #2c5759"
RAIL = "green enamel #d28338"
RACK_M = 2.8
TIER_M = 1.34


def stores_goods(tags):
    use = tags.get("building:use") or tags.get("building")
    if use in ("warehouse", "storage", "logistics"):
        return True
    return use in (None, "yes") and not any(
        tags.get(key)
        for key in (
            "sport",
            "leisure",
            "amenity",
            "shop",
            "tourism",
            "office",
            "public_transport",
            "railway",
            "aeroway",
        )
    )


def _banks(plan, runs, access, post_width):
    # Leave cross aisles at columns and a continuous clear strip around the shell.
    for axis, _, _, posts in runs:
        along = axis[::-1] * [-1, 1]
        axes = np.stack((along, -axis))
        for a, b in itertools.pairwise(posts):
            span = np.linalg.norm(b - a)
            count = int((span - 2 * WALK_WIDTH_M - post_width) // RACK_M)
            if count < 1:
                continue
            centre = (a + b) / 2
            half = np.array([count * RACK_M / 2, 1.15])
            corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]]) * (
                half + WALK_WIDTH_M
            )
            clearance = shapely.Polygon(centre + corners @ axes)
            if not plan.covers(clearance) or (
                access is not None and access.intersects(clearance)
            ):
                continue
            for i in range(count):
                yield centre + (i - (count - 1) / 2) * RACK_M * along, axes


def draw_storage(meshes, plan, runs, access, floor, ceiling, seed, post_width, view):
    tiers = min(4, int((ceiling - floor - 0.45) / TIER_M))
    if tiers < 2:
        return
    banks = list(_banks(plan, runs, access, post_width))
    if not banks:
        return
    centres, axes = map(np.asarray, zip(*banks, strict=True))
    origins = np.column_stack((centres, np.full(len(centres), floor)))

    def emit(name, u, v, low, high, mask=slice(None), offset=(0, 0)):
        points, faces = members(u, v, low, high)
        selected = origins[mask]
        if not len(selected):
            return
        vertices = np.broadcast_to(points, (len(selected), *points.shape)).copy()
        vertices[:, :, :2] = (points[:, :2] + offset) @ axes[mask]
        vertices += selected[:, None, :]
        indices = faces + np.arange(len(selected))[:, None, None] * len(points)
        meshes.add(name, vertices.reshape(-1, 3), indices.reshape(-1, 3))

    # Once the upright width is subpixel, keep outer posts, shelves and loads.
    delta = np.linalg.norm(centres - view.eye, axis=1)
    height = np.clip(view.elevation, floor, ceiling) - view.elevation
    near = np.hypot(delta, height) * RELIEF_PIXELS <= 0.08 * view.focal
    rails = np.array([-1.08, -0.08, 0.08, 1.08])[:, None] + [-0.04, 0.04]
    uprights = [[-1.39, -1.31], [1.31, 1.39]]
    emit(UPRIGHT, uprights, rails[[0, 3]], 0, tiers * TIER_M - 0.04)
    emit(UPRIGHT, uprights, rails[1:3], 0, tiers * TIER_M - 0.04, near)
    rng = np.random.default_rng(seed)
    for level in range(tiers):
        z = 0.18 + level * TIER_M
        emit(
            UPRIGHT,
            [[-1.37, -1.33], [1.33, 1.37]],
            [[-1.04, -0.12], [0.12, 1.04]],
            z - 0.08,
            z,
            near,
        )
        emit(RAIL, [[-1.31, 1.31]], rails, z - 0.13, z, near)
        emit(RAIL, [[-1.31, 1.31]], [[-1.12, 1.12]], z - 0.13, z, ~near)
        for x in (-0.65, 0.65):
            for y in (-0.58, 0.58):
                offset = (x, y)
                load = rng.integers(0, 5, len(centres))
                filled = (load > 0) & near
                emit(
                    "timber louvre",
                    [[-0.58, 0.58]],
                    [[-0.55, -0.44], [-0.06, 0.06], [0.44, 0.55]],
                    z,
                    z + 0.10,
                    filled,
                    offset,
                )
                emit(
                    "timber louvre",
                    [[-0.6, 0.6]],
                    [[-0.56, 0.56]],
                    z + 0.10,
                    z + 0.14,
                    filled,
                    offset,
                )
                for kind, (material, height) in enumerate(
                    (
                        ("kraft carton", 0.85),
                        ("kraft carton #c39866", 0.56),
                        ("kraft carton #d4c8ae", 0.72),
                    ),
                    1,
                ):
                    keep = load == kind if kind < 3 else load >= 3
                    emit(
                        material,
                        [[-0.56, 0.56]],
                        [[-0.51, 0.51]],
                        z,
                        z + 0.14 + height,
                        keep & ~near,
                        offset,
                    )
                    keep &= near
                    spans = (
                        [[-0.56, -0.01], [0.01, 0.56]] if kind == 1 else [[-0.56, 0.56]]
                    )
                    emit(
                        material,
                        spans,
                        [[-0.51, 0.51]],
                        z + 0.14,
                        z + 0.14 + height,
                        keep,
                        offset,
                    )
                    if kind != 1:
                        emit(
                            "green enamel",
                            [[-0.36, -0.33], [0.33, 0.36]],
                            [[-0.514, 0.514]],
                            z + 0.141,
                            z + 0.143 + height,
                            keep,
                            offset,
                        )
