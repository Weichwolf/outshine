# Polar light review for Outshine #2376

Open the four comparison panels. The Braunschweig and Auckland rows show full scenes from two representative geodetic cameras. The motion and visibility panels use the same sky projection with terrain omitted.

[Braunschweig photograph, Philipp Schulz](https://angeo.copernicus.org/articles/44/1201/2026/#Ch1.F2) · [Auckland photograph, Prosperosity](https://commons.wikimedia.org/wiki/File:Aurora_australis_from_Auckland_20240511_205854.jpg)

## Replay

Check out Outshine at 0a7c5e559. Extract this review tree to a separate directory, set the absolute paths below and run from the Outshine root. Use the installed Python reference and a Blender 5.2.5 binary with a working EEVEE GPU backend. The terrain was pinned against cache snapshot 20260927_080001_pt.

```sh
export PYTHONPATH="$PWD/lib:$PWD"
export OUTSHINE_BLENDER=/absolute/path/to/blender
export OPENBLAS_NUM_THREADS=1
review_dir=/absolute/path/to/review
mkdir -p build/shots/2376
cp "$review_dir/"{braunschweig,auckland}-pins.json build/shots/2376/
for event in braunschweig auckland braunschweig-baseline auckland-baseline \
  braunschweig-motion auckland-motion braunschweig-cloud \
  braunschweig-quiet braunschweig-daylight; do
  for renderer in sky glsl blender; do
    nice -n 10 python "$review_dir/replay-aurora.py" "$renderer" "$event"
  done
done
for event in braunschweig-baseline auckland-baseline braunschweig-cloud \
  braunschweig-quiet braunschweig-daylight; do
  python "$review_dir/replay-aurora.py" metrics "$event"
done
```

For the headless RTX 3060 run, DISPLAY was unset and VK_ICD_FILENAMES was set to /usr/share/vulkan/icd.d/nvidia_icd.json. The metrics are summed RGB values of the shared linear aurora texture before display encoding. Zero means the aurora image was omitted for that case. The cloud control uses generated overcast at the Braunschweig storm timestamp and a matching clear baseline.
