"""Catalogued Hipparcos stars in the observer's east/north/up frame."""

from functools import lru_cache
from pathlib import Path

import erfa
import numpy as np

CATALOG = Path(__file__).with_name("data") / "hipparcos_vmag75_v1.csv.gz"
HIPPARCOS_EPOCH = 1991.25
CATALOG_FIELDS = (
    ("hip", "i4"),
    ("ra", "f8"),
    ("dec", "f8"),
    ("pm_ra", "f8"),
    ("pm_dec", "f8"),
    ("parallax", "f8"),
    ("magnitude", "f8"),
    ("bv", "f8"),
)


@lru_cache(maxsize=1)
def hipparcos_catalog():
    entries = np.loadtxt(CATALOG, delimiter=",", skiprows=1, dtype=list(CATALOG_FIELDS))
    entries.flags.writeable = False
    return entries


def stellar_directions(astrom, entries):
    """Topocentric airless directions from J1991.25 ICRS astrometry."""
    ra = np.deg2rad(entries["ra"])
    dec = np.deg2rad(entries["dec"])
    mas_to_rad = np.deg2rad(1 / 3_600_000)
    # Hipparcos stores mu_alpha*cos(delta). ERFA expects d(alpha)/dt.
    pm_ra = mas_to_rad * entries["pm_ra"] / np.cos(dec)
    pm_dec = mas_to_rad * entries["pm_dec"]
    parallax = np.maximum(entries["parallax"], 0.0) / 1_000
    # atciq's pmt is the proper-motion interval, normally from J2000.0.
    shifted = astrom.copy()
    shifted["pmt"] += 2000.0 - HIPPARCOS_EPOCH
    ri, di = erfa.atciq(ra, dec, pm_ra, pm_dec, parallax, 0.0, shifted)
    azimuth, zenith, *_ = erfa.atioq(ri, di, astrom)
    return erfa.s2c(np.pi / 2 - azimuth, np.pi / 2 - zenith)
