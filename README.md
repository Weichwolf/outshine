# Innsbruck valley fog and clearing

The weather development anchor covers two same-day photographs from the UNI Innsbruck West webcam on 31 January 2026. At 08:50 CET LOWI reported mist, 4 km prevailing visibility and an overcast base of 500 ft above the airport. The fixture converts the prevailing range to 0.44936 km⁻¹ extra extinction relative to the 10 km upper reporting bin, using the WMO 5% optical-range convention. It uses the ceiling as a 152.4 m thickness proxy. At 12:20 CET LOWI reported at least 10 km prevailing visibility. The airport is about 3 km west of the webcam.

[08:50 CET photograph](https://www.foto-webcam.eu/webcam/innsbruck-uni-west/2026/01/31/0850) · [12:20 CET photograph](https://www.foto-webcam.eu/webcam/innsbruck-uni-west/2026/01/31/1220) · [Webcam metadata](https://www.foto-webcam.eu/webcam/innsbruck-uni-west/infos/) · [WMO optical range](https://space.oscar.wmo.int/variables/view/meteorological_optical_range_mor_surface)

The position uses the webcam coordinates. The recorded 610 m altitude intersects the reference geometry, so the rendered eye is at 622 m. Orientation and field of view come from fitting the clear-reference skyline to the terrain. The fit has roughly 1.16° mean absolute vertical error on 29 sampled skyline edges. Near buildings and bridge framing still differ from the photograph. The observed patchiness, vertical fog bounds and exposure are uncertain.

The EEVEE and GLSL fog controls keep the camera, time, weather and the same base sky archive. The dated clearing uses its own observations and daylight. The archive represents the distant sky. Both renderers apply the ground-fog layer along the foreground and visible sky rays.

## Replay

Run from the source root with the Python render dependencies and retained geometry available. The source fixture pins the METAR and image receipts. The archived CSV contains the retrieved station reports. The geometry file pins the terrain and vector inputs used by the render.

```sh
review_dir=/absolute/path/to/review
export PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1
# On the RTX 3060 Linux host use headless EGL and Blender Vulkan.
unset DISPLAY
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
nice -n 10 build/reference-python/bin/python "$review_dir/replay.py" \
  --pins "$review_dir/geometry-pins.json"
nice -n 10 build/reference-python/bin/python "$review_dir/measure.py" \
  --pins "$review_dir/geometry-pins.json"
```

## Opened comparisons and optical probes

Opened six 1280 × 720 images on RTX 3060 in GLSL and Blender 5.2.5 EEVEE/Vulkan. The fog reduces contrast across the valley and scatters light over the river and nearby buildings. The dated clearing reveals the mountain outlines on both render paths. The photograph has winter snow patches on the far slopes, a different skyline and more varied cloud texture than the render.

Distances are first intersections of the central camera rays with render geometry. The direct fraction refers to the modeled ground-fog optical depth. The luma entries are median Rec. 709 encoded values in 13 × 13 PNG windows centered on the probe pixels.

| Probe | Distance | Modeled direct fraction | GLSL control → fog | EEVEE control → fog |
|---|---:|---:|---:|---:|
| Near river | 230 m | 90.20% | 24.95 → 39.38 | 45.96 → 71.74 |
| Opposite bank | 271 m | 88.52% | 30.08 → 41.80 | 52.01 → 72.66 |
| Left slope | 3,742 m | 46.52% | 29.52 → 84.45 | 61.18 → 129.52 |
| Upper sky | — | 93.72% | 120.17 → 119.95 | 159.02 → 158.23 |

The upper-sky effect is small because the ray leaves the finite layer quickly and its scattered light resembles the background overcast. Across the deeper valley, pre-existing cloud opacity limits how much the extra fog changes the image at the far-horizon probe.

[Six opened renders](innsbruck-fog-and-clearing.jpg) · [All probes](probes.json) · [Skyline fit](camera-fit.json) · [Full Python run](python-suite.log)
