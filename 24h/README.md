# Kirigamine 24-hour winter sequence

The fixed bog camera samples all 24 local hours on 3 March 2025 JST. Both renderers use the same camera, geometry, weather input window and per-hour sky archives. The station's settled depth is linearly interpolated between its daily measurements. ERA5 precipitation inputs apply to the preceding hour and are represented at that interval's midpoint. The daily station report independently records snowfall and ground depth at 09:00 local time.

Each contact sheet pairs the two full-frame renders at the same hour. The CSV contains the sun and moon altitude, archived cloud transmission, maximum scene-linear sky channel, input weather, median displayed Rec. 709 luma in the upper 160 and lowest 180 PNG rows, the fraction of pixels with any nonzero channel, and exact PNG hashes. The luma readings include each renderer's default exposure and display transform. The archive value is reported separately from displayed luma.

```sh
review_dir=/absolute/path/to/review
bash "$review_dir/replay-kirigamine-day.sh"
PYTHONPATH="$PWD/lib:$PWD" OPENBLAS_NUM_THREADS=1 nice -n 10 \
  build/reference-python/bin/python "$review_dir/24h/make-review.py" \
  --output build/shots/2375/kirigamine-snow/day-review
```

[Station record (March table)](https://nature2.jp/marsh/weather/2025.pdf) · [Nearby 1 March photograph](https://yamatabi-kabatan.jp/2025/03/06/kirigamine/)

## Opened comparison

- From 09:00 to 13:00 local, snow intensifies and the distant tree belt mostly disappears. The belt becomes distinct again as snow weakens after 14:00. The lake-edge and mesh seams remain visible.
- The 11:00 image is brighter in both renderers. The archived direct-beam transmission briefly reaches 5.34%, compared with 0.0073% at 10:00 and 0.0324% at 12:00. The sharp brightness change needs a finer time comparison and an observed exposure reference.
- At 05:00 the median displayed sky luma is 11.86 in GLSL and 21.58 in EEVEE. At 06:00 it reaches 108.95 and 150.09. Under the default exposures, the upper-region median reaches zero in both renderers from 00:00 to 04:00 and 20:00 to 23:00. In the first five hours GLSL RGB is entirely zero and EEVEE has no channel above code value 1.
- The weather record and the two-day-earlier photo anchor the winter case. A matched photographic time series and a calibrated night exposure remain open.

[00:00–05:00](kirigamine-00-05-jst.jpg) · [06:00–11:00](kirigamine-06-11-jst.jpg) · [12:00–17:00](kirigamine-12-17-jst.jpg) · [18:00–23:00](kirigamine-18-23-jst.jpg) · [Measurements](kirigamine-24h.csv)
