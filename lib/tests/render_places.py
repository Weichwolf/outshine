"""Render the pinned comparison cameras used by the Python tests."""

import argparse
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from outshine.rendering.image import blender_run, gl_context, render_scene

from .fixtures.vegetation.catalog import load_holdout_anchors, load_sites, site_views
from .fixtures.vienna.catalog import ROOT, available_views, load_catalog, selected_views
from .fixtures.vienna.walk_reference import walk_keyframes
from .fixtures.weather.catalog import load_sites as load_weather_sites
from .fixtures.weather.catalog import site_views as weather_views


def vegetation_views(records, site_ids, catalog, atlas, *, walks):
    for site_id in dict.fromkeys(site_ids):
        site = records[site_id]
        for view, config in site_views(site, catalog):
            if atlas is not None:
                config = config | {"vegetation_atlas": atlas}
            yield view, config
            if walks and "walk" in site:
                profile = config["walks"][site["walk"]]
                if view["id"] == profile["origin"]:
                    yield from (
                        (frame, config)
                        for frame in walk_keyframes(view, config, profile)
                    )


def main():
    config = load_catalog()
    sites = load_sites()
    holdouts = {
        site["id"]: site for site in load_holdout_anchors() if "capture" in site
    }
    weather_sites = load_weather_sites()
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--place", action="append", choices=[v["id"] for v in available_views(config)]
    )
    selection.add_argument(
        "--vegetation-site",
        action="append",
        choices=sites,
        help="render the pinned views for a vegetation corpus site",
    )
    selection.add_argument(
        "--vegetation-holdout",
        action="append",
        choices=holdouts,
        help="render the pinned views for an independent vegetation holdout",
    )
    selection.add_argument(
        "--weather-site",
        action="append",
        choices=weather_sites,
        help="render the pinned weather comparisons for a corpus site",
    )
    parser.add_argument("--backend", choices=("blender", "glsl"), default="blender")
    parser.add_argument(
        "--weather-receipt", type=Path, help="ERA5 data for one weather site"
    )
    parser.add_argument("--weather-time", action="append", type=datetime.fromisoformat)
    parser.add_argument(
        "--dry-control", action="store_true", help="set airborne rain and snow to zero"
    )
    parser.add_argument("--blender", type=Path)
    parser.add_argument("--engine", choices=("eevee", "cycles"), default="eevee")
    parser.add_argument("--cycles-samples", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--sky-dir", type=Path)
    parser.add_argument("--export-sky", action="store_true")
    parser.add_argument("--linear", action="store_true")
    parser.add_argument("--display-linear", type=Path, nargs="+")
    parser.add_argument("--street-bounce", action="store_true")
    parser.add_argument("--street-sky", action="store_true")
    parser.add_argument(
        "--vegetation-atlas", type=Path, help="directory containing the compiled atlas"
    )
    parser.add_argument(
        "--vegetation-walks",
        action="store_true",
        help="also render keyframes along each pinned vegetation walk",
    )
    args = parser.parse_args()
    vegetation = args.vegetation_site or args.vegetation_holdout
    if args.vegetation_walks and not vegetation:
        parser.error(
            "--vegetation-walks requires --vegetation-site or --vegetation-holdout"
        )
    atlas = str(args.vegetation_atlas.resolve()) if args.vegetation_atlas else None
    if args.weather_receipt and (not args.weather_site or len(args.weather_site) != 1):
        parser.error("--weather-receipt requires one --weather-site")
    if (args.weather_time or args.dry_control) and not args.weather_receipt:
        parser.error("--weather-time and --dry-control require --weather-receipt")
    if args.weather_site:
        views = [
            entry
            for site_id in dict.fromkeys(args.weather_site)
            for entry in weather_views(weather_sites[site_id], config, sites)
        ]
    elif vegetation:
        records = sites if args.vegetation_site else holdouts
        views = vegetation_views(
            records, vegetation, config, atlas, walks=args.vegetation_walks
        )
    else:
        views = [(view, config) for view in selected_views(config, args.place)]
    if args.weather_receipt:
        from .fixtures.weather.era5 import load_era5_series

        series = load_era5_series(args.weather_receipt)
        timed_views = []
        for view, view_config in views:
            for instant in args.weather_time or [datetime.fromisoformat(view["utc"])]:
                state = series.at(instant)
                suffix = instant.astimezone(UTC).strftime("%Y%m%dT%H%M%S%fZ")
                if suffix.endswith("000000Z"):
                    suffix = suffix[:-7] + "Z"
                if args.dry_control:
                    state = replace(state, rain_mm_h=0.0, snowfall_cm_h=0.0)
                    suffix += "-dry"
                timed_view = view | {
                    "id": f"{view['id']}-{suffix}",
                    "utc": instant.isoformat(),
                    "observed_weather": asdict(state),
                }
                timed_views.append((timed_view, view_config))
        views = timed_views
    if atlas is not None and not vegetation:
        views = [
            (view, view_config | {"vegetation_atlas": atlas})
            for view, view_config in views
        ]
    default = (
        "glsl-agx"
        if args.display_linear
        else "glsl"
        if args.backend == "glsl"
        else "places"
    )
    output = args.output or ROOT / "build/shots" / default
    if args.display_linear:
        request = [list(map(str, args.display_linear)), str(output)]
        blender_run(
            "from outshine.rendering.blender import display_request; display_request()",
            request,
            args.blender,
        )
        return
    if args.export_sky or args.linear:
        from outshine.rendering.glsl import export_sky, render

        with gl_context() as ctx:
            for view, view_config in views:
                if args.export_sky:
                    export_sky(ctx, view, view_config, output)
                else:
                    render(
                        ctx,
                        view,
                        view_config,
                        output / (view["id"] + ".npy"),
                        sky_dir=args.sky_dir,
                        linear=True,
                        street_sky=args.street_sky,
                    )
        return
    for view, view_config in views:
        render_scene(
            view,
            view_config,
            output / (view["id"] + ".png"),
            backend=args.backend,
            engine=args.engine,
            blender=args.blender,
            sky_dir=args.sky_dir,
            street_bounce=args.street_bounce,
            street_sky=args.street_sky,
            cycles_samples=args.cycles_samples,
        )


if __name__ == "__main__":
    main()
