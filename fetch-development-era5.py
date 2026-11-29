"""Acquire canonical ERA5 UTC development receipts for the 2025 weather sweep."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

from lib.tests.fixtures.weather.catalog import load_anchors

FIELDS = (
    "temperature_2m",
    "dew_point_2m",
    "cloud_cover",
    "cloud_cover_low",
    "cloud_cover_mid",
    "cloud_cover_high",
    "precipitation",
    "rain",
    "snowfall",
    "wind_speed_10m",
    "wind_direction_10m",
)
START = datetime(2025, 1, 1)
TIMES = [
    (START + timedelta(hours=i)).isoformat(timespec="minutes") for i in range(8760)
]


def request(url):
    for delay in (1, 4, None):
        try:
            with urlopen(url, timeout=60) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in {500, 502, 503, 504} or delay is None:
                raise ValueError(
                    f"Weather provider HTTP {error.code}: {error.read().decode(errors='replace')}"
                ) from error
        except URLError:
            if delay is None:
                raise
        sleep(delay)


def validate(site, snapshot):
    if snapshot["utc_offset_seconds"] != 0:
        raise ValueError(f"{site}: expected UTC")
    hourly = snapshot["hourly"]
    if hourly["time"] != TIMES or any(
        len(hourly[field]) != len(TIMES) or None in hourly[field] for field in FIELDS
    ):
        raise ValueError(f"{site}: incomplete hourly evidence")


def fetch(group, root):
    options = {
        key: ",".join(str(site[key]) for site in group)
        for key in ("latitude", "longitude")
    }
    options.update(
        start_date="2025-01-01",
        end_date="2025-12-31",
        models="era5",
        hourly=",".join(FIELDS),
        wind_speed_unit="ms",
        timezone="GMT",
    )
    url = "https://archive-api.open-meteo.com/v1/archive?" + urlencode(options)
    snapshots = request(url)
    if isinstance(snapshots, dict):
        snapshots = [snapshots]
    for site, snapshot in zip(group, snapshots, strict=True):
        site_id = site["id"]
        validate(site_id, snapshot)
        snapshot.pop("generationtime_ms", None)
        snapshot["source"] = url
        encoded = (
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode()
        path = root / f"{site_id}.json"
        temporary = path.with_suffix(".tmp")
        temporary.write_bytes(encoded)
        temporary.replace(path)
    print(f"Fetched {len(group)} sites through {group[-1]['id']}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path("build/weather-receipts/2025")
    )
    parser.add_argument("--limit", type=int)
    parser.add_argument("--workers", type=int, default=2)
    args = parser.parse_args()
    sites = load_anchors("development")
    args.root.mkdir(parents=True, exist_ok=True)
    per_continent = {}
    counts = {}
    for site in sorted(sites.values(), key=lambda row: row["id"]):
        continent = site["continent"]
        waiting = per_continent.setdefault(continent, [])
        counts.setdefault(continent, 0)
        if (args.root / f"{site['id']}.json").is_file():
            counts[continent] += 1
        else:
            waiting.append(site)
    pending = []
    while any(per_continent.values()):
        eligible = (
            continent for continent, remaining in per_continent.items() if remaining
        )
        continent = min(eligible, key=lambda key: (counts[key], key))
        pending.append(per_continent[continent].pop(0))
        counts[continent] += 1
    if args.limit is not None:
        pending = pending[: args.limit]
    group_size = 6
    groups = [pending[i : i + group_size] for i in range(0, len(pending), group_size)]
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        for _ in executor.map(lambda group: fetch(group, args.root), groups):
            pass
    manifest = {}
    for site_id in sorted(sites):
        path = args.root / f"{site_id}.json"
        if not path.exists():
            continue
        payload = path.read_bytes()
        snapshot = json.loads(payload)
        validate(site_id, snapshot)
        manifest[site_id] = {
            "sha256": sha256(payload).hexdigest(),
            "source": snapshot["source"],
            "latitude": snapshot["latitude"],
            "longitude": snapshot["longitude"],
            "elevation_m": snapshot["elevation"],
        }
    (args.root.parent / "development-2025-manifest.json").write_text(
        json.dumps({"model": "ERA5", "year": 2025, "sites": manifest}, indent=2) + "\n"
    )
    print(f"Verified {len(manifest)}/{len(sites)} annual receipts")


if __name__ == "__main__":
    main()
