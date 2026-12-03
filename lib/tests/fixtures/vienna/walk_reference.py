"""Sample a walk against the solved render mesh."""

from dataclasses import dataclass

import numpy as np
import shapely
from outshine.terrain.ground_surface import at_grade_width
from outshine.world.scene import prepare_view
from outshine.world.view import support_height
from shapely.geometry import LineString, Point
from shapely.ops import substring


@dataclass(frozen=True)
class Walk:
    route: LineString
    eyes: np.ndarray
    spacing_m: float
    foot_heights: np.ndarray


def mapped_footpath(features, near):
    lines = [
        line
        for layer, shape, tags in features
        if layer == "transportation"
        and tags.get("class") == "path"
        and at_grade_width(tags) is not None
        for line in shapely.get_parts(shape)
        if line.geom_type == "LineString" and line.length > 0
    ]
    if not lines:
        raise ValueError("no mapped at-grade footpath for the walk")
    point = Point(near)
    return min(lines, key=lambda line: line.distance(point))


def projected_support(mesh, bounds):
    vertices, faces = mesh
    polygons = np.asarray(vertices)[np.asarray(faces, dtype=int), :2]
    if not len(polygons):
        return shapely.Polygon()
    lo, hi = np.asarray(bounds).reshape(2, 2)
    overlap = np.all(
        (polygons.min(axis=1) <= hi) & (polygons.max(axis=1) >= lo), axis=1
    )
    footprints = shapely.polygons(polygons[overlap])
    return shapely.union_all(footprints[shapely.area(footprints) > 1e-12])


def plan_walk(world, config, profile):
    step = float(profile["step_m"])
    if not 0 < step < np.inf:
        raise ValueError("walk step must be positive and finite")
    authored = profile.get("route_east_north_m")
    if authored is None:
        path = mapped_footpath(world.source.features, world.eye[:2])
        origin = path.project(Point(world.eye[:2]))
        start, end = origin + np.asarray(profile["station_offsets_m"], dtype=float)
        if not 0 <= min(start, end) < max(start, end) <= path.length:
            raise ValueError("walk stations must define a section of one mapped path")
        route = substring(path, start, end)
    else:
        xy = np.asarray(authored, dtype=float)
        if xy.ndim != 2 or xy.shape[1] != 2 or len(xy) < 2 or not np.isfinite(xy).all():
            raise ValueError("an authored walk needs finite east and north stations")
        route = LineString(xy)
        if route.length <= 0:
            raise ValueError("an authored walk needs distinct stations")
    mesh = world.local[world.support]
    tolerance = 1e-6  # Allow submicrometre roundoff at fitted triangle edges.
    bounds = np.asarray(route.bounds) + tolerance * np.array([-1, -1, 1, 1])
    if not projected_support(mesh, bounds).buffer(tolerance).covers(route):
        raise ValueError("walk crosses a gap in the solved support mesh")
    overlays = world.walkable_overlays(world.support)

    def stations(resolution):
        count = max(1, int(np.ceil(route.length / resolution - 1e-9)))
        distance = np.linspace(0, route.length, count + 1)
        return shapely.get_coordinates(shapely.line_interpolate_point(route, distance))

    def elevation(points):
        surfaces = (mesh, *overlays)
        return np.array(
            [
                max(
                    support_height(surface, xy).max(initial=-np.inf)
                    for surface in surfaces
                )
                for xy in points
            ]
        )

    xy = stations(step)
    height = elevation(xy) + getattr(world, "eye_height_m", config["eye_height_m"])
    foot_heights = elevation(stations(0.1))
    if not np.isfinite(height).all() or not np.isfinite(foot_heights).all():
        raise ValueError("walk crosses a gap in the solved support mesh")
    return Walk(route, np.column_stack((xy, height)), route.length / (len(xy) - 1), foot_heights)


def walk_view(view, world, suffix, xy, detail_path):
    """Move the eye while retaining the source camera's terrain relief window."""
    terrain = world.regional_terrain_projection
    camera = view.get("regional_terrain_camera")
    if camera is None:
        eye = world.eye if terrain is None else terrain.eye
        camera = {
            "eye_m": eye.tolist(),
            "heading_deg": view["heading_deg"],
            "pitch_deg": view["pitch_deg"],
            "vertical_fov_deg": world.fov,
        }
    return view | {
        "id": f"{view['id']}-Walk{suffix}",
        "offset_east_north_m": list(xy),
        "regional_terrain_camera": camera,
        "vegetation_detail_path_m": detail_path,
        "terrain_relief_origin_east_north_m": view.get(
            "terrain_relief_origin_east_north_m",
            view.get("offset_east_north_m", [0.0, 0.0]),
        ),
    }


def walk_keyframes(view, config, profile):
    """Sample the solved route using the capture's original coordinate frame."""
    world = prepare_view(view, config)
    walk = plan_walk(world, config, profile)
    detail_path = walk.eyes.tolist()
    for suffix, fraction in (("Start", 0), ("Middle", 0.5), ("End", 1)):
        point = walk.route.interpolate(fraction, normalized=True).coords[0]
        if (
            suffix == "Start" and "route_east_north_m" not in profile
            and np.allclose(point, world.eye[:2], rtol=0, atol=0.001)
        ):
            continue
        yield walk_view(view, world, suffix, point, detail_path)


def walk_samples(view, config, profile, stations):
    """Replay specific solved stations in walking order."""
    world = prepare_view(view, config)
    eyes = plan_walk(world, config, profile).eyes
    indices = sorted(set(stations))
    if indices and (indices[0] < 0 or indices[-1] >= len(eyes)):
        raise ValueError(f"{view['id']}: walk sample must be between 0 and {len(eyes) - 1}")
    detail_path = eyes.tolist()
    for index in indices:
        yield walk_view(view, world, f"{index:04d}", eyes[index, :2].tolist(), detail_path)
