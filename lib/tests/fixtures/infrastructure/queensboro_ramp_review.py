"""Replay the two directed Queensboro ground-to-deck routes from pinned tiles."""

import argparse
import json
from pathlib import Path

from .route_review import HERE, _assemble

CASE = {"at": [40.75294, -73.94538], "radius_m": 406}
DIRECTIONS = {1989246272: False, 329472902: True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    args = parser.parse_args()
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        source["url"]: source["sha256"]
        for group in catalog["sources"].values()
        for source in group
    }
    _, world = _assemble(
        CASE, catalog["source_snapshot"], pins, args.cache, automatic_overpasses=True
    )
    routes = {
        ramp.ground_tags["id"]: ramp for ramp in world.architecture.ground_deck_ramps
    }
    if {way: ramp.toward_deck for way, ramp in routes.items()} != DIRECTIONS:
        raise ValueError(
            "Both directed approaches must be accepted by the scene builder"
        )
    print(
        json.dumps(
            [
                {
                    "way": way,
                    "toward_deck": ramp.toward_deck,
                    "ground_approach_m": round(ramp.starter.length, 3),
                    "ramp_m": round(ramp.connection.road.axes[0].length, 3),
                }
                for way, ramp in sorted(routes.items())
            ]
        )
    )


if __name__ == "__main__":
    main()
