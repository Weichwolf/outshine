# Kirigamine snowfall and settled snow

The six reference frames were opened on an RTX 3060 in Blender 5.2.5 EEVEE/Vulkan and GLSL at 1280 × 720. They use the pinned bog camera under lib/tests and the numerical weather added in source commit 8a29a29c8. At 09:00 JST on 3 March 2025, the Yashimagahara station recorded snowfall and 31 cm of settled snow. The 11:30 JST render uses 2.87 cm/h from the ERA5 preceding-hour accumulation and 31.4 cm of settled snow interpolated from the station's daily measurements. The no-precipitation control shares both the sky archive and the settled depth.

The sunny 1 March comparison uses the existing camera and a plausible early afternoon time. The photograph uses a nearby viewpoint. The bare branches in its foreground and some terrain detail are missing in the renders. Exposed vegetation bands and terrain seams remain visible. The storm comparison uses station and reanalysis evidence. Particle motion and bulk extinction use representative aggregate size and speed.

[Station report, March table](https://nature2.jp/marsh/weather/2025.pdf) · [Nearby 1 March photograph and report](https://yamatabi-kabatan.jp/2025/03/06/kirigamine/) · [Snowfall visibility measurements](https://doi.org/10.1175/JTECH-D-20-0088.1)

## Measurements

Distances are centre-ray hits on the rendered terrain. PNG brightness is 13 × 13 median Rec. 709 encoded luma. Transmission is the modeled snow-only direct component. The 1,719 snow quads reported by each renderer are geometric candidates. In the top 160 rows, 82 pixels in GLSL and 64 in EEVEE differ by at least three code values between the control and snowfall.

| Probe | Distance | Direct transmission | GLSL dry → snowfall | EEVEE dry → snowfall |
|---|---:|---:|---:|---:|
| Foreground | 3.80 m | 97.92% | 113.88 → 114.60 | 154.02 → 154.74 |
| Midground | 57.13 m | 72.88% | 113.60 → 118.95 | 154.74 → 157.88 |
| Far hill | 2,579.83 m | 0.000080% | 51.52 → 131.23 | 91.03 → 165.30 |

The sky probe at (882,84) is unchanged within each pair. The brightness of the obscured hill comes from the modeled scattered light. The numerical transmission has no independent field measurement.

## Replay

Run the commands from the Outshine source root with the reference dependencies and geometry cache available. The default paths point to the original GPU environment. Set OUTSHINE_PYTHON, OUTSHINE_BLENDER or VK_ICD_FILENAMES to the equivalent paths when needed.

```sh
review_dir=/absolute/path/to/review
bash "$review_dir/replay-kirigamine.sh"
PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1 nice -n 10 \
  build/reference-python/bin/python "$review_dir/measure-kirigamine.py"
bash "$review_dir/replay-kirigamine-day.sh"
```

The 2025 numerical report covers all 240 development anchors and 2,102,400 site-hours. It records the weather checks and exact receipt hashes. The independent holdouts are reserved for the recipe freeze. The source data are ERA5 weather served by Open-Meteo, with provider queries and grid metadata retained.

```sh
mkdir -p build/weather-receipts/2025
tar -xJf "$review_dir/era5-development-2025.tar.xz" -C build/weather-receipts/2025
PYTHONPATH="$PWD/lib:$PWD" nice -n 10 build/reference-python/bin/python \
  -m lib.tests.fixtures.weather.sweep_weather --receipts build/weather-receipts/2025 \
  --workers 3 --output build/weather-receipts/annual-snow-weather.json
```

[Copernicus ERA5](https://doi.org/10.24381/cds.adbb2d47) · [Open-Meteo historical weather API](https://open-meteo.com/en/docs/historical-weather-api)

[Opened 24-hour sequence and measurements](24h/)
