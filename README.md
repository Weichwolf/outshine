# Finite solar disk at the geometric horizon

The isolated camera sky controls use the Karekare development observer at 5.338 m elevation and four topocentric directions during the sunset of 28 November 2025. The directions come from the reference ephemeris. A black environment isolates the direct disk. Both views use the same fixed preview gain for the stored linear image. The production renderers use the same observer-horizon mask and RGB extinction profile across the disk. The surface beam integrates the visible area and uses its centroid while partly occulted.

| Centre relative to geometric horizon | UTC | Integrated beam transmission Y |
|---|---|---:|
| −0.30° | 07:20:41.375 | 0 |
| −0.10° | 07:19:33.667 | 0.012913 |
| +0.10° | 07:18:26.064 | 0.037780 |
| +0.30° | 07:17:18.563 | 0.057683 |

The solar diameter is 0.54014°. Both renderers show the exposed upper limb at −0.10°. Their masks overlap by 97.25% of the union at a threshold of half the peak red radiance in each image. The peak red radiance differs by at most 0.34% in the three visible cases. GLSL used llvmpipe, and EEVEE used Vulkan with Mesa's software device. The disk tests use the spherical airless horizon. Atmospheric refraction and the shape of partially occulted shadow penumbrae remain open.

The finite-disk beam agrees with 243 independently evaluated elevation strips at three observer heights. The largest absolute weighted RGB transmission difference is 0.00000696. The test suite for the atmosphere and camera sky passes all 19 tests. The full Python suite ran 1,233 tests with ten skips and the two established window-bay mesh round-trip errors.

[GLSL sunset controls](glsl.png) · [EEVEE sunset controls](eevee.png) · [GLSL results](glsl.json) · [EEVEE results](eevee.json) · [Independent control](disk-strip-control.csv) · [Targeted tests](tests.log)

## Replay

From revision `a781b9b6e`, after installing the reference render dependencies, use `PYTHONPATH="$PWD/lib:$PWD"` and run `python /path/to/replay.py glsl /path/to/output` with an OpenGL context. Run the same script with Blender 5.2.5 through `--background --python-use-system-env --python /path/to/replay.py -- eevee /path/to/output`. Both backends write linear arrays and their fixed-gain PNG strip.
