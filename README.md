# Direct Moon lighting in White Sands and Cape Point

These development comparisons use the same sky archive in GLSL and Blender 5.2.5 EEVEE/Vulkan for each view. Both ran at 1280 × 720 on the RTX 3060. The archived solar sky in each night control is identical to its paired frame. Setting the archived lunar transmission to zero removes the lunar beam, visible disk and glint.

## White Sands moonrise at 02:42:45 UTC

The National Park Service photograph is dated 20 June 2016 at 20:42:45. The EXIF clock is interpreted as local daylight time and the model camera uses the EXIF GPS position. The model eye is 1,213.44 m, 2.96 m higher than the EXIF altitude. The model Sun is at −5.62° elevation and the Moon at +1.74°, azimuth 114.15° and apparent diameter 0.507°. Bearing and pitch were fitted to the Moon in the photograph. The frame checks the scene around that lunar position. The ephemeris validation is independent and uses the Horizons cases in #2374.

The EXIF aperture f/2.8, shutter time 1/60 s and ISO 4000 give EV100 3.56. Relative to the assumed EV100 15 daytime setting this adds 11.44 stops. That correction brings out the twilight sky and dunes in both renderers. Relative to the photo, the render sky is more violet and the dunes are darker and redder. The photo has distant terrain, finer dune relief, vegetation and people absent from the matched geometry. AgX in EEVEE, the GLSL filmic curve and the camera's JPEG processing give different display responses. Treat the comparison as a visual diagnostic for twilight lighting.

ERA5 through Open-Meteo gives zero cloud cover at 02:00, 03:00, 07:00 and 08:00 UTC. The original response is included. The capture photograph is credited to the US National Park Service, which marks the asset as public domain. The overview uses a centre crop; the fixture pins the downloaded original.

[Moonrise comparison](white-sands-moonrise-comparison.png) · [NPS record and original](https://npgallery.nps.gov/AssetDetail/20A33859-1DD8-B71B-0B80FDC4B415757E) · [ERA5 response](white-sands-2016-era5.json) · [Solar and lunar position checks](https://github.com/Weichwolf/outshine/issues/2374)

## White Sands shadow at 07:42:45 UTC

The same-night control uses the established WhiteSands-Yucca camera at +14 EV. The Moon is 38.0° high at azimuth 178.1°. A yucca casts a shadow toward the left, consistent with the camera facing azimuth 102.59° and the shadow extending north. The plant, shadow and adjacent lit sand are visible in both renderers.

| Median displayed luma | GLSL | EEVEE |
|---|---:|---:|
| Shadow with the beam | 2.28 | 0.00 |
| Adjacent sand with the beam | 18.49 | 34.20 |
| Lower half, beam zero → enabled | 2.28 → 18.21 | 0.00 → 31.85 |

Sky scattering from the Moon is absent in these renders. That gap limits the shadow fill. The star display currently overstates bright-star visibility at long exposures.

[White Sands shadow controls](white-sands-moonlit-controls.png) · [Measured regions](displayed-luma.json)

## Cape Point reflection at 04:00 UTC

The 9 July 2025 clear offshore camera sits 2.5 m above sea level and looks along bearing 241.7°. The Moon is at 241.69° azimuth and 8.21° elevation. Both renderers show a glint in the water below the Moon. The same water pixel at column 629, row 378 changes from 0.93 to 165.19 in GLSL and from 0.00 to 177.43 in EEVEE. The fixed crop's 99th-percentile luma changes from 5.77 to 7.13 in GLSL and 4.41 to 50.25 in EEVEE. The crop statistic is sensitive to glint width and to the two display curves. This is a synthetic isolation control for the ripple-adjusted reflection.

[Water controls](cape-point-moon-reflection-controls.png) · [Measured regions](displayed-luma.json)

## Replay

Use the source revision named in the review tag and run from the Outshine root with the reference installed. The following commands assume Blender 5.2.5 at the replay script's default path. Use `--blender` to supply a different path. These exact night and water controls use the fixed clear recipe. The photo receipt documents the dated comparison's regional cloud state.

```sh
review_dir=/absolute/path/to/review
shots=build/shots/1965/replay
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json

nice -n 10 python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-white-sands-dune-life --fetch \
  --output build/vegetation-atlas/weather-white-sands \
  --check-pins lib/tests/fixtures/weather/atlas-white-sands-pins.json
nice -n 10 python "$review_dir/replay.py" --output "$shots" \
  --pins "$review_dir/geometry-pins.json" --water-pins "$review_dir/water-pins.json"
python "$review_dir/measure.py" "$shots"
```

The atlas manifest SHA-256 is `c0298dd60de5dcd2a7168db4c438b16925c095e2558d989999d7fce8df785c7a`. The night geometry uses the source pins in the established White Sands fixture. The other two views use the attached geometry pins. Source data are checked by the reference loader. The probes apply Rec. 709 channel weights to 8-bit display codes. Bounds are zero-based, measured from the top left and exclude the ending pixel. The numbers measure paired display contrast.

The twilight RGB comparison uses the 720 × 405 centre crop. The sky patch is columns 430–629, rows 60–89. The sand patch is columns 430–629, rows 250–309. [Median RGB codes](twilight-colours.json)
