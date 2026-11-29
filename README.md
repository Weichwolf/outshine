# Laguna Toreadora through 21 August 2023

The fixed camera replays the pinned 72-hour ERA5 receipt through a local midnight-to-midnight day in Ecuador. Each hour has an independently rendered GLSL and EEVEE image at the same pose and 0 EV offset. The two renderers consume the same scene-linear sky archive for that hour. The date comes from the existing photo case. The photo documents weather and visibility near 17:00 local time. Its clock offset and framing limit the visual comparison.

The scene uses the instance atlas built from pinned terrain and vegetation sources. Rain and cloud fractions come from the regional grid. The reference infers one cloud layer from the provider's low, mid and high fractions. The five-minute series exposes a 293 m increase in modeled cloud base around 18:00, when the reported low cloud cover falls from 44.4% to 40%. The result shows the sensitivity of a single layer to mixtures of different cloud heights. The inferred rain peaks at 2.1 mm/h. The Sun crosses the geometric horizontal between 06:20 and 06:25, then between 18:15 and 18:20 local time. The geometric crossings describe the direction relative to the local horizontal. Terrain, Earth curvature and cloud transmission govern actual visibility.

At 0 EV, the full overcast night has very little display signal with the Sun and Moon below the horizon. The daylight sequence shows the veil and its reflection across changing rain and illumination. The diagnostic uses fixed exposure; its dark frames leave the low-light exposure review open.

[Five-minute weather and geometry](five-minute-controls.png) · [Site and original weather source](https://github.com/Weichwolf/outshine/blob/a4dd15923/lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json) · [Dated photo, paired render and evidence limits](https://github.com/Weichwolf/outshine/tree/0c6b4beee948b807444175cb8e950f0db184f71e)

## Reproduce

Run from Outshine source revision `a4dd15923` with the Python render extras installed, NVIDIA EGL and the existing Blender 5.2.5 Vulkan profile. The atlas was rebuilt from the pinned sources, using the local vegetation catalogue in that revision. Pin digests are in [source-sha256.txt](source-sha256.txt). The replay scripts accept the output root as their first parameter.

```sh
review_dir=/absolute/path/to/review
shots=build/shots/1965/toreadora-24h
export PYTHONPATH="$PWD/lib:$PWD"
nice -n 10 build/reference-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ec-cajas-laguna-toreadora --fetch \
  --output build/vegetation-atlas/toreadora-cloud-irradiance \
  --check-pins lib/tests/fixtures/weather/atlas-toreadora-pins.json
bash "$review_dir/replay.sh" "$shots"
nice -n 10 build/reference-python/bin/python "$review_dir/review.py" "$shots"
nice -n 10 build/reference-python/bin/python "$review_dir/transitions.py" > "$shots/five-minute-controls.csv"
nice -n 10 build/reference-python/bin/python "$review_dir/weather-plot.py" "$shots"
nice -n 10 build/reference-python/bin/python "$review_dir/luminance-plot.py" "$shots"
```

## Opened image results

All 48 full-scene 1280 × 720 frames completed on the RTX 3060 and were reviewed in the contact sheets. The EEVEE run resumed at the first missing image after interruption. The resume check verified the existing PNGs, dimensions and pinned source revision. Both renderers retain the ridge veil, vegetation silhouettes and lake reflection during daylight. EEVEE displays brighter daylight terrain and reflections with its AgX view. GLSL uses its reference filmic transform. At 06:00 the three GLSL medians are at about code 1 while EEVEE remains at code 0. The 24 samples capture the hourly progression. Individual cloud transitions and calibrated exposure still need separate review.

The table records PNG median Rec. 709 Y′ on the 0–255 scale. The upper image patch is `[420:860, 48:180]` in x/y order. The lake patch is `[570:670, 342:370]`. The foreground uses the full width from row 590. Coordinates have a top-left origin and exclusive upper bounds.

| Local time | Upper GLSL / EEVEE | Lake GLSL / EEVEE | Foreground GLSL / EEVEE |
|---|---:|---:|---:|
| 00:00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |
| 06:00 | 1.28 / 0.00 | 1.00 / 0.00 | 1.00 / 0.00 |
| 12:00 | 135.72 / 168.22 | 64.80 / 108.30 | 34.77 / 65.69 |
| 16:00 | 101.30 / 144.94 | 55.66 / 97.09 | 24.35 / 46.85 |
| 18:00 | 32.44 / 64.24 | 13.86 / 27.30 | 9.21 / 13.71 |
| 19:00 | 0.00 / 0.00 | 0.00 / 0.00 | 0.00 / 0.00 |

[GLSL sequence](timeline-glsl.png) · [EEVEE sequence](timeline-blender.png) · [Luminance plot](hourly-luminance.png) · [Hourly measurements](hourly.csv) · [Initial run](render-initial.log) · [Resumed EEVEE run](render-resumed-eevee.log)
