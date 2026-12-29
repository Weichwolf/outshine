"""Check station alternatives on emitted surfaces and isolated stair revisions."""

from math import hypot

import numpy as np
import shapely
from outshine.architecture.transport.road_grade_contacts import surface_index
from outshine.architecture.transport.walk_clearance import WALK_FINISH_ALLOWANCE_M
from outshine.contracts import Mesh
from outshine.geometry.surface_overlay import CONTACT_TOLERANCE_M, face_height


def _strip_run(axis, point, width, upper_mm):
    """Check a transverse path independently of the rational projection."""
    run = 0.0
    for segment in shapely.get_segments(axis):
        a, b = np.asarray(segment.coords)
        along = (np.asarray(point.coords[0]) - a) @ (b - a)
        offset = segment.distance(point)
        length = run + segment.project(point) + offset
        if (
            -1e-10 <= along <= segment.length**2 + 1e-10
            and offset <= width / 2 + 1e-12
            and length * 1000 <= upper_mm + 1e-8
        ):
            return length
        run += segment.length
    raise AssertionError("No supported transverse witness")


def _check_obstruction(world, search, axis, level, hit):
    """Recover a face point and its clearance margin from the published mesh."""
    points, faces = world[hit.material]
    triangle = np.asarray(hit.triangle)
    assert np.any(np.all(points[faces] == triangle, axis=(1, 2)))
    u, v = hit.weights
    assert min(u, v, 1 - u - v) > 0
    contact = np.array([1 - u - v, u, v]) @ triangle
    point = shapely.Point(contact[:2])
    slope = hypot(search.maximum_grade, search.maximum_crossfall)
    length = _strip_run(axis, point, search.width, hit.run_upper_mm)
    delta = contact[2] - level
    slack = min(delta - WALK_FINISH_ALLOWANCE_M, search.headroom - delta)
    margin = slack - slope * length - CONTACT_TOLERANCE_M
    assert 0 < hit.intrusion_mm <= 1000 * margin + 1e-8
    return {
        "material": hit.material,
        "point_enu_m": contact.tolist(),
        "run_upper_mm": hit.run_upper_mm,
        "intrusion_mm": hit.intrusion_mm,
    }


def _check_platform_level(pavement, index, target, level):
    """Require the proposed platform lip to meet actual nonvertical paving."""
    point = shapely.Point(target)
    near = index.query(point, "dwithin", distance=CONTACT_TOLERANCE_M)
    for face in near:
        panel = index.geometries[face]
        if panel.area <= CONTACT_TOLERANCE_M**2:
            continue
        xy = np.asarray(shapely.shortest_line(point, panel).coords)[-1:]
        z = face_height(pavement, [face], xy)[0]
        if abs(z - level) <= CONTACT_TOLERANCE_M:
            return
    raise AssertionError("No emitted support for the platform level")


def _transfer_trial(hall, trial):
    """Check a dry-run transfer independently of the retained strip witnesses."""
    trials = trial.route.transfers
    assert all(t.reason and t.transfer is None for t in trials[:-1])
    selected = trials[-1]
    fit = selected.transfer
    report = {
        "advance_m": selected.advance,
        "rejections": [t.reason for t in trials if t.reason],
        "seated": trial.seated_platform is not None,
    }
    if selected.profile_failure:
        report["rest_rejection"] = selected.profile_failure
    elif selected.extensions_mm:
        report["rest_extensions_mm"] = list(selected.extensions_mm)
    if fit is None:
        assert selected.reason and not report["seated"]
        return report
    assert selected.reason is None
    low, high = fit.stair.ports
    tol = CONTACT_TOLERANCE_M
    assert fit.approach.coords[0] == hall.link.route.coords[-1]
    assert fit.approach.coords[-1] == low.point
    assert fit.floor.buffer(tol).covers(shapely.LineString(low.edge))
    assert abs(low.elevation - hall.elevation) <= tol
    assert np.all(
        (np.diff(fit.stair.heights) >= 0) & (np.diff(fit.stair.heights) <= 0.20 + tol)
    )
    assert trial.platform.footprint.covers(fit.landing)
    assert fit.landing.buffer(tol).covers(shapely.LineString(high.edge))
    assert fit.shaft.equals(fit.stair.footprint.intersection(trial.platform.footprint))
    panels = [(fit.floor, low.elevation), (fit.landing, high.elevation)]
    panels.extend(zip(fit.stair.treads, fit.stair.heights, strict=True))
    for opening in fit.openings:
        block = opening.owner.polygon
        solid = shapely.union_all(opening.piers)
        assert solid.union(opening.corridor).buffer(tol).covers(block)
        assert opening.soffit + 0.40 <= opening.owner.top + tol
        for panel, z in panels:
            overlap = panel.intersection(block)
            if overlap.area > tol**2:
                assert opening.sole <= z
                assert z + 2.50 <= opening.soffit + tol
                assert not solid.intersects(overlap.buffer(-tol))
    revised = trial.seated_platform
    if revised is not None:
        assert revised is not trial.platform
        assert revised.footprint.equals(
            trial.platform.footprint.difference(fit.stair.footprint)
        )
        assert len(revised.landings) == len(trial.platform.landings) + 1
        patch = revised.walk_surfaces[-1]
        edge = shapely.LineString(high.edge)
        assert shapely.union_all(patch.index.geometries).buffer(tol).covers(edge)
        samples = shapely.get_coordinates(shapely.segmentize(edge, 0.05))
        assert np.all(abs(patch.heights(samples) - high.elevation) <= tol)
    report.update(
        risers=int(np.count_nonzero(np.diff(fit.stair.heights))),
        shaft_m2=round(fit.shaft.area, 3),
        buildings=len(fit.openings),
    )
    return report


def hall_approaches(world, hall, case):
    """Check fixed-strip witnesses using emitted vertices and metric projections."""
    (search,) = (s for s in world.architecture.access.hall_searches if s.hall is hall)
    assert search.headroom == case["headroom_m"]
    assert search.width == case["width_m"]
    assert search.maximum_grade == case["maximum_grade"]
    assert search.maximum_crossfall == case["maximum_crossfall"]
    slope = hypot(search.maximum_grade, search.maximum_crossfall)
    points, faces = world["paving"]
    paving = points[np.unique(faces)]
    pavement = Mesh(points, faces)
    index = surface_index(pavement)
    results = []
    for trial in search.approaches:
        assert trial.axis.coords[0] == hall.link.route.coords[-1]
        assert trial.platform.footprint.dwithin(
            shapely.Point(trial.axis.coords[-1]), CONTACT_TOLERANCE_M
        )
        item = {"axis_m": round(trial.axis.length, 3), "status": trial.status}
        if trial.contact is not None:
            contact = np.asarray(trial.contact)
            assert np.any(np.all(paving == contact, axis=1))
            assert trial.platform.footprint.dwithin(
                shapely.Point(contact[:2]), CONTACT_TOLERANCE_M
            )
            z = trial.platform.heights(contact[None, :2])[0]
            assert abs(z - contact[2]) <= CONTACT_TOLERANCE_M
            point = shapely.Point(contact[:2])
            length = _strip_run(
                trial.axis, point, search.width, trial.bound.run_upper_mm
            )
            rise = abs(hall.elevation - contact[2]) - 2 * CONTACT_TOLERANCE_M
            if trial.bound.deficit_mm > 0:
                assert 1000 * (rise - slope * length) >= trial.bound.deficit_mm - 1e-8
            item.update(
                contact_enu_m=trial.contact,
                run_upper_mm=trial.bound.run_upper_mm,
                minimum_run_mm=trial.bound.minimum_run_mm,
                deficit_mm=trial.bound.deficit_mm,
            )
        item["obstructions"] = [
            _check_obstruction(world, search, trial.axis, hall.elevation, hit)
            for hit in trial.obstructions
        ]
        target = trial.platform.heights(np.asarray(trial.axis.coords)[-1:])[0]
        if trial.platform_obstructions:
            _check_platform_level(pavement, index, trial.axis.coords[-1], target)
        item["platform_obstructions"] = [
            _check_obstruction(world, search, trial.axis.reverse(), target, hit)
            for hit in trial.platform_obstructions
        ]
        item["stair_trial"] = _transfer_trial(hall, trial)
        results.append(item)
    for expected in case.get("hall_shared_rests", ()):
        (item,) = (
            row for row in results if abs(row["axis_m"] - expected["axis_m"]) <= 0.01
        )
        assert item["stair_trial"]["seated"]
        assert item["stair_trial"]["rest_extensions_mm"] == expected["extensions_mm"]
    seated = sum(item["stair_trial"]["seated"] for item in results)
    assert seated >= case.get("minimum_seated_stair_trials", 0), results
    # A newly open hall end may still lead to a blocked platform end.
    for field, obstructed in (
        ("hall_obstructed_strips_m", True),
        ("hall_open_strips_m", False),
    ):
        for axis in case.get(field, ()):
            (item,) = (item for item in results if abs(item["axis_m"] - axis) <= 0.01)
            assert bool(item["obstructions"]) == obstructed, item
    for axis in case.get("platform_obstructed_strips_m", ()):
        (item,) = (item for item in results if abs(item["axis_m"] - axis) <= 0.01)
        assert any(
            hit["run_upper_mm"] <= 210 and hit["intrusion_mm"] >= 590
            for hit in item["platform_obstructions"]
        )
    for expected in case["hall_fixed_strips"]:
        assert any(
            abs(item["axis_m"] - expected["axis_m"]) <= 0.01
            and item.get("deficit_mm", 0) >= expected["minimum_deficit_mm"]
            for item in results
        ), results
    return results
