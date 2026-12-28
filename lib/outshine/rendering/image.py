"""Render one camera to one PNG with Blender or the GLSL reference backend."""

import gc
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from itertools import count
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from outshine.rendering.timing import CPU_SCOPE, cpu_time
from outshine.world import LOCAL_RADIUS_M


@dataclass(frozen=True, slots=True)
class Camera:
    latitude: float
    longitude: float
    heading_deg: float
    pitch_deg: float = 0.0
    height_m: float = 1.7
    vertical_fov_deg: float = 54.0
    above_ground: bool = True
    exposure_ev: float = 0.0
    offset_east_north_m: tuple[float, float] = (0.0, 0.0)

    def __post_init__(self):
        if len(self.offset_east_north_m) != 2 or not all(
            isfinite(value) and abs(value) < LOCAL_RADIUS_M
            for value in self.offset_east_north_m
        ):
            raise ValueError("camera offset must stay inside the local terrain window")

        if (
            not all(
                map(
                    isfinite,
                    (
                        self.latitude,
                        self.longitude,
                        self.heading_deg,
                        self.pitch_deg,
                        self.height_m,
                        self.vertical_fov_deg,
                        self.exposure_ev,
                    ),
                )
            )
            or abs(self.latitude) >= 85.05112878
            or abs(self.longitude) > 180
            or abs(self.pitch_deg) >= 90
            or not 0 < self.vertical_fov_deg < 180
        ):
            raise ValueError(
                "finite camera pose in the Web Mercator source domain required"
            )


def render_png(
    camera,
    output,
    *,
    backend="blender",
    time=None,
    weather="clear",
    surface_weather=None,
    weather_series=None,
    cache="build/reference-sources",
    snapshot="latest",
    blender=None,
    engine="eevee",
    cycles_device="gpu",
    vegetation_atlas=None,
    sky_brightness_mag_arcsec2=None,
    airglow_scale=1.0,
    geomagnetic_activity=None,
    spotlights=(),
    rail_designs=(),
    indoor_routes=(),
    buried_rails=(),
    suspension_designs=(),
    transport_attributes=(),
    water_bridge_profiles=(),
    masonry_vaults=(),
):
    """Render a geographic view. Camera height is above solved ground by default.

    East and north offsets move the eye within a shared geographic frame.
    Camera exposure adds stops to the selected renderer's display preset.
    Cloudy views can use a surface weather sample with elevation_m, temperature_c
    and dew_point_c to estimate the cloud base from the same station for all poses.
    A WeatherSeries supplies time-interpolated clouds, precipitation, fog and wind.
    The optional V-band sky brightness sets an above-horizon radiance floor in
    magnitudes per square arcsecond.
    Airglow scale multiplies the reference nocturnal emission, with zero disabling it.
    Pass observed kp, dst_nt and ae_nt in geomagnetic_activity for the scenario time.
    Spotlights supply geodetic positions, beam geometry and intensity for this frame.
    Rail designs declare gauge and maximum bore grade for mapped OSM way IDs.
    Indoor routes supply original node and way records, an ordered itinerary of
    way and endpoint IDs, two levelled landings, an escalator and a surface way.
    The supplied rise estimate is attached to the assembled exterior threshold.
    Buried rails supply original track chains, a fixed bed datum and a bore profile.
    Suspension designs supplement mapped outlines with a shared cable profile.
    Transport attributes supplement identified vector ways from versioned OSM tags.
    Water bridge profiles supply camber or an evidenced navigation opening for
    a mapped bridge outline.
    Masonry vaults supply measured span, covered length and crown by upper way ID.
    """
    time = datetime.now(UTC) if time is None else time
    if time.utcoffset() is None:
        raise ValueError("an explicit timezone is required")
    place = {
        "id": "camera",
        "latitude": camera.latitude,
        "longitude": camera.longitude,
        "heading_deg": camera.heading_deg,
        "pitch_deg": camera.pitch_deg,
        "vertical_fov_deg": camera.vertical_fov_deg,
        "exposure_ev": camera.exposure_ev,
        "weather": weather,
    }
    if any(camera.offset_east_north_m):
        place["offset_east_north_m"] = list(camera.offset_east_north_m)
    if not camera.above_ground:
        place["absolute_eye_m"] = camera.height_m
    if weather_series is not None:
        place["observed_weather"] = asdict(weather_series.at(time))
    config = {
        "utc": time.isoformat(),
        "eye_height_m": camera.height_m,
        "vertical_fov_deg": camera.vertical_fov_deg,
        "seed": 2083,
        "surface_weather": surface_weather,
        "source_snapshot": snapshot,
        "source_cache": str(Path(cache).resolve()),
    }
    if not isfinite(airglow_scale) or airglow_scale < 0:
        raise ValueError("airglow scale must be finite and nonnegative")
    if airglow_scale != 1.0:
        config["airglow_scale"] = airglow_scale
    if rail_designs:
        config["rail_designs"] = rail_designs
    if indoor_routes:
        config["indoor_routes"] = indoor_routes
    if buried_rails:
        config["buried_rails"] = buried_rails
    if suspension_designs:
        config["suspension_designs"] = suspension_designs
    if transport_attributes:
        config["transport_attributes"] = transport_attributes
    if water_bridge_profiles:
        config["water_bridge_profiles"] = water_bridge_profiles
    if masonry_vaults:
        config["masonry_vaults"] = masonry_vaults
    if vegetation_atlas is not None:
        config["vegetation_atlas"] = str(Path(vegetation_atlas).resolve())
    if sky_brightness_mag_arcsec2 is not None:
        if not isfinite(sky_brightness_mag_arcsec2):
            raise ValueError("sky brightness must be finite")
        config["sky_brightness_mag_arcsec2"] = sky_brightness_mag_arcsec2
    if geomagnetic_activity is not None:
        from outshine.weather.geomagnetic import GeomagneticActivity

        GeomagneticActivity(**geomagnetic_activity)
        config["geomagnetic_activity"] = dict(geomagnetic_activity)
    if spotlights:
        from .spotlights import Spotlight

        config["spotlights"] = [
            asdict(light if isinstance(light, Spotlight) else Spotlight(**light))
            for light in spotlights
        ]
    return render_scene(
        place, config, output, backend=backend, engine=engine, blender=blender,
        cycles_device=cycles_device,
    )


_context_lock = threading.RLock()
_nvidia_driver = Path("/proc/driver/nvidia")


@contextmanager
def _shader_cache():
    # A full shared NVIDIA cache can recompile the large surface shader
    # on every launch. The driver picks its directory at context creation.
    key = "__GL_SHADER_DISK_CACHE_PATH"
    if key in os.environ or os.environ.get("__GL_SHADER_DISK_CACHE") == "0" or not _nvidia_driver.is_dir():
        yield
        return
    try:
        root = os.environ.get("XDG_CACHE_HOME")
        cache = Path(root) if root and Path(root).is_absolute() else Path.home() / ".cache"
        directory = cache / "outshine"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except (OSError, RuntimeError):
        yield
        return
    os.environ[key] = str(directory)
    try:
        yield
    finally:
        os.environ.pop(key, None)


def gl_context():
    import moderngl

    create = moderngl.create_standalone_context
    if not sys.platform.startswith("linux"):
        return create(require=410)

    with _context_lock, _shader_cache():
        return _linux_context(create)


def _linux_context(create):
    # A desktop session can expose only software GL on a machine with EGL GPUs.
    software = ("llvmpipe", "softpipe", "swrast", "software rasterizer")
    if "GLCONTEXT_DEVICE_INDEX" in os.environ:
        return create(require=410, backend="egl")
    software_index = None
    for index in count():
        try:
            context = create(require=410, backend="egl", device_index=index)
        except Exception as error:
            # glcontext reports both inaccessible devices and end of enumeration
            # as Exception. Only initialization failure identifies a present device.
            if str(error).startswith("eglInitialize failed"):
                continue
            if software_index is None and not os.environ.get("DISPLAY"):
                raise
            break
        renderer = context.info["GL_RENDERER"].lower()
        if not any(driver in renderer for driver in software):
            return context
        context.release()
        software_index = index

    if os.environ.get("DISPLAY"):
        try:
            return create(require=410)
        except Exception:
            if software_index is None:
                raise
    return create(require=410, backend="egl", device_index=software_index)


def blender_run(expression, request, binary=None):
    binary = binary or shutil.which("blender")
    if binary is None and sys.platform == "darwin":
        app = Path("/Applications/Blender.app/Contents/MacOS/Blender")
        if app.is_file():
            binary = app
    if binary is None:
        raise FileNotFoundError("Blender is required. Set --blender or put it on PATH.")
    gpu_backend = "metal" if sys.platform == "darwin" else "vulkan"
    python_paths = dict.fromkeys(
        [
            str(Path(__file__).resolve().parents[2]),
            *(entry for entry in sys.path if Path(entry).name == "site-packages"),
        ]
    )
    with ExitStack() as stack:
        directory = stack.enter_context(TemporaryDirectory(prefix="outshine-blender-"))
        payload = Path(directory) / "request.json"
        payload.write_text(json.dumps(request))
        command = [
            str(binary),
            "--gpu-backend",
            gpu_backend,
            "-b",
            "--factory-startup",
            "--python-use-system-env",
            "--python-exit-code",
            "1",
            "--python-expr",
            expression,
            "--",
            str(payload),
        ]
        process_options = {}
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            import fcntl

            lock_directory = Path.home() / ".cache" / "outshine"
            lock_directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_path = lock_directory / f"blender-{socket.gethostname()}.lock"
            lock = stack.enter_context(lock_path.open("a"))
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            # Blender can outlive the Python client after an interruption.
            process_options["pass_fds"] = (lock.fileno(),)
            adjustment = max(0, 10 - os.getpriority(os.PRIO_PROCESS, 0))
            command[:0] = ["nice", "-n", str(adjustment)]
        subprocess.run(
            command,
            env=os.environ | {"PYTHONPATH": os.pathsep.join(python_paths)},
            check=True,
            **process_options,
        )


def _needs_sky_archive(place, config, backend):
    weather = place.get("weather", config.get("weather", "clear"))
    if place.get("observed_weather") is not None or weather in (
        "broken-cloud",
        "overcast",
    ):
        return True
    # GLSL can compute clear daylight in its own pass. Blender needs the same radiance.
    if backend == "blender":
        return True
    if config.get("airglow_scale", 1.0) == 0:
        return False
    from outshine.world.celestial import celestial_bodies

    from .sky_environment import AIRGLOW_TWILIGHT_START

    sky = celestial_bodies(
        place["latitude"],
        place["longitude"],
        place.get("absolute_eye_m", 0.0),
        datetime.fromisoformat(place.get("utc", config["utc"])),
    )
    return sky.sun.direction[2] < AIRGLOW_TWILIGHT_START


def _compute_context(resources):
    from .elevation_compute import elevation_compute
    from .mesh_compute import mesh_compute
    from .segment_compute import segment_compute

    # Fitted local roads need the same cut and height queries as regional tiles.
    ctx = resources.enter_context(gl_context())
    resources.enter_context(mesh_compute(ctx))
    resources.enter_context(segment_compute(ctx))
    resources.enter_context(elevation_compute(ctx))
    return ctx


@contextmanager
def _scene_allocations(*, resident=False):
    """Batch older-generation scans while the scene graph is still growing."""
    # A frame builds millions of short-lived coordinates around a retained
    # world. Keep young collections active and avoid repeatedly walking that
    # same live world. Respect custom policies and shared interpreters.
    original = gc.get_threshold()
    if (
        sys.implementation.name != "cpython" or not gc.isenabled()
        or threading.active_count() != 1 or original not in ((700, 10, 10), (2000, 10, 10))
    ):
        yield
        return
    gc.set_threshold(original[0], original[1], 64)
    building = gc.get_threshold()
    try:
        yield
        # Restoring the normal limit can leave a whole-world scan due on
        # the next young collection. Finish it before handing over to motion.
        if resident and gc.get_threshold() == building and gc.isenabled() and gc.get_count()[2] >= original[2]:
            gc.collect()
    finally:
        if gc.get_threshold() == building:
            gc.set_threshold(*original)


@contextmanager
def resident_scene(place, config, *, sky_dir=None, street_sky=False, panorama=True):
    """Yield a callable renderer for a fitted scene.

    draw(look, offset_east_north_m=xy) completes one view. For continuous
    movement, draw.sequence(poses) accepts (look, xy) pairs and overlaps
    two frames. Consume each display before requesting the next one.
    Offsets are absolute in the original local frame. None turns at the
    current station. Static geometry and coverage stay fixed.
    Set panorama=False to shade geometry directly on every turn.
    """
    from outshine.materials.detail_cache import material_tiles
    from outshine.sources.elevation import shared_terrain_rasters
    from outshine.vegetation.template_cache import woodland_templates
    from outshine.world.scene import prepare_view

    from .canopy_compute import canopy_compute
    from .glsl import export_sky, prepared_frames

    with ExitStack() as resources:
        with _scene_allocations(resident=True), shared_terrain_rasters():
            ctx = _compute_context(resources)
            view = prepare_view(place, config)
            if sky_dir is None and _needs_sky_archive(place, config, "glsl"):
                sky_dir = Path(resources.enter_context(TemporaryDirectory(prefix="outshine-reference-sky-")))
                export_sky(ctx, view, place, sky_dir)
            cache = config.get("source_cache")
            resources.enter_context(woodland_templates(cache))
            resources.enter_context(material_tiles(cache))
            resources.enter_context(canopy_compute(ctx))
            draw = resources.enter_context(prepared_frames(
                ctx, view, place, config, sky_dir=sky_dir, street_sky=street_sky, panorama=panorama,
            ))
            ctx.finish()
        yield draw


class _RenderStages:
    """Non-overlapping host intervals without forcing the GPU to drain."""

    def __init__(self):
        self.values = {}
        self.wall, self.cpu = perf_counter(), cpu_time()

    def finish(self, name):
        wall, cpu = perf_counter(), cpu_time()
        self.values[name] = {
            "elapsed_s": round(wall - self.wall, 4),
            f"{CPU_SCOPE}_cpu_s": round(cpu - self.cpu, 4),
        }
        self.wall, self.cpu = wall, cpu


def render_scene(
    place,
    config,
    output,
    *,
    backend="blender",
    engine="eevee",
    blender=None,
    sky_dir=None,
    street_bounce=False,
    street_sky=False,
    cycles_samples=None,
    cycles_device="gpu",
    linear=False,
):
    output = Path(output).resolve()
    suffix = ".npy" if linear else ".png"
    if output.suffix.lower() != suffix:
        raise ValueError(f"output must be a {suffix[1:].upper()} path")
    if backend not in ("blender", "glsl"):
        raise ValueError(f"unknown renderer {backend!r}")
    if cycles_device not in ("gpu", "cpu"):
        raise ValueError(f"unknown Cycles device {cycles_device!r}")
    stages = _RenderStages() if backend == "glsl" else None
    needs_sky = sky_dir is None and _needs_sky_archive(place, config, backend)
    with ExitStack() as resources:
        if backend == "glsl":
            from outshine.sources.elevation import shared_terrain_rasters

            resources.enter_context(_scene_allocations())
            resources.enter_context(shared_terrain_rasters())
            ctx = _compute_context(resources)
        if backend == "glsl" or needs_sky:
            from outshine.world.scene import prepare_view

            if stages is not None:
                stages.finish("context_and_imports")
            start = perf_counter()
            view = prepare_view(place, config)
            prepare_seconds = perf_counter() - start
            if stages is not None:
                stages.finish("prepare_view")
        output.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(resources.enter_context(
            TemporaryDirectory(dir=output.parent, prefix=".outshine-render-")
        )) / output.name
        if needs_sky:
            from .glsl import export_sky

            sky_dir = resources.enter_context(
                TemporaryDirectory(prefix="outshine-reference-sky-")
            )
            if backend == "glsl":
                export_sky(ctx, view, place, Path(sky_dir))
            else:
                with gl_context() as sky_ctx:
                    export_sky(sky_ctx, view, place, Path(sky_dir))
                del view
                gc.collect()
        sky_dir = Path(sky_dir).resolve() if sky_dir is not None else None
        if backend == "glsl":
            from outshine.materials.detail_cache import material_tiles
            from outshine.vegetation.template_cache import woodland_templates

            from .canopy_compute import canopy_compute
            from .glsl import render

            cache = config.get("source_cache")
            with woodland_templates(cache), material_tiles(cache), canopy_compute(ctx):
                render(
                    ctx,
                    view,
                    place,
                    config,
                    staging,
                    prepare_seconds=prepare_seconds,
                    stages=stages,
                    sky_dir=sky_dir,
                    linear=linear,
                    street_sky=street_sky,
                )
        else:
            request = [
                place,
                config,
                {
                    "output": str(staging),
                    "engine": engine,
                    "sky_dir": str(sky_dir) if sky_dir is not None else None,
                    "street_bounce": street_bounce,
                    "street_sky": street_sky,
                    "cycles_samples": cycles_samples,
                    "cycles_device": cycles_device,
                    "linear": linear,
                },
            ]
            blender_run(
                "from outshine.rendering.blender import render_request; render_request()",
                request,
                blender,
            )
        if linear:
            staging.with_suffix(".npy.json").replace(output.with_suffix(".npy.json"))
        staging.replace(output)
    return output
