"""Run the production Sun, Moon and star transforms over the development year."""

import argparse
import hashlib
import json
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
from outshine.world.celestial import celestial_bodies
from outshine.world.stars import hipparcos_catalog, stellar_directions

from .catalog import HOLDOUTS, PILOT, load_anchors, load_sites

HEIGHTS = PILOT.with_name("annual-observer-elevations.json")
DE440S_SHA256 = "c1c7feeab882263fc493a9d5a5b2ddd71b54826cdf65d8d17a76126b260a49f2"
STAR_IDS = (11767, 30438, 32349, 60718, 69673, 71683, 91262)
STEP_LIMIT_DEG = (16, 17, 15.1)
DE440S_LIMIT_ARCSEC = {"sun": 2, "moon": 10}
LEVELS_DEG = (0, -6, -12, -18)
BODIES = ("sun", "moon", "stars")
HOUR = timedelta(hours=1)


def observers():
    document = json.loads(HEIGHTS.read_text())
    if document["version"] != 1:
        raise ValueError("unsupported annual observer elevation manifest")
    height = document["elevation_m"]
    sites = load_anchors("development")
    pilot = load_sites()
    aurora = json.loads(PILOT.with_name("aurora-events.json").read_text())["sites"]
    for site_id, site in sorted(sites.items()):
        source = site["source"]
        if source == "weather-pilot":
            altitude = pilot[site_id]["cases"][0]["camera_altitude_m"]
        elif source == "aurora":
            altitude = aurora[site_id]["height_m"]
        elif source == "ncei-isd":
            altitude = site["station_elevation_m"]
        else:
            altitude = height[site_id]
        yield site_id, (site["latitude"], site["longitude"], altitude)


def angular_difference(a, b):
    return np.rad2deg(
        np.arctan2(np.linalg.norm(np.cross(a, b), axis=-1), np.sum(a * b, axis=-1))
    )


def verify_series(site_id, latitude, directions, diameter, phase, sun_elevation):
    norms = np.linalg.norm(directions, axis=-1)
    if not np.allclose(norms, 1, atol=1e-12, rtol=0):
        raise ValueError(f"{site_id} has non-unit or nonfinite directions")
    hourly_step = angular_difference(directions[1:], directions[:-1])
    maxima = (
        float(hourly_step[:, 0].max()),
        float(hourly_step[:, 1].max()),
        float(hourly_step[:, 2:].max()),
    )
    for body, maximum, limit in zip(BODIES, maxima, STEP_LIMIT_DEG, strict=True):
        if maximum > limit:
            raise ValueError(f"{site_id} {body} moved {maximum:.5f} degrees in an hour")
    if not (
        np.isfinite(phase).all()
        and 0 <= phase.min() < 0.005
        and 0.995 < phase.max() <= 1
    ):
        raise ValueError(f"{site_id} lunar phase missed the annual bounds")
    if np.abs(np.diff(phase)).max() > 0.008:
        raise ValueError(f"{site_id} has a discontinuous lunar phase")
    for body, disk, lower, upper in zip(
        BODIES[:2], diameter.T, (0.51, 0.47), (0.55, 0.59), strict=True
    ):
        if not (np.isfinite(disk).all() and lower < disk.min() <= disk.max() < upper):
            raise ValueError(f"{site_id} {body} disk outside the apparent size bounds")
    days = (sun_elevation[1:-1].reshape(-1, 24) > 0).sum(axis=1)
    if abs(latitude) <= 2 and (days.min() < 11 or days.max() > 13):
        raise ValueError(f"{site_id} missed the near-equatorial daylight range")
    if abs(latitude) >= 70 and (days.min() != 0 or days.max() != 24):
        raise ValueError(f"{site_id} missed polar day or polar night")
    return {
        "largest_hourly_step_deg": dict(zip(BODIES, maxima, strict=True)),
        "largest_first_boundary_step_deg": float(hourly_step[0].max()),
        "largest_last_boundary_step_deg": float(hourly_step[-1].max()),
        "lunar_phase_range": [float(phase.min()), float(phase.max())],
        "solar_diameter_deg": [
            float(diameter[:, 0].min()),
            float(diameter[:, 0].max()),
        ],
        "lunar_diameter_deg": [
            float(diameter[:, 1].min()),
            float(diameter[:, 1].max()),
        ],
        "days_all_hours_sun_up": int((days == 24).sum()),
        "days_all_hours_sun_down": int((days == 0).sum()),
    }


def sunrise_brackets(observer, start, elevation):
    results = {}
    for level in LEVELS_DEG:
        crossings = np.flatnonzero(
            (elevation[:-1] >= level) != (elevation[1:] >= level)
        )
        edges = []
        for index in sorted(set(crossings[:1]) | set(crossings[-1:])):
            lo = start + int(index) * HOUR
            hi = lo + HOUR
            initially_above = elevation[index] >= level
            for _ in range(6):
                midpoint = lo + (hi - lo) / 2
                direction = celestial_bodies(*observer, midpoint).sun.direction
                altitude = np.rad2deg(np.arcsin(direction[2]))
                if (altitude >= level) == initially_above:
                    lo = midpoint
                else:
                    hi = midpoint
            edges.append([lo.isoformat(), hi.isoformat()])
        results[str(level)] = {
            "crossing_count": len(crossings),
            "first_and_last": edges,
        }
    return results


def compare_de440(observer, times, directions, kernel):
    from astropy import units
    from astropy.coordinates import (
        AltAz,
        EarthLocation,
        get_body,
        solar_system_ephemeris,
    )
    from astropy.time import Time
    from astropy.utils import iers

    iers.conf.auto_download = False
    latitude, longitude, height = observer
    location = EarthLocation.from_geodetic(longitude, latitude, height)
    when = Time(times)
    # Match the airless rendering convention, including its UTC approximation.
    when.delta_ut1_utc = 0
    frame = AltAz(obstime=when, location=location, pressure=0 * units.hPa)
    errors = {}
    # Use the same kernel for body positions and the observer's Earth barycentre.
    with solar_system_ephemeris.set(kernel):
        for column, name in enumerate(BODIES[:2]):
            observed = get_body(name, when, location).transform_to(frame)
            altitude, azimuth = observed.alt.rad, observed.az.rad
            horizontal = np.cos(altitude)
            enu = np.stack(
                (
                    horizontal * np.sin(azimuth),
                    horizontal * np.cos(azimuth),
                    np.sin(altitude),
                ),
                axis=-1,
            )
            errors[name] = float(
                3600 * angular_difference(enu, directions[:, column]).max()
            )
    return errors


def check_observer(request):
    site_id, observer, year, kernel = request
    catalogue = hipparcos_catalog()
    stars = catalogue[np.isin(catalogue["hip"], STAR_IDS)]
    if len(stars) != len(STAR_IDS):
        raise ValueError("missing annual sweep stars in Hipparcos subset")
    first = datetime(year, 1, 1, tzinfo=UTC)
    stop = datetime(year + 1, 1, 1, tzinfo=UTC)
    hours = (stop - first).days * 24
    start = first - HOUR
    times = [start + index * HOUR for index in range(hours + 2)]
    directions = np.empty((len(times), 2 + len(stars), 3))
    diameter = np.empty((len(times), 2))
    phase = np.empty(len(times))
    for index, time in enumerate(times):
        state = celestial_bodies(*observer, time)
        directions[index, 0] = state.sun.direction
        directions[index, 1] = state.moon.direction
        directions[index, 2:] = stellar_directions(state.astrom, stars)
        diameter[index] = 2 * np.rad2deg(
            [state.sun.angular_radius_rad, state.moon.angular_radius_rad]
        )
        phase[index] = state.lunar_illuminated_fraction
    sun_elevation = np.rad2deg(np.arcsin(np.clip(directions[:, 0, 2], -1, 1)))
    result = verify_series(
        site_id, observer[0], directions, diameter, phase, sun_elevation
    )
    result["hourly_samples"] = hours
    result["observer"] = observer
    result["solar_elevation_deg"] = [
        float(sun_elevation[1:-1].min()),
        float(sun_elevation[1:-1].max()),
    ]
    result["solar_horizon_and_twilight"] = sunrise_brackets(
        observer, start, sun_elevation
    )
    if kernel:
        # Rotate UTC through the sampled dates as longitude and season vary.
        longitude_hour = round((observer[1] % 360) / 15)
        indices = np.arange(1 + longitude_hour, len(times) - 1, 31 * 24 + 5)
        errors = compare_de440(
            observer, [times[index] for index in indices], directions[indices], kernel
        )
        result["de440s_directions"] = {
            "timestamps": len(indices),
            "largest_error_arcsec": errors,
        }
    return site_id, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--site", action="append", help="Development site ID to include"
    )
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--de440s", type=Path, help="Optional pinned JPL kernel for Astropy"
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    elevation_sites = dict(observers())
    if args.site and (missing := set(args.site) - elevation_sites.keys()):
        parser.error(f"unknown development sites {', '.join(sorted(missing))}")
    if args.workers < 1:
        parser.error("--workers must be positive")
    kernel = None
    if args.de440s is not None:
        with args.de440s.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != DE440S_SHA256:
            parser.error("DE440s kernel SHA-256 does not match the pinned file")
        kernel = str(args.de440s.resolve())
    year = json.loads(HOLDOUTS.read_text())["reference_year"]
    requests = [
        (site_id, observer, year, kernel)
        for site_id, observer in elevation_sites.items()
        if not args.site or site_id in args.site
    ]
    sites = {}
    with ProcessPoolExecutor(max_workers=args.workers) as workers:
        for site_id, result in workers.map(check_observer, requests):
            sites[site_id] = result
            if len(sites) % 20 == 0 or len(sites) == len(requests):
                print(
                    f"Annual celestial sweep {len(sites)}/{len(requests)}", flush=True
                )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(
            {
                "reference_year": year,
                "hipparcos_ids": STAR_IDS,
                "de440s_limit_arcsec": DE440S_LIMIT_ARCSEC if kernel else None,
                "sites": sites,
            },
            indent=2,
        )
        + "\n"
    )
    if kernel:
        outliers = [
            f"{site_id} {body} {error:.3f} arcseconds"
            for site_id, site in sites.items()
            for body, error in site["de440s_directions"]["largest_error_arcsec"].items()
            if error > DE440S_LIMIT_ARCSEC[body]
        ]
        if outliers:
            raise SystemExit("DE440s limits exceeded at " + ", ".join(outliers))


if __name__ == "__main__":
    main()
