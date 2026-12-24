"""Render the pinned comparison cameras used by the Python tests."""

import argparse
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

from outshine.rendering.image import blender_run, gl_context, render_scene

from .fixtures.vegetation.catalog import load_holdout_captures, load_sites, site_views
from .fixtures.vienna.catalog import ROOT, available_views, load_catalog, selected_views
from .fixtures.vienna.walk_reference import walk_keyframes, walk_samples
from .fixtures.weather.catalog import load_sites as load_weather_sites
from .fixtures.weather.catalog import site_views as weather_views


def vegetation_replay_atlas(site, override):
    if override is not None or "atlas_replay" not in site:
        return override
    from .fixtures.vegetation.build_atlas import replay_atlas

    return str(replay_atlas(site))


def vegetation_views(records, site_ids, catalog, atlas, *, walks):
    for site_id in dict.fromkeys(site_ids):
        site = records[site_id]
        site_atlas = vegetation_replay_atlas(site, atlas)
        for view, config in site_views(site, catalog):
            if site_atlas is not None:
                config = config | {"vegetation_atlas": site_atlas}
            yield view, config
            if walks and "walk" in site:
                profile = config["walks"][site["walk"]]
                if view["id"] == profile["origin"]:
                    yield from (
                        (frame, config)
                        for frame in walk_keyframes(view, config, profile)
                    )


def vegetation_walk_samples(site, catalog, atlas, indices):
    atlas = vegetation_replay_atlas(site, atlas)
    for view, config in site_views(site, catalog):
        profile = config["walks"][site["walk"]]
        if view["id"] == profile["origin"]:
            if atlas is not None:
                config = config | {"vegetation_atlas": atlas}
            return [(frame, config) for frame in walk_samples(view, config, profile, indices)]
    raise ValueError(f"{site['id']}: missing pinned walk origin")


def render_pairs(views, output, *, engine, blender, sky_dir, **options):
    """Retain matched scene-linear frames and apply one display transform to both."""
    linear = output / "linear"
    linear.mkdir(parents=True, exist_ok=True)
    display_sources = []
    sky_output = sky_dir or output / "sky"
    for view, config in views:
        if sky_dir is None:
            from outshine.rendering.glsl import export_sky
            from outshine.world.scene import prepare_view

            with gl_context() as ctx:
                export_sky(ctx, prepare_view(view, config), view, sky_output)
        for backend, label in (("glsl", "glsl"), ("blender", engine)):
            frame = linear / f"{view['id']}-{label}.npy"
            render_scene(
                view,
                config,
                frame,
                backend=backend,
                engine=engine,
                blender=blender,
                sky_dir=sky_output,
                linear=True,
                **options,
            )
            display_sources.append(str(frame))
    if display_sources:
        blender_run(
            "from outshine.rendering.blender import display_request; display_request()",
            [display_sources, str(output)],
            blender,
        )


def main():
    config = load_catalog()
    sites = load_sites()
    holdouts = load_holdout_captures()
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
        help="render pinned views for a vegetation holdout or its archived replay",
    )
    selection.add_argument(
        "--weather-site",
        action="append",
        choices=weather_sites,
        help="render the pinned weather comparisons for a corpus site",
    )
    parser.add_argument(
        "--view", action="append",
        help="render only named views from the selected sites or holdouts (repeatable)",
    )
    rendering = parser.add_mutually_exclusive_group()
    rendering.add_argument("--backend", choices=("blender", "glsl"), default="blender")
    rendering.add_argument(
        "--paired",
        action="store_true",
        help="render both backends with a shared sky and apply the same AgX view",
    )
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
    parser.add_argument("--cycles-device", choices=("gpu", "cpu"), default="gpu")
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--baseline-cache",
        type=Path,
        help="record a new Vienna reference with the supplied cache and its own PNG source receipts",
    )
    parser.add_argument("--sky-dir", type=Path)
    parser.add_argument("--export-sky", action="store_true")
    parser.add_argument(
        "--linear", action="store_true", help="write scene-linear RGB NPY"
    )
    parser.add_argument("--display-linear", type=Path, nargs="+")
    parser.add_argument("--street-bounce", action="store_true")
    parser.add_argument("--street-sky", action="store_true")
    parser.add_argument(
        "--vegetation-atlas", type=Path,
        help="use a compiled atlas directory in place of the site's pinned replay atlas",
    )
    walk = parser.add_mutually_exclusive_group()
    walk.add_argument(
        "--vegetation-walks",
        action="store_true",
        help="also render keyframes along each pinned vegetation walk",
    )
    walk.add_argument(
        "--vegetation-walk-sample",
        action="append",
        type=int,
        help="render only the selected zero-based stations of one pinned vegetation walk",
    )
    args = parser.parse_args()
    if args.baseline_cache is not None:
        if not args.place or not args.baseline_cache.is_dir():
            parser.error("--baseline-cache requires an existing cache and explicit --place selections")
        config.pop("source_pins")
        config["source_cache"] = str(args.baseline_cache.resolve())
    if args.paired and (args.linear or args.export_sky or args.display_linear):
        parser.error("--paired includes scene-linear, sky and display output")
    vegetation = args.vegetation_site or args.vegetation_holdout
    if args.view and not (vegetation or args.weather_site):
        parser.error("--view requires a vegetation site, holdout or weather site")
    if args.vegetation_walks and not vegetation:
        parser.error(
            "--vegetation-walks requires --vegetation-site or --vegetation-holdout"
        )
    if args.vegetation_walk_sample is not None and not vegetation:
        parser.error("--vegetation-walk-sample requires one vegetation site or holdout")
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
        if args.vegetation_walk_sample is not None:
            unique_sites = tuple(dict.fromkeys(vegetation))
            if len(unique_sites) != 1 or "walk" not in records[unique_sites[0]]:
                parser.error("--vegetation-walk-sample requires one site with a pinned walk")
            try:
                views = vegetation_walk_samples(
                    records[unique_sites[0]], config, atlas, args.vegetation_walk_sample
                )
            except ValueError as error:
                parser.error(str(error))
        else:
            views = vegetation_views(
                records, vegetation, config, atlas, walks=args.vegetation_walks
            )
    else:
        views = [(view, config) for view in selected_views(config, args.place)]
    if args.view:
        requested = set(args.view)
        views = [(view, cfg) for view, cfg in views if view["id"] in requested]
        missing = requested.difference(view["id"] for view, _ in views)
        if missing:
            parser.error(f"unknown view for the selected sites: {', '.join(sorted(missing))}")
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
    if args.paired or args.display_linear or args.linear or args.export_sky:
        default = "experiments"
    elif args.backend == "glsl":
        default = "places"
    else:
        default = "showcase" if args.engine == "cycles" else "experiments"
    output = args.output or ROOT / "build/shots" / default
    if args.paired:
        render_pairs(
            views,
            output,
            engine=args.engine,
            blender=args.blender,
            sky_dir=args.sky_dir,
            street_bounce=args.street_bounce,
            street_sky=args.street_sky,
            cycles_samples=args.cycles_samples,
            cycles_device=args.cycles_device,
        )
        return
    if args.display_linear:
        request = [list(map(str, args.display_linear)), str(output)]
        blender_run(
            "from outshine.rendering.blender import display_request; display_request()",
            request,
            args.blender,
        )
        return
    if args.export_sky:
        from outshine.rendering.glsl import export_sky
        from outshine.world.scene import prepare_view

        with gl_context() as ctx:
            for view, view_config in views:
                export_sky(ctx, prepare_view(view, view_config), view, output)
        return
    suffix = ".npy" if args.linear else ".png"
    for view, view_config in views:
        render_scene(
            view,
            view_config,
            output / (view["id"] + suffix),
            backend=args.backend,
            engine=args.engine,
            blender=args.blender,
            sky_dir=args.sky_dir,
            street_bounce=args.street_bounce,
            street_sky=args.street_sky,
            cycles_samples=args.cycles_samples,
            cycles_device=args.cycles_device,
            linear=args.linear,
        )


if __name__ == "__main__":
    main()
