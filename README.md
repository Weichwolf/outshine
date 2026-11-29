# Cloud lighting through twilight

The shared Python sky pass samples atmospheric multiple scattering at the cloud top. It adds an isotropic approximation for the direct irradiance intercepted by the layer. Each cloud sample checks the curved planet for direct Sun and Moon visibility. The revised diffuse term follows the available light through twilight. The redistribution and directional phase terms still approximate transport within a single cloud layer.

The 52-case sweep covers 13 solar elevations in clear and overcast conditions at 5.338 m and 3,939 m. At sea level at −6° the overcast mean upper-hemisphere luma changes from 0.09246 to 0.0000480. At +45° it goes from 0.21909 to 0.20748. The altitude test separately verifies that a beam at −1° can clear the planet at 3,939 m and that a beam at −3° is blocked.

[Plot](cloud-solar-sweep.png) · [Baseline values](solar-before.json) · [Updated values](solar-after.json) · [48 hourly clear and overcast Karekare sky samples](karekare-hourly-after.csv)

## Opened full-scene comparisons

The archive column is a solid-angle-weighted upper-hemisphere mean in scene-linear Rec. 709 weights. The image columns are median Rec. 709 Y′ values in the same upper image patch on the 0–255 output scale. Each camera uses the same exposure for both code revisions. At each of the four archive times the angular cloud transmission field and the spatial direct solar transmission map compare equal between revisions.

| Case | Solar elevation | Archive before → after | GLSL before → after | EEVEE before → after |
|---|---:|---:|---:|---:|
| Karekare twilight, +8 EV | −6.00° | 0.08995 → 0.0000466 | 255 → 19.42 | 255 → 39.77 |
| Karekare daytime, 0 EV | 31.37° | 0.20117 → 0.16117 | 152.14 → 135.71 | 178.07 → 167.57 |
| Cajas with timed weather, 0 EV | 19.22° | 0.12912 → 0.06599 | 114.03 → 74.38 | 154.09 → 119.81 |

Both Karekare twilight images recover the outline of the land and some sky gradient at the same exposure. The daytime images retain the bright underside and darker cloud band near the horizon. The Cajas renders retain the cloud veil and lake reflection. At the declared exposure their mid-distance terrain becomes darker and farther from the photographed appearance. EEVEE remains brighter than GLSL. The photograph also shows more fine cloud contact at the ridges. Keep cloud detail and exposure calibration open.

The timed Cajas replay uses the pinned ERA5 receipt at 21:58:44 UTC on 21 August 2023 and the existing camera. The photo has local EXIF time 16:58:44. The JPEG has no offset or GPS time, while Commons displays −07:00. The fixture interprets the clock in Ecuador at UTC−05:00. The photo has a different pose and a nominal EV100 of 13.48 from f/8, 1/250 s and ISO 140. The render uses its declared fixed 0 EV offset. The photo comparison supports a qualitative check of cloud contact and visibility. Its clock, framing and exposure leave absolute brightness unresolved.

The dated contact sheet includes a resized centre crop of *El Cajas National Park Laguna Toreadora in rainy weather seen from the viewpoint 1* by **Ymblanter**. The crop and composite are shared under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). [Original photograph](https://commons.wikimedia.org/wiki/File:El_Cajas_National_Park_Laguna_Toreadora_in_rainy_weather_seen_from_the_viewpoint_1.jpg)

[Karekare twilight](karekare-twilight.png) · [Karekare day](karekare-day.png) · [Cajas before and after](cajas-before-after.png) · [Cajas photo comparison](cajas-dated-photo.png) · [Measurements](scene-probes.json)

## Replay

Use the Outshine Python reference from baseline `748bcec0d` and candidate `409418a82` in turn. Run from the root of each checkout. The tested device is an NVIDIA RTX 3060, with EGL for GLSL and Blender 5.2.5 Vulkan for EEVEE. Karekare uses the pinned geometry from this review. Cajas uses the in-tree geometry, weather and atlas source pins. The rebuilt atlas manifest SHA-256 is `4d558d2d0ee23e89ac3df3e1486774c16ae352b55bd99b7308039653df7cdbf2`.

```sh
review_dir=/absolute/path/to/review
replay_root=/absolute/path/to/replay
revision=before # use after on the candidate
shots="$replay_root/$revision"
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json

nice -n 10 python "$review_dir/compare_clouds.py" --output "$shots" --stage sky
nice -n 10 python "$review_dir/compare_clouds.py" --output "$shots" --stage render \
  --case karekare-twilight karekare-day
nice -n 10 python "$review_dir/sweep.py" > "$replay_root/solar-$revision.json"
nice -n 10 python "$review_dir/hourly.py" > "$replay_root/karekare-hourly-$revision.csv"

nice -n 10 python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ec-cajas-laguna-toreadora --fetch \
  --output build/vegetation-atlas/toreadora-cloud-irradiance \
  --check-pins lib/tests/fixtures/weather/atlas-toreadora-pins.json
bash "$review_dir/cajas.sh" "$shots/cajas"
```

Provide the original photo with SHA-256 `bfea1bbc8060d67af47dedbb9a82e2c520f9aab289663409415bd82923f3ae5d`. Regenerate the sheets and JSON metrics after both revisions finish.

```sh
python "$review_dir/review.py" "$replay_root" /path/to/original.jpg "$replay_root" \
  > "$replay_root/scene-probes.json"
```

## Tests

Ruff and 27 focused Python tests passed. The full suite ran 1,154 tests with ten skips and reproduced the existing failures in `test_capacity_before_expansion_and_caller_owned_buffers` and `test_union_mesh_roundtrip_rejects_known_chamfered_counterexamples`. Both report a topology or volume loss in the window-bay mesh round trip. [Full log](logs/python-suite.log)
