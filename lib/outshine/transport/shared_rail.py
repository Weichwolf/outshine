"""Generate a single bed and switch assembly for overlapping ground tracks."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.geometry.sampling import SurfaceSampler

from .elevated_rail import BALLAST_WIDTH
from .rail_approaches import RailFormation
from .rail_ballast import fit_shared_ballast
from .rail_switch_hardware import SwitchHardware, plan_switch_hardware, switch_meshes
from .rail_turnouts import TrackLayout, rail_diamonds, track_layout

ALIGNMENT_ALLOWANCE_M = 0.20
STEM_TOLERANCE_M = 2e-5


@dataclass(frozen=True, slots=True)
class _SwitchBed:
    layout: TrackLayout
    formation: RailFormation
    hardware: SwitchHardware

    def product(self):
        return self.formation, switch_meshes(
            self.hardware,
            self.layout,
            self.formation.footprint,
            self.formation.surface.mesh,
        )


def _clip_axes(axes, domain):
    parts = shapely.get_parts(shapely.intersection(axes, domain))
    return parts[
        (shapely.get_type_id(parts) == 1) & (shapely.length(parts) >= BALLAST_WIDTH)
    ]


def _fit_switch_bed(outline, layout, axes, height, tunnels, overpasses):
    hardware = plan_switch_hardware(layout, axes, outline)
    if hardware is None:
        return None
    try:
        mesh, _ = fit_shared_ballast(
            outline, axes, height, tunnels, overpasses=overpasses
        )
        surface = SurfaceSampler(mesh, xy_tolerance_m=3e-6, height_tolerance_m=4e-6)
    except ValueError:
        return None
    centre = np.asarray(max(axes, key=shapely.length).coords)
    return _SwitchBed(layout, RailFormation(outline, centre, surface), hardware)


def _contains_switch(axes):
    if len(axes) != 2:
        return False
    main, branch = axes
    start = shapely.Point(main.coords[0])
    if not shapely.dwithin(start, shapely.Point(branch.coords[0]), STEM_TOLERANCE_M):
        return False
    overlap = main.intersection(branch.buffer(STEM_TOLERANCE_M))
    stem = max(
        (
            part.length
            for part in shapely.get_parts(overlap)
            if shapely.dwithin(part, start, STEM_TOLERANCE_M)
        ),
        default=0.0,
    )
    return (
        stem >= BALLAST_WIDTH
        and min(main.length, branch.length) - stem >= BALLAST_WIDTH
    )


def _local_switch_outlines(turnouts, allowed, blocked, covered):
    for switch in turnouts:
        paths = (switch.main, switch.branch)
        if not any(path.intersects(covered) for path in paths):
            continue
        axes = _clip_axes(paths, allowed)
        beds = shapely.buffer(
            axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
        )
        outline = shapely.union_all(beds, grid_size=1e-6).difference(blocked)
        for part in shapely.get_parts(outline):
            if part.geom_type != "Polygon" or not part.intersects(covered):
                continue
            local = _clip_axes(paths, part.buffer(2e-6).intersection(allowed))
            if _contains_switch(local):
                yield replace(switch, main=local[0], branch=local[1]), part


def _diamond_patch(diamond, allowed):
    pivot = diamond.axes[0].intersection(diamond.axes[1])
    axes = _clip_axes(diamond.axes, allowed)
    axes = tuple(axes[shapely.dwithin(axes, pivot, STEM_TOLERANCE_M)])
    if len(axes) != 2 or not axes[0].crosses(axes[1]):
        return None
    outline = shapely.union_all(
        shapely.buffer(axes, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"),
        grid_size=1e-6,
    )
    if outline.geom_type != "Polygon":
        return None
    return replace(diamond, axes=axes), outline


def ground_diamond_rails(
    courses, paths, allowed, blocked, height, tunnels, overpasses, occupied
):
    tracks = shapely.STRtree([line for _, line in courses])
    half = BALLAST_WIDTH / 2
    fitted = []
    for diamond in rail_diamonds(courses, paths, ALIGNMENT_ALLOWANCE_M):
        patch = _diamond_patch(diamond, allowed)
        if patch is None:
            continue
        local, outline = patch
        if (
            outline.intersection(blocked).area > 1e-6
            or outline.intersection(occupied).area > 1e-6
        ):
            continue
        peers = [
            i for i in tracks.query(outline, "dwithin", half) if i not in local.members
        ]
        if any(
            outline.intersection(
                tracks.geometries[i].buffer(half, cap_style="flat")
            ).area
            > 1e-6
            for i in peers
        ):
            continue
        below = tuple(
            t for t in tunnels if outline.intersects(t.footprint.difference(t.openings))
        )
        layout = TrackLayout((), (), (local,))
        bed = _fit_switch_bed(outline, layout, local.axes, height, below, overpasses)
        if bed is not None:
            fitted.append(bed.product())
            occupied = occupied.union(outline, grid_size=1e-6)
    return fitted


def _recover_switch_beds(
    layout, allowed, blocked, height, tunnels, claimed, overpasses
):
    covered = shapely.union_all([t.footprint.difference(t.openings) for t in tunnels])
    fixed = shapely.union_all([bed.formation.footprint for bed in claimed])
    fitted = []
    for switch, outline in _local_switch_outlines(
        layout.turnouts, allowed, blocked, covered
    ):
        if outline.intersection(fixed).area > 1e-6:
            continue
        neighbours = [
            bed
            for bed in fitted
            if outline.intersection(bed.formation.footprint).area > 1e-6
        ]
        footprint = shapely.union_all(
            [outline, *(bed.formation.footprint for bed in neighbours)], grid_size=1e-6
        )
        if (
            footprint.geom_type != "Polygon"
            or footprint.intersection(blocked).area > 1e-6
        ):
            continue
        group = TrackLayout(
            (), (*(turn for bed in neighbours for turn in bed.layout.turnouts), switch)
        )
        bed = _fit_switch_bed(footprint, group, group.axes, height, tunnels, overpasses)
        if bed is not None:
            replaced = {id(item) for item in neighbours}
            fitted = [item for item in fitted if id(item) not in replaced]
            fitted.append(bed)
    return fitted


def shared_tunnel_rails(
    candidates, courses, allowed, blocked, tunnels, height, *, overpasses=()
):
    beds = shapely.buffer(
        candidates, BALLAST_WIDTH / 2, cap_style="flat", join_style="mitre"
    )
    target = shapely.union_all([tunnel.footprint for tunnel in tunnels])
    components = shapely.get_parts(shapely.union_all(beds, grid_size=1e-6))
    near_cover = components[shapely.intersects(components, target)]
    if not len(near_cover):
        return ()
    layout = track_layout(courses, ALIGNMENT_ALLOWANCE_M)
    if not layout.turnouts:
        return ()
    axes = _clip_axes(layout.axes, allowed)
    result = []
    for outline in near_cover:
        if outline.intersection(blocked).area > 1e-6:
            continue
        boundary = outline.buffer(1e-6)
        source = shapely.covered_by(candidates, boundary)
        if np.count_nonzero(source) < 2:
            continue
        local_axes = axes[shapely.covered_by(axes, boundary)]
        if len(local_axes) < 2:
            continue
        bed = _fit_switch_bed(outline, layout, local_axes, height, tunnels, overpasses)
        if bed is not None:
            result.append(bed)
    recovered = _recover_switch_beds(
        layout, allowed, blocked, height, tunnels, result, overpasses
    )
    return [bed.product() for bed in (*result, *recovered)]
