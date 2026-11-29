# Calibrated stellar radiance

The star layer uses a Johnson V zero-point irradiance of 5.03 × 10⁻¹¹ reference units. This follows from the Sun's apparent V magnitude of −26.74 and the reference direct solar irradiance of 2.5 units at 1 AU. The gnomonic image divides each point-spread contribution by the pixel's solid angle. Atmospheric and angular cloud transmission attenuate the star before deposition. Earth and the lunar disk occlude sources in their projected directions.

Measured sky brightness in mag/arcsec² sets a uniform above-horizon minimum radiance. It enters the camera sky and the shared lighting environment. The brighter parts of the modeled atmosphere and clouds retain their radiance. Star contrast then follows the sky, point spread, exposure and display curve. Unresolved Milky Way emission, airglow, lens halo and the observed distribution of artificial glow require separate inputs. [NASA NSSDCA solar reference](https://nssdc.gsfc.nasa.gov/planetary/factsheet/sunfact.html?level=1)

## White Sands and Karekare at +15 EV

The existing camera and geometry pins supply the northern Orion and southern Crux comparisons. White Sands uses 20 December 2025, 06:00 UTC. Karekare uses 27 May 2025, 12:00 UTC, with clear, 18 mag/arcsec² and overcast controls. The brighter-sky run shares the same archive as clear and applies the specified floor when rendering. These are controlled contrasts at chosen exposures.

The integrated White Sands star layer is 8.42 × 10⁻¹⁰ reference units, compared with 2.05 × 10⁻⁵ for the preceding empirical gain. This comparison uses each pixel's solid angle to integrate both layers. In EEVEE the background near Acrux is 3.42 display codes in clear conditions and 22.49 with the brighter-sky floor. The local peak above background changes from 87.10 to 72.96. In GLSL the background is 4.92 then 12.14 and the peak above background 54.24 then 50.74. The overcast scene reduces that peak to 17.65 in EEVEE and 10.29 in GLSL. These are display measurements with each renderer's existing view transform. The rendered coast shows orange ground and water glow even with the Sun at −73.8° and the Moon at −77.3°. The source archive reaches 1.31 × 10⁻³ in lower-hemisphere radiance in the overcast case. Investigating that light leak remains part of the night lighting review.

[White Sands Orion](white-sands-orion.png) · [Karekare Crux](karekare-crux-controls.png) · [Display probes and integrated flux](star-photometry.json)

## Dated Orion mosaic at Belfort

Thomas Bresson's Orion mosaic has a GPS timestamp of 13 February 2013 at 21:40:03 UTC and a WGS-84 altitude of 369 m. The camera fit uses Betelgeuse, Bellatrix, Saiph and Rigel. At the original image resolution, the three omitted belt stars are within 1.68 pixels. The sheet rotates and crops the photograph to the fitted camera and uses the same sky crop in both 1280 × 720 renders. The full GLSL attempt was obscured by local model geometry, and the full EEVEE process was terminated before writing a frame. Both comparison renders use the reference optical and sky paths in isolation at the EXIF pose. The EXIF altitude is 0.50 m above the current DEM sample. [Obscured full GLSL attempt](belfort-full-scene-glsl.png)

The 2 s, f/2.5 and ISO 320 EXIF values describe individual subexposures. The renderer uses +15.034 EV relative to a nominal EV100 15 daylight exposure. The photographer stacked eleven images for each of two fields. The merged JPEG supports point-placement and visibility comparisons. The belt stars appear in both renders. The comparison still lacks the photograph's amber background gradient, nebulosity and faint stars beyond the catalogue cutoff. Absolute flux and the local background gradient would require calibrated linear captures and an angular measurement of the sky glow. ERA5 reports 6% and 3% regional cloud cover in the hours bracketing the exposure. The comparison uses a clear sector.

[Matched Orion views](belfort-orion-comparison.png) · [Camera fixture](https://github.com/Weichwolf/outshine/blob/0e33f916a/lib/tests/fixtures/weather/orion-belfort-2013.json) · [ERA5 record](belfort-era5.json)

Photograph credit. Thomas Bresson, *Orion constellation*, 13 February 2013. The downloaded JPEG is included unchanged. The comparison sheet crops, rotates and rescales that JPEG. [Original on Flickr](https://www.flickr.com/photos/36519414@N00/8472210301) · [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/)

## Replay

Use source commit `0e33f916a` with the reference Python dependencies installed. Run from the Outshine root. The scripts accept `--blender` when Blender 5.2.5 is installed elsewhere. The attached geometry manifests pin the HTTP datasets for each camera.

```sh
review_dir=/absolute/path/to/review
shots=build/shots/1965/stellar-replay
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/10_nvidia.json
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json

nice -n 10 python "$review_dir/replay.py" --output "$shots"
nice -n 10 python "$review_dir/replay_photo.py" --output "$shots" \
  --pins "$review_dir/belfort-pins.json"
python "$review_dir/fit_photo.py"
python "$review_dir/measure.py" "$shots"
python "$review_dir/compose.py" "$shots" "$review_dir/bresson-orion.jpg" "$shots"
```
