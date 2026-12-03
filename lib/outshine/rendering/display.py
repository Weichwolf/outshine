"""Shared SDR display calibration for Outshine and Blender research frames."""

from pathlib import Path

DISPLAY_VIEW = "AgX"
DISPLAY_LOOK = "AgX - Medium High Contrast"
DISPLAY_EXPOSURE_EV = 1.0
DISPLAY_LUT_VERSION = "agx-medium-high-1"
DISPLAY_LUT_SIDE = 512
DISPLAY_LUT = Path(__file__).with_name("data") / (DISPLAY_LUT_VERSION + ".rgba16f")


def display_parameters(exposure_ev, *, lookup=False):
    parameters = {
        "view_transform": DISPLAY_VIEW,
        "look": DISPLAY_LOOK,
        "exposure_ev": exposure_ev,
    }
    if lookup:
        parameters["lut"] = DISPLAY_LUT_VERSION
    return parameters
