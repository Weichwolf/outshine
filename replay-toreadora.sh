#!/bin/bash
set -e
shots=build/shots/2375/timed-toreadora
common=(--weather-site ec-cajas-laguna-toreadora --weather-receipt lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json --vegetation-atlas build/vegetation-atlas/toreadora)
sequence=(--weather-time 2023-08-21T21:43:44Z --weather-time 2023-08-21T21:58:44Z --weather-time 2023-08-21T22:13:44Z)
dry=(--weather-time 2023-08-21T21:58:44Z --dry-control)
export PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1 VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
unset DISPLAY
blender=build/2086-tools/blender-5.2.5-linux-x64/blender
nice -n 10 build/reference-python/bin/python -m lib.tests.render_places "${common[@]}" "${sequence[@]}" --export-sky --output "$shots/sky"
cp "$shots/sky/Toreadora-Stand-20230821T215844Z-sky.npz" "$shots/sky/Toreadora-Stand-20230821T215844Z-dry-sky.npz"
for backend in glsl blender; do
  nice -n 10 build/reference-python/bin/python -m lib.tests.render_places "${common[@]}" "${sequence[@]}" --backend "$backend" --blender "$blender" --sky-dir "$shots/sky" --output "$shots/$backend"
  nice -n 10 build/reference-python/bin/python -m lib.tests.render_places "${common[@]}" "${dry[@]}" --backend "$backend" --blender "$blender" --sky-dir "$shots/sky" --output "$shots/$backend"
done
