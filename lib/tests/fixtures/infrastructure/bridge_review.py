"""Screen mapped traces against travel surfaces emitted on the selected bridge layer."""

from collections import defaultdict

import numpy as np
import shapely
from outshine.architecture.transport.bridge_lane_layout import MINIMUM_LANE_WIDTH_M
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.triangle_projection import project_triangles
from outshine.terrain.ground_surface import PASSAGE_WIDTH_M


def deck_geometry(world, layer, window):
    """Keep fitted deck faces only, including each rail deck's per-layer footprint."""
    parts = defaultdict(list)
    for deck in world.support.deck_faces:
        if deck.layer != layer or not deck.footprint.intersects(window):
            continue
        area = deck.footprint.intersection(window)
        for name, section in deck.faces.items():
            vertices, faces = world[name]
            triangles = vertices[faces[section]]
            if not len(triangles):
                continue
            polygons = shapely.polygons(triangles[:, :, :2])
            selected = (shapely.area(polygons) > 1e-10) & shapely.intersects(
                polygons, area
            )
            cells, owners = shapely.get_parts(
                shapely.intersection(polygons[selected], area), return_index=True
            )
            keep = shapely.area(cells) > 1e-10
            if keep.any():
                points, indices = project_triangles(
                    cells[keep], triangles[selected][owners[keep]]
                )
                parts[name].append(points[indices])
    result = {}
    for name, pieces in parts.items():
        xyz = np.concatenate(pieces).reshape(-1, 3)
        result[name] = xyz, np.arange(len(xyz)).reshape(-1, 3)
    return result


def covered_walk_grades(world, route, layer, materials):
    """Check both directions of slope on emitted faces within each straight strip."""
    segments = shapely.get_segments(route)
    strips = shapely.buffer(segments, PASSAGE_WIDTH_M / 2, cap_style="flat")
    deck = deck_geometry(world, layer, shapely.union_all(strips))
    floor = [v[t] for name, (v, t) in deck.items() if name in materials]
    if not floor:
        return {}
    return walk_grades(route, np.concatenate(floor))


def walk_grades(route, triangles, *, width=PASSAGE_WIDTH_M):
    segments = shapely.get_segments(route)
    strips = shapely.buffer(segments, width / 2, cap_style="flat")
    shapes = shapely.polygons(triangles[:, :, :2])
    leg, face = shapely.STRtree(shapes).query(strips, "intersects")
    overlap = shapely.intersection(shapes[face], strips[leg])
    valid = shapely.area(overlap) > 1e-8
    if not valid.any():
        return {}
    points = triangles[face[valid]]
    edges = points[:, 1:] - points[:, :1]
    gradients = np.linalg.solve(edges[:, :, :2], edges[:, :, 2:])[:, :, 0]
    vectors = np.diff(shapely.get_coordinates(route), axis=0)[leg[valid]]
    along = vectors / np.linalg.norm(vectors, axis=1)[:, None]
    across = along[:, ::-1] * [-1, 1]
    return {
        "max_grade": round(float(np.max(abs((gradients * along).sum(axis=1)))), 7),
        "max_crossfall": round(float(np.max(abs((gradients * across).sum(axis=1)))), 7),
    }


def bridge_strip(world, trace, layer, surface, materials):
    """Measure support in plan and clearance above the actual clipped triangles."""
    width, height = (
        (MINIMUM_LANE_WIDTH_M, 4.8) if surface == "road" else (PASSAGE_WIDTH_M, 2.1)
    )
    strip = trace.buffer(width / 2, cap_style="flat")
    deck = deck_geometry(world, layer, strip)
    floor = [v[t] for name, (v, t) in deck.items() if name in materials]
    missing = strip.area
    hits = None
    if floor:
        triangles = np.concatenate(floor)
        shapes = shapely.polygons(triangles[:, :, :2])
        missing = strip.difference(shapely.union_all(shapes)).area
        valid = shapely.area(shapes) > 1e-10
        if valid.any():
            cut = ClearanceCut(triangles[valid] + [0, 0, 0.05], height - 0.05)
            hits = sorted(
                name for name, mesh in world.items() if cut.intersects_surface(*mesh)
            )
    return {
        "width_m": width,
        "height_m": height,
        "uncovered_m2": round(missing, 7),
        "obstructions": hits,
    }


def outline_review(case, features, mesh):
    """Report overlaps only. An outline cannot establish a travel direction."""
    radius = case["radius_m"]
    extent = shapely.box(-radius, -radius, radius, radius)
    outlines = []
    for source, way, layer in sorted(
        {
            (source, way, tags.get("layer", 1))
            for _, source, way, tags in case["evidence"]
        }
    ):
        area = shapely.union_all(
            [
                geom
                for name, geom, tags in features
                if name == source and tags.get("id") == way and geom.area
            ]
        ).intersection(extent)
        if area.is_empty:
            continue
        deck = deck_geometry(mesh, layer, area)
        outlines.append(
            {
                "source_way": way,
                "deck_layer": layer,
                "area_m2": round(area.area, 4),
                "travel_area_m2": {
                    name: round(
                        shapely.union_all(shapely.polygons(v[t][:, :, :2])).area, 4
                    )
                    for name, (v, t) in deck.items()
                },
            }
        )
    return {"status": "no route leg", "outlines": outlines}
