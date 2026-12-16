"""Fit bounded wavefront corrections and publish a checked hip plan."""

import time as clock

import numpy as np

from .hip_plan import HipPlan, SkeletonBudgetExceeded, immutable_array
from .hip_validation import face_boundaries, validate


def refine(nodes, distances, faces, owners):
    refined = nodes.copy()
    heights = distances.copy()
    incident = [[] for _ in nodes]
    for face, (_, gradient, intercept) in zip(faces, owners, strict=True):
        for index in face:
            incident[index].append((gradient, intercept))
    for index, constraints in enumerate(incident):
        if heights[index] == 0:
            continue
        matrix = np.array([[*gradient, -1.0] for gradient, _ in constraints])
        right = -np.array([intercept for _, intercept in constraints])
        current = np.r_[nodes[index], heights[index]]
        delta, _, rank, _ = np.linalg.lstsq(
            matrix, right - matrix @ current, rcond=None
        )
        solution = current + delta
        if rank < 2 or np.max(abs(matrix @ solution - right)) > 1e-7:
            raise ValueError(
                "Skeleton ridge topology has incompatible edge-plane constraints"
            )
        guard = (
            64
            * np.finfo(float).eps
            * max(1.0, np.max(abs(right)), np.max(abs(current)))
        )
        if np.max(abs(matrix @ current - right)) <= guard:
            solution = current
        if rank == 2:
            candidates = np.array(
                [
                    nodes[index] @ gradient + intercept
                    for gradient, intercept in constraints
                ]
            )
            if np.ptp(candidates) > 1e-7:
                raise ValueError(
                    "Collinear skeleton facets disagree at their shared node"
                )
            heights[index] = float(candidates.mean())
        else:
            refined[index], heights[index] = solution[:2], solution[2]
    displacement = float(np.linalg.norm(refined - nodes, axis=1).max())
    if (
        displacement > 5e-5
        or not np.isfinite(refined).all()
        or not np.isfinite(heights).all()
        or heights.min() < -1e-8
    ):
        raise ValueError("Skeleton refinement exceeds its metric correction contract")
    heights = np.maximum(heights, 0.0)
    return refined, heights, displacement


def finish(origin, local, boundaries, data, method, limits, began, fallback=None, owners=None):
    nodes, distances, faces, events = data
    if len(nodes) > limits.nodes:
        raise SkeletonBudgetExceeded('Hip node budget exceeded')
    if owners is None:
        owners = face_boundaries(nodes, faces, boundaries)
    nodes, distances, correction = refine(nodes, distances, faces, owners)
    facets = validate(local, nodes, distances, faces, owners)
    if clock.perf_counter()-began > limits.seconds:
        raise SkeletonBudgetExceeded('Hip preparation exceeded the cooperative deadline')
    return HipPlan(tuple(origin), local, immutable_array(nodes), immutable_array(distances), facets, method, events, correction, fallback)
