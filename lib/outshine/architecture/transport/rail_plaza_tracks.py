"""Find embedded ground light rail from pedestrian plaza and route evidence."""

import shapely

from outshine.terrain.ground_surface import at_grade_width

from .rail_approaches import _light_rail_curve
from .rail_parameters import BALLAST_WIDTH
from .rail_routes import surface_rail_courses
from .rail_turnouts import TrackLayout, track_layout


def pedestrian_plazas(paved):
    return shapely.union_all(
        [
            shapely.make_valid(shape)
            for shape, tags in paved
            if tags.get("class") == "path"
            and tags.get("subclass") == "pedestrian"
            and at_grade_width(tags) is not None
            and shape.geom_type.endswith("Polygon")
        ]
    )


def plaza_track_layout(graph, project, plazas):
    if graph is None or plazas.is_empty:
        return TrackLayout((), ())
    courses = surface_rail_courses(graph, project, kind="transit", mode="light_rail")
    return track_layout(
        (
            (nodes, curve)
            for nodes, axis in courses
            if axis.intersects(plazas)
            and (curve := _light_rail_curve(axis, BALLAST_WIDTH)) is not None
        ),
        BALLAST_WIDTH / 2,
        paths=graph.paths,
    )


def plaza_grading_axes(graph, project, plazas):
    tracks = plaza_track_layout(graph, project, plazas).axes
    if not tracks:
        return ()
    return tuple(
        part
        for part in shapely.get_parts(shapely.intersection(tracks, plazas))
        if part.geom_type == "LineString" and part.length > 0
    )
