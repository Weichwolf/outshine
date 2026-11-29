"""Fit a pinhole projection to four named stars in the dated Orion mosaic."""

from datetime import datetime
from pathlib import Path

import numpy as np
from outshine.rendering.water_reflection import camera_axes
from outshine.world.celestial import celestial_bodies
from outshine.world.scene import direction
from outshine.world.stars import hipparcos_catalog, stellar_directions
from PIL import Image
from scipy.optimize import least_squares

HIPS = {
    "Betelgeuse": 27989,
    "Bellatrix": 25336,
    "Saiph": 27366,
    "Rigel": 24436,
    "Alnitak": 26727,
    "Alnilam": 26311,
    "Mintaka": 25930,
}
POINTS = [
    (499, 165),
    (767, 301),
    (350, 809),
    (668, 862),
    (512, 550),
    (563, 538),
    (613, 518),
]
OBSERVER = (47.651794550017924, 6.846655009920635, 369)
UTC = datetime.fromisoformat("2013-02-13T21:40:03Z")


def solve(path):
    image = np.asarray(Image.open(path).convert("RGB"), dtype=float)
    height, width = image.shape[:2]
    observed = []
    for x, y in POINTS:
        cut = image[y - 3 : y + 4, x - 3 : x + 4].max(axis=2)
        row, col = np.unravel_index(np.argmax(cut), cut.shape)
        observed.append([x - 3 + col + 0.5, y - 3 + row + 0.5])
    observed = np.array(observed)
    catalogue = hipparcos_catalog()
    stars = catalogue[np.searchsorted(catalogue["hip"], list(HIPS.values()))]
    sky = celestial_bodies(*OBSERVER, UTC)
    rays = stellar_directions(sky.astrom, stars)
    centre = rays[:4].mean(axis=0)
    initial_azimuth = np.rad2deg(np.arctan2(centre[0], centre[1])) % 360
    initial_pitch = np.rad2deg(np.arcsin(centre[2] / np.linalg.norm(centre)))

    def project(parameters):
        azimuth, pitch, roll, log_focal = parameters
        focal = np.exp(log_focal)
        view = direction(azimuth, pitch)
        right, up = camera_axes(view)
        c, s = np.cos(np.deg2rad(roll)), np.sin(np.deg2rad(roll))
        x, y = rays @ right, -(rays @ up)
        rotated = np.column_stack((x * c - y * s, x * s + y * c))
        return np.array([width, height]) / 2 + focal * rotated / (rays @ view)[:, None]

    fit = least_squares(
        lambda p: (project(p)[:4] - observed[:4]).ravel(),
        (initial_azimuth, initial_pitch, 0.0, np.log(2000)),
    )
    predicted = project(fit.x)
    azimuth, pitch, roll, log_focal = fit.x
    focal = np.exp(log_focal)
    print(
        "camera",
        azimuth,
        pitch,
        roll,
        focal,
        "fov",
        2 * np.rad2deg(np.arctan(height / (2 * focal))),
    )
    for name, xy, exact in zip(HIPS, observed, predicted, strict=True):
        print(name, xy, exact, np.linalg.norm(exact - xy))
    return fit.x


if __name__ == "__main__":
    solve(Path(__file__).with_name("bresson-orion.jpg"))
