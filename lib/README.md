# Outshine Python reference

`outshine` is the Python/GLSL reference library and the current development
focus. It prepares a geographic scene and renders one PNG per camera. It
contains sources, procedural generators, materials and the GLSL and Blender
renderers. Blender Cycles provides the visual reference.
[Architecture and interface contract](ARCHITECTURE.md)

The Python reference shares the application's external world input contract.
World generation uses only elevation data, OpenStreetMap and weather. Tests
and experiments may use additional evidence for procedural recipe calibration
and comparison. [World input boundary](ARCHITECTURE.md#world-inputs)

Install the optional `bathymetry` extra alongside `render` to load surveyed
GeoTIFFs for coastal references such as Weedon Island.
Install `elevation` for the pinned Vicmap DEM in the Gariwerd reference.
The `render` extra includes imagecodecs for lossless terrain cover caching.
Without Blosc, the reference reads and writes plain arrays and rebuilds
compressed entries on demand.

| Path | Contents |
|---|---|
| `outshine/` | Python implementation and reference shader sources |
| `outshine/architecture/` | Built-environment generators for transport, buildings and their shared construction rules |
| `tests/` | Python tests, pinned camera and source fixtures, image comparisons |
| `experiments/` | Standalone Python research probes |

Install from the checkout. For Blender, use a virtual environment with the same
Python major and minor as Blender. The reference launches Blender with Metal on
macOS and Vulkan on Linux and Windows. On Linux and macOS, each Outshine Blender
process waits for the previous one on the same host and account to exit. Blender
runs at CPU niceness 10 or higher. Both backends use the Outshine atmosphere for
the background, surface lighting and reflections. Blender receives a sky map
exported by GLSL before launch, including in clear daylight. This step uses
the packaged GLSL shaders and an OpenGL 4.1 context (EGL first on Linux),
even when Cycles samples on the CPU. Pass an existing matching sky archive
with `--sky-dir` to `lib/tests/render_places.py` to skip the export.

```sh
nice -n 10 python -m pip install -e './lib[render,assets,roofs,atlas]'
nice -n 10 python -m unittest discover -s lib/tests
nice -n 10 python -m outshine --latitude 48.13737 --longitude 11.57574 --heading 290 \
  --absolute-height --height 565 --pitch -14 --time 2026-06-21T10:00:00Z --backend glsl --output build/shots/places/Munich.png
```

Use `--backend glsl` for the alternate reference renderer or `--engine cycles`
for Blender light transport. Cycles selects an available compute device
independently of Blender's graphics API. Factory startup uses CUDA on NVIDIA
and Metal on Apple GPUs. GPU mode fails if no compute device is available.
Use `--cycles-device cpu` to select CPU sampling
and denoising for Cycles. Camera height defaults to 1.7 m above the solved
surface. `--absolute-height` selects a height above sea level. Coordinates use
the Web Mercator domain of the elevation and OSM providers. Source cache and
snapshot can be selected via `--cache` and `--snapshot`.

For a short walk, keep the same latitude, longitude, snapshot and cache.
Move the eye with `--offset EAST_M NORTH_M` or set
`Camera(..., offset_east_north_m=(east, north))`. Surface-relative height
follows the ground at each stop. The shared origin lets unchanged terrain
cuts survive a camera move. Start a new frame before leaving the local
terrain window. The PNG records the origin, offset and resolved camera.

Direct and paired PNGs from the Python render client carry versioned JSON
in the `Outshine.Render` text entry. It records the requested and solved
camera, scenario time, weather, seed, renderer, display settings and source
receipts. Read the entry with Pillow.

```sh
nice -n 10 python -c 'from PIL import Image; import sys; print(Image.open(sys.argv[1]).text["Outshine.Render"])' build/shots/places/Munich.png
```

### Reproduce the Vienna startup benchmark

Capture a local baseline once, before changing the implementation. The
bank step moves 55 cm south and the junction step moves 55 cm west.
`--baseline-cache` explicitly uses the cache's source versions in place of
the historical Vienna pins. Each PNG records its actual input receipts.
Use the same reference files on both sides of an optimization.

```sh
export PYTHONPATH=lib
cache=build/reference-sources
refs=build/shots/places
nice -n 10 python -m lib.tests.render_places --backend glsl --baseline-cache "$cache" \
  --place AspernerSee-Bank --place AspernerSee-Bank-Step \
  --place Hauptallee-Junction --place Hauptallee-Junction-Step --place Dechantlacke
for view in AspernerSee-Bank Hauptallee-Junction; do
  nice -n 10 python -m experiments.render.measure_frames \
    "$refs/$view.png" "$refs/$view-Step.png" --cache "$cache" --runs 3
done
```

Each walk starts with an empty derived cache. Each image starts a new
process. Check local inputs, source and camera matches, elapsed time and
RGB changes separately. Inspect the independent Dechantlacke view too.

### Resident motion

To measure a turn at a fixed eye position, pass a 720p GLSL reference PNG
and a local source cache. Run from the repository root.

```sh
PYTHONPATH=lib nice -n 10 python -m experiments.render.measure_turn "$REFERENCE" "$CACHE" --steps 36
```

The benchmark fits one world, initializes GPU resources and times the first
frame separately. It queues at most two poses and reads the GPU timers for
each completed display in order. The last frame drains the queue. Use
`--serial` to wait before each new submission. `elapsed_ms` is the interval
between observed completions. `latency_ms` spans submission start through
observation and includes time preparing the next pose. Offscreen FPS
excludes presentation, readback and PNG encoding.
At the initial eye the default path samples a resident HDR panorama of the
static scene. Its capture time is part of initialization. Use `--geometry`
to shade every view from the meshes, or `--travel EAST NORTH` in metres
for an out-and-back walk. Add `--rotate` to sweep 360° during that walk.
Use `--laps N` to repeat the route on the same scene. Each lap has
`--steps` frames. `lap_peak_rss_bytes` records the process high-water mark
after each return, including the accumulated timing records.

Check the per-frame `representation` when comparing results. With a displaced
eye, `travel` draws live foreground surfaces, updates dirty ground pages
and reprojects the distant scene inside the reported local radius.
Outside the radius the geometry path takes over. A turn at a fixed eye
does not measure translation.

GPU pass timers can include idle gaps during submission. Upload counters
cover static mesh buffers, compact colour instances and new base detail
textures. They exclude temporary shadow and water geometry. `surface_variants`
counts the packed material variants prepared so far in this scene.
`surface_uniform_writes` counts their uniform updates across colour passes
in the current frame. Peak RSS is host memory. The fitted scene limits
coverage during turns.

Keep the `.npy.json` receipt next to a scene-linear `.npy` frame to retain
its render parameters when applying the paired display transform later.

The night sky includes a reference airglow layer seen through the clear-air
and cloud columns. `--airglow-scale` (Python `airglow_scale`) scales its
emission from the default of 1. Use 0 for a comparison without airglow.

`render_png(..., rail_designs=...)` accepts operator-backed track designs for
single-track bores and approaches. Each record names OSM `ways`, `gauge_mm`,
`maximum_bore_grade` as rise divided by run, and `references`. Include the
mapped approach ways to preserve the same gauge at both ends.
`transport_attributes` accepts versioned OSM way tags. For vector features
with several lines or a merged course, include `osm_way.coordinates_lon_lat`
in way order. The supplement follows the geometrically matched sections.
Other sections keep their delivered attributes. An ID alone can supplement
a single line.
Cloudy scenarios can supply the station elevation, air temperature and dew
point with `--surface-weather` to estimate the cloud base. The Python API
takes the same values as `elevation_m`, `temperature_c` and `dew_point_c` in
its `surface_weather` mapping.

`render_png` also accepts a `WeatherSeries` as `weather_series`. Use the
same series across frames so cloud advection integrates wind from the same
start. The CLI reads the constructor fields from a JSON file through
`--weather-series`. Supply one `elevation_m` and equally sized arrays for
`times` with timezone offsets, `temperature_c`, `dew_point_c`, `cloud_cover`,
`cloud_cover_low`, `cloud_cover_mid`, `cloud_cover_high`, `rain_mm_h`,
`wind_east_m_s` and `wind_north_m_s`. Cloud cover values are fractions from
zero to one. Wind components point in the direction of transport.
The optional `snowfall_cm_h` array describes falling fresh snow and
`snow_depth_m` describes the snow already on the ground. Supply
`fog_depth_m` above the weather sample elevation and
`fog_extinction_per_km` near the surface for a finite fog layer. A zero
extinction leaves the fog inactive. Scenario times need to fall between the
first and last samples.

Supply `aerosol_optical_depth_550` for the vertical aerosol column at
550 nm. `aerosol_elevation_m` gives the instrument altitude and defaults to
the weather sample elevation. The reference extends the measured column to
sea level with its 1.2 km aerosol scale height. Zero optical depth is a
molecular-air control. An omitted column uses the selected weather preset.
[Dated weather replay](tests/fixtures/weather/README.md#time-series-replay)

At night, stars use the packaged Hipparcos subset. The camera can take a
measured V-band night sky brightness in magnitudes per square arcsecond via
`--sky-brightness` or the `sky_brightness_mag_arcsec2` argument to `render_png`.
It controls stellar visibility alongside twilight, moonlight and cloud
transmission. Without a measurement the reference uses a 22 mag/arcsec²
rural sky. [Catalogue and validation](tests/fixtures/weather/README.md#stellar-astrometry-and-visibility)

Pass the observed Kp, Dst and AE for the scene's time through
`--geomagnetic KP DST_NT AE_NT` or the `geomagnetic_activity` mapping with
`kp`, `dst_nt` and `ae_nt` in `render_png`. This enables field-aligned aurora
with the same atmosphere and clouds as the stars.
[Aurora events and model](tests/fixtures/weather/README.md#auroral-events)

For artificial direct light, pass a sequence of `Spotlight` values to
`render_png` or a JSON array through `--spotlights`. Each entry has
`latitude`, `longitude`, `elevation_m` above sea level, `heading_deg`
clockwise from north, `pitch_deg` above the horizontal, the full `beam_deg`,
on-axis `intensity_cd` and `reach_m`. Optional `linear_rgb` specifies the
relative colour, `blend` sets the fraction of the beam's cosine range used
for its soft edge, and `radius_m` sets the emitter radius. EEVEE and GLSL
apply a soft cutoff at `reach_m`. Cycles retains its inverse-square tail.
A caller supplies the lights for its scenario time. An intensity of zero
switches a light off. Use `--exposure` for camera compensation in stops.

```python
from outshine import Camera, render_png

render_png(Camera(48.13737, 11.57574, 290, -14, 565, above_ground=False),
           "build/shots/places/Munich.png", backend="glsl")
```

Run the [pinned pedestrian comparisons](tests/fixtures/vienna/) with
`nice -n 10 python -m lib.tests.render_places --place Adlerhof`. These fixtures
own their camera catalog, source receipts and survey controls. The camera API
uses the requested position and source snapshot directly.

For a vegetation site, holdout or weather site, pass `--view NAME` once per
camera to render a subset of its pinned views. Use `--paired` to capture
GLSL and Blender with a shared sky and display transform. The place renderer
writes 1280 × 720 PNGs directly under `build/shots/places/` for GLSL,
`build/shots/showcase/` for Cycles and `build/shots/experiments/` for EEVEE
and comparisons. Paired PNGs carry the backend in the filename. Use
`--output` to select a different destination.

Use the smallest fixture that exposes the change. Open the renders and compare
with dated photos and earlier results. See the
[generation methods](../doc/references/procedural/outshine-generation.md) for
research and known gaps.

## Frame budget

Use two accepted 1280 × 720 GLSL PNGs from a short walk with the same scene
settings and a populated source cache. Run from the repository root.

```sh
nice -n 10 python lib/experiments/render/measure_frames.py --cache build/reference-sources \
  build/shots/places/start.png build/shots/places/step.png
```

The probe starts one process per frame and measures through PNG completion
and process exit. The first frame starts with an empty derived cache. The
step and return share that cache. Each frame must take less than 60 seconds.
Outputs go directly into `build/shots/experiments/`.

The probe returns zero when all three frames meet the time limit, use
local tiles, match their reference inputs and reproduce the RGB pixels.
Changed source receipts make a pair inconclusive. Refresh both sides with
the same inputs. For intentional visual changes, inspect the output and
movement before adopting new references. Keep the same time limit.

The render extra installs xxhash for disposable local geometry, vegetation
and terrain cache keys. Without it these keys use SHA-256. Switching between
the two rebuilds affected entries on demand. Source receipts and asset
checks keep their original digests.

During single-threaded GLSL scene construction on CPython with default
three-generation GC thresholds, Outshine temporarily raises the oldest
generation threshold to 64. This process-wide setting reduces repeated
scans of live geometry. Young collections stay active. The original
thresholds are restored on exit or before yielding a resident camera,
unless the host has changed them in the meantime.
