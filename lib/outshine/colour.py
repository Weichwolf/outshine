"""Relative luminance for scene-linear sRGB across generators and backends."""

import numpy as np

V_LUMA = np.array([0.2126, 0.7152, 0.0722])
V_LUMA.setflags(write=False)
