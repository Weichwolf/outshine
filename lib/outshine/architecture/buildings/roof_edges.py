"""Pitched roof verges, stepped cappings and protected setback terraces."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.geometry.mesh_buffers import (
    add_polygon_cap,
    boundary_edge_mask,
    boundary_edges,
    vertical_faces,
)
from outshine.geometry.polygons import polygons

from .building_colours import building_seed
from .building_envelope import FLAT_ROOF_DEPTH_M
from .facade_layout import RELIEF_PIXELS
from .hall_roof import draw_rooflights
from .roof_services import draw_roof_services
from .section_roofs import RoofSection, section_surface
from .terrace import PARAPET_WIDTH, draw_terrace_troughs

GABLE_OVERHANG_M = 0.36
FASCIA_DEPTH_M = 0.16
DRIP_EDGE_M = 0.045


@dataclass(frozen=True)
class GableOverhang:
    footprint: shapely.Polygon
    section: RoofSection
    neighbours: tuple[shapely.Polygon, ...]


def _roof_outline(footprint):
    return footprint.buffer(GABLE_OVERHANG_M, join_style="mitre", mitre_limit=1.5)


def extended_gable(section):
    left, ridge, right = np.asarray(section.knots)
    # The top and underside share the ridge split, including at mitred corners.
    extension = 2 * GABLE_OVERHANG_M
    left += extension * (left - ridge) / (ridge[0] - left[0])
    right += extension * (right - ridge) / (right[0] - ridge[0])
    return RoofSection(tuple(map(tuple, (left, ridge, right))), section.axis_xy)


def draw_gable_overhang(meshes, overhang, view, material="roof tile"):
    """Continue both roof planes past the wall and return the soffit under them."""
    footprint, section = overhang.footprint, overhang.section
    reach = GABLE_OVERHANG_M * view.focal / RELIEF_PIXELS
    if not footprint.dwithin(shapely.Point(view.eye), reach):
        return ()
    surfaces = []
    outline = _roof_outline(footprint)
    if overhang.neighbours:
        reserved = shapely.union_all([_roof_outline(p) for p in overhang.neighbours])
        outline = outline.difference(reserved)
    for strip in polygons(outline.difference(footprint)):
        try:
            skirt = section_surface(strip, section)
        except (ValueError, shapely.GEOSException):
            continue
        if _draw_fascia(meshes, skirt, outline.boundary, footprint.boundary, material):
            surfaces.append(skirt["vertices"][skirt["faces"]])
    return tuple(surfaces)


def _draw_fascia(meshes, skirt, boundary, wall, material):
    upper, faces = skirt["vertices"], skirt["faces"]
    edges = upper[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
    bearing = boundary_edges(edges, wall)
    if (
        np.linalg.norm(bearing[:, 1, :2] - bearing[:, 0, :2], axis=1).sum()
        < GABLE_OVERHANG_M
    ):
        return
    outer = boundary_edges(edges, boundary)
    meshes.add(material, upper, faces)
    meshes.add("timber louvre", upper - [0, 0, FASCIA_DEPTH_M], faces[:, ::-1])
    vertical_faces(meshes, "roof coping", outer, outer[:, :, 2] - DRIP_EDGE_M)
    vertical_faces(
        meshes,
        "painted iron",
        outer - [0, 0, DRIP_EDGE_M],
        outer[:, :, 2] - FASCIA_DEPTH_M,
    )
    return True


def _edge_runs(plan, top):
    for part in polygons(plan):
        for ring in (part.exterior, *part.interiors):
            xy = np.asarray(ring.coords)
            points = np.column_stack((xy, np.full(len(xy), top)))
            yield np.stack((points[:-1], points[1:]), axis=1)


def draw_roof_edge(meshes, form, view, neighbours):
    footprint = form.polygon
    projection = 0.08 + 0.12 * form.windows.width
    reach = projection * view.focal / RELIEF_PIXELS
    if abs(form.top - view.elevation) > reach or not footprint.dwithin(
        shapely.Point(view.eye), reach
    ):
        return

    # Keep the top datum and turn the cap around outer and courtyard corners.
    top = form.top
    ledge = top - 0.095
    base = ledge - 0.055
    blocked = [
        volume.footprint
        for volume, _ in neighbours
        if volume.top > base and volume.bottom <= top
    ]
    mask = shapely.union_all(blocked)
    exposed = footprint.boundary.difference(mask)
    if exposed.is_empty:
        return
    occupied = footprint.union(mask) if blocked else footprint
    boundary = occupied.boundary

    def rim(width):
        outline = footprint.buffer(width, join_style="mitre", mitre_limit=1.5)
        parts = polygons(outline.difference(occupied))
        return shapely.union_all(
            [p for p in parts if p.intersection(exposed).length > 0]
        )

    cap = rim(projection)
    neck = rim(projection * 0.45)
    for material, plan, upper, lower in (
        ("street trim", cap, top, ledge),
        ("frame", neck, ledge, base),
    ):
        for edges in _edge_runs(plan, upper):
            vertical_faces(
                meshes, material, edges[~boundary_edge_mask(edges, boundary)], lower
            )
    add_polygon_cap(meshes, "street trim", cap, lambda xy: top)
    add_polygon_cap(
        meshes, "street trim", cap.difference(neck), lambda xy: ledge, underside=True
    )
    add_polygon_cap(meshes, "frame", neck, lambda xy: base, underside=True)


def draw_roof_terrace(meshes, footprint, storey, wall, site, view):
    """Close the terrace around both the street edge and open courts."""
    base = storey.base
    top = base + 1.1
    thickness = 0.20 if storey.mechanical else PARAPET_WIDTH
    inside = footprint.buffer(-thickness, join_style="mitre", mitre_limit=1.5)
    if not inside.contains_properly(storey.plan):
        add_polygon_cap(
            meshes, "roof", footprint.difference(storey.plan), lambda xy: base
        )
        return shapely.Polygon()
    walk = inside.difference(storey.plan)
    add_polygon_cap(meshes, "roof terrace", walk, lambda xy: base)
    parapet = footprint.difference(inside)
    add_polygon_cap(meshes, "roof coping", parapet, lambda xy: top)
    for edges in _edge_runs(parapet, top):
        vertical_faces(meshes, "frame", edges, top - 0.09)
        edges[:, :, 2] = top - 0.09
        vertical_faces(meshes, wall, edges, base)
    if not storey.mechanical:
        draw_terrace_troughs(meshes, footprint, parapet, top, site, view)
    return walk


def draw_flat_roof(
    meshes, roof, top, tags, *, view=None, hall=None, workplace=False, source=None
):
    """Fit a parapet and drainage strip and return the structural deck elevation."""
    material = tags.get("roof:material", tags.get("roof_material"))
    if material in {"roof_tiles", "tiles", "clay_tiles"}:
        add_polygon_cap(meshes, "roof tile", roof, lambda xy: top)
        return top
    industrial = tags.get("building", tags.get("class")) in {
        "industrial",
        "warehouse",
        "factory",
        "hangar",
    }
    field = "roof membrane" if industrial else "roof ballast"
    if material in {"bitumen", "tar_paper", "asphalt"}:
        field = "roof"
    elif material == "gravel":
        field = "roof ballast"
    if (
        (view is None and roof.area < 400)
        or tags.get("roof:shape", tags.get("roof_shape")) not in (None, "flat")
        or tags.get("historic") not in (None, False, "no")
    ):
        finish = field if material == "gravel" or industrial else "roof"
        add_polygon_cap(meshes, finish, roof, lambda xy: top)
        return top
    inside = roof.buffer(-0.24, join_style="mitre", mitre_limit=1.5)
    bed = inside.buffer(-0.65, join_style="mitre", mitre_limit=1.5)
    if bed.area < 0.5 * roof.area:
        add_polygon_cap(meshes, "roof", roof, lambda xy: top)
        return top
    deck = top - FLAT_ROOF_DEPTH_M
    add_polygon_cap(meshes, "roof coping", roof.difference(inside), lambda xy: top)
    for edges in _edge_runs(inside, top):
        vertical_faces(meshes, "frame", edges[:, ::-1], deck)
    add_polygon_cap(meshes, "roof", inside.difference(bed), lambda xy: deck)
    if hall is not None:
        available = (
            bed if hall.roof_obstacles is None else bed.difference(hall.roof_obstacles)
        )
        lights = draw_rooflights(meshes, hall.plan, available, deck)
        if lights is not None:
            bed = bed.difference(lights)
            hall.rooflights = (
                lights if hall.rooflights is None else hall.rooflights.union(lights)
            )
    add_polygon_cap(meshes, field, bed, lambda xy: deck)
    if (
        view is not None
        and material in (None, "gravel", "concrete", "bitumen", "tar_paper", "asphalt")
        and roof.dwithin(shapely.Point(view.eye), view.focal * 0.5)
    ):
        if hall is not None and hall.rooflights is not None:
            inside = inside.difference(hall.rooflights)
            bed = bed.difference(hall.rooflights.buffer(0.75))
        seed = (
            building_seed(tags, roof.centroid.coords[0], source)
            if tags.get("id") is not None
            else None
        )
        draw_roof_services(
            meshes,
            bed,
            deck,
            tags,
            workplace or industrial,
            seed=seed,
            latitude=getattr(source, "lat", None),
            above=view.elevation > top,
            walkable=inside,
        )
    return deck
