"""Replay a pinned single-bore railway traversal against the emitted mesh."""

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import shapely
from outshine.architecture.transport.rail_hardware import RAIL_TOP_ABOVE_BED
from outshine.architecture.transport.rail_tunnels import RailTunnel
from outshine.architecture.transport.tram_rails import RAIL_HEAD_WIDTH_M
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.rendering.image import render_scene
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.mesh import assemble
from outshine.world.scene import prepare_view
from outshine.world.sources import LocalScene

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class BoreCourse:
    tunnel: RailTunnel
    centre: np.ndarray
    normal: np.ndarray
    station: np.ndarray

    @classmethod
    def from_model(cls, local):
        (tunnel,) = local.architecture.rail_tunnels
        edges = tunnel.bore.points[:, [0, -1]]
        centre = edges.mean(axis=1)
        across = edges[:, 1, :2] - edges[:, 0, :2]
        normal = across / np.linalg.norm(across, axis=1)[:, None]
        station = np.r_[
            0, np.cumsum(np.linalg.norm(np.diff(centre[:, :2], axis=0), axis=1))
        ]
        return cls(tunnel, centre, normal, station)

    def at(self, stations, coordinates):
        return np.stack(
            [np.interp(stations, self.station, axis) for axis in coordinates.T], axis=-1
        )


def check_running_surfaces(local, course, gauge, step):
    length = course.station[-1]
    stations = np.linspace(0.001, length - 0.001, 1 + int(np.ceil(length / step)))
    xy = course.at(stations, course.centre[:, :2])
    first, last = course.station[list(course.tunnel.bore.covered)]
    core = (stations >= first) & (stations <= last)
    if course.tunnel.clip_bounds is not None:
        core |= shapely.contains_xy(shapely.box(*course.tunnel.clip_bounds), *xy.T)
    else:
        core[:] = True
    xy, stations = xy[core], stations[core]
    normal = course.at(stations, course.normal)
    spread = normal * ((gauge + RAIL_HEAD_WIDTH_M) / 2)
    heads = indexed_surface_elevations(local["rail head"])
    ballast = indexed_surface_elevations(local["rail ballast"])
    for label, elevations in (
        ("left running rail", heads(xy - spread)),
        ("right running rail", heads(xy + spread)),
        ("ballast", ballast(xy)),
    ):
        if not np.isfinite(elevations).all():
            gaps = stations[~np.isfinite(elevations)]
            raise ValueError(f"{label} absent at {gaps[0]:.3f} m ({len(gaps)} samples)")
    return len(stations)


def check_body_poses(local, course, vehicle):
    half_length = vehicle["body_length_m"] / 2
    half_width = vehicle["body_width_m"] / 2
    half_wheelbase = vehicle["wheelbase_m"] / 2
    trim = half_length + vehicle["end_margin_m"]
    reach = course.station[-1] - 2 * trim
    if reach <= 0:
        raise ValueError("the vehicle needs a longer course")
    stations = trim + np.linspace(
        0, reach, 1 + int(np.ceil(reach / vehicle["pose_step_m"]))
    )
    rear = course.at(stations - half_wheelbase, course.centre)
    front = course.at(stations + half_wheelbase, course.centre)
    tangent = front - rear
    tangent /= np.linalg.norm(tangent, axis=1)[:, None]
    right = np.column_stack((tangent[:, 1], -tangent[:, 0], np.zeros(len(tangent))))
    right /= np.linalg.norm(right, axis=1)[:, None]
    centre = (rear + front) / 2 + [
        0,
        0,
        RAIL_TOP_ABOVE_BED + vehicle["base_above_rail_m"],
    ]
    corners = centre[:, None, :] + (
        tangent[:, None, :] * (half_length * np.array([-1, 1, 1, -1]))[None, :, None]
        + right[:, None, :] * (half_width * np.array([-1, -1, 1, 1]))[None, :, None]
    )
    floor = corners[:, [[0, 1, 2], [0, 2, 3]]].reshape(-1, 3, 3)
    sweep = ClearanceCut(floor, vehicle["body_height_m"])
    running = {"rail head", "rail sleeper", "rail ballast"}
    for material, (vertices, faces) in local.items():
        if material not in running and sweep.intersects_surface(vertices, faces):
            raise ValueError(f"inspection vehicle intersects {material}")
    return len(stations)


def replay_config(path, cache):
    review = json.loads(path.read_text())
    cases = json.loads((path.parent / "cases.json").read_text())
    supplemental = json.loads((path.parent / "supplemental.json").read_text())
    context = next(
        row for row in supplemental["contexts"] if row["id"] == review["context"]
    )
    receipts = (*cases["sources"].values(), context["source_receipts"])
    pins = {row["url"]: row["sha256"] for rows in receipts for row in rows}
    config = {
        key: review[key] for key in ("utc", "seed", "eye_height_m", "vertical_fov_deg")
    }
    config.update(
        source_cache=str(cache),
        source_snapshot=cases["source_snapshot"],
        source_pins=pins | review["source_pins"],
        rail_designs=context["rail_designs"],
    )
    return review, config


def render_traversal(review, config, output):
    views = {view["id"]: view for view in review["views"]}
    for record in review["traversal_views"]:
        view = views[record["portal"]] | record["camera"]
        light = review["inspection_light"] | record["light"]
        render_scene(
            view,
            config | {"spotlights": [light]},
            output / f"{view['id']}.png",
            engine="cycles",
            cycles_samples=review["cycles_samples"],
        )


def check_course(local, label, gauge, vehicle):
    course = BoreCourse.from_model(local)
    samples = check_running_surfaces(local, course, gauge, vehicle["rail_step_m"])
    poses = check_body_poses(local, course, vehicle)
    print(
        f"{label} {course.station[-1]:.2f} m, {samples} rail samples, {poses} clear vehicle poses",
        flush=True,
    )
    return course


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--cache", type=Path, default=Path("build/reference-sources"))
    parser.add_argument("--render", type=Path, help="write Cycles traversal keyframes")
    args = parser.parse_args()
    review, config = replay_config(HERE / args.fixture, args.cache)
    vehicle = review["inspection_vehicle"]
    gauges = {design["gauge_mm"] / 1000 for design in config["rail_designs"]}
    (gauge,) = gauges
    for view in review["views"]:
        check_course(prepare_view(view, config).local, view["id"], gauge, vehicle)
    for window in review.get("buried_windows", ()):
        radius = window["radius_m"]
        source = LocalScene(
            window,
            config["source_snapshot"],
            config["source_cache"],
            radius,
            pins=config["source_pins"],
            rail_designs=config["rail_designs"],
        )
        course = check_course(assemble(source, radius), window["id"], gauge, vehicle)
        bounds = shapely.box(-radius, -radius, radius, radius)
        if (
            not course.tunnel.bore.openings.is_empty
            or shapely.intersects_xy(bounds, *course.centre[[0, -1], :2].T).any()
        ):
            raise ValueError(f"{window['id']}: expected a buried interior window")
    if args.render is not None:
        render_traversal(review, config, args.render)


if __name__ == "__main__":
    main()
