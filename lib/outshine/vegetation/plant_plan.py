"""Bounded branching recipes with canonical axes and deferred leaf groups."""

import hashlib
import itertools
import json
import math
from dataclasses import asdict, dataclass, field
from functools import cached_property, lru_cache
from types import MappingProxyType

import numpy as np

from ._pcg64 import plant_draws
from .blade_surface import Blade
from .curve_frame import arc_frame
from .plan_arrays import detail_budget, immutable_array, repeated_prefix
from .plant_levels import AxisLevel
from .plant_radii import axis_radii, radius_limits
from .shoot_plan import normal_frame

UP = immutable_array((0.0, 0.0, 1.0))
GOLDEN_ANGLE = np.pi * (3 - np.sqrt(5))
PLAN_VERSION = "branching-plant-2"


@lru_cache(maxsize=16)
def blade_areas(blades):
    return tuple(blade.area() for blade in blades)


def _placements(origins, frames):
    """Validate and freeze one batch of right-handed branch frames."""
    if (
        origins.dtype.kind not in "fiu"
        or frames.dtype.kind not in "fiu"
        or origins.ndim != 2 or origins.shape[1] != 3
        or frames.shape != (len(origins), 3, 3)
        or not np.isfinite(origins).all()
        or not np.isfinite(frames).all()
        or np.max(np.abs(frames.swapaxes(1, 2) @ frames - np.eye(3))) > 2e-14
        or np.any(abs(np.linalg.det(frames) - 1) > 2e-14)
    ):
        raise ValueError("finite position and right-handed orthonormal frame required")
    return immutable_array(origins.astype(float, copy=False)), immutable_array(frames.astype(float, copy=False))


@dataclass(frozen=True)
class AxisState:
    path: tuple[int, ...]
    id: int
    length: float
    bend: float
    origin: np.ndarray
    frame: np.ndarray
    phase: float
    parent_parameter: float
    path_capacity: int = 64
    tip_bend: float | None = None

    def __post_init__(self):
        origins, frames = _placements(np.asarray(self.origin)[None], np.asarray(self.frame)[None])
        object.__setattr__(self, "origin", origins[0])
        object.__setattr__(self, "frame", frames[0])
        self._validate()

    def _validate(self):
        if (
            not isinstance(self.path, tuple)
            or len(self.path) > 7
            or type(self.path_capacity) is not int
            or self.path_capacity not in (64, 256)
            or any(
                type(slot) is not int or not 0 <= slot < self.path_capacity
                for slot in self.path
            )
            or type(self.id) is not int
            or not 0 <= self.id < 2**64
            or not math.isfinite(self.length) or self.length <= 0
            or not abs(self.bend) <= np.pi
            or (self.tip_bend is not None and not abs(self.tip_bend) <= np.pi)
            or not abs(self.phase) <= np.pi
            or not 0 <= self.parent_parameter <= 1
        ):
            raise ValueError("invalid branch identity or dimensions")

    @classmethod
    def _order(cls, pending, base, level, capacity, origins, frames, phases, parameters, variations):
        origins, frames = _placements(origins, frames)
        lengths = [level.length_at(slot) for slot in range(level.branches)]
        for (path, ordinal), origin, frame, phase, parameter, variation in zip(
            pending, origins, frames, phases, parameters, variations, strict=True,
        ):
            # Placements are already immutable views into the validated batch.
            state = object.__new__(cls)
            vars(state).update(
                path=path, id=base + ordinal, length=lengths[path[-1]], bend=level.bend + variation,
                origin=origin, frame=frame, phase=phase, parent_parameter=parameter, path_capacity=capacity,
                tip_bend=None if level.tip_bend is None else level.tip_bend + variation,
            )
            state._validate()
            yield path, state

    def sample(self, t):
        """Sample centre and frame in local coordinates along normalized arc length."""
        return arc_frame(self.length, self.bend, 0, t, tip_bend=self.tip_bend)


def _attachment(level, slot, phase, draws):
    jitter = draws[2] * 2 - 1 if level.attachment_jitter else 0.
    parameter = level.attachment(slot, jitter)
    angle = level.azimuth_at(slot, phase) + (draws[-2] * (2 * level.azimuth_variation) - level.azimuth_variation)
    inclination = level.inclination_at(slot) + (draws[-1] * (2 * level.angle_variation) - level.angle_variation)
    return parameter, angle, inclination


def _branch_direction(tangent, lateral, normal, angle, inclination):
    radial = np.cos(angle) * lateral + np.sin(angle) * normal
    return np.cos(inclination) * tangent + np.sin(inclination) * radial


def sample_axes(axes, t):
    """Sample one order with one or more stations per axis."""
    lengths = np.asarray([axis.length for axis in axes])
    bends = np.asarray([axis.bend for axis in axes])
    tips = None
    if axes[0].tip_bend is not None:
        tips = np.asarray([axis.tip_bend for axis in axes])[:, None]
    if t.ndim == 1 and tips is None:
        return arc_frame(lengths, bends, 0, t)
    # Keep a single station as a one-row dot product per axis. Combining
    # those rows into one matrix changes the quadrature rounding.
    stations = t[:, None] if t.ndim == 1 else t
    samples = arc_frame(lengths[:, None], bends[:, None], 0, stations, tip_bend=tips)
    return tuple(part[:, 0] for part in samples) if t.ndim == 1 else samples


@dataclass(frozen=True)
class PlantPlan:
    seed: int
    levels: tuple[AxisLevel, ...]
    blades: tuple[Blade, ...]
    _axes: dict = field(default_factory=dict, init=False, repr=False, compare=False)
    _leaves: dict = field(default_factory=dict, init=False, repr=False, compare=False)

    def __post_init__(self):
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("unsigned 64-bit plant seed required")
        if not isinstance(self.levels, tuple) or not 1 <= len(self.levels) <= 8:
            raise ValueError("one to eight immutable axis orders required")
        if not all(isinstance(level, AxisLevel) for level in self.levels):
            raise ValueError("axis recipes required")
        if self.levels[0].branches != 1:
            raise ValueError("exactly one root axis required")
        if self.levels[0].radius_parent_ratio is not None:
            raise ValueError("root axis cannot inherit a parent radius")
        if self.levels[0].branch_arrangement != "spiral":
            raise ValueError("lateral arrangement applies to child axes")
        if not isinstance(self.blades, tuple) or not 0 <= len(self.blades) <= 64:
            raise ValueError("zero to 64 immutable blade variants required")
        if any(
            level.tip_bend is not None and (depth != 1 or self.blades)
            for depth, level in enumerate(self.levels)
        ):
            raise ValueError("terminal bend is supported on first-order bladeless limbs")
        if not self.blades and any(
            level.leaf_internode is not None for level in self.levels
        ):
            raise ValueError("blade-bearing levels require blade variants")
        if not all(isinstance(blade, Blade) for blade in self.blades):
            raise ValueError("blade recipes required")
        if self.blades and len({blade.petiole for blade in self.blades}) != 1:
            raise ValueError("shared placement requires equal petiole lengths")
        for parent, child in zip(self.levels, self.levels[1:]):
            if (
                parent.radius_parent_ratio is not None
                and child.radius_parent_ratio is None
            ):
                raise ValueError(
                    "descendants of radius-capped axes require an explicit ratio"
                )
            radius = (
                parent.base_radius
                + (parent.tip_radius - parent.base_radius) * child.last
            )
            if child.radius_parent_ratio is None and child.base_radius > radius:
                raise ValueError(
                    "child root must fit inside the parent at its attachment"
                )
        if sum(self.axis_counts) >= 2**64 or sum(self.leaf_counts) >= 2**64:
            raise ValueError("plant IDs must fit unsigned 64-bit integers")

    @cached_property
    def identity(self):
        return hashlib.sha256(
            json.dumps(self.recipe(), sort_keys=True).encode()
        ).hexdigest()

    def recipe(self):
        arranged = any(level.branch_arrangement != "spiral" for level in self.levels)
        curved = arranged or any(level.tip_bend is not None for level in self.levels)
        scaled = curved or any(level.length_scales for level in self.levels)
        adaptive = any(level.radius_parent_ratio is not None for level in self.levels)
        extended = not self.blades or any(
            level.whorl_size != 1 or level.angle_tip is not None
            for level in self.levels
        )
        levels = [asdict(level) for level in self.levels]
        for level in levels:
            if level["leaf_whorl"] == 3:
                level.pop("leaf_whorl")
            if not arranged:
                level.pop("branch_arrangement")
            if not curved:
                level.pop("tip_bend")
            if not scaled:
                level.pop("length_scales")
            if not adaptive and not scaled:
                level.pop("radius_parent_ratio")
            if not extended and not scaled:
                level.pop("whorl_size")
                level.pop("angle_tip")
        return {
            "version": (
                "branching-plant-7"
                if arranged
                else "branching-plant-6"
                if curved
                else "branching-plant-5"
                if scaled
                else "branching-plant-4"
                if adaptive
                else "branching-plant-3"
                if extended
                else PLAN_VERSION
            ),
            "seed": self.seed,
            "levels": levels,
            "blades": [asdict(blade) for blade in self.blades],
        }

    @classmethod
    def from_recipe(cls, recipe):
        if (
            not isinstance(recipe, dict)
            or set(recipe) != {"version", "seed", "levels", "blades"}
            or recipe["version"]
            not in (
                PLAN_VERSION,
                "branching-plant-3",
                "branching-plant-4",
                "branching-plant-5",
                "branching-plant-6",
                "branching-plant-7",
            )
        ):
            raise ValueError("complete supported plant recipe required")
        arranged = recipe["version"] == "branching-plant-7"
        curved = arranged or recipe["version"] == "branching-plant-6"
        scaled = curved or recipe["version"] == "branching-plant-5"
        adaptive = recipe["version"] == "branching-plant-4"
        extended = scaled or adaptive or recipe["version"] == "branching-plant-3"
        for level in recipe["levels"]:
            if ("branch_arrangement" in level) != arranged:
                raise ValueError("declared plant version must match branch arrangement")
            if ("tip_bend" in level) != curved:
                raise ValueError("declared plant version must match terminal bend semantics")
            if ("radius_parent_ratio" in level) != (adaptive or scaled):
                raise ValueError("declared plant version must match radius semantics")
            if ("length_scales" in level) != scaled or (
                scaled and not isinstance(level["length_scales"], (tuple, list))
            ):
                raise ValueError(
                    "declared plant version must match branch length semantics"
                )
            keys = {"whorl_size", "angle_tip"}
            if (extended and not keys.issubset(level)) or (
                not extended and keys.intersection(level)
            ):
                raise ValueError("declared plant version must match axis semantics")
        if adaptive and not any(
            level["radius_parent_ratio"] is not None for level in recipe["levels"]
        ):
            raise ValueError("plant v4 requires explicit parent-relative radii")
        if arranged and not any(
            level["branch_arrangement"] != "spiral" for level in recipe["levels"]
        ):
            raise ValueError("plant v7 requires explicit lateral arrangement")
        if curved and not arranged and not any(
            level["tip_bend"] is not None for level in recipe["levels"]
        ):
            raise ValueError("plant v6 requires explicit terminal bend")
        if scaled and not curved and not any(
            level["length_scales"] for level in recipe["levels"]
        ):
            raise ValueError("plant v5 requires explicit branch length scales")
        if not extended and not recipe["blades"]:
            raise ValueError("bladeless wood plans require plant v3")
        return cls(
            recipe["seed"],
            tuple(
                AxisLevel(**(level | {"length_scales": tuple(level["length_scales"])}))
                if scaled
                else AxisLevel(**level)
                for level in recipe["levels"]
            ),
            tuple(Blade(**blade) for blade in recipe["blades"]),
        )

    @cached_property
    def axis_counts(self):
        return tuple(
            itertools.accumulate(
                (level.branches for level in self.levels), lambda a, b: a * b
            )
        )

    @cached_property
    def slot_leaf_counts(self):
        return tuple(
            tuple(level.leaf_count(slot) for slot in range(level.branches))
            for level in self.levels
        )

    @cached_property
    def leaf_counts(self):
        return tuple(
            count // level.branches * sum(slots)
            for count, level, slots in zip(
                self.axis_counts, self.levels, self.slot_leaf_counts
            )
        )

    def ordinal(self, path):
        if not isinstance(path, tuple) or len(path) >= len(self.levels):
            raise ValueError("bounded immutable axis path required")
        ordinal = 0
        for depth, slot in enumerate(path, 1):
            if type(slot) is not int or not 0 <= slot < self.levels[depth].branches:
                raise ValueError("axis path outside the recipe")
            ordinal = ordinal * self.levels[depth].branches + slot
        return ordinal

    def leaf_prefix(self, depth, ordinal):
        return repeated_prefix(self.slot_leaf_counts[depth], ordinal)

    def summary(self, path=()):
        ordinal, depth = self.ordinal(path), len(path)
        variants, axes, leaves = [0] * len(self.blades), 0, 0
        for order in range(depth, len(self.levels)):
            count = self.axis_counts[order] // self.axis_counts[depth]
            offset = sum(self.leaf_counts[:order])
            first = offset + self.leaf_prefix(order, ordinal * count)
            last = offset + self.leaf_prefix(order, (ordinal + 1) * count)
            if variants:
                cycles, remainder = divmod(last - first, len(variants))
                variants = [value + cycles for value in variants]
                for index in range(remainder):
                    variants[(first + self.seed + index) % len(variants)] += 1
            axes += count
            leaves += last - first
        extent = max(
            (
                blade.length
                + blade.petiole
                + blade.width / 2 * np.sqrt(1 + blade.fold**2)
                for blade in self.blades
            ),
            default=0,
        )
        bound = self.levels[depth].length_at(path[-1] if path else 0)
        bound += sum(level.length for level in self.levels[depth + 1 :])
        bound += max(level.base_radius for level in self.levels[depth:]) + extent
        return {
            "identity": self.identity,
            "bound_anchor_path": path,
            "axes": axes,
            "leaves": leaves,
            "variant_counts": variants,
            "leaf_area_m2": sum(
                count * area for count, area in zip(variants, blade_areas(self.blades))
            ),
            "root_bound_radius_m": float(bound),
        }

    def children(self, path):
        self.ordinal(path)
        return (
            tuple(path + (slot,) for slot in range(self.levels[len(path) + 1].branches))
            if len(path) + 1 < len(self.levels)
            else ()
        )

    def paths(self, *, order=None):
        """Enumerate canonical paths, optionally for one branch order."""
        if order is not None and (type(order) is not int or not 0 <= order < len(self.levels)):
            raise ValueError("branch order outside the recipe")
        for depth in range(len(self.levels)) if order is None else (order,):
            yield from itertools.product(
                *(range(level.branches) for level in self.levels[1 : depth + 1])
            )

    def _draws(self, identity, level):
        # Independent streams keep sparse and complete requests identical.
        count = 5 if level.attachment_jitter else 4
        return np.random.default_rng((self.seed, identity)).random(count)

    @cached_property
    def _path_capacity(self):
        return 256 if any(level.branches > 64 for level in self.levels) else 64

    def axis(self, path):
        ordinal, depth = self.ordinal(path), len(path)
        if path in self._axes:
            return self._axes[path]
        level = self.levels[depth]
        identity = sum(self.axis_counts[:depth]) + ordinal
        parent = self.axis(path[:-1]) if path else None
        draws = self._draws(identity, level)
        phase = draws[0] * (2 * np.pi) - np.pi
        variation = draws[1] * (2 * level.bend_variation) - level.bend_variation
        parameter = 0.
        if path:
            parameter, angle, inclination = _attachment(level, path[-1], parent.phase, draws)
            centre, tangent, lateral, normal = parent.sample(parameter)
            local = _branch_direction(tangent, lateral, normal, angle, inclination)
            direction = parent.frame @ local
            if level.upward_bias:
                direction = (1 - level.upward_bias) * direction + level.upward_bias * UP
                direction /= np.linalg.norm(direction)
            origin = parent.origin + parent.frame @ centre
            frame = normal_frame(direction, UP)
        else:
            origin = np.zeros(3)
            frame = normal_frame(UP, np.array((np.cos(phase), np.sin(phase), 0)))
        state = AxisState(
            path, identity, level.length_at(path[-1] if path else 0), level.bend + variation,
            origin, frame, phase, parameter, path_capacity=self._path_capacity,
            tip_bend=None if level.tip_bend is None else level.tip_bend + variation,
        )
        self._axes[path] = state
        return state

    def _order_axes(self, depth):
        """Materialize one requested order and its ancestors in path order."""
        if not depth:
            return [self.axis(())]
        detail_budget(self.axis_counts[depth])
        paths = list(self.paths(order=depth))
        pending = [(path, i) for i, path in enumerate(paths) if path not in self._axes]
        if pending:
            self._order_axes(depth - 1)
            for start in range(0, len(pending), 4096):
                self._grow(depth, pending[start:start + 4096])
        return [self._axes[path] for path in paths]

    def _grow(self, depth, pending):
        level = self.levels[depth]
        base = sum(self.axis_counts[:depth])
        parents = [self._axes[path[:-1]] for path, _ in pending]
        if len(pending) < 64:
            draws = np.array([self._draws(base + ordinal, level) for _, ordinal in pending]).T
        else:
            ids = [base + ordinal for _, ordinal in pending]
            draws = plant_draws(ids, 5 if level.attachment_jitter else 4, seed=self.seed)
        phase = draws[0] * (2 * np.pi) - np.pi
        variation = draws[1] * (2 * level.bend_variation) - level.bend_variation
        slots = np.array([path[-1] for path, _ in pending])
        parameters, angle, inclination = _attachment(level, slots, np.array([p.phase for p in parents]), draws)
        parameters = np.broadcast_to(parameters, slots.shape)
        centre, tangent, lateral, normal = sample_axes(parents, parameters)
        local = _branch_direction(tangent, lateral, normal, angle[:, None], inclination[:, None])
        parent_frames = np.array([p.frame for p in parents])
        direction = (parent_frames @ local[..., None])[..., 0]
        if level.upward_bias:
            direction = (1 - level.upward_bias) * direction + level.upward_bias * UP
            # Keep scalar dot-product rounding before the second normalization.
            direction /= np.array([np.linalg.norm(v) for v in direction])[:, None]
        origins = np.array([p.origin for p in parents]) + (parent_frames @ centre[..., None])[..., 0]
        frames = normal_frame(direction, UP)
        self._axes.update(AxisState._order(
            pending, base, level, self._path_capacity, origins, frames, phase, parameters, variation,
        ))

    def radii(self, path):
        self.ordinal(path)
        return axis_radii(self, path)

    @cached_property
    def radius_limits(self):
        return radius_limits(self.levels)

    def shoot_seed(self, axis):
        return (self.seed ^ ((axis.id + 1) * 0x9E3779B97F4A7C15)) % 2**64

    def shoot(self, axis):
        level = self.levels[len(axis.path)]
        slot = axis.path[-1] if axis.path else 0
        return level.shoot(
            slot, self.shoot_seed(axis), axis.bend, self.blades[0], tuple(axis.frame.T @ UP)
        )

    def leaves(self, path, max_leaves, *, retain=True):
        ordinal, depth = self.ordinal(path), len(path)
        detail_budget(max_leaves)
        slot = path[-1] if path else 0
        count = self.slot_leaf_counts[depth][slot]
        if count == 0 or count > max_leaves:
            return None
        if path in self._leaves:
            return self._leaves[path]
        first = sum(self.leaf_counts[:depth]) + self.leaf_prefix(depth, ordinal)
        # A complete table already owns these rows in canonical path order.
        if (tables := vars(self).get("_tables")) is not None:
            return MappingProxyType({
                key[5:]: values[first:first + count]
                for key, values in tables.items()
                if key.startswith("leaf_") and key != "leaf_axis_ids"
            })
        axis = self.axis(path)
        local = self.shoot(axis).detail(count)
        ids = np.arange(first, first + count, dtype=np.uint64)
        result = {
            "ids": ids,
            "variants": (
                (ids % len(self.blades) + self.seed % len(self.blades))
                % len(self.blades)
            ).astype(np.uint8),
            "nodes": local["nodes"] @ axis.frame.T + axis.origin,
            "origins": local["origins"] @ axis.frame.T + axis.origin,
            "frames": np.einsum("ij,njk->nik", axis.frame, local["frames"]),
            "stem_parameter": local["stem_parameter"],
        }
        group = MappingProxyType({key: immutable_array(v) for key, v in result.items()})
        if retain:
            self._leaves[path] = group
        return group

    def expand(self, max_axes, max_leaves):
        detail_budget(max_axes)
        detail_budget(max_leaves)
        if sum(self.axis_counts) > max_axes or sum(self.leaf_counts) > max_leaves:
            return None
        axes, groups = [], []
        for path in self.paths():
            axes.append(self.axis(path))
            group = self.leaves(path, max_leaves)
            if group is not None:
                groups.append(group)
        return {"axes": tuple(axes), "groups": tuple(groups)}

    def tables(self, max_axes, max_leaves):
        detail_budget(max_axes)
        detail_budget(max_leaves)
        if sum(self.axis_counts) > max_axes or sum(self.leaf_counts) > max_leaves:
            return None
        return self._tables

    @cached_property
    def _tables(self):
        from .plant_tables import canonical_tables

        return canonical_tables(self)
