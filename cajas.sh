#!/usr/bin/env bash
set -euo pipefail

root="$1"
stage="${2:-both}"
reference_python="${OUTSHINE_REFERENCE_PYTHON:-python}"
blender_path="${OUTSHINE_BLENDER:-build/2086-tools/blender-5.2.5-linux-x64/blender}"
cajas=(
  --weather-site ec-cajas-laguna-toreadora
  --weather-receipt lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json
  --weather-time 2023-08-21T21:58:44Z
  --vegetation-atlas build/vegetation-atlas/toreadora-cloud-irradiance
)
if [ "$stage" != "render" ]; then
  nice -n 10 "$reference_python" -m lib.tests.render_places "${cajas[@]}" \
    --export-sky --output "$root/sky"
fi
if [ "$stage" != "sky" ]; then
  for backend in glsl blender; do
    nice -n 10 "$reference_python" -m lib.tests.render_places "${cajas[@]}" \
      --backend "$backend" --blender "$blender_path" --sky-dir "$root/sky" \
      --output "$root/$backend"
  done
fi
