# Historical native dependencies

These notes describe the [retired C++ implementation](https://github.com/Weichwolf/outshine/tree/b5ed8e765).
For the current reference, see [Python setup](../lib/README.md).

Use system packages behind native interfaces. Verify integration and
performance on the consuming path.

SDL3, SDL3_image and SDL3_ttf use installed CMake config packages and
imported targets. CMake resolves transitive libraries and runtime paths.
When available, CMP0156 and CMP0179 deduplicate library arguments based on
linker capabilities and retain the first archive occurrence. CMake 3.28
remains the minimum and predates those policies.

| Library | Locally checked version | Issue | Use |
|---|---|---|---|
| GEOS | 3.15.0 | [#8](https://github.com/Weichwolf/outshine/issues/8) | Polygon operations, triangulation and roof contours via the C API. Requires 3.12 or newer. |
| OSQP | 1.0.0 | [#760](https://github.com/Weichwolf/outshine/issues/760) | Native physical water fit through the Float64 C API. The solver and full checks run during asset creation. |
| HiGHS | 1.15.1 | [#1003](https://github.com/Weichwolf/outshine/issues/1003) | Bounded stair and path profile fitting via the C API. Rechecks the original constraints. World integration is pending. |
| SQLite | 3.54.0 | [#10](https://github.com/Weichwolf/outshine/issues/10) | Native asset package index with transactional metadata and R*Tree. |
| Zstandard | 1.5.7 | [#10](https://github.com/Weichwolf/outshine/issues/10) | Lossless native package compression. Preserves asset identity and load bounds. |
| OpenSSL libcrypto | 3.5.7 | [#1098](https://github.com/Weichwolf/outshine/issues/1098) | One-shot SHA-256 for Linux callers that need it. Apple uses CommonCrypto. |

The 2026-10-20 maintenance review checked local packages against upstream
activity. GEOS 3.15.0 was dated 2026-09. OSQP 1.0.0 was dated 2025-03 with
a checked main-branch commit in 2025-11. SQLite 3.54.1 was dated 2026-10.
Zstd 1.5.7 was dated 2025-02 with main-branch changes in 2026-10.
[GEOS](https://libgeos.org/usage/download/) ·
[OSQP](https://github.com/osqp/osqp/releases) ·
[SQLite](https://sqlite.org/changes.html) ·
[Zstd](https://github.com/facebook/zstd/releases)

## Other dependencies in use

| Library | Use |
|---|---|
| SDL3 | Windowing, input, audio and platform services. Rendering uses native Metal and Vulkan. |
| SDL3_image / SDL3_ttf | Image codecs and fonts. Inventory actual image consumers before combining paths. |
| libcurl | HTTP, TLS and transfers. |
| zlib | PNG and existing cache formats. |
| libtiff / libwebp | Copernicus raster and Terrarium elevation decoding. |
| SPIRV-Cross | Native shader translation and reflection. glslang is a build tool. |
| Vulkan headers / loader | Linux backend. The headers must contain `VK_KHR_internally_synchronized_queues`, checked with 1.4.363. Check runtime support independently on the device. |
| QuickJS-NG | JavaScript semantics and VM. MIT. Limits memory, stack and cooperative execution. Has zero transitive runtime packages. The host provides only its declared JS capabilities. |
| nlohmann/json | Native benchmark reports. Scenario inputs currently use the parser in `src/base/format/`. Replacement requires the contract checks in #1320. |

The install commands below cover the numerical and asset packages. See the
build profiles and [application notes](https://github.com/Weichwolf/outshine/blob/b5ed8e765/src/app/README.md) for platform
SDKs, SDL, codecs and shader tools. Metal and Vulkan use their native
backend interfaces.

## Installation

```sh
brew install ccache geos osqp highs sqlite zstd quickjs-ng nlohmann-json
```

Debian or Ubuntu, subject to release package availability.

```sh
sudo apt install ccache libgeos-dev libsqlite3-dev libzstd-dev libssl-dev nlohmann-json3-dev
```

Linux uses system libcrypto for one-shot SHA-256. `libssl-dev` supplies the
headers and `libcrypto.pc`. Check with `pkg-config --modversion libcrypto`.
Prefix and append states and cache formats are preserved. Isolated render
and stage profiles omit libcrypto. On Apple use CommonCrypto.

On Linux, CMake checks the Vulkan feature structure and queue flags for
Iris Xe single-queue presentation. Header 1.4.309 lacks the required API.
Check windowed presentation separately from an offscreen build. CMake
rejects incompatible headers before compiling the product. Switching SDKs
or editing the chosen header triggers a new check with Ninja. Set
`-DVulkan_INCLUDE_DIR=<SDK>/include` to a directory containing
`vulkan/vulkan_core.h`. Discover the loader and driver separately. The
checked combination uses headers 1.4.363, loader 1.4.309 and Mesa 26.1.6.
The driver must advertise and enable the required feature or the backend
reports unsupported. This check applies to Vulkan.
[Decision and counterexamples #1346](https://github.com/Weichwolf/outshine/issues/1346)

Scripting uses QuickJS-NG, checked with 0.18.0, with `qjsConfig.cmake`
and the imported target `qjs`. Package availability depends on the Linux
distribution. Use `CMAKE_PREFIX_PATH` for a separate prefix. Require the
QuickJS-NG ABI when selecting the library. Scripting is its only direct
consumer.

GEOS requires 3.12 for `GEOSOrientPolygons`. Check with
`pkg-config --modversion geos`. GEOS, SQLite and Zstandard supply pkg-config
metadata. The water elevation fit requires OSQP 1.x with Float64. If
pkg-config metadata is absent, the build checks common system prefixes.
Set `OSQP_PREFIX` for a separate install. HiGHS requires its system library
and `highs.pc`. Check with `pkg-config --modversion highs`. OSQP and HiGHS
development packages depend on distribution availability.
Profile fitting uses one thread and bounded dual-simplex iterations and
time. The native owner handles cancellation and rechecks the original
matrix. In the same local LP, the OSQP alternative reached the time limit
with violated constraints. Other scalings remain open for experimentation.

Meshoptimizer is used by optional research comparisons with a separately
installed library. Their invocation and historical versions are recorded
with the experiments.

## Reduction and shared mathematics

[#954](https://github.com/Weichwolf/outshine/issues/954) records the decision.
The unused simdjson, pugixml and Bullet were removed from installation
requirements. JSON, XML and the current physics remain available. Keep
research packages separate from native product requirements.

The shared CSC component at `src/base/math/SparseMatrix.h` replaces Eigen.
It handles sorted triplets, merged duplicates, upper triangles and ordinary
and transposed matrix-vector products. OSQP consumes those arrays directly.
`src/base/geo/Geocentric.h` replaces GeographicLib. Water, terrain and the
camera use the same forward and inverse transforms and derived WGS84
constants. The inverse solves the ellipsoid normal condition with bounded
Newton iteration and derives heights by normal projection. Reject
non-finite, centrally ambiguous or unconverged inputs. The supported range
covers the Earth surface, subsurface and orbit. Historical geodesic corpora
remain in tests.

[#955](https://github.com/Weichwolf/outshine/issues/955) replaced SFCGAL with
the bounded native contour path. Rectangles use analytical solutions.
Concave footprints and courtyards use directed contour events, source-owned
swept facets and shared ridge nodes. GEOS handles polygons. Keep checking
original eaves, planes, coverage, capacity and deadlines. The roof path
has dropped SFCGAL and its transitive CGAL, Boost, GMP, MPFR and Eigen
dependencies. Historical Python comparisons retain their provenance.
Expand the common geometry kernel when another consumer needs it.
Assess fixed GPU recipes and branched CPU topology independently.

GEOS handles robust polygon operations and OSQP handles the constrained
water QP. [#1032](https://github.com/Weichwolf/outshine/issues/1032) removed
the unused ArtifactStore, LZ4 container and optional task path. Current
building products use AssetCache over SQLite and Zstandard with the same
formats and packages.

Consolidate JSON where the input contracts can be retained. Detect duplicate
keys, preserve source slices and key order, check numeric bounds and
maximum nesting, and report errors without exceptions. Check atomic cases
and real scenario and recipe consumers under #1320. Image codecs remain
candidates if existing formats and data stay readable.

Compare native code with Python experiments. Because Shapely shares GEOS
and both OSQP interfaces share the solver, add analytical cases and
independent invariants.

## SQLite and DuckDB

SQLite provides transactional indexing and targeted key and spatial queries
over versioned, Zstandard-compressed payloads. The layout has no measured
additional savings from DuckDB column compression. Larger savings would
need a different layout. Measure file size, RAM and decode work separately.
DuckDB remains an optional analysis candidate.
[DuckDB storage](https://duckdb.org/docs/current/internals/storage) ·
[DuckDB execution](https://duckdb.org/docs/current/guides/performance/how_to_tune_workloads) ·
[SQLite R*Tree](https://sqlite.org/rtree.html)

The native asset cache links SQLite and Zstandard at runtime. Static
`liboutshine.a` consumers add `pkg-config --libs sqlite3 libzstd`. Polygon
and roof methods also require `pkg-config --libs geos`.

Native builds use `ccache`. The default compiler cache lives under
`${TMPDIR:-/tmp}/outshine-compiler-cache` and is limited to 1 GiB.
Existing `CCACHE_DIR` and `CCACHE_MAXSIZE` settings take precedence.
The cache contains disposable compiler products.
