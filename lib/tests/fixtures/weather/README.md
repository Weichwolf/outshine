# Weather and lighting corpus

The pilot has two development sites per inhabited continent. Each site links
to an existing camera and its geometry pins. Its weather case pins the recipe,
UTC scenario time, dated photo and SHA-256, and an ERA5 hourly receipt retrieved
through Open-Meteo. Photograph time and scenario time are separate fields. The
receipt records the resolved grid point and the provider's sample elevation.
That elevation belongs to the weather sample. The reviewed camera altitude in
`camera_altitude_m` comes from the inherited DEM and support solver.

Where available, the photo clock uses embedded UTC or the recorded time zone.
Cases with inferred or unresolved clocks record the basis and evidence limits.
The Vienna and Cajas cases retain their established scenario clock and pose.
The other cases match the photo clock where the evidence supports it. The
coarse weather receipt provides regional context. Cloud contact and local
visibility are checked against the photographed scene. The overcast cases
with a surface sample use its temperature, dew point and elevation.

The Python reference bundles the NASA POWER 2001–2020 monthly normals for
persistent habitat. These normals are independent of the hourly ERA5
replays. To rebuild them, install `numcodecs` in the build environment and
run from the repository root with the reference library installed.

```sh
nice -n 10 python -m lib.tests.fixtures.weather.build_climate_normals \
  --output build/weather/nasa-power-merra2-2001-2020-v1.npz
```

The importer keeps the original MERRA-2 grid and approximates reference
evapotranspiration from monthly temperatures. The sibling JSON records the
archive attribution, input chunk hashes and packed-grid SHA-256. Credit
NASA POWER under the [bucket's CC BY 4.0 licence](https://nasa-power.s3.us-west-2.amazonaws.com/LICENSE.txt).

The bundled MERRA-2 surface reference uses `PHIS` from the constant model
parameters. Install the reference library with the raster dependencies to
rebuild this grid.

```sh
nice -n 10 python -m lib.tests.fixtures.weather.build_climate_normals \
  --surface-height --output build/weather/merra2-surface-height-v1.npz
```

The importer verifies the NASA source digest and grid registration and
converts geopotential to metres. Compare the output with the packed-grid
SHA-256 in its sibling JSON. [MERRA-2 constant model parameters](https://doi.org/10.5067/ME5QX6Q5IGGU)

Run the existing comparison driver from the repository root with the reference
library installed. This example reuses the retained Cajas atlas and gives both
renderers the same sky archive.

```sh
site=ec-cajas-laguna-toreadora
shots=build/shots/2373
atlas_dir=build/vegetation-atlas/toreadora
nice -n 10 python -m lib.tests.fixtures.vegetation.build_atlas \
  --site "$site" --fetch --output "$atlas_dir" \
  --check-pins lib/tests/fixtures/weather/atlas-toreadora-pins.json
atlas=(--vegetation-atlas "$atlas_dir")
nice -n 10 python -m lib.tests.render_places --weather-site "$site" "${atlas[@]}" \
  --backend glsl --export-sky --output "$shots/sky"
for backend in glsl blender; do
  nice -n 10 python -m lib.tests.render_places --weather-site "$site" "${atlas[@]}" \
    --backend "$backend" --sky-dir "$shots/sky" --output "$shots/$backend"
done
```

Repeat with the other IDs in `pilot.json`. For the cases with an `atlas` entry,
substitute its output directory and source pin file, and compare the resulting
`atlas.json` digest. Use an empty `atlas` array for the remaining sites. The
geometry cache comes from the inherited view. Record image verdicts, changed
evidence and reproducibility gaps in the corpus issue.

## Time series replay

The pinned Cajas receipt spans 20–22 August 2023 and includes the photograph's
local capture time, 16:58:44 in Ecuador. The provider records surface values
and cloud fractions on its regional ERA5 grid. The fixture adapter converts
wind bearings to east and north components before interpolation. It places
each preceding-hour rain amount at the middle of that hour and interpolates
the resulting rates. Temperature and dew point differences up to 0.2 °C
are resolved at saturation when the rounded dew point is higher.

The renderer integrates the interpolated 10 m wind as a common advection
proxy. The reported low, mid and high fractions drive distinct cloud bands.
Total cover caps each fraction and contributes any unresolved absolute cover
to the low band. The low base uses the estimated lifting condensation level
capped at 2.2 km above the station. The middle and high bases are placed 3
and 6 km above the station with 1.2 and 0.7 km thickness. These heights and
the optical densities are model estimates. Cloud bands share the same
positions across sky radiance, direct transmission and terrain shadows.
The sky lighting attenuates direct light between bands and approximates
downward diffuse transmission with a reduced optical depth.
Above each band its shadow contribution clears. Within each band the
projected optical depth scales with the remaining fraction of its height.

Timed sky archives from recipe 3 require re-export with recipe 4. The new
spatial solar map stores one transmission channel per height band. The
prescribed single-layer cloud recipes retain their existing archive format.

The liquid rain rate sets
optical depth below the cloud base through a Marshall–Palmer drop distribution
and geometric-optics extinction. A smooth vertical profile distributes the
rain around the station elevation. Both renderers apply it to the visible
surface and to the reflected terrain beyond the water. Local extinction is
modeled from the regional receipt.
[Open-Meteo historical data](https://open-meteo.com/en/docs/historical-weather-api)

```sh
shots=build/shots/2375/timed-toreadora
weather=(--weather-site ec-cajas-laguna-toreadora
  --weather-receipt lib/tests/fixtures/weather/toreadora-2023-08-21-era5.json
  --weather-time 2023-08-21T21:58:44Z
  --vegetation-atlas build/vegetation-atlas/toreadora)
nice -n 10 python -m lib.tests.render_places "${weather[@]}" --export-sky --output "$shots/sky"
cp "$shots/sky/Toreadora-Stand-20230821T215844Z-sky.npz" \
  "$shots/sky/Toreadora-Stand-20230821T215844Z-dry-sky.npz"
for backend in glsl blender; do
  nice -n 10 python -m lib.tests.render_places "${weather[@]}" \
    --backend "$backend" --sky-dir "$shots/sky" --output "$shots/$backend"
  nice -n 10 python -m lib.tests.render_places "${weather[@]}" --dry-control \
    --backend "$backend" --sky-dir "$shots/sky" --output "$shots/$backend"
done
```

For the annual numerical check, store one UTC ERA5 receipt per development
anchor under `build/weather-receipts/2025` using the site ID as the file stem.
Include the original query in `source` and the provider's unit, grid and
hourly metadata. The report carries hashes, missing IDs and per-site checks.

```sh
nice -n 10 python -m lib.tests.fixtures.weather.sweep_weather \
  --receipts build/weather-receipts/2025 --workers 3 \
  --output build/weather-receipts/annual-weather.json
```

## Falling and deposited snow

`kirigamine-2025-03-snow.json` includes a March 2025 ERA5 window and
independent daily depth measurements from the Yashimagahara station.
This series interpolates those depths between the station's 09:00 JST
readings. Falling snow still follows the ERA5 accumulation intervals,
using the same midpoint convention as rainfall. At the 3 March station
reading the records show snowfall and 31 cm of settled snow.
[Yashimagahara station readings](https://nature2.jp/marsh/weather/2025.pdf) ·
[Nearby 1 March photograph](https://yamatabi-kabatan.jp/2025/03/06/kirigamine/)

The snow and rain rates contribute to the same finite visibility layer.
The snow estimate uses one representative ice aggregate for extinction.
The shared near-camera mesh falls under gravity and moves with integrated
wind. Terrain shading uses the supplied depth and surface slope. Short
grass and meadow plants show only the height above that depth. The replay
keeps the terrain geometry and uses the measured snow depth for surface
appearance. Local drifting and particle size distributions are inferred.
[Snow visibility measurements](https://doi.org/10.1175/JTECH-D-20-0088.1)

For a same-light comparison use `--dry-control` at
`2025-03-03T02:30:00Z`. This sets the two airborne precipitation rates to
zero and retains the snow on the ground. The paired frames share the sky
archive. Use `2025-03-01T04:25:00Z` with the same receipt for the sunny
photographic comparison from the existing bog camera.

## Valley fog and clearing

`innsbruck-2026-01-31-fog.json` reuses the Innsbruck development anchor.
The LOWI station reported 4 km prevailing visibility and mist at 07:50 UTC,
and at least 10 km visibility at 11:20 UTC. Both times have archived images
from the same camera above the river. The fixture estimates extra extinction
with the WMO 5% optical range and uses the reported broken or overcast ceiling
as a proxy for fog depth. It records the station and camera separately. The
render camera is raised 12 m to clear the modelled roof. Its orientation and
field of view come from a skyline fit to the clearer image.

The `series` object can be passed to `WeatherSeries`. For the same-time control,
set the fog extinction to zero while sharing the original sky archive. Compare
the dated clearing separately with its own weather and lighting. The visibility
is measured at the airport, about 3 km west of the camera. Local patchiness and
the fog-top height remain inferred.
[Webcam metadata](https://www.foto-webcam.eu/webcam/innsbruck-uni-west/infos/) ·
[WMO meteorological optical range](https://space.oscar.wmo.int/variables/view/meteorological_optical_range_mor_surface)

## Measured coastal aerosols

`cape-point-2017-09-06-haze.json` pairs a Dias Beach panorama with the Cape
Point sun photometer at 230 m. The recorded camera clock is interpreted as
14:30:51 SAST, inside the EBAS sampling interval of 12:30–13:29 UTC. The
500.9 nm and 863.0 nm observations give an optical depth of 0.14388 at
550 nm under an Ångström power law. ERA5 supplies the remaining weather.
The fixture uses the measured column over the camera sector and retains the
estimated camera orientation and observed local clock basis. The aerosol
scale height is the reference atmosphere's assumption. The scenario seed
keeps the Sun unobscured and the hemispheric cover close to ERA5.

Replay the aerosol control with zero optical depth and identical camera,
wind, cloud and precipitation inputs. Export a sky archive per variant so
both renderers use the same radiance for each optical column.
[Dated panorama](https://commons.wikimedia.org/wiki/File:Cape_of_Good_Hope_panorama_(46478992695).jpg) ·
[GAW-WDCA measurements via EBAS](https://doi.org/10.48597/FTWY-TXFC)

## Development anchors

`development.json` adds 228 geodetic anchors to the twelve replayable pilot
sites. The inventory has 40 development sites per inhabited continent.
It reuses vegetation development locations, infrastructure development survey
windows and the two auroral cameras. A survey window counts once. The NOAA
Integrated Surface Database station metadata fills geographic and weather gaps
such as polar day and night, Patagonia, equatorial islands and dry inland
basins. The station ID follows `ncei-<USAF><WBAN>`. Its listed elevation belongs
to the instrument site. The stratum describes the evidence sought. The two
auroral cases have separate review records. The new anchors still need full
weather qualification.

Use `load_anchors("development")` and `load_anchors("holdout")` from
`lib.tests.fixtures.weather.catalog` for the geodetic inventory.
`load_sites()` is the catalogue of replayable weather cases. A case records its
camera and elevation datum, geometry pins, scenario seed, UTC weather and
photographic provenance.
[NOAA Integrated Surface Database](https://www.ncei.noaa.gov/products/land-based-station/integrated-surface-database)

## Holdout sites

`holdouts.json` reserves ten sites per inhabited continent. Each group shares
six anchors from `../vegetation/holdouts.json` and three survey windows from
`../infrastructure/survey.csv`. Look up shared anchors by site ID or survey
area, respectively. Each survey window counts once regardless of case or
camera count. The tenth site on each continent links directly to its coordinate
source and a potential evidence provider.

The reservation pins WGS84 anchors and the weather or lighting checks sought
at each site. It excludes these sites and their observations from recipe tuning.
Qualification adds the camera and its elevation datum, pinned source assets,
UTC weather and image evidence, and applicability of the checks. If a holdout
informs tuning, preserve its result and record the replacement in the corpus
issue.

Use the completed non-leap year 2025 for the hourly numeric sweep. Dated image
comparisons retain their own capture years.

`holdout-evidence-leads.json` pins the 2025 ERA5 receipt hashes and dated image
leads beside the 60 reserved anchors. Wikimedia Commons GeoSearch supplied
original file URLs, provider SHA-1 digests and the available capture and camera
metadata. A camera time without an explicit UTC or EXIF GPS value keeps its
original clock. Commons file geotags can describe the photographed subject.
Use the recorded position basis and offset from the anchor when choosing a
camera. The twelve sites with regional leads still need their camera location
and fit to the reserved anchor established.

The opened Commons originals and three observatory frames carry SHA-256 pins.
The local copies are under `build/weather-receipts/holdout-evidence/photos`.
Mt John's live URL rotates and the retained file identifies the dated frame.
Poker Flat and Tromsø have an on-frame UTC time. Their all-sky projection and
camera geometry still require calibration.

Porto's night image has a GPS time, camera coordinates and true heading.
`holdout-porto-2016-12-18-era5.json` brackets the capture across UTC midnight.
The photo still needs a matched camera pitch, calibrated field of view and
pinned geometry. Prepare evidence and camera metadata before the freeze and
reserve the resulting render comparisons for acceptance.

[Weather corpus #2373](https://github.com/Weichwolf/outshine/issues/2373)

## Longyear polar day and night

`longyear-2025-solstices.json` pins 24 hourly panoramas from the same fixed
camera on 21 June and 21 December 2025. This camera is about 4 km from the
Longyear development station. The 24-hour clock is local and every frame
records its UTC timestamp. The inferred pinhole pose faces the fjord from
59 m elevation, using the provider's coordinates and a fit to the daytime
panorama's mountain silhouette. The panorama stores ISO 400 and omits the
shutter time. The winter replay uses a fixed +13 EV for inspection.

Separate ERA5 receipts bracket each date and supply anonymous weather for the
same camera. The airport METAR samples provide independent regional weather
checks. ERA5 snowfall enters the view while deposited snow lacks a camera-local
depth measurement. The camera manifest records the regional ERA5-Land estimate
and the observed limits on its applicability.

```sh
nice -n 10 python -m lib.tests.fixtures.weather.replay_hourly \
  lib/tests/fixtures/weather/longyear-2025-solstices.json \
  --linear --output build/shots/1965/longyear-solstices
```

Use `--sequence summer --hour 1` or `--sequence winter --hour 12` for the
initial matched views. Omit the selectors for both 24-hour sequences and both
renderers. Each pair uses the same saved sky archive. Choose a fresh output
directory to compare different rendering revisions. Render the linear arrays
under one display transform for the matched brightness comparison.
[Camera archive](https://weathercam.kystnor.no/lns-spitsbergen)

## Sun and Moon ephemerides

Both renderers mask the visible solar disk at the airless spherical horizon
for the actual observer elevation. They sample the same RGB extinction
profile across its height. The direct solar beam integrates the visible disk
and follows the centroid of the unocculted area while the horizon crosses it.
The lamp and shadow filter retain the physical disk diameter. The cloud
receipt uses the same representative direction for its direct solar probe.
Re-export archived cloudy horizon cases to apply the updated probe.

`celestial-horizons.json` records JPL Horizons values for development observers.
Use target `10` for the Sun and `301` for the Moon. Pass the timestamp as
`TLIST` in UTC and the observer as `SITE_COORD` in longitude, latitude and
elevation in kilometres. The regression compares direction along the sphere
with a 10 arcsecond tolerance, angular diameter with a 0.1 arcsecond tolerance,
and lunar illumination with a 0.01 percentage point tolerance. The directions
are airless. The Python reference uses UTC in place of UT1 and uses zero polar
motion. Export a fresh sky archive when replaying a view calculated with the
older ephemeris. [JPL Horizons API](https://ssd-api.jpl.nasa.gov/doc/horizons.html) ·
[ERFA](https://github.com/liberfa/erfa)

Run the annual celestial sweep from the repository root with the Python
reference installed. It checks the Sun, Moon and seven Hipparcos directions
at all 8,760 hours at each development anchor. It adds the hour before and
after the reference year for continuity. The first and last hourly crossings
of the geometric horizon and the civil, nautical and astronomical twilight
levels are narrowed to intervals of about 56 seconds.

```sh
sweep_dir=build/2374-sweep
mkdir -p "$sweep_dir"
curl -fL https://naif.jpl.nasa.gov/pub/naif/generic_kernels/spk/planets/de440s.bsp \
  -o "$sweep_dir/de440s.bsp"
OPENBLAS_NUM_THREADS=1 nice -n 10 python -m lib.tests.fixtures.weather.sweep_celestial \
  --workers 5 --de440s "$sweep_dir/de440s.bsp" --output "$sweep_dir/development.json"
```

The DE440s option checks roughly monthly airless Sun and Moon positions
through Astropy and jplephem. The reference run used Astropy 7.2.4 and
jplephem 2.24. Both transforms approximate UT1 by UTC. The limits of
2 arcseconds for the Sun and 10 arcseconds for the Moon are smaller than
a pixel in the 720p comparison views.

The sweep uses the pilot and aurora camera heights and NOAA instrument
elevations. `annual-observer-elevations.json` pins Copernicus GLO-90 terrain
heights at the reused vegetation and infrastructure anchors. The API requests
group those anchors by sorted ID in batches of 50. These heights approximate
the observer height for the sweep. The computed horizon follows the local
horizontal plane. A terrain silhouette, weather and exposure are checked
in the corresponding visual cases.
[Copernicus elevation data through Open-Meteo](https://open-meteo.com/en/docs/elevation-api) ·
[JPL DE440 and DE441](https://doi.org/10.3847/1538-3881/abd414)

`lunar-horizons.json` checks topocentric libration, the subsolar point and the
position angle of lunar north. It records the three DE440 orientation angles
at each retarded emission time for offline regression. The real render reads
the SHA-256-pinned JPL binary kernel and applies the fixed mean Earth rotation
defined in `moon_de440_250416.tf`. Its angles are 67.8526, 78.6944 and 0.2785
arcseconds about axes 3, 2 and 1. [JPL NAIF frame definition](https://naif.jpl.nasa.gov/pub/naif/generic_kernels/fk/satellites/moon_de440_250416.tf)

Both renderers project the same scene-linear disk with the NASA Scientific
Visualization Studio's 2025 LROC color map `lroc_color_2k.jpg` and LOLA
elevation map `ldem_4_uint.tif`. Both maps place the equator in the middle,
north on top and zero longitude in the middle with east increasing to the
right. The unsigned elevations give half-metres above a 1,727.4 km radius.
The ray intersects the displaced surface. Terrain normals and self-shadowing
resolve visible relief at the terminator. Cloudy archives retain transmission
toward the Moon's centre. Re-export older cloudy archives to add that field.
[NASA Scientific Visualization Studio CGI Moon Kit](https://svs.gsfc.nasa.gov/4720/)

## Stellar astrometry and visibility

The packaged Hipparcos subset contains 25,713 ICRS entries from the ESA 1997
catalogue (CDS I/239), using the HEASARC export last modified 2022-02-05. It
retains entries with coordinates and Johnson V magnitude at or below 7.5.
Missing proper motion and parallax use zero, and missing B−V uses 0.65.
The source digest is pinned in `build_hipparcos.py`. Rebuild with
`python -m lib.tests.fixtures.weather.build_hipparcos heasarc_hipparcos.tdat.gz lib/outshine/world/data/hipparcos_vmag75_v1.csv.gz`.
The packaged gzip has SHA-256
`8efbf4d9f0b2318ad7b7ae71e5876ebaaaf9617b96ade8db086a3d34e1506aac`.
[ESA catalogue](https://www.cosmos.esa.int/web/hipparcos/catalogues) ·
[NASA HEASARC export](https://heasarc.gsfc.nasa.gov/W3Browse/star-catalog/hipparcos.html)

`hipparcos-altaz.json` compares the airless directions against Astropy AltAz
after propagating the J1991.25 star coordinates to the scenario time. The
0.005° regression tolerance is about 0.05 pixels at a 70° vertical field of
view and 720 pixels at frame centre. Both approaches use zero radial velocity.
The reference renderer uses UTC for UT1 and zero polar motion. [Astropy AltAz](https://docs.astropy.org/en/stable/api/astropy.coordinates.AltAz.html)

The shared star image uses the apparent solar magnitude of −26.74 and the
reference solar irradiance at 1 AU to set the zero-magnitude flux. It
distributes point flux over the subpixel point spread and converts it to
radiance using each pinhole pixel's solid angle. Atmospheric extinction and the
angular cloud transmission archive attenuate each direction. Twilight and
moonlight change the surrounding sky radiance and camera contrast.

The optional V-band sky brightness in magnitudes per square arcsecond raises
the above-horizon radiance to that level where the modeled sky is darker.
The floor is evaluated after airglow. Re-export older cloudy skies to add
angular transmission for stars and airglow.
[NASA solar photometry](https://nssdc.gsfc.nasa.gov/planetary/factsheet/sunfact.html?level=1)

The reference airglow is a thin, azimuthally uniform shell at 87 km. Its
zenith level reproduces the GAMBONS V-band mean for a clear observer at 1 km.
Linear RGB comes from the PALACE test spectrum for a zenith view at 100 sfu,
integrated against the CIE 1931 observer after converting photons to power.
The reference removes its own approximation to the 2,640 m clear-air zenith
attenuation from the tint. The shell contribution is weighted smoothly from
zero at solar elevation −6° to full at −18°. Its slant path and directional
air and cloud extinction affect the visible sky, ambient light and water
reflections. The default strength gives a representative natural background.
Airglow bands, variation with solar activity, cloud scattering into the line
of sight, unresolved Milky Way light and zodiacal light remain open.
[GAMBONS §6 and Table 4](https://doi.org/10.1093/mnras/staa4005) ·
[PALACE spectrum](https://doi.org/10.5281/zenodo.14064022) ·
[CIE 1931 observer](https://cie.co.at/datatable/cie-1931-colour-matching-functions-2-degree-observer)

The [Belfort Orion case](orion-belfort-2013.json) pins the photograph, GPS time,
clear-sky weather evidence and camera fitted to four stars. The source is a
processed mosaic of two stacked fields. The belt stars check the local fit.
The EXIF exposure describes an individual exposure with a nominal EV100 15
daylight reference for the renderer's relative exposure.

## Auroral events

`aurora-events.json` pins northern and southern development observations of
the 10–11 May 2024 Gannon storm. Each camera selects a containing one-hour
OMNI2 record. Its Kp originates at GFZ and its Dst and AE at WDC Kyoto. The
record also pins both photographs and states the camera and clock evidence.
Quiet and daytime controls use other documented OMNI2 hours.
[NASA SPDF OMNI2 format and sources](https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/omni2.text)

The renderer interpolates the first-degree IGRF-14 coefficients from 1900 to
2030. It uses the resulting centred dipole and the projected Sun to calculate
magnetic latitude and local time. The Kp oval follows a simplified local-time
dependence. During severe activity the Yokoyama storm-minimum relationship
constrains the equatorward red emission. AE scales the glow. These indices
define the overall activity, and the reference models individual curtains
procedurally along magnetic field lines.
[IGRF-14 coefficients](https://www.ngdc.noaa.gov/IAGA/vmod/coeffs/igrf14coeffs.txt) ·
[Auroral belt and Dst](https://doi.org/10.1007/s00585-998-0566-z)

The image integrates emission between 85 km and 435 km, with green oxygen
centred at 114 km, red oxygen at 239 km and violet nitrogen bands below the
green and in a weak storm component. Both renderers sample the same volume
projection with the shared atmospheric and angular cloud transmission. An
empirical gain maps the emission to the reference camera exposure. The
geometric comparison uses representative poses, and the photographs have
their own exposure and white balance.
[Braunschweig observation](https://doi.org/10.5194/angeo-44-1201-2026) ·
[Auckland observation](https://commons.wikimedia.org/wiki/File:Aurora_australis_from_Auckland_20240511_205854.jpg)
