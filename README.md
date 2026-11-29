# Outshine weather time series and finite rain veil

These are the full-scene EEVEE and GLSL visual checks on the RTX 3060 for source commit 6fe202cbc. The replay shares the retained geometry, geodetic camera, sky archives and vegetation atlas. Its centre timestamp matches the photograph's EXIF clock interpreted in Ecuador. The camera is the existing comparison view near the source position.

[Dated reference photograph](https://commons.wikimedia.org/wiki/File:El_Cajas_National_Park_Laguna_Toreadora_in_rainy_weather_seen_from_the_viewpoint_1.jpg)

The two centre frames control rain extinction using the same archived clouds and light. The west and south components of the modelled cloud displacement over the half-hour sequence are 234 m and 658 m. They come from the reported 10 m ERA5 wind. The terrain probe report counts distance from the camera to the first rendered surface. The brightness entries are median Rec.709 encoded luma on 13 × 13 windows. Rain transmission refers to the optical depth along the direct camera ray, including the direct view of the lake where applicable.

## Replay

Run from the source repository root with the reference installed. The dated weather receipt and the usual product fixture replay are in the main checkout. The retained vegetation atlas has SHA-256 61c29b4397eba510bf3e23ceb0d1dd2b2f283eb681e97dcdbe033e219ed97f37. Set the equivalent Blender binary and Python path when running on another host.

```sh
review_dir=/absolute/path/to/review
bash "$review_dir/replay-toreadora.sh"
PYTHONPATH="$PWD/lib:$PWD" nice -n 10 python "$review_dir/measure-toreadora.py"
mkdir -p build/weather-receipts/2025
tar -xJf "$review_dir/era5-development-2025.tar.xz" -C build/weather-receipts/2025
PYTHONPATH="$PWD/lib:$PWD" nice -n 10 python -m lib.tests.fixtures.weather.sweep_weather \
  --receipts build/weather-receipts/2025 --workers 3 \
  --output build/weather-receipts/annual-weather.json
```

The annual report includes the modelled cloud and rain checks and the receipt SHA-256, query and grid position for each completed anchor. The archive contains ERA5 weather data served by Open-Meteo. The original source queries and provider metadata are retained per file.
[Copernicus ERA5](https://doi.org/10.24381/cds.adbb2d47) · [Open-Meteo historical weather API](https://open-meteo.com/en/docs/historical-weather-api)
