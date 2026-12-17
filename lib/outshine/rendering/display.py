"""Shared SDR display calibration for Outshine and Blender research frames."""

from pathlib import Path

import numpy as np

from outshine.colour import V_LUMA

DISPLAY_VIEW = "AgX"
DISPLAY_LOOK = "AgX - Medium High Contrast"
DISPLAY_EXPOSURE_EV = 1.0
DISPLAY_LUT_VERSION = "agx-medium-high-1"
DISPLAY_LUT_SIDE = 512
DISPLAY_LUT = Path(__file__).with_name("data") / (DISPLAY_LUT_VERSION + ".rgba16f")

# Extra gain and half-gain luminance in camera-linear Rec. 709, before AgX.
# Each term adds a bounded g*k*Y/(k+Y) to luminance, preserving black and order.
DAYLIGHT_BANDS = ((7.0, 0.003), (0.7, 0.25))


def daylight_weight(sun_up):
    """Fade the daylight response in over the first twelve degrees above the horizon."""
    t = min(1.0, max(0.0, float(sun_up) / 0.208))
    return t * t * (3 - 2 * t)


def daylight_rgb(rgb, exposure_ev, daylight):
    """Scale all channels together. The view transform still owns exposure."""
    if not daylight:
        return rgb
    y = np.maximum(rgb @ V_LUMA.astype(np.float32), 0) * 2.0**exposure_ev
    gain = sum(g / (1 + y / knee) for g, knee in DAYLIGHT_BANDS)
    return rgb * (1 + daylight * gain[..., None])


def display_parameters(exposure_ev, *, lookup=False, daylight=0.0):
    parameters = {
        "view_transform": DISPLAY_VIEW,
        "look": DISPLAY_LOOK,
        "exposure_ev": exposure_ev,
    }
    if lookup:
        parameters["lut"] = DISPLAY_LUT_VERSION
    if daylight:
        parameters["daylight_response"] = {"weight": daylight, "bands": DAYLIGHT_BANDS}
    return parameters
