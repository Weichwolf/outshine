"""Fit suspended members to an existing deck using a shared geographic profile."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
import shapely

from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.mesh_members import circular_sweep, rectangular_member
from outshine.architecture.transport.cable_stayed_bridges import (
    CableStayedDesign,
    cable_stayed_design,
)
from outshine.architecture.transport.deck_grades import DeckGradeControl, deck_grade_control
from outshine.architecture.transport.rail_parameters import MAXIMUM_RAIL_GRADE


@dataclass(frozen=True)
class ConcreteApproach:
    outline_id: int | None
    pier_positions: tuple
    pier_radius: float


def _concrete_approach(record):
    way = record["osm_way"]
    xy = np.asarray(record["piers_lon_lat"], dtype=float)
    radius = float(record["pier_radius_m"])
    if (
        type(way["id"]) is not int
        or way["id"] <= 0
        or way["tags"].get("man_made") != "bridge"
        or xy.ndim != 2
        or xy.shape[1] != 2
        or not len(xy)
        or not np.isfinite(xy).all()
        or np.any(abs(xy) > [180, 90])
        or not np.isfinite(radius)
        or radius <= 0
    ):
        raise ValueError(
            "Concrete approach requires a mapped outline and pier positions"
        )
    return ConcreteApproach(way["id"] * 10 + 2, tuple(map(tuple, xy)), radius)


@dataclass(frozen=True)
class SuspensionDesign:
    anchors: tuple
    sag: tuple
    cable_spacing: float
    cable_diameter: float
    hanger_pitch: float
    tower_width: float
    underside_elevation: float
    concrete_approaches: tuple[ConcreteApproach, ...] = ()
    deck_controls: tuple = ()
    paint_origin: tuple = ()
    connected_decks: tuple[tuple[int, int], ...] = ()
    lower_deck_layer: int | None = None
    stayed_decks: tuple[tuple[int, CableStayedDesign], ...] = ()
    grade_control: DeckGradeControl | None = None


def suspension_designs_by_outline(records):
    designs = {}
    claimed = set()
    for record in records:
        source = record["osm_way"]
        anchors = np.asarray(record["anchors_lon_lat_elevation_m"], dtype=float)
        sag = np.asarray(record["sag_m"], dtype=float)
        dimensions = [
            record[key]
            for key in (
                "cable_spacing_m",
                "cable_diameter_m",
                "hanger_pitch_m",
                "tower_width_m",
            )
        ]
        underside = record["minimum_deck_underside_elevation_m"]
        controls = np.asarray(
            record.get("lower_deck_controls_lon_lat_elevation_m", ()), dtype=float
        )
        paint_origin = np.asarray(record.get("paint_origin_lon_lat", ()), dtype=float)
        if (
            source["tags"].get("bridge:structure") != "suspension"
            or type(source["id"]) is not int
            or source["id"] <= 0
            or not record["references"]
            or anchors.shape != (4, 3)
            or sag.shape != (3,)
            or not np.isfinite(anchors).all()
            or np.any(abs(anchors[:, :2]) > [180, 90])
            or not np.isfinite([*sag, *dimensions, underside]).all()
            or min(sag) < 0
            or min(dimensions) <= 0
            or max(anchors[[0, -1], 2]) >= min(anchors[1:3, 2])
            or dimensions[1] >= dimensions[3]
            or (
                paint_origin.shape != (0,)
                and (
                    paint_origin.shape != (2,)
                    or not np.isfinite(paint_origin).all()
                    or np.any(abs(paint_origin) > [180, 90])
                )
            )
            or (
                controls.shape != (0,)
                and (
                    controls.shape != (2, 3)
                    or not np.isfinite(controls).all()
                    or np.any(abs(controls[:, :2]) > [180, 90])
                    or np.array_equal(controls[0, :2], controls[1, :2])
                )
            )
        ):
            raise ValueError(
                "Suspension design requires a mapped way and a valid span profile"
            )
        # OpenFreeMap uses the OpenMapTiles numeric way ID for bridge outlines.
        outline_id = source["id"] * 10 + 2
        approaches = tuple(
            _concrete_approach(x) for x in record.get("concrete_approaches", ())
        )
        linked = tuple(record.get("connected_decks", ()))
        if any(
            type(deck["osm_way_id"]) is not int
            or deck["osm_way_id"] <= 0
            or type(deck["outline_layer"]) is not int
            for deck in linked
        ):
            raise ValueError("Connected deck requires an identified, layered outline")
        design = SuspensionDesign(
            tuple(map(tuple, anchors)),
            tuple(sag),
            *dimensions,
            underside,
            approaches,
            tuple(map(tuple, controls)),
            tuple(paint_origin),
            tuple(
                (deck["osm_way_id"] * 10 + 2, deck["outline_layer"]) for deck in linked
            ),
            int(source["tags"]["layer"]) if linked else None,
            tuple(
                (deck["osm_way_id"] * 10 + 2, cable_stayed_design(stays))
                for deck in linked
                if (stays := deck.get("cable_stays")) is not None
            ),
            deck_grade_control(grade) if (grade := record.get("deck_grade")) else None,
        )
        if designs.setdefault(outline_id, design) != design:
            raise ValueError(
                f"Conflicting suspension designs for OSM way {source['id']}"
            )
    for outline_id, design in designs.items():
        identifiers = [
            outline_id,
            *(x.outline_id for x in design.concrete_approaches),
            *(key for key, _ in design.connected_decks),
        ]
        if len(set(identifiers)) != len(identifiers) or claimed.intersection(
            identifiers
        ):
            raise ValueError("Shared deck outlines need exactly one suspension profile")
        claimed.update(identifiers)
    return designs


def suspension_deck_plane(design, project, datum):
    if not design or not design.deck_controls:
        return None
    if project is None:
        raise ValueError("Geographic deck profile requires a metric projection")
    controls = np.asarray(design.deck_controls)
    xy = project(*controls[:, :2].T)
    rise = controls[1, 2] - controls[0, 2]
    travel = xy[1] - xy[0]
    length = np.linalg.norm(travel)
    if (
        not np.isfinite(length)
        or length <= 0
        or abs(rise) > MAXIMUM_RAIL_GRADE * length
    ):
        raise ValueError("Geographic deck profile exceeds the shared rail grade")
    gradient = travel * (rise / length**2)
    intercept = controls[0, 2] - datum - xy[0] @ gradient
    return intercept, gradient


@dataclass(frozen=True)
class SuspensionFrame:
    origin: np.ndarray
    along: np.ndarray
    across: np.ndarray
    stations: np.ndarray
    heights: np.ndarray

    def xy(self, stations, lateral=0.0):
        return (
            self.origin
            + np.asarray(stations)[..., None] * self.along
            + lateral * self.across
        )


def suspension_frame(design, source):
    anchors = np.asarray(design.anchors)
    xy = source.metric(*anchors[:, :2].T)
    direction = xy[-1] - xy[0]
    length = np.linalg.norm(direction)
    if not np.isfinite(length) or length <= 0:
        return None
    along = direction / length
    across = along[::-1] * [-1, 1]
    stations = (xy - xy[0]) @ along
    if np.any(np.diff(stations) <= design.hanger_pitch) or np.any(
        abs((xy - xy[0]) @ across) > design.cable_diameter / 2
    ):
        return None
    return SuspensionFrame(xy[0], along, across, stations, anchors[:, 2] - source.datum)


def cable_height(t, first, last, sag):
    return first + t * (last - first) - 4 * sag * t * (1 - t)


def _deck_section(deck, midpoint, across, half_spacing):
    cut = shapely.LineString(
        midpoint + np.array([-3, 3])[:, None] * half_spacing * across
    )
    section = shapely.intersection(cut, deck.footprint)
    if section.geom_type != "LineString" or section.is_empty:
        return None
    edges = np.asarray(section.coords)[[0, -1]]
    positions = (edges - midpoint) @ across
    if not -half_spacing <= positions[0] < 0 < positions[1] <= half_spacing:
        return None
    if min(abs(positions)) < half_spacing / 2:
        return None
    return edges


def _hangers(meshes, deck, frame, design, stations, heights):
    cross = np.r_[frame.across, 0]
    travel = np.r_[frame.along, 0]
    half_spacing = design.cable_spacing / 2
    size = design.cable_diameter / 5
    for station, top in zip(stations, heights, strict=True):
        center = frame.xy(station)
        edges = _deck_section(deck, center, frame.across, half_spacing)
        if edges is None:
            continue
        for side, edge in zip((-1, 1), edges, strict=True):
            surface = float(deck.height(edge))
            underside = float(deck.soffit(edge))
            base = (surface + underside) / 2
            if top <= base + design.cable_diameter:
                continue
            xy = frame.xy(station, side * half_spacing)
            rectangular_member(
                meshes,
                np.r_[edge - side * 0.2 * frame.across, base],
                np.r_[xy, base],
                travel,
                3 * size,
                min(3 * size, surface - underside),
                "bridge metal",
            )
            rectangular_member(
                meshes,
                np.r_[xy, base],
                np.r_[xy, top],
                cross,
                size,
                size,
                "bridge metal",
            )


def _tower(meshes, source, deck, frame, design, station, saddle, extent, clearance):
    center = frame.xy(station)
    half_spacing = design.cable_spacing / 2
    width = design.tower_width
    if not shapely.dwithin(extent, shapely.Point(center), half_spacing + width):
        return
    edges = _deck_section(deck, center, frame.across, half_spacing)
    if edges is None or np.any(
        abs((edges - center) @ frame.across) >= half_spacing - width / 2
    ):
        return
    feet = np.stack([frame.xy(station, side * half_spacing) for side in (-1, 1)])
    ground = source.covered_height(feet)
    deck_top = max(deck.height(np.vstack((edges, center))))
    if (
        not np.isfinite(ground).all()
        or max(ground) >= deck_top
        or 0.42 * (saddle - deck_top) - 0.325 * width < clearance
    ):
        return
    travel, cross = np.r_[frame.along, 0], np.r_[frame.across, 0]
    for foot, base in zip(feet, ground, strict=True):
        rectangular_member(
            meshes,
            np.r_[foot, base - 1],
            np.r_[foot, saddle],
            cross,
            width,
            1.35 * width,
            "bridge deck",
        )
    for fraction in (0.42, 0.73, 0.96):
        z = deck_top + fraction * (saddle - deck_top)
        rectangular_member(
            meshes,
            np.r_[feet[0], z],
            np.r_[feet[1], z],
            travel,
            1.2 * width,
            0.65 * width,
            "bridge deck",
        )


def _anchorages(meshes, source, deck, frame, design, extent):
    half_spacing = design.cable_spacing / 2
    width = 1.5 * design.tower_width
    inset = design.cable_diameter / 2
    corners = np.array([[-1, -1], [1, -1], [1, 1], [-1, 1]])
    offsets = corners @ np.stack((width * frame.along, width / 2 * frame.across))
    cross = np.r_[frame.across, 0]
    for index in (0, -1):
        station, elevation = frame.stations[index], frame.heights[index]
        for side in (-1, 1):
            xy = frame.xy(station, side * (half_spacing + width / 2 - inset))
            base_plan = shapely.Polygon(xy + offsets)
            if not extent.intersects(base_plan) or deck.footprint.intersects(base_plan):
                continue
            base = float(source.covered_height(xy[None])[0])
            depth = abs(elevation - base)
            if not 0 <= depth <= 8 * design.tower_width:
                continue
            rectangular_member(
                meshes,
                np.r_[xy, min(elevation, base) - 0.5],
                np.r_[xy, max(elevation, base) + 0.5],
                cross,
                width,
                2 * width,
                "bridge deck",
            )


def draw_suspension(meshes, deck, source, extent, clearance):
    if deck.outline_id is None or not deck.stack_spacing:
        return
    design = getattr(source, "suspension_designs", {}).get(deck.outline_id)
    if design is None or (frame := suspension_frame(design, source)) is None:
        return
    if abs(frame.along @ deck.direction) < 0.98:
        return
    half_spacing = design.cable_spacing / 2
    target = meshes

    class Cropped:
        def add(self, material, vertices, faces):
            vertices, faces = crop_triangles(vertices, np.asarray(faces), extent.bounds)
            if len(faces):
                target.add(material, vertices, faces)

    mesh = Cropped()
    window = (shapely.get_coordinates(extent) - frame.origin) @ frame.along
    footprint = (shapely.get_coordinates(deck.footprint) - frame.origin) @ frame.along
    start, stop = max(window.min(), footprint.min()), min(window.max(), footprint.max())
    for index, (first, last) in enumerate(pairwise(frame.stations)):
        if last < start or first > stop:
            continue
        bays = int(np.ceil((last - first) / design.hanger_pitch))
        samples = np.linspace(0, 1, 4 * bays + 1)
        stations = first + samples * (last - first)
        begin = max(0, np.searchsorted(stations, start) - 1)
        end = min(len(stations), np.searchsorted(stations, stop, side="right") + 1)
        selection = slice(begin, end)
        z = cable_height(
            samples[selection], *frame.heights[index : index + 2], design.sag[index]
        )
        if len(z) < 2:
            continue
        if index == 1 and np.any(
            z <= deck.height(frame.xy(stations[selection])) + design.cable_diameter
        ):
            continue
        midpoint = frame.xy(np.clip((start + stop) / 2, first, last))
        if not shapely.dwithin(deck.footprint, shapely.Point(midpoint), 1e-5):
            continue
        for offset in (-half_spacing, half_spacing):
            xy = frame.xy(stations[selection], offset)
            circular_sweep(
                mesh,
                np.c_[xy, z],
                np.r_[frame.across, 0],
                design.cable_diameter / 2,
                "bridge metal",
            )
        hanger = (
            (np.arange(begin, end) % 4 == 0)
            & (samples[selection] > 0)
            & (samples[selection] < 1)
        )
        _hangers(mesh, deck, frame, design, stations[selection][hanger], z[hanger])
    for station, saddle in zip(frame.stations[1:3], frame.heights[1:3], strict=True):
        _tower(mesh, source, deck, frame, design, station, saddle, extent, clearance)
    _anchorages(mesh, source, deck, frame, design, extent)
