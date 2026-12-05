# Scenarios

Native shaders and the AgX display lookup live in `shaders/` next to the
executable. Move the whole package with the program. Loading requires that
package at the executable path.

`outshine run [options] <scenario> [name]`

Supply an XML or JSON file or a complete inline JSON object. JSON scalars map
to attributes, objects to sections, object arrays to repeated children and
scalar arrays to vectors. Booleans are `true` and `false`. Field names and
validation follow the XML format.

```sh
build/outshine run --offline --view station /path/to/world.scenario
build/outshine run --scenario-overrides '{"world":{"vegetation":false}}' /path/to/world.scenario
```

`--scenario-overrides <JSON object>` applies to `run`, `measures` and
`benchmark`. Objects merge fields, arrays replace collections and `null`
removes a field. Overrides select layers first and then take precedence over
their contents. Resolve relative layer paths from the scenario file's
directory, or the supplied data directory for inline JSON. Input, overrides
and loaded layers share a 16 MiB limit. Validation rejects unknown fields,
duplicate keys and invalid values. Set content through scenario fields.

The [test driver](../../test/outshine/data/places/README.md) owns named views
and their camera catalogs.

# Hardware benchmark

```sh
build/outshine benchmark
build/outshine benchmark --output /tmp/outshine-calibration.json
MTL_DEBUG_LAYER=1 build/outshine benchmark --gpu-validation --output /tmp/outshine-calibration-validated.json
```

This command measures the fixed version 2 CPU, GPU and memory workloads.
Metal validation needs `MTL_DEBUG_LAYER=1` before process launch. Vulkan
ignores that variable. The benchmark runs with the executable alone. An
output path by itself still selects the synthetic workload. It writes JSON
to stdout by default and replaces a result file atomically after successful
validation.

Each workload has one preparation run and five timed samples. CPU FMA uses
the same total work across 1, 2, 4 and 6 workers. The OS chooses the cores.
JSON records the device, compiler flags, build, host load and validation
state. GPU timestamps, host encoding, submission and waits are separate.
Missing GPU measurements are `null`. Logical bytes and operations describe
the workload. Measure physical DRAM traffic and hardware performance
separately. Compare validated runs separately.

# Scenario benchmark

```sh
build/outshine benchmark --scenario /path/to/world.json --view station --frames 60 \
  --angular-velocity 0,-360,0 --offline \
  --output /tmp/outshine-scene.json --image /tmp/outshine-scene.png
```

Files and inline JSON use the same setup as `run`. Set resolution, content
and target fps in the scenario and optionally use `--scenario-overrides`.
The image defaults to 1280×720. `--frames` accepts 1 through 1,000,000
samples. Normal scenario playback has its own duration.
`--linear-velocity x,y,z` uses world metres per second.
`--angular-velocity x,y,z` uses a right-handed world-axis vector in degrees
per second. Geographic world axes are east, up and south. At sample `i`,
update the initial camera pose by `(i+1)/fps` with the original lens.

The benchmark runs at maximum throughput. Target fps determines simulation
step and budget. Frame count, pose and lens are explicit. Report version 2
sets `profile.pacing` to `unpaced` and labels the sample window
`unpaced_window`. `wall_throughput_fps` counts complete frames divided by
elapsed window time including the final GPU wait. This also applies to
Places. One scenario second contains the declared number of simulation steps.

Shared profiles under `data/profiles/` cover 720p, 1080p, 1440p and 2160p at
30 and 60 fps, such as `720p30.json` and `2160p60.json`. Both commands use
the same profile data. Playback targets its rate and benchmarks measure
throughput. Record the actual execution configuration when comparing image
quality, memory and frame rate.

```sh
build/outshine run --scenario-overrides "$(cat data/profiles/1080p60.json)" /path/to/world.json
build/outshine benchmark --scenario /path/to/world.json --frames 60 \
  --scenario-overrides "$(cat data/profiles/1080p60.json)" --offline
```

Prepare the selected view fully at Refined quality before sampling.
`--preload-seconds` sets the deadline, ten seconds by default. Only timed
frames are submitted. If requested, the last measured frame is written as
PNG atomically. Use distinct JSON and PNG paths. Input, loading or device
errors preserve existing files. Without `--output`, JSON goes to stdout.

The report separates CPU wall time, native GPU timestamps, complete frame
count, world coverage and GPU sample completeness. CPU time includes
synchronous waits. GPU reporting uses bounded storage prepared before the
sample window and adds zero queries or waits. Full GPU percentiles and
budget acceptance require complete GPU timings. Setup, preload, unpaced
window, final GPU wait and PNG writing are reported separately.

The SHA-256 of the effective declaration includes overrides and provider
configuration. Verify external asset content separately. The report retains
source and cache costs, device, build and load. For a 720p60 benchmark,
the p99 budget is 1,000 / 60 ≈ 16.67 ms. A successful invocation can report
over-budget time or incomplete world coverage. Use `--gpu-validation`
with the synthetic benchmark. JSON reporting requires the header package
`nlohmann_json` via pkg-config. Install `nlohmann-json3-dev` with apt or
`nlohmann-json` with Homebrew.

# Cache maintenance

```sh
build/outshine cache trim --assets-mib 8192 --sources-mib 2048
build/outshine cache trim --assets-mib 8192 --sources-mib 2048 --apply --compact
```

The default is a preview. `--apply` removes selected entries. A size of
zero empties the selected cache. `--root <directory>` selects a parent with
`assets/` and `sources/`. Defaults are `assets/` next to the executable
and `sources/` in the SDL application preferences directory. The command
requires neither a network connection nor GPU initialization.

Set the persistent physical limit separately from the one-time trim payload
budget.

```sh
outshine cache limit
outshine cache limit --assets-mib 32768
```

The default is 32 GiB = 32 × 1024³ bytes for the generated asset banks
combined. A bank's parent directory is its asset root. The limit counts banks
and sidecar files within one root. Give tests a dedicated temporary root so
they can remove it as a unit. `--root` has the same meaning as for `trim`.
Close cache clients before changing the limit. Account for file lengths,
allocated blocks, WAL and SHM files and budget metadata. Sources and saves
have their own storage. Links inside the asset root are disallowed.

The backend reserves space for checkpointing and maintenance. Quota
backpressure retains prepared publications. An attempt removes at most one
LRU package or returns at most 256 free pages. Live SQLite readers retain
their snapshots and loaded products retain their bytes.

`over_budget=1` indicates an oversized existing root. Publications and a
coalesced persistent engine job reduce it incrementally, including when
runtime requests hit the cache. The existing worker pool performs at most
one package or 256 free pages per step. Frames only dispatch work and read
status. Active readers cause deferred retries. The transition reserve ends
when there is regular checkpoint and maintenance headroom. Every new
publication must meet the configured limit. Diagnostics report phase,
errors, steps, physical bytes and limit.

Legacy banks without incremental reclaim need explicit `trim --compact`
and working space. Opening preserves current database files. Automatic
conversion and long-run acceptance are tracked in #1920.

`assets.sqlite` and `prototypes.sqlite` share the compressed payload budget.
Trim removes orphaned packages first, then least recently used packages.
Each removal includes the members, request bindings and R*Tree entries.
Prepared assets are independent products and a later miss invokes the
generator. Loaded leases retain their bytes.

The source budget counts recognized hash files and negative-cache markers.
It preserves unknown files, symlinks and foreign directories. Orphaned use
metadata is removed. Known last use controls ordering. Older entries are
counted as unknown and fall back to package insertion order or source-file
write time. Those fallback values are not persisted as last use.

Budget settings count payload. Compact `CACHE` records also include physical
SQLite, WAL and SHM sizes. By default SQLite retains reclaimed pages for
reuse. `--compact` releases pages to the filesystem. New banks support
incremental reclamation in steps of at most 256 free pages with WAL
checkpoints in between. Explicit compaction converts legacy banks to this
mode with VACUUM and needs free working space. When compaction is blocked,
the command reports completed trim work and the error. Previews list
selections for potential removal.

Source and package metadata records byte count, last successful use and a
known creation time. Legacy entries without these fields remain unknown.
Bounded buffers coalesce and rate-limit updates. A metadata error leaves
assets loadable. This lets one-off visits be evicted before recent content.

Run maintenance between application sessions. A live process can still
hold unsaved observations or new cache entries. Each database is
transactionally consistent. Separate databases and source files have
independent transactions. Partial errors identify the affected cache.

## Metal tile benchmark

```sh
build/outshine benchmark --scenario "$scenario" --tile-product "$tile" --frames 30 \
  --image "$image" --output "$report"
```

The benchmark takes a geodetic camera at an absolute height and a prepared
surface tile at 1280×720. `lib/experiments/render/export_surface_tile.py`
exports an explicit Z/X/Y page from a Ground region with embedded pages
or a complete terrain pack (`--kind ground-terrain-pack`). The exporter
uses stored elevations and the terrain mesher's triangulation. Its error
bound refers to the triangulation of those same elevation cells.

The offline bake assigns buildings from prepared source tiles at each
detail level. It keeps complete buildings together and checks set coverage
whenever children fully replace a parent. Repeat building keys where the
data is available and restrict the area with `--extent WEST SOUTH EAST NORTH`.
The tool needs Python 3.10 or later. If detailed meshes exceed tile format
capacity, it writes complete building envelopes for the tile.

```sh
cmake --build build --target outshine_experiment_surface_buildings
python3 -B lib/experiments/render/bake_surface_buildings.py "$asset_cache" \
  "$geometry_cache" build/outshine_experiment_surface_buildings "$output_dir" "$grid" \
  --building-key "$building_key" --fine-level "$fine_level"
```

For the SSD comparison, the client imports packed tiles and distant
panoramas under a shared SHA-256 revision identifying the source and
generator version.

```sh
python3 -B lib/experiments/render/pack_surface_tile.py "$tile" "$packed"
build/outshine cache import-surface "$database" "$revision" "$packed"
build/outshine cache import-panorama "$database" "$revision" "$first" "$next"
build/outshine benchmark --scenario "$scenario" --product-store "$database" \
  --product-revision "$revision" --frames 30 --image "$image" --output "$report"
```

For the material comparison, the experimental bake uses ground classes
and material recipes from a Ground region with embedded pages. It stores
three bytes of linear colour and one byte of roughness per sample and
preserves geometry and building colours.

```sh
cmake --build build --target outshine_experiment_surface_ground
python3 -B lib/experiments/render/bake_surface_ground.py "$cache" "$region_key" \
  build/outshine_experiment_surface_ground "$output_dir" "$packed"
```

With a depth cubemap and near boundary, the SSD path selects a tile cut
for the camera path. Spatial queries find entry points. Hierarchy
traversal adds parents and missing siblings to preserve full coverage.
Missing or corrupt children retain the parent. `--stream-products` begins
with coarse tiles and paces frames at the scenario rate. A worker reads and
uploads a finer cut to Metal buffers. The renderer switches at a frame
boundary once the finer buffers are ready and cover the same area.
`surface_stream` records preparation time, buffer reuse and the first
frame with the finer cut. The default prepares the selected cut before
the first frame.

One panorama or two compatible panoramas cover the flight. Compare
directly with `--panorama-product` and `--panorama-next`. The result reports
requested bytes, physical package reads, decoded bytes and GPU uploads.
Without product parameters the same scenario uses the standard world
path. The tile report includes scene hash, tile revision, start and end
camera, initialization, upload and per-frame GPU time for the Metal
command buffer that renders the tile pass.
