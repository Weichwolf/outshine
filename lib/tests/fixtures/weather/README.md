# Weather and lighting corpus

The pilot has two development sites per inhabited continent. Each site links
to an existing camera and its geometry pins. Its weather case pins the recipe,
UTC scenario time, dated photo and SHA-256, and an ERA5 hourly receipt retrieved
through Open-Meteo. Photograph time and scenario time are separate fields. The
receipt records the resolved grid point and the provider's sample elevation.
That elevation belongs to the weather sample. Scene geometry and camera
altitude come from the inherited DEM and support solver.

Where available, the photo clock uses embedded UTC or the recorded time zone.
Cases with inferred or unresolved clocks record the basis and evidence limits.
The Vienna and Cajas cases retain their established scenario clock and pose.
The other cases match the photo clock where the evidence supports it. The
coarse weather receipt provides regional context. Cloud contact and local
visibility are checked against the photographed scene. The overcast cases
with a surface sample use its temperature, dew point and elevation.

Run the existing comparison driver from the repository root with the reference
library installed. This example reuses the retained Cajas atlas and gives both
renderers the same sky archive.

```sh
site=ec-cajas-laguna-toreadora
shots=build/shots/2373
atlas=(--vegetation-atlas build/vegetation-atlas/toreadora)
nice -n 10 python -m lib.tests.render_places --weather-site "$site" "${atlas[@]}" \
  --backend glsl --export-sky --output "$shots/sky"
for backend in glsl blender; do
  nice -n 10 python -m lib.tests.render_places --weather-site "$site" "${atlas[@]}" \
    --backend "$backend" --sky-dir "$shots/sky" --output "$shots/$backend"
done
```

Repeat with the other IDs in `pilot.json` and omit the Cajas atlas argument.
Use the geometry source cache honored by each inherited camera. Record image
verdicts, changed evidence and reproducibility gaps in the corpus issue.
[Weather corpus #2373](https://github.com/Weichwolf/outshine/issues/2373)
