# Night lighting and the planet shadow

The shared atmosphere checks whether a ray toward the source intersects the ground. Near the surface its inward shadow bias could place the calculation point a few metres below the sphere. The first root was then negative and the light path was treated as clear. The correction treats inward rays starting at the biased surface as immediate hits. For origins above the surface it uses the conjugate form for the nearer intersection to retain precision at low altitude. The shared operation applies in the CPU solver and the shaders.

## Karekare at midnight

The camera opens over the same coast at 27 May 2025, 12:00 UTC, which is 28 May, 00:00 NZST. The Sun is −73.85° and the Moon −77.35° in elevation. Both renderers use the same clear or overcast archive for each pair at +15 EV. The archived radiance excludes the separately drawn stars. The comparisons use the existing terrain pins and prescribed weather.

| Weather | Before, max lower archive luma | Corrected | Lower-image median GLSL | Lower-image median EEVEE |
|---|---:|---:|---:|---:|
| Clear | 7.13 × 10⁻⁵ | 0 | 13.91 → 0 | 21.80 → 0 |
| Overcast | 1.31 × 10⁻³ | 0 | 19.73 → 0 | 42.77 → 0 |

The archive luma is scene-linear. The image values use Rec. 709 channel weights on display codes in rows 590–719. The orange ground and water disappear in both weather cases. The visible stars remain in the clear frame. The overcast angular transmission and solar map arrays compare equal across the two revisions. These isolated night controls use the Sun, Moon, procedural clouds and stars. They show where the reference still has room for natural airglow and local nighttime sources.

[Clear before and after](karekare-comparison.png) · [Overcast before and after](karekare-cloud-comparison.png) · [Prior stellar controls](https://github.com/Weichwolf/outshine/issues/1965#issuecomment-7260279436)

## Altitude and solar elevation

The numerical test compares 52 sky renders with the Sun as the light source, at 5.338 m and 3,939 m, in clear and overcast settings. At 5.338 m and −74° the clear upper-hemisphere mean goes from 6.48 × 10⁻⁸ to zero. At −6° it is 7.62 × 10⁻⁵ after the correction. At +45° it is 0.04788. The overcast twilight recipe still gives 0.09246 at −6° in the same sample. Its ambient term remains a separate calibration problem.

The hourly sweep uses the computed Sun and Moon for all 24 hours of 28 May 2025 NZST, with prescribed clear and overcast conditions. It records two sky radiance measures per hour. The altitude and ephemeris are those of the Karekare camera. The clear upper-hemisphere mean is zero at midnight and 0.04600 at 12:00.

[Before sweep](solar-baseline.json) · [Corrected sweep](solar-corrected.json) · [Hourly Karekare samples](karekare-hourly-sky.csv)

## Replay

Run from the Outshine root with source revision `853144440` and the Python reference installed. The commands assume Blender 5.2.5 at the replay scripts' default location. Pass `--blender` to provide another executable. The previous Karekare renders and archive measurements use source revision `0e33f916a`.

```sh
review_dir=/absolute/path/to/review
shots=build/shots/1965/ground-shadow-replay
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json

nice -n 10 python "$review_dir/replay.py" --output "$shots" --case karekare karekare-cloud
nice -n 10 python "$review_dir/sweep.py" > "$shots/solar-samples.json"
nice -n 10 python "$review_dir/hourly.py" > "$shots/karekare-hourly-sky.csv"

nice -n 10 python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-white-sands-dune-life --fetch \
  --output build/vegetation-atlas/weather-white-sands-ground-shadow \
  --check-pins lib/tests/fixtures/weather/atlas-white-sands-pins.json
nice -n 10 python "$review_dir/replay_direct.py" --output "$shots/white-sands" \
  --pins "$review_dir/geometry-pins.json" --case night photo
python "$review_dir/compare.py" /path/to/previous/karekare "$shots" \
  /path/to/nps-original.jpg "$shots"
```

## White Sands checks

The 21 June 2016 same-night moonlight pair at 07:42:45 UTC keeps the sky radiance fixed and disables the direct beam in one copy. The lower-half median display luma is 4.72 with diffuse light and 19.07 with the beam in GLSL. In EEVEE it is 3.65 and 38.21. The direct Moon casts recognizable yucca shadows. I rebuilt the vegetation atlas against the current species catalogue using the pinned source inputs. The atlas manifest SHA-256 is `53801da84f972d923adf6d02e5b686513dce48a84ae31a9818be8895db21b276`.

The second camera matches the date and fitted moonrise pose of the public-domain NPS image. The +11.44 EV exposure follows its EXIF data and a nominal EV100 15 daylight reference. The scene still has a darker, redder foreground than the photographed dunes. The comparison includes the NPS centre crop.

[Same-night moonlight controls](white-sands-moonlight.png) · [Dated twilight](white-sands-dated-twilight.png) · [NPS original](https://npgallery.nps.gov/AssetDetail/20A33859-1DD8-B71B-0B80FDC4B415757E) · [All image and archive measurements](image-and-archive-probes.json)

## Tests

The focused run is 24 Python tests. The 1,153-test suite has ten skips and the two established window-bay mesh round-trip errors. Ten native sky test programs were compiled with GCC 14 and passed. The native test include paths were `src/world/sky`, `src/base/math` and `test/harness/shared`, with `-std=c++23`.

[Python suite log](python-suite.log) · [Native test log](native-sky-tests.log)
