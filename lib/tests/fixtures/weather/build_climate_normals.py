"""Pack NASA POWER's 2001–2020 monthly meteorology for offline generation."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import numpy as np
from outshine.weather.climate_normals import (
    CLIMATE_NORMALS_PATH,
    CLIMATE_NORMALS_URL,
    GRID_SHAPE,
    SURFACE_HEIGHT_PATH,
    SURFACE_HEIGHT_URL,
)

POWER_FIELDS = ("PRECTOTCORR", "T2M", "T2M_MIN_AVG", "T2M_MAX_AVG")
MONTH_MIDDLE_DAY = np.array((15, 45, 74, 105, 135, 166, 196, 227, 258, 288, 319, 349))
SURFACE_SOURCE_SHA256 = "64e8820c2ebb97b38b1d4fc6263c159b49a53fae840326e55459734f8661e953"


def retrieve(path):
    with urlopen(f"{CLIMATE_NORMALS_URL}/{path}", timeout=30) as response:
        return response.read()


def field(metadata, name, index):
    from numcodecs import get_codec

    spec = metadata[f"{name}/.zarray"]
    shape = spec["chunks"]
    chunk = ".".join(map(str, (index, *([0] * (len(shape) - 1)))))
    payload = retrieve(f"{name}/{chunk}")
    decoded = get_codec(spec["compressor"]).decode(payload)
    axis = np.frombuffer(decoded, dtype=spec["dtype"])
    for transform in reversed(spec["filters"] or ()):
        axis = get_codec(transform).decode(axis)
    return axis.reshape(shape), sha256(payload).hexdigest()


def extraterrestrial_radiation(latitudes):
    """FAO-56 monthly midpoint approximation in equivalent mm/day."""
    annual = 2 * np.pi * MONTH_MIDDLE_DAY[:, None, None] / 365
    earth_sun = 1 + 0.033 * np.cos(annual)
    declination = 0.409 * np.sin(annual - 1.39)
    latitude = np.deg2rad(np.clip(latitudes, -89.999, 89.999))[None, :, None]
    sunset = np.arccos(np.clip(-np.tan(latitude) * np.tan(declination), -1, 1))
    illumination = (
        sunset * np.sin(latitude) * np.sin(declination)
        + np.cos(latitude) * np.cos(declination) * np.sin(sunset)
    )
    return 0.408 * (24 * 60 / np.pi) * 0.0820 * earth_sun * np.maximum(illumination, 0)


def pack_rates(rates):
    return np.rint(40 * np.log1p(rates)).astype(np.uint8)


def build(output):
    manifest = retrieve(".zmetadata")
    metadata = json.loads(manifest)["metadata"]
    attributes = metadata[".zattrs"]
    dates = (attributes["time_coverage_start"], attributes["time_coverage_end"])
    if tuple(date[:10] for date in dates) != ("2001-01-01", "2020-12-31"):
        raise ValueError(f"Unexpected NASA POWER climatology period {dates}")

    latitudes, _ = field(metadata, "lat", 0)
    longitudes, _ = field(metadata, "lon", 0)
    months, _ = field(metadata, "time", 0)
    np.testing.assert_allclose(latitudes, np.arange(-90, 90.5, 0.5), rtol=0, atol=1e-8)
    np.testing.assert_allclose(longitudes, np.arange(-180, 180, 0.625), rtol=0, atol=1e-8)
    indices = [int(np.flatnonzero(months == month)[0]) for month in range(1, 13)]
    tasks = [(name, index) for name in POWER_FIELDS for index in indices]
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda job: field(metadata, *job), tasks))
    payloads, digests = zip(*results, strict=True)
    climate = np.concatenate(payloads).reshape(4, 12, len(latitudes), len(longitudes))
    precip, temp, low, high = climate
    if not np.isfinite(climate).all() or precip.min() < 0 or np.max(np.abs(temp)) >= 85:
        raise ValueError("NASA POWER inputs fall outside the packed climate range")
    demand = 0.0023 * np.maximum(temp + 17.8, 0) * np.sqrt(np.maximum(high - low, 0))
    demand *= extraterrestrial_radiation(latitudes)
    if max(precip.max(), demand.max()) >= np.expm1(255 / 40):
        raise ValueError("NASA POWER water flux cannot be packed")
    provenance = {
        "source": CLIMATE_NORMALS_URL,
        "license": "https://nasa-power.s3.us-west-2.amazonaws.com/LICENSE.txt",
        "period": dates,
        "source_metadata_sha256": sha256(manifest).hexdigest(),
        "source_chunk_sha256": {
            name: list(digests[i * 12:(i + 1) * 12]) for i, name in enumerate(POWER_FIELDS)
        },
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".power-normals-", dir=output.parent) as directory:
        packed = Path(directory) / "normals.npz"
        recipe = packed.with_suffix(".json")
        np.savez_compressed(
            packed,
            precipitation=pack_rates(precip), demand=pack_rates(demand),
            temperature=np.rint(1.5 * temp).astype(np.int8),
        )
        provenance["sha256"] = sha256(packed.read_bytes()).hexdigest()
        recipe.write_text(json.dumps(provenance, indent=2) + "\n")
        packed.replace(output)
        recipe.replace(output.with_suffix(".json"))


def build_surface_height(output):
    import rasterio

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".merra2-surface-", dir=output.parent) as directory:
        source = Path(directory) / "surface.nc4"
        with urlopen(SURFACE_HEIGHT_URL, timeout=30) as response:
            payload = response.read()
        if sha256(payload).hexdigest() != SURFACE_SOURCE_SHA256:
            raise ValueError("MERRA-2 surface geopotential source changed")
        source.write_bytes(payload)
        with rasterio.open(f'NETCDF:"{source}":PHIS') as raster:
            transform = raster.transform
            np.testing.assert_allclose(
                (transform.c + transform.a / 2, transform.f + transform.e / 2, transform.a, transform.e),
                (-180., 90., 0.625, -0.5), rtol=0, atol=1e-8,
            )
            geopotential = raster.read(1)
        # GeoTIFF-style row order runs north to south. The weather grid starts at -90°.
        height = geopotential[::-1] / 9.80665
        if height.shape != GRID_SHAPE[1:] or not ((-500 <= height) & (height < 9000)).all():
            raise ValueError("Unexpected MERRA-2 surface geopotential")
        packed = Path(directory) / "height.npz"
        np.savez_compressed(packed, height_m=np.rint(height).astype("<i2"))
        provenance = {
            "source": SURFACE_HEIGHT_URL,
            "doi": "10.5067/ME5QX6Q5IGGU",
            "source_sha256": SURFACE_SOURCE_SHA256,
            "variable": "PHIS",
            "gravity_m_s2": 9.80665,
            "stored_units": "m",
            "sha256": sha256(packed.read_bytes()).hexdigest(),
        }
        recipe = packed.with_suffix(".json")
        recipe.write_text(json.dumps(provenance, indent=2) + "\n")
        packed.replace(output)
        recipe.replace(output.with_suffix(".json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--surface-height", action="store_true")
    args = parser.parse_args()
    if args.surface_height:
        build_surface_height(args.output or SURFACE_HEIGHT_PATH)
    else:
        build(args.output or CLIMATE_NORMALS_PATH)
