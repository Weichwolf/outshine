#!/usr/bin/env bash
set -euo pipefail

shots=build/shots/2375/kirigamine-snow/day-2025-03-03-jst
common=(--weather-site jp-kirigamine-yashimagahara --weather-receipt lib/tests/fixtures/weather/kirigamine-2025-03-snow.json)
hours=()
for hour in {15..23}; do hours+=(--weather-time "2025-03-02T$hour:00:00Z"); done
for hour in {00..14}; do hours+=(--weather-time "2025-03-03T$hour:00:00Z"); done

export PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1
export VK_ICD_FILENAMES="${VK_ICD_FILENAMES:-/usr/share/vulkan/icd.d/nvidia_icd.json}"
unset DISPLAY
blender=${OUTSHINE_BLENDER:-build/2086-tools/blender-5.2.5-linux-x64/blender}
python=${OUTSHINE_PYTHON:-build/reference-python/bin/python}

run() { nice -n 10 "$python" -m lib.tests.render_places "${common[@]}" "$@"; }
run "${hours[@]}" --export-sky --output "$shots/sky"
for backend in glsl blender; do
    run "${hours[@]}" --backend "$backend" --blender "$blender" --sky-dir "$shots/sky" --output "$shots/$backend"
done
