# Outshine astronomical reference year and Karekare sky sequence

The annual JSON records the 2025 checks for the 240 development sites. Use the checked-in weather fixture replay at the source revision below.

The contact sheets show the clear-sky diagnostic from the Karekare development camera on 28 November 2025. Times are NZDT, UTC+13. The frames cover the whole local day at hourly intervals. The camera, display settings and synthetic clear atmosphere stay fixed. The geodetic horizon is visible. The diagnostic omits terrain and uses the production surface-free sky, solar disk, NASA lunar disk and stellar projection.

The encoded luma table averages Rec. 709 coefficients over RGB pixels at x448–831 and y64–159 of the 1280 × 720 output. It measures displayed appearance. Each solar centre uses the brightness-weighted centre of pixels over 220 in that encoding.

## Replay

Use the Outshine source checkout at fe5cc5322, an installed Python reference and a working Blender 5.2.5 GPU backend. The main repository weather fixture README has the numerical sweep command and JPL kernel source.

Run the sky replay from the main repository root. Set the absolute Blender and review directory paths for the local installation.

```sh
export PYTHONPATH="$PWD/lib:$PWD"
export OUTSHINE_BLENDER=/absolute/path/to/blender
export OPENBLAS_NUM_THREADS=1
review_dir=/absolute/path/to/review
nice -n 10 python "$review_dir/replay-karekare-hours.py" sky glsl blender
nice -n 10 python "$review_dir/karekare-contact-sheets.py"
```

The headless GPU run unset DISPLAY and used VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json on the RTX 3060.

The annual run used NumPy 2.5.5, PyERFA 2.0.1.5, Astropy 7.2.4, astropy-iers-data 0.2026.11.23.0.35.53 and jplephem 2.24. The exact DEM elevation and kernel identifiers are in the main repository fixtures.

## Cloud transmission control

At 20:00 NZDT the centre of the Sun is 3.34 degrees above the local horizontal plane. The cropped sky-only panels use the measured archive transmission of 100%, 0.01426% and 0% along the centre ray in clear, broken-cloud and overcast recipes. In the paired full scenes the archived broken cloud contributes the same centre-ray transmission.

Use source commit 0eea32aab for the cloud control with the same environment above.

```sh
nice -n 10 python "$review_dir/replay-karekare-cloud-controls.py" sky glsl blender
nice -n 10 python "$review_dir/replay-karekare-cloud-scene.py" glsl blender
```
