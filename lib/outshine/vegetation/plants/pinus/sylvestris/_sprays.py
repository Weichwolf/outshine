"""Grouped needle silhouettes along the shoots of Scots pine."""

import numpy as np


def twig_sprays(plant, span, planes, teeth, reach):
    budget = plant.window_summary(nominal_span_m=span)
    windows = plant.windows(budget["axes"], budget["windows"], nominal_span_m=span)
    frames = windows["frames"]
    rng = np.random.default_rng(plant.wood.seed ^ 0x7D3A)
    shape = (len(frames), planes, teeth)
    phase = windows["phases"][:, None, None] + np.arange(planes)[None, :, None] * (
        2 * np.pi / planes
    )
    phase = phase + rng.uniform(-0.42, 0.42, shape)
    radial = (
        np.cos(phase)[..., None] * frames[:, None, None, :, 0]
        + np.sin(phase)[..., None] * frames[:, None, None, :, 2]
    )
    orders = windows["orders"]
    spacing = np.array([0, *(pattern.spacing for pattern in plant.patterns[1:])])
    groups = 0.5 * windows["needle_counts"]
    stem_span = (groups - 1) * spacing[orders] + 0.070
    stations = np.linspace(-0.43, 0.43, teeth)
    stagger = 0.10 * np.cos(phase) + rng.uniform(-0.26, 0.26, shape) / teeth
    centres = (stations + stagger) * stem_span[:, None, None]
    width = 0.82 * stem_span / teeth
    along = centres[..., None] + width[:, None, None, None] * [-0.50, -0.34, 0.88, 0.44]
    sweep = 0.41 + 0.59 * np.cos(0.8 * stations)
    projection = reach * rng.uniform(0.61, 1.13, shape) * sweep
    out = projection[..., None] * [0.015, 0.46, 1.0, 0.29]
    points = (
        windows["origins"][:, None, None, None, :]
        + along[..., None] * frames[:, None, None, None, :, 1]
        + out[..., None] * radial[..., None, :]
    )
    offsets = np.arange(len(points) * planes * teeth, dtype=np.int32) * 4
    faces = np.array([[0, 1, 3], [1, 2, 3]], dtype=np.int32)
    return points.reshape(-1, 3), (faces + offsets[:, None, None]).reshape(-1, 3)
