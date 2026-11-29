#!/bin/bash
set -e
shots=build/shots/2375/kirigamine-snow
common=(--weather-site jp-kirigamine-yashimagahara --weather-receipt lib/tests/fixtures/weather/kirigamine-2025-03-snow.json)
sequence=(--weather-time 2025-03-01T04:25:00Z --weather-time 2025-03-03T02:30:00Z)
dry=(--weather-time 2025-03-03T02:30:00Z --dry-control)
export PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1 VK_ICD_FILENAMES="${VK_ICD_FILENAMES:-/usr/share/vulkan/icd.d/nvidia_icd.json}"
unset DISPLAY
blender=${OUTSHINE_BLENDER:-build/2086-tools/blender-5.2.5-linux-x64/blender}
python=${OUTSHINE_PYTHON:-build/reference-python/bin/python}
if ! test -f "$shots/sky/Kirigamine-Bog-Overcast-20250301T042500Z-sky.npz" || ! test -f "$shots/sky/Kirigamine-Bog-Overcast-20250303T023000Z-sky.npz"; then
  nice -n 10 "$python" -m lib.tests.render_places "${common[@]}" "${sequence[@]}" --export-sky --output "$shots/sky"
fi
cp "$shots/sky/Kirigamine-Bog-Overcast-20250303T023000Z-sky.npz" "$shots/sky/Kirigamine-Bog-Overcast-20250303T023000Z-dry-sky.npz"
for backend in glsl blender; do
  nice -n 10 "$python" -m lib.tests.render_places "${common[@]}" "${sequence[@]}" --backend "$backend" --blender "$blender" --sky-dir "$shots/sky" --output "$shots/final/$backend"
  nice -n 10 "$python" -m lib.tests.render_places "${common[@]}" "${dry[@]}" --backend "$backend" --blender "$blender" --sky-dir "$shots/sky" --output "$shots/final/$backend"
done
