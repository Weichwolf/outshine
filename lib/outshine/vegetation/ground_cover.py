"""Bounded homogeneous Poisson roots on canonical planar metre cells."""

import hashlib
import json
from dataclasses import dataclass
from numbers import Real

import numpy as np

from . import _cell_streams


@dataclass(frozen=True)
class GroundCoverPlan:
    seed: int
    density_m2: float
    cell_m: float = 1.0

    def __post_init__(self):
        if type(self.seed) is not int or not 0 <= self.seed < 2**64:
            raise ValueError("uint64 seed required")
        if (
            not isinstance(self.density_m2, Real)
            or not np.isfinite(self.density_m2)
            or not 0 <= self.density_m2 <= 2048
        ):
            raise ValueError("finite expected root density within0..2048/m2 required")
        if (
            not isinstance(self.cell_m, Real)
            or not np.isfinite(self.cell_m)
            or not 0.25 <= self.cell_m <= 16
        ):
            raise ValueError("finite canonical cell side within0.25..16m required")

    def recipe(self):
        return {
            "format": "ground-cover-plan-1",
            "numpy": np.__version__,
            "seed": self.seed,
            "density_m2": float(self.density_m2),
            "cell_m": float(self.cell_m),
        }

    @classmethod
    def from_recipe(cls, recipe):
        if (
            recipe["format"] != "ground-cover-plan-1"
            or recipe["numpy"] != np.__version__
        ):
            raise ValueError("matching versioned Poisson/RNG replay required")
        return cls(recipe["seed"], recipe["density_m2"], recipe["cell_m"])

    @property
    def identity(self):
        return hashlib.sha256(
            json.dumps(self.recipe(), sort_keys=True).encode()
        ).hexdigest()

    @property
    def _prefix(self):
        return b"outshine-cover-1\0" + self.seed.to_bytes(8, "little")

    def _random(self, cell, purpose):
        digest = _cell_streams.cell_digest(self._prefix, np.asarray(cell, dtype="<i8"), purpose)
        return np.random.Generator(np.random.PCG64(int.from_bytes(digest, "little")))

    def _batch(self, cells):
        # Tiny queries cost less as individual streams.
        return len(cells) >= 256

    def _region(self, lower, upper, max_cells):
        lower, upper = np.asarray(lower, float), np.asarray(upper, float)
        if (
            lower.shape != (2,)
            or upper.shape != (2,)
            or not np.isfinite([lower, upper]).all()
            or np.any(abs(lower) > 10_000_000)
            or np.any(abs(upper) > 10_000_000)
            or np.any(upper < lower)
            or type(max_cells) is not int
            or not 0 <= max_cells <= 65536
        ):
            raise ValueError(
                "ordered finite planar metre bounds and bounded cell budget required"
            )
        first = np.floor(lower / self.cell_m).astype(np.int64)
        last = np.ceil(upper / self.cell_m).astype(np.int64)
        if np.any(lower == upper):
            return lower, upper, np.empty((0, 2), np.int64)
        if int(np.prod(last - first)) > max_cells:
            return None
        x, y = np.meshgrid(
            np.arange(first[0], last[0]), np.arange(first[1], last[1]), indexing="ij"
        )
        return lower, upper, np.column_stack((x.ravel(), y.ravel()))

    def summary(self, lower, upper, max_cells=4096):
        region = self._region(lower, upper, max_cells)
        if region is None:
            return None
        lower, upper, cells = region
        mean = self.density_m2 * self.cell_m**2
        if not self.density_m2:
            counts = np.zeros(len(cells), np.int64)
        elif self._batch(cells) and mean < 10:
            counts = _cell_streams.counts(self._prefix, cells, mean)
        elif self._batch(cells):
            counts = _cell_streams.dense_counts(self._prefix, cells, mean)
        else:
            counts = np.fromiter(
                (self._random(cell, b"count").poisson(mean) for cell in cells),
                dtype=np.int64,
                count=len(cells),
            )
        return {
            "cells": cells,
            "counts": counts,
            "candidate_roots": int(counts.sum()),
            "expected_roots_in_query": float(np.prod(upper - lower) * self.density_m2),
        }

    def sites(self, lower, upper, max_sites=1_000_000, max_cells=4096, *, include_ids=True):
        if type(max_sites) is not int or not 0 <= max_sites <= 1_000_000:
            raise ValueError("candidate-root budget within0..1000000 required")
        summary = self.summary(lower, upper, max_cells)
        if summary is None or summary["candidate_roots"] > max_sites:
            return None
        total = summary["candidate_roots"]
        cells, counts = summary["cells"], summary["counts"]
        ids = np.empty((total, 3), np.int64) if include_ids else None
        if not total:
            return {"ids": ids, "xy": np.empty((0, 2)), "marks": np.empty((0, 3))}
        if self._batch(cells):
            if self.density_m2 * self.cell_m**2 < 10:
                draws = _cell_streams.site_draws(self._prefix, cells, counts)
            else:
                draws = _cell_streams.dense_site_draws(self._prefix, cells, counts)
            owners = np.repeat(cells, counts, axis=0)
            if include_ids:
                ids[:, :2] = owners
                ids[:, 2] = np.arange(total) - np.repeat(counts.cumsum() - counts, counts)
            xy = owners * self.cell_m + draws[:, :2] * self.cell_m
            del owners
            marks = draws[:, 2:]
        else:
            xy = np.empty((total, 2))
            marks = np.empty((total, 3))
            begin = 0
            for cell, count in zip(cells, counts, strict=True):
                if not count:
                    continue
                end = begin + int(count)
                u = self._random(cell, b"sites").random((count, 5))
                xy[begin:end] = cell * self.cell_m + u[:, :2] * self.cell_m
                if include_ids:
                    ids[begin:end, :2] = cell
                    ids[begin:end, 2] = np.arange(count)
                marks[begin:end] = u[:, 2:]
                begin = end
        x, y = xy.T
        selected = (x >= lower[0]) & (x < upper[0]) & (y >= lower[1]) & (y < upper[1])
        return {"ids": ids[selected] if include_ids else None, "xy": xy[selected], "marks": marks[selected]}
