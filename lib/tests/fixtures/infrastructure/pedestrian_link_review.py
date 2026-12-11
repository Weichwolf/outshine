"""Replay a proposed sidewalk link against both retained pavement seams."""

import argparse
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from outshine.architecture.buildings.plinth_grade_contacts import PlinthGradeContacts
from outshine.architecture.transport.crossing_approaches import (
    _WALK_OPTIONS,
    _walk_surface,
)
from outshine.architecture.transport.paved_walk_routes import find_paved_walk
from outshine.architecture.transport.pavement_links import fit_pavement_link
from outshine.architecture.transport.retaining_contacts import (
    pavement_retaining_contacts,
)
from outshine.contracts import Mesh
from outshine.geometry.mesh_crop import crop_triangles
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M
from outshine.terrain.ground_surface import (
    CARRIAGEWAY_MATERIALS,
    PAVED_WALK_MATERIALS,
    SOIL_MATERIALS,
    cut_terrain,
    replace_terrain_patch,
)

from .route_review import HERE, _assemble

LOCAL_PORT = (0.866999858055375, -30.051361775129532)
PROPOSAL = (
    LOCAL_PORT,
    (1.4184127519542056, -30.482573811652305),
    (6.4, -31.2),
    (13.6, -38.1569542),
    (13.581199754279009, -42.77923956977029),
    (14.320303380288038, -42.47309282387822),
)
RECEIVING_PORT = (14.70833278394278, -42.31236578228488)
LINK_WIDTH_M = 0.84


def review(cache, mesh_output):
    catalog = json.loads((HERE / "cases.json").read_text())
    pins = {
        data["url"]: data["sha256"]
        for family in catalog["sources"].values()
        for data in family
    }
    case = next(
        row for row in catalog["cases"] if row["id"] == "sa-valparaiso-cordillera-1"
    )
    with patch(
        "outshine.world.crossing_contacts._install_crossing_links",
        side_effect=lambda built, candidates, surfaces, *args, **kwargs: (
            surfaces,
            set(),
        ),
    ):
        _, world = _assemble(case, catalog["source_snapshot"], pins, cache)
    crossing = min(
        (
            item
            for item in world.architecture.ground_crosswalks
            if item.road == 9997172442
        ),
        key=lambda item: shapely.get_point(item.course, 0).distance(
            shapely.Point(LOCAL_PORT)
        ),
    )
    opposite = crossing.course.coords[-1]
    course = shapely.LineString(PROPOSAL)
    through = shapely.LineString([opposite, *PROPOSAL, RECEIVING_PORT])
    bounds = through.buffer(8).bounds
    surfaces = {
        name: crop_triangles(*world.ground_pavement(name), bounds)
        for name in (*CARRIAGEWAY_MATERIALS, *PAVED_WALK_MATERIALS)
    }
    surfaces.update(
        {
            name: crop_triangles(
                *world.get(name, (np.empty((0, 3)), np.empty((0, 3), int))), bounds
            )
            for name in SOIL_MATERIALS
        }
    )
    pavement_and_soil = (*PAVED_WALK_MATERIALS, *SOIL_MATERIALS)
    coverage = {}
    for name, (points, faces) in surfaces.items():
        regions = shapely.polygons(np.asarray(points)[faces, :2])
        coverage[name] = shapely.union_all(regions[shapely.area(regions) > 1e-10])
    buildings = shapely.union_all(world.architecture.building_footprints)
    blocked = shapely.union_all(
        [buildings, *(coverage[name] for name in CARRIAGEWAY_MATERIALS)]
    )
    support = shapely.union_all([coverage[name] for name in pavement_and_soil])
    available = support.difference(blocked).buffer(CONTACT_TOLERANCE_M)
    area = course.buffer(LINK_WIDTH_M / 2, cap_style="flat", quad_segs=16)
    area = area.intersection(available).buffer(0)
    assert area.geom_type == "Polygon"
    assert area.intersection(blocked).area < CONTACT_TOLERANCE_M * area.length
    local = {name: surfaces[name] for name in ("road", *pavement_and_soil)}

    def trace(surfaces):
        pavement, domain = _walk_surface(crossing, (through,), surfaces)
        return find_paved_walk(
            pavement,
            domain,
            opposite,
            RECEIVING_PORT,
            guides=(through,),
            **_WALK_OPTIONS,
        )

    assert trace(local) is None
    drainage = PlinthGradeContacts((), (buildings,), (), shapely.Polygon())
    outlets = ()
    for _ in range(3):
        link = fit_pavement_link(
            course, area, LINK_WIDTH_M, local, maximum_change_m=0.5, drainage=outlets
        )
        assert link is not None, "held pavement seams make the link infeasible"
        staged = {name: cut_terrain(*local[name], area) for name in pavement_and_soil}
        staged["sidewalk"] = replace_terrain_patch(
            *local["sidewalk"], link.vertices, link.triangles, footprint=area
        )
        revised = local | staged
        path = trace(revised)
        assert path is not None, "assembled link fails the swept route test"
        if drainage.accepts(local, revised, area, {}, {}):
            break
        outlets = tuple(drainage.drainage_paths(local, revised, area))
        assert outlets, "new ponding lacks a retained drainage outlet"
    else:
        raise AssertionError("link obstructs existing drainage")
    xyz = np.concatenate([points[faces] for points, faces in local.values()]).reshape(
        -1, 3
    )
    native = Mesh(xyz, np.arange(len(xyz)).reshape(-1, 3))
    walls = pavement_retaining_contacts(
        link, native, area.boundary.buffer(CONTACT_TOLERANCE_M)
    )
    assert walls is not None, "link rim does not seat against the retained ground"
    if mesh_output is not None:
        np.savez(
            mesh_output,
            **{
                f"{variant}_{name}_{i}": data
                for variant, surfaces in (("before", local), ("after", revised))
                for name, surface in surfaces.items()
                for i, data in enumerate(surface)
            },
            wall_edges=walls[0],
            wall_heights=walls[1],
            course=shapely.get_coordinates(path, include_z=True),
        )
    return {
        "walk_m": path.length,
        "triangles": len(link.triangles),
        "outlets": len(outlets),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--mesh", type=Path)
    options = parser.parse_args()
    print(json.dumps(review(options.cache, options.mesh)))
