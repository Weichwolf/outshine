#!/usr/bin/env bash
set -euo pipefail

root="${1:?output directory required}"
reference_python="${OUTSHINE_REFERENCE_PYTHON:-build/reference-python/bin/python}"
blender_path="${OUTSHINE_BLENDER:-build/2086-tools/blender-5.2.5-linux-x64/blender}"
export PYTHONPATH="$PWD/lib:$PWD"
unset DISPLAY
export __EGL_VENDOR_LIBRARY_FILENAMES="${__EGL_VENDOR_LIBRARY_FILENAMES:-/usr/share/glvnd/egl_vendor.d/10_nvidia.json}"
export VK_ICD_FILENAMES="${VK_ICD_FILENAMES:-/usr/share/vulkan/icd.d/nvidia_icd.json}"

mkdir -p "$root"
git rev-parse HEAD > "$root/revision.txt"
night_weather=(
  --weather-site ec-cajas-laguna-toreadora
  --weather-receipt lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json
  --vegetation-atlas build/vegetation-atlas/toreadora-cloud-irradiance
)

mapfile -t instants < <(
  "$reference_python" - <<'PY'
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

site_midnight = datetime(2023, 8, 21, tzinfo=ZoneInfo("America/Guayaquil"))
for hour in range(24):
    print((site_midnight + timedelta(hours=hour)).isoformat())
PY
)
if [ "${#instants[@]}" -ne 24 ]; then
  exit 1
fi
dates=()
for instant in "${instants[@]}"; do
  dates+=(--weather-time "$instant")
done

nice -n 10 "$reference_python" -m lib.tests.render_places "${night_weather[@]}" "${dates[@]}" \
  --export-sky --output "$root/sky"
for backend in glsl blender; do
  nice -n 10 "$reference_python" -m lib.tests.render_places "${night_weather[@]}" "${dates[@]}" \
    --backend "$backend" --blender "$blender_path" --sky-dir "$root/sky" --output "$root/$backend"
done
