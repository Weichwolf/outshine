# Diffuse lunar light at White Sands

The two renderers use the same scene-linear sky archive per view. It carries the diffuse atmospheric and cloud scattering from the Sun and Moon. The reference applies lunar irradiance from the ephemeris, V-band phase law and Earth–Moon distance. Atmospheric and cloud attenuation toward the disk still govern the direct beam separately.

## Clear and overcast controls

The WhiteSands-Yucca camera points east-southeast at 07:42:45 UTC on 21 June 2016. The Moon is 38° above the horizon, the Sun 33° below. The comparison uses +14 EV. The direct lunar transmission is zero in all four control columns. The overcast pair has exactly matching cloud recipe, angular cloud transmission and solar map arrays. The clear solar-only archive comes from the preceding direct-Moon review. The same EEVEE exposure path renders every control. The overcast deck is a numerical diagnostic, using the same camera and clock as the clear case.

| Case | Diffuse sky luma toward the Moon | Median lower-half GLSL luma | Median lower-half EEVEE luma |
|---|---:|---:|---:|
| Clear, solar sky | 1.09 × 10⁻⁸ | 2.28 | 1.14 |
| Clear, solar and lunar sky | 7.77 × 10⁻⁸ | 5.14 | 5.22 |
| Overcast, solar sky | 3.08 × 10⁻⁹ | 3.63 | 5.26 |
| Overcast, solar and lunar sky | 2.29 × 10⁻⁶ | 18.28 | 38.12 |

Sky measurements use linear RGB and a bilinear sample in the geometric lunar direction. Render measurements use Rec. 709 weights on the 8-bit display codes. The display patches use the same pixel bounds within each pair. The clear case shows dim blue fill on the sand, while the modeled cloud deck scatters more light toward the ground. The overcast image is appreciably brighter in EEVEE than in GLSL. The source Sun lies below astronomical twilight and a red horizon glow remains visible in the solar-only controls.

[Clear control sheets](clear-diffuse-controls.png) · [Overcast control sheets](overcast-diffuse-controls.png) · [All measured patches](diffuse-probes.json)

## EEVEE precision and dated exposure

A Lambert plane under a 5 × 10⁻⁸ constant environment renders black with the entire gain in the display transform. Moving the same 14 stops before lighting gives RGB code values of 2 on the plane and 3 in the unobstructed sky. Both retain the reference AgX transform with its existing exposure offset. The scene renderer moves at most 16 positive exposure stops before lighting and applies any remaining gain at display time.

The NPS photo supplies the local camera clock, position and EXIF exposure. Its camera orientation is fitted to the lunar centre. EV100 15 is the nominal daylight baseline for the +11.44 stop exposure. The diffuse sky changes little in that twilight frame. Rendered sand remains darker and redder than in the photo. The same-night direct-light frame still shows the yucca shadows on top of the diffuse fill. Bright stars remain exaggerated at this exposure. The NPS marks the original photograph as public domain. The sheet uses a centre crop.

[Precision control](precision/) · [Dated image comparison and direct-light frame](twilight-diffuse-comparison.png) · [NPS original](https://npgallery.nps.gov/AssetDetail/20A33859-1DD8-B71B-0B80FDC4B415757E)

## Replay

Use source commit `be9478323` and run from the Outshine root with the reference installed. The following commands assume Blender 5.2.5 at the replay scripts' default location. The prior review pins the same White Sands geometry. Include the retained vegetation atlas or rebuild it against the pinned inputs.

```sh
review_dir=/absolute/path/to/review
shots=build/shots/1965/diffuse-replay
previous=build/shots/1965/diffuse-replay-solar-only
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json

nice -n 10 python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-white-sands-dune-life --fetch \
  --output build/vegetation-atlas/weather-white-sands \
  --check-pins lib/tests/fixtures/weather/atlas-white-sands-pins.json
nice -n 10 python "$review_dir/replay_direct.py" --output "$shots" \
  --pins "$review_dir/geometry-pins.json" --case night photo
nice -n 10 python "$review_dir/replay_cloud.py" --output "$shots"
cp -r "$review_dir/previous" "$previous"
nice -n 10 python "$review_dir/replay_eevee.py" "$shots" "$previous" \
  --pins "$review_dir/geometry-pins.json"
python "$review_dir/measure.py" "$shots" "$previous"
nice -n 10 python "$review_dir/sweep_sky.py" > "$shots/hourly-sky.csv"
```

The numerical sweep uses 24 local hours, rendering the sky at 192 × 96 without a camera scene and measuring the solid-angle-weighted upper-hemisphere luma. The development scene checks continue to use full 1280 × 720 outputs. [Hourly sky samples](white-sands-hourly-sky.csv) · [Original direct-light review](https://github.com/Weichwolf/outshine/issues/1965#issuecomment-7259819822)

## Offshore exposure check

Replayed the earlier Cape Point direct-Moon pair in EEVEE with the original archive and +6 EV. With the gain before lighting, the glint remains at the same bearing. Display luma at column 629, row 378 is 165.64 with the lunar beam and 0 with it disabled. The earlier display-gain path gave 177.43 and 0 at that pixel. The new glint is slightly darker. [Before and after exposure transport](eevee-water-controls.png)
