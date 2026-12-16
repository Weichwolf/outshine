"""Fit a shared rail formation above a pinned pedestrian tunnel."""

import argparse
import json
import time
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.rail_ballast import fit_shared_ballast
from outshine.architecture.transport.rail_parameters import BALLAST_WIDTH
from outshine.terrain.lattice import terrain_height
from outshine.world.mesh import assemble
from outshine.world.sources import LocalScene

CATALOG = (
    Path(__file__).resolve().parents[2] / "tests/fixtures/infrastructure/cases.json"
)


def formation_domain(lines, window, tunnel):
    focus = tunnel.footprint.buffer(3 * BALLAST_WIDTH)
    candidates = [
        part
        for line in lines
        if line.intersects(focus)
        for part in shapely.get_parts(line.intersection(window))
        if part.geom_type == "LineString" and part.length >= BALLAST_WIDTH
    ]
    bed = shapely.union_all(
        shapely.buffer(
            candidates, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        ),
        grid_size=1e-6,
    )
    members = [
        (area, [line for line in candidates if line.difference(area).length <= 1e-5])
        for area in shapely.get_parts(bed)
        if area.intersects(tunnel.footprint)
    ]
    if not members:
        raise ValueError("no mapped rail formation crosses this tunnel")
    outline, courses = max(members, key=lambda group: len(group[1]))
    if len(courses) < 2:
        raise ValueError("the window must contain a shared railway formation")
    return outline, courses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case_id")
    parser.add_argument("--window", nargs=4, type=float, required=True)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalog = json.loads(CATALOG.read_text())
    cases = {
        case["id"]: case for case in catalog["cases"] if case["split"] == "development"
    }
    if args.case_id not in cases:
        parser.error("choose a pinned development case")
    case = cases[args.case_id]
    pins = {
        item["url"]: item["sha256"]
        for entries in catalog["sources"].values()
        for item in entries
    }
    latitude, longitude = case["at"]
    radius = case["radius_m"]
    west, south, east, north = args.window
    if not (-radius <= west < east <= radius and -radius <= south < north <= radius):
        parser.error("the window must be nonempty and inside the pinned crop")
    source = LocalScene(
        {"latitude": latitude, "longitude": longitude},
        catalog["source_snapshot"],
        args.cache,
        radius,
        pins=pins,
    )
    if any(item.get("sha256") != pins.get(item["url"]) for item in source.receipts):
        raise ValueError("source bytes differ from the pinned development case")
    world = assemble(source, radius)
    if (
        len(world.architecture.pedestrian_tunnels) != 1
        or world.support.terrain_lattice is None
    ):
        parser.error(
            "the case must have one solved pedestrian tunnel and a terrain lattice"
        )
    [passage] = world.architecture.pedestrian_tunnels
    outline, courses = formation_domain(
        source.surface_rail_lines, shapely.box(*args.window), passage.bore
    )
    began = time.perf_counter()
    product, report = fit_shared_ballast(
        outline,
        courses,
        lambda xy: terrain_height(world.support.terrain_lattice, xy),
        (passage.bore,),
    )
    print(
        json.dumps(
            report | {"fit_seconds": time.perf_counter() - began}, sort_keys=True
        )
    )
    np.savez(
        args.output,
        vertices=product.vertices,
        faces=product.triangles,
        footprint=np.frombuffer(shapely.to_wkb(outline), np.uint8),
        **{f"axis_{i}": np.asarray(line.coords) for i, line in enumerate(courses)},
    )


if __name__ == "__main__":
    main()
