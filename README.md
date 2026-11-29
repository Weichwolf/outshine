# Cape Point coastal aerosol

The 6 September 2017 panorama shows Dias Beach from the published coordinates. The file records 14:30:51, interpreted as South African Standard Time (12:30:51 UTC). Five sun-photometer samples in each band contribute to the local EBAS measurement over 12:30–13:29 UTC. The nearby Cape Point station sits at 230 m. A power-law interpolation between the 500.9 and 863.0 nm optical depths gives 0.14388 at 550 nm. Under the reference's exponential 1.2 km profile this corresponds to sea-level aerosol extinction of 0.14523 km⁻¹. The camera solve gives 60.15 m eye altitude.

The fixture uses ERA5 for weather beside the optical column. The development cloud seed scan chose the first tested seed with at least 90% direct solar cloud transmission and hemispheric coverage within 0.20 of the reported cloud fraction. The final seed gives an unobscured Sun and 47.8% rendered cover. The panorama shows sunlit rock. The pose approximates a sector of the panorama. The retained geometry represents a later snapshot and its foreground beach, vegetation and cliff details differ from the photograph.

[Panorama by Raita Futo](https://commons.wikimedia.org/wiki/File:Cape_of_Good_Hope_panorama_(46478992695).jpg) · [Cape Point station](https://gml.noaa.gov/aero/net/cpt.html) · [EBAS station dataset and licensing](https://doi.org/10.48597/FTWY-TXFC)

## Opened comparisons

Opened four 1280 × 720 frames on the RTX 3060 using GLSL and Blender 5.2.5 EEVEE/Vulkan. Each backend used the same two sky archives. The cloud recipe, Sun direction, direct solar cloud transmission, camera, geometry and wind match between the two controls. Aerosol attenuation leaves 78.15% of direct sunlight at the camera for the 42.23° solar altitude. The sky and its water reflection both darken near the horizon under the measured column. Nearby water changes less.

| Probe | Range | Modeled aerosol direct fraction | GLSL zero → measured | EEVEE zero → measured |
|---|---:|---:|---:|---:|
| Sky above horizon | — | — | 171.32 → 69.45 | 187.91 → 114.03 |
| Offshore water | 2.93 km | 66.06% | 161.25 → 68.09 | 181.55 → 106.31 |
| Near water | 189 m | 97.35% | 58.56 → 55.77 | 98.94 → 93.57 |

The table uses median Rec. 709 code values over 13 × 13 pixel windows. The direct fraction comes from the aerosol integral on the centre ray. The rendered sky and water also respond to the changing sky lighting and reflection. The separate horizon check samples seven image rows above and below the central horizon using the 57 centre columns. It gives about 0.32 displayed Michelson contrast in the panorama, 0.001 in the measured-aerosol GLSL image and 0.024 in EEVEE. The panorama's exposure and stitching limit the numerical comparison. The render shows broader cloud reflections, a much weaker ocean horizon, and no matching shore break. These are visible gaps in the case.

[Opened renders](cape-point-aerosol-controls.jpg) · [Optical probes](probes.json) · [Horizon readings](horizon-luma.json) · [Cloud seed trials](cloud-seed-scan.jsonl)

## Replay

Run from the Outshine root with the reference installed and the retained geometry available. The fixture in the source checkout pins the photograph, meteorological inputs and aerosol sample. The review pins the geometry independently and includes the original hourly aerosol file.

```sh
review_dir=/absolute/path/to/review
export PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1
unset DISPLAY
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
nice -n 10 build/reference-python/bin/python "$review_dir/replay.py" \
  --pins "$review_dir/geometry-pins.json" --output build/shots/2375/cape-point-aerosol/final
nice -n 10 build/reference-python/bin/python "$review_dir/measure.py" \
  --pins "$review_dir/geometry-pins.json"
nice -n 10 build/reference-python/bin/python "$review_dir/measure-horizon.py" \
  --photo /path/to/pinned-1280px-panorama.jpg
```

Data citation. PMOD/WRC, W., and Labuschagne, C., GAW-WDCA, 2011–2018, Aerosol optical depth at Cape Point, data hosted by EBAS at NILU. Data were accessed from EBAS, hosted by NILU, and include GAW-WDCA data. The NetCDF file is distributed unchanged under CC BY 4.0. [Data DOI](https://doi.org/10.48597/FTWY-TXFC)
