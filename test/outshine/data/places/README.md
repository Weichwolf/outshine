# Native Places and scenario comparisons

Choose locations, cameras and content for the visual question. Use vegetation
for forest, park edges and urban green space. Diagnostic views expose terrain,
building and transport contacts. Phase 1 uses the
[Python and Blender views](../../../../lib/tests/fixtures/vienna/).
`references.json` preserves webcam sources and archive comparisons, including
archived locations. Use dated webcam captures as the primary visual references.
Compare repeated views across time of day, weather and season. Align the camera
before comparing geometry. Keep references in `build/shots/reference/webcams/`
and current local review images in `build/shots/places/`. Publishing to the
README or `doc/` requires a separate request.

Each `.scenario` file is an ordinary Outshine scenario. The external driver
uses its filename stem as the test name. It requires a geodetic camera,
fixed time and positive render size.

```sh
make shots PLACE=Wien
make prepare-place PLACE=Wien PREPARE_SECONDS=1800
make bench BENCH_PROFILE=a18 BENCH_ARGS=Wien
python3 -B test/scripts/places.py --catalog test/outshine/data/places Wien Tokyo
```

`shots` and the direct driver run offline by default. `prepare-place`
downloads missing source data, builds missing assets and captures the scene.
`PLACES_CATALOG` selects a catalog. `OUTSHINE_CACHE_DIR` selects the source
cache. `SHOTS_ARGS` passes driver options such as `--check-budget`.

`make bench` measures still views, rotation, walking and flight offline with
three repetitions. A complete rotation updates the Place image. Without a
location filter the benchmark covers the catalog. `BENCH_ARGS` selects
locations or driver options. `--online` allows the preparation run to fetch
missing sources. The three measured runs stay offline. The report records
preparation separately.

Keep the latest successful hashed PNG per location in `build/shots/places/`.
Keep private reports and logs in the system temporary directory. Use the
native benchmark report for CPU and GPU p99, completeness and measured frame
cost. The named benchmark profiles preserve historical comparison conditions.

[#5](https://github.com/Weichwolf/outshine/issues/5) covers visual questions,
location selection and camera calibration. Some heights, pitches and fields
of view are estimates. Flensburg uses the published position, bearing and
height. Its vertical field of view comes from a 57-degree horizontal sector
at 16:9. Pitch and vertical datum are unresolved. Match weather and time for
quantitative comparison. Obtain weather observations separately from images.

Select additional scenarios with `--catalog test/outshine/data/diagnostic-places`.
Check appearance, completeness, setup and frame time in the chosen comparison
profile. Record the hardware used. Measure source downloads and cache setup
separately.
