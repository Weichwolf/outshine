"""Replay the source-pinned Howrah profile through the production planner."""

import argparse
import json
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.bridgehead_fit import plan_water_bridgeheads
from outshine.architecture.transport.bridges import plan_water_crossings
from outshine.architecture.transport.deck_clearance import SLAB_DEPTH
from outshine.architecture.transport.heights import _face_gradients
from outshine.architecture.transport.passage_pavement import MAXIMUM_GRADE
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.surface_overlay import face_height, surface_overlay
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from outshine.world.sources import LocalScene

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "infrastructure"


def load_case(source_cache, *, radius=None):
    catalog = json.loads((FIXTURES / "cases.json").read_text())
    fixture = json.loads((FIXTURES / "howrah-cantilever.json").read_text())
    (case,) = (case for case in catalog["cases"] if case["id"] in fixture["cases"])
    recipe = fixture["bridgehead_fit"]
    lat, lon = case["at"]
    pins = {
        row["url"]: row["sha256"]
        for rows in catalog["sources"].values()
        for row in rows
    }
    radius = recipe["radius_m"] if radius is None else radius
    source = LocalScene(
        {"latitude": lat, "longitude": lon},
        catalog["source_snapshot"],
        source_cache,
        radius,
        pins=pins,
        water_bridge_profiles=fixture["water_bridge_profiles"],
    )
    if any(pins.get(row["url"]) != row["sha256"] for row in source.receipts):
        raise ValueError("Howrah replay requires pinned source data")
    extent = shapely.box(-radius, -radius, radius, radius)
    water = shapely.union_all(
        [shape for layer, shape, _ in source.features if layer == "water"]
    )
    (crossing,) = (
        item
        for item in plan_water_crossings(
            source.features,
            extent,
            water,
            source.covered_height,
            profiles=source.water_bridge_profiles,
        )
        if item.cantilever is not None
    )
    return source, radius, crossing, recipe["expected_lower_way_ids"]


def _surface_area(vertices, triangles):
    faces = vertices[triangles]
    normals = np.cross(faces[:, 1] - faces[:, 0], faces[:, 2] - faces[:, 0])
    return 0.5 * np.linalg.norm(normals, axis=1).sum()


def _verify_clearance(world, floor, footprint, clearance):
    faces = floor.vertices[floor.triangles]
    overlap = shapely.intersection(shapely.polygons(faces[:, :, :2]), footprint)
    parts, owners = shapely.get_parts(overlap, return_index=True)
    valid = shapely.area(parts) > 1e-9
    points, triangles = project_triangles(parts[valid], faces[owners[valid]])
    if not len(triangles):
        raise ValueError("clearance footprint is missing its road floor")
    points[:, 2] += 1e-6
    swept = ClearanceCut(points[triangles], clearance - 1e-6)
    low, high = np.asarray(footprint.bounds).reshape(2, 2)
    for material, (vertices, faces) in world.items():
        vertices, faces = np.asarray(vertices), np.asarray(faces)
        xy = vertices[faces, :2]
        near = (xy.max(axis=1) >= low).all(axis=1) & (xy.min(axis=1) <= high).all(
            axis=1
        )
        faces = faces[near]
        remaining = swept.subtract(vertices, faces)
        if _surface_area(vertices, faces) - _surface_area(*remaining) > 1e-6:
            raise ValueError(f"{material!r} obstructs the {clearance:g} m opening")


def _verify_treads(world, extent, walk):
    treads = tuple(
        (stair.sections[:-1].mean(axis=1) + stair.sections[1:].mean(axis=1)) / 2
        for stair in walk.stairs
    )
    for xy, stair in zip(treads, walk.stairs, strict=True):
        visible = shapely.intersects_xy(extent, *xy.T)
        if not visible.any():
            continue
        floor = indexed_surface_elevations(
            tuple(np.asarray(a) for a in world[stair.material])
        )
        if not np.allclose(
            floor(xy[visible]), stair.heights[visible], atol=2e-6, rtol=0
        ):
            raise ValueError("the assembled world has a missing or obstructed tread")


def _ramp_grade(walk, world, extent):
    mesh = walk.ramp.upper_contact
    gradient = _face_gradients(
        mesh.vertices[:, :2], mesh.triangles, mesh.vertices[:, 2]
    )
    grade = np.linalg.norm(gradient, axis=1).max()
    if grade > MAXIMUM_GRADE + 1e-8:
        raise ValueError("ground connection exceeds the walkway grade")
    if world is not None:
        centres = mesh.vertices[mesh.triangles].mean(axis=1)
        visible = shapely.intersects_xy(extent, *centres[:, :2].T)
        if visible.any():
            targets = centres[visible]
            floor = indexed_surface_elevations(
                tuple(np.asarray(a) for a in world["paving"])
            )
            if not np.allclose(floor(targets[:, :2]), targets[:, 2], atol=2e-6, rtol=0):
                raise ValueError("the assembled world has a missing or obstructed ramp")
    return grade


def _verify_ground_exit(world, extent, walk):
    edge = walk.ground_exit
    points = shapely.get_coordinates(
        shapely.line_interpolate_point(edge, np.linspace(0.1, 0.9, 5), normalized=True)
    )
    a, b = shapely.get_coordinates(edge)
    outward = (b - a)[::-1] * [-1, 1]
    outward /= np.linalg.norm(outward)
    outward *= np.sign(
        outward @ (points.mean(axis=0) - np.array(walk.ground_apron.centroid.coords[0]))
    )
    land = points + 1e-3 * outward
    approach = points - 1e-3 * outward
    if not shapely.intersects_xy(extent, *np.vstack((land, approach)).T).all():
        return
    materials = (
        "ground",
        "grass",
        "meadow",
        "forest floor",
        "road",
        "paving",
        "sidewalk",
        "unpaved path",
    )
    floors = (
        indexed_surface_elevations(tuple(np.asarray(a) for a in world[name]))
        for name in materials
        if name in world
    )
    ground = np.maximum.reduce([height(land) for height in floors])
    deck = indexed_surface_elevations(tuple(np.asarray(a) for a in world["paving"]))
    gap = np.max(abs(ground - deck(approach)))
    if not np.isfinite(gap) or gap > 0.002:
        raise ValueError(f"the emitted walkway-to-ground seam opens by {gap:.3f} m")


def replay(source_cache, *, assembled=False, radius=None):
    source, radius, crossing, expected = load_case(source_cache, radius=radius)
    extent = shapely.box(-radius, -radius, radius, radius)
    if assembled:
        world = assemble(source, radius, crossings=[crossing])
        if not all(np.isfinite(points).all() for points, _ in world.values()):
            raise ValueError("the assembled world contains nonfinite geometry")
        approaches = world.architecture.water_bridgeheads
    else:
        vertices, quads = source.road_terrain.grid(radius)
        approaches = plan_water_bridgeheads(source, vertices, quads, crossing)
    if len(approaches) != 2:
        raise ValueError("both pinned bridgeheads must fit")
    for bank, plan in zip(("east", "west"), approaches, strict=True):
        if {key[1] for key in plan.lower_sources} != set(expected[bank]):
            raise ValueError(f"{bank}: pinned lower crossing inventory changed")
        print(
            f"{bank}: {len(plan.piers)} piers, {len(plan.cut.soil.triangles)} soil faces"
        )
        if plan.cantilever_bank is None or len(plan.cantilever_bank.bearings) != 2:
            raise ValueError(f"{bank}: the outer steel arm lost its ground bearings")
        print("  outer arm on two ground bearings")
        if len(plan.walks) != 2:
            raise ValueError(f"{bank}: a pinned footway lost its ground connection")
        for walk in plan.walks:
            if assembled:
                _verify_ground_exit(world, extent, walk)
            if walk.ramp is not None:
                grade = _ramp_grade(walk, world if assembled else None, extent)
                print(f"  pedestrian ramp: maximum gradient {grade:.3%}")
                continue
            if assembled:
                _verify_treads(world, extent, walk)
            rises = np.concatenate(
                [abs(np.diff(stair.heights)) for stair in walk.stairs]
            )
            print(
                f"  pedestrian access: {len(walk.stairs)} flights, "
                f"maximum riser {rises.max():.3f} m"
            )
        for opening in plan.openings:
            high, low = plan.surfaces[opening.upper], plan.surfaces[opening.lower]
            xy, a, b = surface_overlay(high, low, opening.footprint)
            gap = face_height(high, a, xy) - face_height(low, b, xy) - SLAB_DEPTH
            design = crossing.road_access
            required = design.road_clearance_m + design.clearance_reserve_m
            if not len(gap) or gap.min() < required - 1e-6:
                raise ValueError(f"{bank}: pavement fit lost its clearance reserve")
            print(f"  {gap.min():.3f} m across {len(xy)} overlap vertices")
            if assembled:
                area = opening.footprint.intersection(extent)
                if area.area > 0:
                    _verify_clearance(world, low, area, design.road_clearance_m)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source-cache", type=Path, default=Path("build/reference-sources")
    )
    parser.add_argument("--assembled", action="store_true")
    parser.add_argument("--radius", type=float)
    options = parser.parse_args()
    replay(options.source_cache, assembled=options.assembled, radius=options.radius)
