"""Fit the local coordinate frame to an oriented surface."""

import math

import numpy as np

from .scope import Scope


def euler(axes):
    horizontal = math.hypot(axes[0, 0], axes[1, 0])
    y = math.atan2(-axes[2, 0], horizontal)
    if horizontal > 1e-12:
        x, z = math.atan2(axes[2, 1], axes[2, 2]), math.atan2(axes[1, 0], axes[0, 0])
    else:
        x, z = math.atan2(-axes[1, 2], axes[1, 1]), 0.0
    return tuple(np.rad2deg([x, y, z]))


def aligned_scope(vertices, up, old, negative):
    up = up / np.linalg.norm(up)
    x = old.axes[:, 0] - np.dot(old.axes[:, 0], up) * up
    if np.linalg.norm(x) < 1e-10:
        x = old.axes[:, 1] - np.dot(old.axes[:, 1], up) * up
    x /= np.linalg.norm(x)
    axes = np.column_stack((x, up, np.cross(x, up)))
    coordinates = vertices @ axes
    low, high = coordinates.min(axis=0), coordinates.max(axis=0)
    size = high - low
    if negative:
        low[1] = high[1]
        size[1] = -size[1]
    origin = axes @ low
    position = old.pivot_axes.T @ (origin - old.pivot_origin)
    angles = euler(old.pivot_axes.T @ axes)
    return Scope(tuple(position), angles, tuple(size), old.pivot, old.object_frame)
