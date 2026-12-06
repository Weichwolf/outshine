# Vegetation corpus inputs

`pilot.json` and `development.json` record the development sites, cameras,
photographic references and habitat checks. Use the Python image driver with
`--vegetation-site` to render a site's camera set. A reference photo's
`sha256` identifies the downloaded image at `image_url`. The evidence gaps
record cases where that URL serves a smaller rendition. Its `camera` records
the photographer's pose where available.

Use `lib.tests.compare_colours` for a first comparison of display images.
It applies embedded ICC profiles and assumes sRGB for untagged files.
Whole-frame numbers describe composition and carry no screening flags.
Pair patches of the same cover at the same site with normalized
coordinates. Match season, lighting and exposure. Mark a region as neutral
only where it contains a known neutral surface under comparable light.
The report reads EXIF and Outshine PNG settings.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.compare_colours \
  reference.jpg scene-eevee.png scene-glsl.png \
  --region grass 0.6,0.85,0.9,0.98 0.4,0.9,0.8,0.98 --json build/colour-report.json
```

Initial screening flags median differences of 8 `L*` or 5 `C*` units,
an `a*b*` shift of 5 units, histogram overlap below 0.55 or a clipping
difference of 5 percentage points. Review the light, time, frame and source
processing before adjusting recipes. These thresholds flag differences and
do not determine acceptance.

The wooded-margin fixtures compare the Mulunguzi dam catchment, the
Shixin crags, Hornisgrinde and Mummelsee, Maroon Lake, Piedra del Águila
and the Wilkies lava pools. Use the near and wider stations to compare
tree and shrub contact with rock or water and the continuity of wooded
slopes. The site records identify dated photos, known positions, camera
estimates and the limits of the water evidence.

Replay the shared atlas from the pinned windows. Add `--fetch` to fill a fresh source cache.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site mw-zomba-mulunguzi-wooded-margin --site cn-huangshan-shixin-pine-crags \
  --site de-hornisgrinde-mummelsee-woodland --site us-maroon-lake-aspen-margin \
  --site cl-nahuelbuta-piedra-del-aguila --site nz-taranaki-wilkies-lava-pools \
  --check-pins lib/tests/fixtures/vegetation/atlas-wooded-margins-pins.json \
  --output build/vegetation-atlas/wooded-margins
```

Use the same site IDs with `--vegetation-site` and pass the atlas to
`lib.tests.render_places`.

Hornisgrinde uses aligned 10 m DLR windows for 2022 dominant tree groups and
confirmed monthly canopy loss. The renderer uses supported groups on the
existing woodland anchors. It opens recent loss patches in views dated after
the detection month. The five-year window represents procedural early regrowth.
The source cannot resolve individual survivors, heights or regrowth rates.

The Maroon Lake cases use the native 30 m LANDFIRE Existing Vegetation
Type window for Rocky Mountain aspen woodland and subalpine spruce–fir.
Use the September photographs for autumn crown contrast, stand openings
and the lake edge. The 2023 classes constrain stand composition as a
proxy for the photographed years. Stem positions, local tree heights and
the timing of each aspen cohort remain inferred.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-maroon-lake-aspen-margin --output build/vegetation-atlas/maroon-montane-forest
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site us-maroon-lake-aspen-margin --vegetation-atlas build/vegetation-atlas/maroon-montane-forest \
  --backend glsl
```

The spring and littoral cases cover Zelenci, Ichetucknee, Lake Bunyonyi,
Five Flower Lake, Lake Titicaca and Te Waikoropupū. Compare the photographed
chalk, submerged timber, emergent reeds and wooded banks. The Florida pair
looks at the same fitted water patch from both sides of the surface. The
Te Waikoropupū stations inspect the bed from the visitor side. Use the
fitted surfaces for replay and the source records for the limits on water
level, bed geometry, clarity and plant cover.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site si-zelenci-spring-chalk-margin --site us-ichetucknee-blue-hole-spring-run \
  --site ug-lake-bunyonyi-kagarama-margins --site cn-jiuzhaigou-five-flower-lake \
  --site pe-titicaca-chucuito-totora --site nz-waikoropupu-main-spring-margin \
  --check-pins lib/tests/fixtures/vegetation/atlas-spring-and-littoral-margins-pins.json \
  --output build/vegetation-atlas/spring-and-littoral-margins
```

The volcanic margins cover Fogo, Arimura on Sakurajima, Capelinhos on Faial,
the Bonito Flow at Sunset Crater, Rangitoto and the Limpiopungo plain at
Cotopaxi. Use the overview for the extent of bare substrate and the
downward view for exposed blocks, loose deposits and vegetation pockets.
The photographs constrain shape and cover. Bearings and lens fields are
estimated. The older Arimura geotag locates the comparison with the 2021
outlook photo. The Fogo survey locates the young deposit, and the local
photograph looks across the earlier caldera surface towards the flows.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site cv-fogo-cha-lava-margin --site jp-sakurajima-arimura-lava-margin \
  --site pt-faial-capelinhos-ash-coast --site us-sunset-crater-bonito-flow \
  --site nz-rangitoto-open-lava-woodland --site ec-cotopaxi-limpiopungo-plain \
  --check-pins lib/tests/fixtures/vegetation/atlas-volcanic-margins-pins.json \
  --output build/vegetation-atlas/volcanic-margins
```

The woodland and open-ground margins pair six landscapes with a closer
substrate or plant-contact view. Cederberg provides a sparse sandstone
control. Hehuanshan, Gavarnie and Mount Fremont bracket exposed ridges and
wooded slopes. Dove Lake and Laguna Capri add glacial shorelines and
lower woodland. The Hehuanshan cliff capture has its own station and
heading. The remaining closer views reuse the primary station with a
downward pitch. See the individual evidence gaps for camera framing,
historical snow and the unobserved lake beds.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site za-cederberg-maltese-cross --site tw-hehuanshan-north-peak \
  --site fr-gavarnie-cirque-woodland --site us-rainier-fremont-treeline \
  --site au-cradle-mountain-dove-lake --site ar-fitz-roy-laguna-capri \
  --check-pins lib/tests/fixtures/vegetation/atlas-woodland-edges-pins.json \
  --output build/vegetation-atlas/woodland-edges
```

The river-valley cases cover the Soča, Exit Glacier, Augrabies, Tràng An,
Rio Preto and Brachina Gorge. Use the two stations or framings to check
the relation between the channel, rock and plant cover. The dated photos
include both dry and wetted reaches. Keep the dry wash and the glacier
foreland distinct from the banks of perennial water.

The Tràng An boat camera uses a bounded water footprint from the
12 February 2024 Sentinel-2 scene and the mapped channel axes. Its
capture pins the source windows and records the extraction. The nadir
view uses a crop of the same true-colour scene registered to the solved
ground. It checks the footprint and canopy context at 10 m. The
photographed stage, shaded side channels and bed remain unresolved.

Brachina's dry creek view uses the dated ground photo and a registered
Sentinel-2 window from the same morning. The capture applies that bounded
observation to the mapped intermittent channel. Its banks, track and
remaining wet segments use the shared terrain and fitted water plan.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site si-soca-velika-korita --site us-kenai-exit-glacier-foreland \
  --site za-augrabies-orange-gorge --site vn-trang-an-karst-waterway \
  --site br-chapada-veadeiros-rio-preto --site au-flinders-brachina-gorge \
  --check-pins lib/tests/fixtures/vegetation/atlas-river-valleys-pins.json \
  --output build/vegetation-atlas/river-valleys
```

The dryland substrate cases cover Keetmanshoop, Hunder, Ille-sur-Têt,
Schulman Grove, Nambung and Purmamarca. Compare the photographed
plant spacing, exposed sediment, boulder contacts and erosion forms.
Hunder has separate cameras and dates for the dune margin and the
ephemeral pool. The sources support the setting and visible cover.
They leave individual plant locations, subgrid pillars and pool stage
unresolved.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site na-keetmanshoop-quiver-grove --site in-hunder-nubra-dune-margin \
  --site fr-ille-sur-tet-orgues --site us-schulman-grove-bristlecones \
  --site au-nambung-pinnacle-desert --site ar-purmamarca-colorados-margin \
  --check-pins lib/tests/fixtures/vegetation/atlas-dryland-substrates-pins.json \
  --output build/vegetation-atlas/dryland-substrates
```

The marsh-margin fixtures compare the Chobe floodplain, Kushiro low moor,
Noordwaard freshwater tidal floodplain, Huntley Meadows hemi-marsh,
Pantanos de Villa and Ōruapaeroa / Travis Wetland. Use the dated frames
to compare open water, standing and growing emergent plants, woody cover
and the verge of walkable access. High water and inundated paths in the
photographs are visual evidence. The replay resolves water and support
from the fitted scene.
The oblique Chobe flight photograph uses an estimated three-dimensional
camera and is linked by view ID. Registered nadir imagery uses the
`aerial_references` schema for measurements in ground coordinates.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site bw-chobe-kasane-floodplain --site jp-kushiro-kottaro-hosooka-marsh \
  --site nl-biesbosch-noordwaard-tidal-marsh --site us-huntley-meadows-hemi-marsh \
  --site pe-lima-pantanos-villa-genesis --site nz-christchurch-travis-wetland \
  --check-pins lib/tests/fixtures/vegetation/atlas-marsh-margins-pins.json \
  --output build/vegetation-atlas/marsh-margins
```

Essaouira, Sagano, Whitley Wood, Cades Cove, Gloucester and Vila Velha
compare open agroforestry, managed bamboo, mature oak wood pasture, a
managed meadow edge, tall karri forest and mixed Araucaria woodland.
Use the dated photographs to check crown shape, spacing, visible ground
and corridor width. Camera gaps identify inferred headings and the
Gloucester and Vila Velha limits on registration to individual trees.

The Essaouira capture pins a native window of the WRI and Meta canopy height
dataset under CC BY 4.0, derived from Vantor imagery dated 2019-08-04
throughout the window. Compare inferred argan with the aggregate crown sizes,
spacing and open areas in the survey. Use the elevated oblique camera to
compare crown-group distribution and open fields.
The field photo shows the grove in 2015.
[Corridor footage](https://www.youtube.com/watch?v=xfTP0l4715M) shows the
asphalt edge and mineral shoulder along the N8. The synthetic roadside
camera checks the fitted contacts. Shoulder width and local wear are inferred.
The authored walk follows fitted soil outside the RN8. Replay its adjacent
stations to check the shoulder and generated crowns while the camera moves.
Compare low herb and grass patches with the exposed soil in the field photo.
The near geometry and distant reflectance share the same procedural patches.
[Dataset](https://registry.opendata.aws/dataforgood-fb-forestsv2/) ·
[Acquisition metadata](https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/global/dinov3_global_chm_v2_ml3/metadata/0331300103.geojson) ·
[Capture and window](development/essaouira-argan.json)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ma-essaouira-argan-agroforestry --site jp-kyoto-sagano-bamboo-path \
  --site gb-new-forest-whitley-oak-wood --site us-smokies-cades-cove-meadow-edge \
  --site au-pemberton-gloucester-karri-forest --site br-vila-velha-araucaria-grassland \
  --check-pins lib/tests/fixtures/vegetation/atlas-woodland-structure-pins.json \
  --output build/vegetation-atlas/woodland-structure
```

Sand Harbor, the upper Rio Sucuri and Yasumiya add a clear freshwater
comparison across North America, South America and Asia. The paired views
look at the same fitted bed from above and below the surface. Use the Tahoe
photos for exposed granite and intervening sand, the Sucuri photographs for
the riparian edge and the transparent channel, and the Yasumiya photograph
for the built shore beneath the forested caldera. The camera-specific water
level and depth remain inferred from the shared fitted scene.
At Sand Harbor, the 2018 TRPA orthophoto locates the granite groups. Their
atlas records share terrain and bed support across the waterline. Block
height, burial and individual underwater positions are inferred.
The `CoveShore`, `CoveAbove` and `CoveBelow` suffixes identify the sandy
cove views. The dissolved TRPA sand class and the photo-interpreted beach
share a substrate recipe. The existing waterline pair faces the boulder
headland and provides a coarse-bottom comparison.
The `Pines` view looks from the headland trail into the open canopy.
The pinned August 2010 lidar height window supports comparison of crown
diameters, heights and gaps. Generate sparse Jeffrey pine with the shared
placement rules and compare its roots against the fitted terrain and
reservations.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-tahoe-sand-harbor --site br-bonito-rio-sucuri --site jp-towada-yasumiya-littoral \
  --check-pins lib/tests/fixtures/vegetation/atlas-clear-freshwater-pins.json \
  --output build/vegetation-atlas/clear-freshwater
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site us-tahoe-sand-harbor --vegetation-site br-bonito-rio-sucuri \
  --vegetation-site jp-towada-yasumiya-littoral \
  --vegetation-atlas build/vegetation-atlas/clear-freshwater --paired --engine eevee
```

Lekhubu (Kubu Island) and eastern Hortobágy compare exposed salt-pan ground
with a grazed alkali steppe. Use Lekhubu's close photo for leaf-off baobab
form and granite contact and the telephoto view for the wooded island
silhouette across the pan. The photos record different dates and the close
camera is inferred. The crown view turns from that same station to frame
the surveyed tree. The atlas takes one stem per distinguishable location
from the June 2011 girth survey. The salt-crust view tilts down from the pan
camera to reveal the patterned dry surface. The atlas uses two 2023
Sentinel-2 acquisitions to constrain the persistent salt footprint and
the exposed granite. The oblique granite station shifts the flank camera
to show slab edges and loose fragments against the fitted ground. Use these
two flank cameras to compare cured grasses and low scrub rooted in soil
pockets between slabs, with species mixtures informed by the regional
flora. The pan camera checks the distant cover and exposed salt.
At the flank, compare residual granitic sand and fine gravel in the soil
pockets and where the slabs meet the ground. Use the oblique view for
grain, colour and interruptions in the deposit.
The tread station moves forward from the pan camera.
Use its down-looking view to inspect the estimated October 2009 tyre marks
and the intact crust between them.
In Hortobágy, two dated GPS stations compare low spring cover and a worn
track. Two overlapping 10 m Sentinel-2 windows from the following day check
broad cover and the track through the same fitted ground.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site bw-kubu-island-sua-pan --site hu-hortobagy-eastern-puszta \
  --check-pins lib/tests/fixtures/vegetation/atlas-inland-alkali-pins.json \
  --output build/vegetation-atlas/inland-alkali
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site bw-kubu-island-sua-pan --vegetation-site hu-hortobagy-eastern-puszta \
  --vegetation-atlas build/vegetation-atlas/inland-alkali --paired --engine cycles
```

Magadi, Xiaoyoukeng, Braies, Mammoth, Waimangu and Tebenquiche add
development comparisons for evaporite margins, winter lake ice and active
geothermal ground. Use the dated ground photographs for exposed substrate,
vegetation boundaries and the broad profile of each site. The Tebenquiche
water pair shares a published shallow-bed sampling position. Its fitted
water level and optics remain diagnostic assumptions.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ke-lake-magadi-soda-shore --site tw-yangmingshan-xiaoyoukeng-fumaroles \
  --site it-braies-frozen-forest-shore --site us-yellowstone-mammoth-minerva-terraces \
  --site nz-waimangu-frying-pan-lake --site cl-atacama-laguna-tebenquiche-salt-margin \
  --check-pins lib/tests/fixtures/vegetation/atlas-hydrothermal-and-lake-margins-pins.json \
  --output build/vegetation-atlas/hydrothermal-and-lake-margins
```

Hall Tarns, Kyanjin Ri, Coire an t-Sneachda, Beartooth Pass, Arthur's Pass
and El Ángel cover exposed alpine ground, low cover, tall rosettes, scree
and the limits of snow and ice. Each site has two cameras.
The Langtang stations use the survey coordinates from Table 2 of the
[repeat photography study](https://doi.org/10.1016/j.dib.2026.112703).
The summit view also uses its surveyed altitude.
The El Ángel shoreline camera is an inferred station. Its field photo
does not specify a camera position.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ke-mount-kenya-hall-tarns --site np-langtang-kyanjin-ri-alpine-moraine \
  --site gb-cairngorm-coire-an-t-sneachda --site us-beartooth-pass-alpine-tundra \
  --site nz-arthurs-pass-alpine-contacts --site ec-el-angel-voladero-paramo \
  --check-pins lib/tests/fixtures/vegetation/atlas-alpine-transitions-pins.json \
  --output build/vegetation-atlas/alpine-transitions
```

Konso, Batad, Val d’Orcia, the Palouse, Millaa Millaa and the Uco Valley
cover managed ground from wet terrace beds to dry plough soil, grass
margins and vineyards. Use the dated images for crop cover, field boundaries
and woody edges. At Batad the April walking view and November overhead view
record different crop states. The Millaa Millaa monochrome view constrains
structure and the separate colour view constrains pasture appearance.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site et-konso-dry-stone-field-terraces --site ph-batad-ifugao-rice-terraces \
  --site it-val-d-orcia-san-quirico-cypresses --site us-palouse-steptoe-butte-fields \
  --site au-millaa-millaa-dairy-pastures --site ar-uco-los-pioneros-vineyard \
  --check-pins lib/tests/fixtures/vegetation/atlas-managed-landscapes-pins.json \
  --output build/vegetation-atlas/managed-landscapes
```

The tidal margins cover Oualidia, Notsuke, Mont Saint-Michel, Blackwater,
Farewell Spit and Laguna de Rocha. Use the inlet, grazed marsh and barrier
views to compare exposed sediment, low vegetation and channels. The dated
photographs constrain the visible exposure and cover. The site records
describe tidal stage, bed and camera limits.
The Mont Saint-Michel case includes two nested 10 m Sentinel-2 windows
over the exposed meadow. Use the solved-ground registration to compare
water coverage at both scales. The DYNALIT heights and Saint-Malo stage
proxy use IGN69. A Sentinel-2 green-cover proxy supplies the May sward
fraction on mapped grassland. Use the solved water contact to mask growth.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ma-oualidia-atlantic-tidal-inlet --site jp-notsuke-todowara-tidal-flat \
  --site fr-mont-saint-michel-grazed-salt-meadow --site us-blackwater-brackish-tidal-marsh \
  --site nz-farewell-spit-puponga-tidal-margin --site uy-laguna-de-rocha-sandy-barrier \
  --check-pins lib/tests/fixtures/vegetation/atlas-tidal-margins-pins.json \
  --output build/vegetation-atlas/tidal-margins
```

The rocky river-drop cases cover Murchison Falls, Bản Giốc–Detian,
Rheinfall, Chute Montmorency, Huka Falls and Kaieteur. Compare the
approach, fall and basin across the near and overview photographs.
Check the wet rock and bank vegetation independently of the visible
aeration and spray. The two Kaieteur plots describe woodland on the
plateau. The photo pairs constrain cliff and water shape where stage,
bed geometry and local plant composition are unmeasured.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ug-murchison-falls-nile-gorge --site vn-cn-ban-gioc-detian-quay-son \
  --site ch-rheinfall-limestone-sill --site ca-chute-montmorency-rock-wall \
  --site nz-huka-falls-waikato-chasm --site gy-kaieteur-potaro-escarpment \
  --check-pins lib/tests/fixtures/vegetation/atlas-river-drops-pins.json \
  --output build/vegetation-atlas/river-drops
```

The ground-cover cases complete the 40 development sites on each of the six
continents. Tsitsikamma, Mount Kurama, Huelgoat, Bear Rocks, Melba Gully
and El Tepual cover low growth on timber, built stone, granite, sandstone
and shaded organic ground. Use the dated views to compare moss and fern
cover, clear walking surfaces, boulder gaps and exposed rock. Bear Rocks
supplies an open heath comparison. The Melba Gully walk checks the fitted
trail and its vegetation margin in motion. The 60 independent holdouts
remain reserved for evaluation.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site za-tsitsikamma-ratel-forest --site jp-kurama-dera-forest-steps \
  --site fr-huelgoat-granite-chaos --site us-bear-rocks-dolly-sods-heath \
  --site au-melba-gully-fern-understorey --site cl-chiloe-el-tepual-boardwalk \
  --check-pins lib/tests/fixtures/vegetation/atlas-ground-cover-pins.json \
  --output build/vegetation-atlas/ground-cover
```

Oukaïmeden, Zhangye, Bardenas, Chiricahua, Lindis Pass and Chungará provide
controls for open ground, from snow and winter water to arid strata and
short montane vegetation. Each capture has a landscape camera and a
lower view for surface contacts. Build their shared atlas and pass its
output directory to the render driver with `--vegetation-atlas`.

```sh
PYTHONPATH=lib nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ma-oukaimeden-high-atlas-lake --site cn-zhangye-danxia-colourful-hills \
  --site es-bardenas-castildetierra --site us-chiricahua-massai-point \
  --site nz-lindis-pass-tussock --site cl-chungara-winter-shore \
  --check-pins lib/tests/fixtures/vegetation/atlas-open-cover-world-pins.json \
  --output build/vegetation-atlas/open-cover-world
```

Build Lindis Pass with `--site nz-lindis-pass-tussock` and
`--check-pins lib/tests/fixtures/vegetation/atlas-lindis-pins.json`.
The compiler adds mapped tall tussock cover from LCDB v5 (2012/13).
The source bounds the grassland community. WCVP supplies the South Island
range evidence for narrow-leaved snow tussock. The eye-level cameras show
rooted crowns, distant slopes and the cleared verge.
[LCDB v5 source](https://lris.scinfo.org.nz/layer/104400-lcdb-v50-land-cover-database-version-50-mainland-new-zealand-deprecated/)

The two north-up Lindis aerial views share a centre on the pass. They
cover 128 × 72 m at 0.4 m and 256 × 144 m at 0.8 m from the same LINZ
orthophoto. The wider window uses the 2× overview. Register both views
against the solved slopes to inspect the vegetation patches, exposed
ground and road edge. The February–March 2014 survey interval is known.
The March render time and its illumination are inferred.
The tussock handoff uses distance from the camera to the fitted support,
including elevation differences on the slopes and from above.
[LINZ tile metadata](https://nz-imagery.s3.ap-southeast-2.amazonaws.com/southland/southland-central-otago_2013-2014_0.4m/rgb/2193/CA14_5000_0704.json)

Skilpad, Pulag, Campo Imperatore, Johnston Ridge, Kalbarri and Jurubatiba
sample low cover over exposed ground. Their close and landscape cameras
compare spring annuals, summit grass and dwarf bamboo, grazed limestone
pasture, volcanic succession, coastal heath and sandy restinga. Use the
Campo Imperatore reference for the late spring snow streaks above the
pasture. The lake camera moves off the geotag to the fitted south bank.
The Jurubatiba lagoon view uses a fitted bank as a habitat comparison.
The Pulag walk follows the fitted summit path for 7.2 m with 0.45 m
between camera stations.

Johnston Ridge uses a native 1 m USGS bare-earth window in NAVD88 and
preserves the mapped route support. Register the two 2019 NAIP windows
to the solved ground before comparing vegetation extent and bare deposits.
The two footprints describe the same ridge at different scales. The
orthophoto includes temporary vehicles and the published acquisition date
provides no precise local capture time.
[USGS 3DEP lidar metadata](https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/metadata/WA_FEMAHQ_2018_D18/USGS_WA_FEMAHQ_2018_D18_WP_Report.pdf) ·
[USDA NAIP imagery](https://www.usgs.gov/centers/eros/science/usgs-eros-archive-aerial-photography-national-agriculture-imagery-program-naip)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site za-namaqua-skilpad-blomveld --site ph-pulag-summit-grassland \
  --site it-campo-imperatore-pietranzoni --site us-mount-st-helens-johnston-recovery \
  --site au-kalbarri-island-rock-heath --site br-jurubatiba-restinga-mosaic \
  --check-pins lib/tests/fixtures/vegetation/atlas-low-cover-pins.json \
  --output build/vegetation-atlas/low-cover
```

Jozani, Gaomei, Bastei, Hopewell Rocks, Punakaiki and Puñihuil add
development checks for creek-root contact, shallow estuarine flats,
vegetated sandstone towers, macrotidal exposure, coastal limestone ledges
and maritime scrub. The captures pair a landscape camera with a closer
material or vegetation diagnostic. The Hopewell Cape prediction is pinned
in chart datum. The baseline uses the mapped coast while the local datum
and intertidal bed are being resolved.

Punakaiki pins a 512 × 512 m native BS19 window from the LINZ 1 m DEM.
The natural terrain mesh recovers measured limestone relief between fitted
vertices. A 1 m margin around mapped route footprints and an 8 m terrain
feather protect the fitted grades. The capture uses the mapped ocean
contact and the recorded offset on the footway. The historical tide and
fine limestone bedding remain unresolved.
[LINZ 1 m DEM, CC BY 4.0](https://data.linz.govt.nz/layer/121859-new-zealand-lidar-1m-dem/) ·
[DOC route description](https://www.doc.govt.nz/parks-and-recreation/places-to-go/west-coast/places/paparoa-national-park/things-to-do/tracks/pancake-rocks-and-blowholes-walk/)

The Bastei high-resolution terrain joins GeoSN DGM1 tiles 4345646 and
4345644 on their native 1 m grid. The two compressed windows retain
the decoded float32 samples, source addresses and checksums for replay.
GeoSN gives 9 February 2025 as the currency date for both tiles. Use the
bare-earth relief for the sandstone and the dated view to assess ledge
cover. The masonry deck, small ledges and overhangs need separate evidence.
[GeoSN DGM1, Datenlizenz Deutschland – Namensnennung 2.0](https://www.geodaten.sachsen.de/downloadbereich-digitale-hoehenmodelle-4851.html)

Postberg, the Frenchman River valley, Gjende, Bekol, Parnka Point and El
Cuzco add six development sites. The ground cameras compare spring flower
cover, autumn prairie, sparse late-summer alpine cover, seasonal savanna,
saline lagoon edges and exposed clay-rich gullies. The Frenchman, Besseggen
and El Cuzco paths each have a fitted 7.2 m walk. The Frenchman route uses
the solved sidewalk support for the mapped footway.
The Uitkyk ground camera uses the coordinates of a late-August herbarium
collection. The spring photographs constrain the regional flower display.
[SANBI specimen NBG0277921-0](https://biodiversityadvisor.sanbi.org/search/detail/e64a8492-228a-4f0d-8711-fa4c5b323b2e)

The atlas pins the SANBI 2018 Saldanha Granite and Limestone Strandveld
polygons (FS2 and FS4). The mapped units bound the Elandsvy and rain daisy
habitat. WCVP supplies native-range evidence, with a Cape crosswalk for
unassigned botanical cells in the mapped Fynbos ecoregion. Keep flowering
patches on solved open soil and preserve the clear width of used routes.
[SANBI vegetation map](https://metadata.sanbi.org/srv/api/records/c6aa4ee1-8f13-49d1-980d-2b74cad4b77b)

The El Cuzco `clay_badlands` window intersects the pinned OSM bare-rock
footprint. The window selects the red-clay sector described in the regional
survey. Runoff follows the coarse elevation field and supplies inferred
local incision. The fitted trail, foundations and wet contacts retain
their solved elevations. For a colour-matched shape control, set
`natural_terrain_relief` to false in the copied capture configuration.
[CAM geomorphology survey](https://www.cam.gov.co/media/filer_public/e4/1d/e41d5fd0-fb8b-4218-adbc-bf04bcc738f2/pma_drmi_la_tatacoa_final_31ene2025.pdf#page=34)

The Gjende and Parnka Point water pairs each share a horizontal position
and aim at one modeled bed patch. The diagnostic targets lie about 7.0 m
and 0.81 m below the fitted surfaces respectively. The Norwegian Water
Resources and Energy Directorate reports a nominal Gjende level of 984 m.
The Coorong monitoring describes shallow-water habitat for *Ruppia tuberosa*.
The historical water levels, local bed surveys and optical measurements for
the paired cameras remain unresolved.
[Gjende watershed](https://www.nve.no/vann-og-vassdrag/vassdragsforvaltning/verneplan-for-vassdrag/innlandet/002-8-sjoa/) ·
[Coorong *Ruppia* monitoring](https://data.environment.sa.gov.au/Content/Publications/CLLMM_220_ECD%20for%20Ruppia%20Tuberosa_2015.pdf#page=2)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site za-postberg-plankiesbaai-spring --site ca-grasslands-frenchman-butte \
  --site no-gjende-gjendesheim-shallows --site id-baluran-bekol-savanna \
  --site au-coorong-parnka-point --site co-tatacoa-el-cuzco \
  --check-pins lib/tests/fixtures/vegetation/atlas-open-landscapes-pins.json \
  --output build/vegetation-atlas/open-landscapes
```

Aokigahara, Bako, the Transpantaneira and Pedra Furada add humid lava
woodland, an intertidal mangrove edge, a seasonally flooded plain and dry
Caatinga on sandstone. The Aokigahara, Bako and Pedra Furada walks use
fitted footways. The Transpantaneira uses a fixed station on the fitted
unpaved road and a separate ground view at the photo geotag. For Bako and
the Transpantaneira, the photos constrain visible water and cover along
the margin. Historical water levels, optics and beds remain unresolved.
The Pedra Furada geotag camera faces the geological survey point for the
arch. A second view approaches the sandstone relief from a mapped track
near the survey point.

The Aokigahara atlas also consumes the GSJ Fuji geologic map, vector V03.
The build clips and rasterizes the `Sd-Aog` basalt flow to the selected atlas
windows. Set `--fetch` on the first build to cache the pinned archive.
The flow constrains the extent of inferred surface relief. The dated photos
guide the exposed rims and fissures. Exact cavity positions and depths are
unresolved. [Source and morphology](../../../../doc/references/terrain/2004-takahashi-aokigahara-lava.md)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site jp-aokigahara-fugaku-lava-forest --site my-bako-telok-assam-mangroves \
  --site br-pocone-transpantaneira-floodplain --site br-serra-da-capivara-pedra-furada \
  --check-pins lib/tests/fixtures/vegetation/atlas-forest-wetland-pins.json \
  --output build/vegetation-atlas/forest-wetland-replay
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site jp-aokigahara-fugaku-lava-forest --vegetation-site my-bako-telok-assam-mangroves \
  --vegetation-site br-pocone-transpantaneira-floodplain --vegetation-site br-serra-da-capivara-pedra-furada \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/forest-wetland-replay \
  --paired --blender build/blender-5.3.1/blender \
  --output build/vegetation-review/2226-forest-wetland
```

Giant’s Causeway, Te Kaihinaki and Gross Spitzkoppe compare exposed
columnar basalt, detached carbonate concretions and granite boulder aprons.
Use the photographed close rock form, the landscape context and the fitted
walk for each site. The geology sources constrain formation and scale.
Use the photos for the visible distribution of bare ground, crevice growth
and shrubs. The records describe where the camera has moved from the
geotag onto solved support. At Te Kaihinaki the 2021 Otago LiDAR pins a
1 m window for both land and the surveyed intertidal bed. The two water
cameras use a fixed 0 m NZVD2016 diagnostic level and aim at the same bed.
Beyond the surveyed intertidal apron, the nearest observed depth tapers into
the fitted ocean fallback over 32 m. The extension carries no habitat evidence.
Historical tides and deeper bathymetry are open. The ground and nadir
views use a traced 2021 Waitaki swash edge with an approximate −0.45 m
NZVD2016 level read from the LiDAR surface. The atlas carries boulder
centres from the orthophoto and estimated exposed heights. The close and
nadir cameras check shape and the spacing of individual groups. The atlas
also traces the sand limit at the bluff foot. The wetness mask follows the
fitted coast through the sand and tread, and the intertidal bed uses the
same sand recipe on a bounded strip.
Elevation data are from the LINZ Data Service, licensed by the Otago
Regional Council under CC BY 4.0.
[Otago Coastal Catchments LiDAR](https://data.linz.govt.nz/layer/109627-otago-coastal-catchments-lidar-1m-dem-2021/)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site gb-giants-causeway-grand-causeway --site nz-moeraki-koekohe-boulders \
  --site na-spitzkoppe-granite-footslope \
  --check-pins lib/tests/fixtures/vegetation/atlas-rock-contacts-pins.json \
  --output build/vegetation-atlas/rock-contacts
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site gb-giants-causeway-grand-causeway --vegetation-site nz-moeraki-koekohe-boulders \
  --vegetation-site na-spitzkoppe-granite-footslope \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/rock-contacts \
  --paired --blender build/blender-5.3.1/blender \
  --output build/vegetation-review/2226-rock-contacts
```

Mono Lake pairs the South Tufa landscape with a fitted shore path and a
shallow-bed comparison. Bourke's Luck covers the quartzite potholes and a
short path above the Blyde–Treur confluence. Kawah Ijen shows a sparse
volcanic crater and an acidic lake at dawn. Kanuméra and Kuto compare
carbonate sand, a coastal rock ledge and a clear-water bed. The Kanuméra
2007 survey supplies an independent seagrass benchmark for the scene.
The camera pairs at Mono Lake and Kanuméra share a position and aim at the
same modeled bed across the interface. The fixture records the limits of
the historical water levels, tide and optical evidence.

Squeaky Beach adds a shore view and a camera pair at the same horizontal
position above and below modelled mean sea level. A clipped 2015 DEA
Coastlines trace fits the shared ocean contact. A pinned 10 m window from
the 2016 DEA Intertidal epoch constrains the shallow bed. The renderer
uses fallback water clarity and fills gaps outside the observed bed.
The dated site photograph guides appearance at the wet edge. Its
instantaneous tide and swash depth are unresolved.
The low `SqueakyBeach-Swash` camera inspects the reflective film on the
fitted sand. Its pulse parameters define a procedural test condition.
Geoscience Australia supplies the shoreline and elevation under CC BY 4.0.
[DEA Coastlines](https://knowledge.dea.ga.gov.au/data/product/dea-coastlines/) ·
[DEA Intertidal](https://knowledge.dea.ga.gov.au/data/product/dea-intertidal/)

The Squeaky Beach atlas also consumes the modelled Victorian coastal vegetation
polygons at 1:100,000 across both shores of Leonard Bay. The pinned WFS
response supplies the vector footprints independently of the atlas raster
extent. Its normalized digest excludes the server timestamp. The
`SqueakyBeach-HeadlandOverlook` station takes its position from the 2019
photograph and calibrates the eye height above solved ground to its 125 m
GPS altitude. The heading and pitch are inferred. Compare
vegetation stature and distribution at this station and at beach level.
The site replay prepares or reuses its atlas under
`build/vegetation-atlas/au-wilsons-promontory-squeaky-beach/`. It checks the
pinned source windows for every camera and requires the coastal habitat and
fractional cover layers. Use `--vegetation-atlas` for a deliberate A/B replay.
[Victoria EVC mapping](https://discover.data.vic.gov.au/dataset/native-vegetation-modelled-2005-ecological-vegetation-classes-with-bioregional-conservation-sta)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site us-mono-lake-south-tufa --site za-blyde-bourkes-luck-potholes \
  --site id-kawah-ijen-acid-lake --site nc-isle-pines-kanumera-kuto \
  --check-pins lib/tests/fixtures/vegetation/atlas-mono-blyde-ijen-kuto-pins.json \
  --output build/vegetation-atlas/mono-blyde-ijen-kuto
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site us-mono-lake-south-tufa --vegetation-site za-blyde-bourkes-luck-potholes \
  --vegetation-site id-kawah-ijen-acid-lake --vegetation-site nc-isle-pines-kanumera-kuto \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/mono-blyde-ijen-kuto \
  --paired --blender build/blender-5.3.1/blender \
  --output build/vegetation-review/2226-mono-blyde-ijen-kuto
```

Lake Bohinj and Ria Formosa include paired views above and below the
fitted water surface at one position. Each pair aims at the same inferred
bed. Bohinj has a separate lake and mountain view for the dated
photograph. The 2022 Secchi measurement supplies the lake optics.
Ria Formosa uses a published lagoon attenuation example and exposes
duplicate lake and ocean tags in the vector snapshot. The comparison
currently uses the fitted lake body. Cabo Polonio compares exposed
Atlantic dune sand and sparse cover.
Jalapão compares orange inland dune sand, the valley vegetation and the
sandstone escarpment. The atlas compiles a pinned July 2023 Sentinel-2 L2A
window into two moist-cover classes using vegetation and moisture indices.
At the Córrego da Areia, the mapped channel and fitted water footprint
limit the placement of grass, thickets and Buriti palms. The spectral
classes represent habitat and the individual plants are generated.
`Jalapao-Vereda` and `Jalapao-VeredaEdge` show the valley from the dune
and from nearer the moist belt. `Jalapao-DuneRidge` checks the exposed
sand. The Lakeside and Jalapão trail stations include short walks on
mapped footpaths.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site si-bohinj-ukanc-littoral --site pt-ria-formosa-faro-tidal-flat \
  --site uy-cabo-polonio-mobile-dunes --site br-jalapao-dune-vereda \
  --check-pins lib/tests/fixtures/vegetation/atlas-bohinj-ria-formosa-cabo-polonio-jalapao-pins.json \
  --output build/vegetation-atlas/bohinj-ria-formosa-cabo-polonio-jalapao
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site si-bohinj-ukanc-littoral --vegetation-site pt-ria-formosa-faro-tidal-flat \
  --vegetation-site uy-cabo-polonio-mobile-dunes --vegetation-site br-jalapao-dune-vereda \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/bohinj-ria-formosa-cabo-polonio-jalapao \
  --backend glsl
```

Tijuca pairs the forest geotag with a separate fitted trail. Nong Phak Chi
pairs the tower approach with a meadow-height view towards the pond.
Kalalau pairs a geotagged view over the valley with a walk on the fitted
paved rim path. Its atlas includes the pinned 30 m native wet cliff
class from the Carbon Assessment of Hawaiʻi. It constrains the ʻuluhe and
low ʻŌhiʻa layers and replaces generic tall canopy within mapped shrubland.
Use the dated images for vegetation structure, visible substrate and
the landscape silhouette. The manifest records the limits of camera
registration and underwater evidence. Include `--fetch` on the first
atlas build to acquire the CAH window.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site br-rio-tijuca-forest --site th-khao-yai-nong-phak-chi --site us-kauai-kalalau-rim \
  --check-pins lib/tests/fixtures/vegetation/atlas-tijuca-nong-phak-chi-kalalau-pins.json \
  --output build/vegetation-atlas/tijuca-nong-phak-chi-kalalau
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site br-rio-tijuca-forest --vegetation-site th-khao-yai-nong-phak-chi \
  --vegetation-site us-kauai-kalalau-rim --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/tijuca-nong-phak-chi-kalalau --backend glsl
```

The Mungo site also includes two north-up aerial comparisons over Walls
Road. `aerial_references` pins the NSW orthoimage exports, footprint, camera
plane and nominal 0.5 m source sampling. The NSW date inventory names the
Turlee capture of 30 October 2014. Both views share the same centre and
cover approximately 193 m and 442 m horizontally. Use the optical
comparison for placement, cover and apparent corridor width. Local solar
time is estimated and the RGB reference has no reflectance calibration.
[Aerial comparison protocol](../../../../doc/references/procedural/outshine-generation.md#multiscale-aerial-comparison)

Run the aerial comparison after rendering the site. Repeat `--renders`
to rank variants from the same renderer, camera and light. The default
ranking averages the 32 m chroma score, the spectral score and
`min(sigma_reference, sigma_render) / max(sigma_reference, sigma_render)`
for lightness contrast over both views. Mean lightness and the other
window scores remain separate. The output measures agreement for the registered RGB inputs.
Review actual cover classes and the eye-level view before accepting a
recipe.

The Jozani fixtures pin a western orientation window at the first photo's
reported location and two overlapping eastern windows over a visible creek
fork. `raster_window` and `bounds` denote the native GeoTIFF pixels and
footprint. Where `raster_overview` is present, `size_px` and the SHA-256
refer to the bounded RGB sample at that overview scale.
`open_water_observation` links a georeferenced trace to the near reference
digest. The registered report includes the area covered by fitted water and
the distance to the nearest fitted water. Development captures also pass
the trace to mangrove placement as an open-water reservation. The original
photo positions remain useful as diagnostics with their published EXIF uncertainty.

The Walls Road receipt also declares the corridor bearing and solved
tread width. The script samples the median lightness across 71 parallel
cross-sections. It reports the apparent width at half the peak lightness
above the local background, and fits an initial smoothstep falloff beyond
the tread in metres. Compare a subsequent render against the same
normalized optical profile. The fitted falloff parameter describes
material coverage over the solved ground.

For the off-road comparison, use the interior of the image from
18 to 120 m away from the fitted road axis. Estimate local substrate
lightness with a 6.5 m morphological closing and smooth it over 0.65 m.
Report areas at least 10.5% and 23% darker than that local envelope.
Require connected patches of at least two samples on the common grid.
This optical proxy includes crown, shadow and substrate contrasts.
Use the mapped community and botanical evidence to constrain the plants.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.aerial_metrics \
  --site au-lake-mungo-lunette --renders build/shots/places
```

Jalapão uses two overlapping Sentinel-2 true-colour windows from the
3 July 2023 overpass. The 320 × 180 m and 480 × 270 m footprints have 10 m
native samples. The receipt pins the raster window, EPSG:32723 bounds and
SHA-256 of the interleaved RGB bytes. The comparison projects each ground
sample through the render camera at the solved terrain height and reports
the displacement from the flat-plane assumption. Both renderers use the
same overpass time, atlas and display transform. Canopy height and the
satellite display response limit the use of this reference to broad sand
and vegetation patterns.

Build a current Jalapão atlas for the observed sand and vegetation
polygons. The compiler uses the pinned red and near-infrared reflectance
and clear-land flags from the 3 July 2023 window. It retains the connected
bright, low-NDVI dune and restores low cover where a vegetation signal
overlaps mapped sand. The transition and surface grain remain procedural.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site br-jalapao-dune-vereda --output build/vegetation-atlas/jalapao
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site br-jalapao-dune-vereda \
  --vegetation-atlas build/vegetation-atlas/jalapao \
  --paired --output build/vegetation-review/jalapao-aerial
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.aerial_metrics \
  --site br-jalapao-dune-vereda --vegetation-atlas build/vegetation-atlas/jalapao \
  --renders build/vegetation-review/jalapao-aerial/agx --paired-backend glsl
```

For shared surface layers, choose matched close and oblique views of wet
natural rock, damp masonry or concrete next to a used route, and a dry or
bare control. Record which relief, exposed stone, thin cover and rooted
plants the dated photographs support. Include a short movement or tile-edge
view that crosses a change in support or detail. Pin camera, source and recipe
versions, weather, exposure and seed for matching EEVEE and GLSL views. Check
that a dry/wet scenario pair changes surface response at the same cover
locations. For the built case record the support IDs, contact tolerance and
which path, opening or drainage reservations must stay clear. Record dominant
silhouette or contact defects before assessing fine material and cover.
Reserve independent holdouts for acceptance in [#2225](https://github.com/Weichwolf/outshine/issues/2225).
[Surface and vegetation layers](../../../../doc/references/procedural/outshine-generation.md#surface-and-vegetation-layers)

Capture pin files record unavailable horizon DEM tiles as `null`. The
horizon uses the highest available source at each location and pins any
coarser tiles it needs for gaps. A replay uses the recorded absence and
retained tile bytes.

Lynn Canyon and Shiratani are contrasting humid forest development sites.
The Lynn Canyon panorama supports open needle litter and moss at stem bases.
The Shiratani photographs support moss on cedar roots and granite, with
open water visible between blocks. The test cameras follow mapped trails.
The site records give the offsets from the photo geotags and the limits
of the comparison. Use the dated photographs for cover and relief checks.
The Shiratani atlas uses the pinned 1:200,000 GSJ granite polygons. The
ravine recipe samples bank blocks inside these polygons along mapped open
channels and seats them on solved terrain outside route and water reserves.
The bank view compares form, weathering and plant attachment at a mapped
tributary crossing. The photograph supplies growth form and block-scale
evidence. Individual blocks and the historical wetted width are unresolved.
Use `--fetch` on the first atlas build to cache the geological archive.
[Geological Survey of Japan, AIST, Seamless Digital Geological Map of Japan V2](https://gbank.gsj.jp/seamless/use_en.html)
On the first Lynn Canyon atlas build use `--fetch` to cache the pinned 2021
Statistics Canada cartographic provincial boundary archive. Its British
Columbia polygon fills missing WGSRPD assignments on mapped land.
The retained British Columbia forest inventory polygons supply canopy species
shares and projected stand heights. The shares describe basal area in mature
stands. Both tree geometry and regional crowns use the same woodland anchors
and convert the shares to stem selection weights using recipe diameters.
[BC Vegetation Resources Inventory](https://open.canada.ca/data/en/dataset/2ebb35d8-c82f-4a17-9c96-612ac3532d55)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ca-lynn-canyon-coastal-forest --site jp-yakushima-shiratani-ravine \
  --check-pins lib/tests/fixtures/vegetation/atlas-lynn-shiratani-pins.json \
  --output build/vegetation-atlas/lynn-shiratani
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site ca-lynn-canyon-coastal-forest --vegetation-site jp-yakushima-shiratani-ravine \
  --vegetation-atlas build/vegetation-atlas/lynn-shiratani --vegetation-walks --backend glsl
```

Use `--paired` for a comparison under the common research AgX view. It
retains scene-linear arrays in `linear/`, display PNGs in `agx/` and camera
sky archives in `sky/` when generated. Each camera and walk keyframe sends
the same sky archive to both renderers. The AgX comparison uses Medium High
Contrast and adds the shared +1 EV to the camera compensation. Use the
scene-linear arrays to measure lighting.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site ca-lynn-canyon-coastal-forest --vegetation-walks --paired \
  --vegetation-atlas build/vegetation-atlas/lynn-shiratani --output build/shots/paired-lynn
```

Myllykoski is the boreal conifer development comparison. Both cameras
use fitted dry trail support above the Kitkajoki. The first is aligned
with the trail near the geotagged 2010 photo, and the second looks toward
the bank. The October photo shows thin snow. The geometry comparison uses
July daylight and exposed ground to inspect inferred woodland relief and
the protected contacts.
[Pieni Karhunkierros photograph by Timo Newton-Syms](https://commons.wikimedia.org/wiki/File:Pieni_Karhunkierros.jpg)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site fi-oulanka-myllykoski --check-pins lib/tests/fixtures/vegetation/atlas-myllykoski-pins.json \
  --output build/vegetation-atlas/oulanka-myllykoski
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site fi-oulanka-myllykoski --vegetation-atlas build/vegetation-atlas/oulanka-myllykoski \
  --vegetation-walks --backend glsl
```

Lake Mungo's dated dry captures name the intermittent OpenFreeMap lake
feature in `dry_intermittent_ids`. The local and regional water plans and
the transport grade use the same dry state. Keep the supporting field
evidence in the site record. The lunette uses a pinned float GeoTIFF
export from the NSW 5 m photogrammetric DEM. The `download` flag retains
the native raster samples after checking the export grid and the
sample digest. The same terrain sampler serves both renderers and
the lookout support. Rebuild this atlas to include the retained NSW
vegetation polygons and the native chenopod catalogue. Castlepoint
compares exposed shore and
coastal slope at two dated stations. Its tide and bathymetry are unresolved.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site au-lake-mungo-lunette --site nz-castlepoint-deliverance-cove \
  --check-pins lib/tests/fixtures/vegetation/atlas-mungo-castlepoint-pins.json \
  --output build/vegetation-atlas/mungo-castlepoint
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site au-lake-mungo-lunette --vegetation-site nz-castlepoint-deliverance-cove \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/mungo-castlepoint \
  --backend blender --blender build/blender-5.3.1/blender
```

Platteklip Gorge compares sandstone bedding, low fynbos and the steep
mapped footpath. It includes a seven-metre ascent from the upstream-facing
station. The atlas uses the three pinned SANBI potential habitat units for
Cape Peninsula fynbos and the Council for Geoscience Peninsula Formation
polygon. The captured terrain blends its base DEM with an interpolation of
the city's pinned 5 m elevation contours. Photographs constrain the shape
and size of inferred tread stones. Use the atlas builder's `--fetch` option
if the atlas source downloads are missing. Anse Source d’Argent compares a boulder-backed
beach and a shallow coast. The above- and below-water views share a
horizontal position and the lower camera looks at the inferred bed. A
separate offshore station frames the shore. The photographs provide
daytime appearance evidence at unresolved tides. The pinned 2011 Seychelles
terrain display cache supplies the relative shape of the coastal shelf.
The capture records the inferred height calibration, smoothing and the
short extrapolation where the cache and fitted shoreline disagree.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site za-platteklip-sandstone-fynbos --site sc-la-digue-anse-source-dargent \
  --check-pins lib/tests/fixtures/vegetation/atlas-platteklip-anse-source-pins.json \
  --output build/vegetation-atlas/africa-new-shore-and-gorge
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site za-platteklip-sandstone-fynbos \
  --vegetation-site sc-la-digue-anse-source-dargent --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/africa-new-shore-and-gorge \
  --backend blender --blender build/blender-5.3.1/blender
```

Toreadora's overcast capture uses the 21 August 2023 22:00 UTC ERA5 surface
sample evaluated at 3,940 m. The reference photo's EXIF capture time is
16:58:44, or approximately 22:00 UTC using local Ecuador time. Air temperature
of 4.3 °C and dew point of 4.2 °C give an estimated cloud base of 3,952.5 m
using the lifting condensation level approximation. The 460 m layer depth
comes from the reference overcast recipe. The fixed capture keeps its own
scenario time for the solar position.
[ERA5 query](https://archive-api.open-meteo.com/v1/archive?latitude=-2.78295&longitude=-79.22314&elevation=3940&start_date=2023-08-21&end_date=2023-08-21&models=era5&hourly=temperature_2m,dew_point_2m,cloud_cover,cloud_cover_low,cloud_cover_mid,cloud_cover_high,precipitation)
· [Cloud-base approximation](https://doi.org/10.1175/BAMS-86-2-225)
· [Laguna Toreadora photograph](https://commons.wikimedia.org/wiki/File:El_Cajas_National_Park_Laguna_Toreadora_in_rainy_weather_seen_from_the_viewpoint_1.jpg)

The overcast surface sample also supplies a finite-distance cloud veil. Its
trapezoidal vertical density uses the same estimated cloud base and top as the
sky. Extinction uses the lower density of the overcast recipe, and airlight
uses the mean shared sky radiance sampled near the horizon. EEVEE and GLSL
integrate the layer to each visible surface, including the water-to-terrain
leg of a planar reflection. The recipe approximates the cloud layer as
horizontally uniform at this scale. The source evidence for rain and the
remaining weather comparisons are tracked in [#2375](https://github.com/Weichwolf/outshine/issues/2375).

Sanetti compares open afroalpine moorland and giant rosette habitat near the
GT10 ground-temperature station. The photographs constrain the landscape and
vegetation form at plateau scale. Mullaghmore's dated camera anchors the
limestone pavement and the transition to Lough Gealáin. Yellow Mounds uses
the photographer's bearings and local evening time. An earlier replay
from the same overlook lets the paleosols and prairie cover be evaluated
in daylight. Tasman Lake uses two dated views to compare
glacial moraine, sparse colonisation and lake colour. The historic lake stage,
local bed depth and sediment concentration remain unresolved.
The Tasman outlet diagnostics include a 7.2 m walk on the fitted path and
paired cameras at +0.62 and −0.24 m relative to the fitted lake level.
The Tasman build includes the QMAP 2023 polygons for Holocene glacial
till. They supply the mapped extent for the regional gravel and fitted
dry clasts. Dated photographs constrain their appearance.
The lower camera has a direct sightline to the modeled bed at about 2.09 m
depth. The upper camera's central ray reaches the same target after
refraction at a flat surface.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site et-bale-sanetti-afroalpine-plateau --site ie-burren-mullaghmore-limestone-pavement \
  --site us-badlands-yellow-mounds-paleosols --site nz-aoraki-tasman-lake-terminal-moraine \
  --check-pins lib/tests/fixtures/vegetation/atlas-four-terrain-sites-pins.json \
  --output build/vegetation-atlas/four-terrain-sites
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site et-bale-sanetti-afroalpine-plateau --vegetation-site ie-burren-mullaghmore-limestone-pavement \
  --vegetation-site us-badlands-yellow-mounds-paleosols --vegetation-site nz-aoraki-tasman-lake-terminal-moraine \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/four-terrain-sites \
  --paired --blender build/blender-5.3.1/blender --output build/vegetation-review/2226-four-terrain-sites
```

Vikos, Tottori, Garden of the Gods, Fish River Canyon, Campo de Piedra Pómez
and Te Rerenga Wairua add geotagged landscape photographs and ground detail
views. The Garden of the Gods cameras use separate photographed positions
and align heading and pitch to the surveyed bare-earth skyline. The source
photographs retain the EXIF bearings for comparison. The vertical field
of view uses the 10 mm EXIF focal length and the 15.6 mm sensor height.
A native 512 m square from the 1 m USGS 3DEP bare-earth grid supplies local
heights in NAVD88. The sampler feathers its edge over 44 m and fits the
paths against the shared terrain.
Pin the KAFF temperature and dew point for the dated cloud altitude
estimate. Use the photographed light to select the cloud preset.
Use the left frame of the Vikos stereo image. The camera evidence and
estimated pose parameters are recorded per site. [Camera specifications](https://www.ricoh-imaging.co.jp/english/products/k-3-2/spec/)

The Garden of the Gods atlas includes interpreted red sandstone exposure
from a 2023 NAIP RGB and near-infrared window and the surveyed slope.
The common substrate mixer fades the procedural stone into the fitted
ground at outcrop edges. The observation file records the native image
window and the bounds of the interpretation. [Outcrop data](rock-outcrops.json)

Both Garden of the Gods stations retain the CHMv2 height window and add
first-return heights from the USGS 3DEP El Paso point collection at the
central rock foot. The refinement footprint follows the area corroborated
by NAIP imagery. It fades to the regional grid. The capture pins the
compressed point tiles and decoded ground-aligned grid. Install the
`lidar` extra to regenerate the grid from the point tiles. Exact stems and
species remain inferred. [Capture and source pins](development/garden-gods.json)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site gr-vikos-oxya-gorge --site jp-tottori-dune-scrub \
  --site us-garden-of-the-gods-sandstone --site na-fish-river-hobas-canyon \
  --site ar-campo-piedra-pomez-volcanic-field --site nz-te-rerenga-wairua-coastal-headland \
  --check-pins lib/tests/fixtures/vegetation/atlas-six-development-sites-pins.json \
  --output build/vegetation-atlas/six-development-sites-expanded
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site gr-vikos-oxya-gorge --vegetation-site jp-tottori-dune-scrub \
  --vegetation-site us-garden-of-the-gods-sandstone --vegetation-site na-fish-river-hobas-canyon \
  --vegetation-site ar-campo-piedra-pomez-volcanic-field --vegetation-site nz-te-rerenga-wairua-coastal-headland \
  --vegetation-atlas build/vegetation-atlas/six-development-sites-expanded \
  --paired --blender build/blender-5.3.1/blender --output build/vegetation-review/2226-six-development-sites
```

`holdouts.json` reserves ten independent site anchors per continent.
Most anchors use the property coordinates and labels published by UNESCO
under CC BY-SA 4.0. Each replacement from another authority specifies its
own source. Captured entries provide solved camera poses, pinned source
digests and dated visual evidence. Use the reserved sites for final
evaluation. If a capture informs recipe tuning, retain its verdict under the
replacement anchor's `replays` and qualify a comparable independent capture
on the same continent.
The photo date can be a calendar month or year where the source gives only that
precision.
[UNESCO World Heritage List](https://data.unesco.org/explore/assets/whc001/)
· [Data license](https://creativecommons.org/licenses/by-sa/4.0/)

Build the atlas for this group of 32 terrestrial and shore holdouts
independently of the development atlas. Add `--fetch` when populating the
source cache.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-98 --holdout whc-1193 --holdout whc-151 --holdout whc-937 \
  --holdout whc-985 --holdout whc-447 --holdout whc-966 --holdout whc-1416 \
  --holdout whc-1102 --holdout whc-33 --holdout whc-419 --holdout whc-1094 \
  --holdout whc-1179 --holdout whc-1410 --holdout whc-1317 --holdout whc-274 \
  --holdout whc-8 --holdout whc-1505 --holdout whc-1013 \
  --holdout whc-145 --holdout whc-333 --holdout whc-1722 --holdout whc-1427 \
  --holdout whc-682 --holdout whc-494 \
  --holdout whc-1751 --holdout whc-1591 --holdout whc-186 --holdout whc-368 \
  --holdout whc-486 --holdout whc-551 --holdout whc-854 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-terrestrial-pins.json \
  --output build/vegetation-atlas/holdout-terrestrial
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-98 --vegetation-holdout whc-1193 \
  --vegetation-holdout whc-151 --vegetation-holdout whc-937 \
  --vegetation-holdout whc-985 --vegetation-holdout whc-447 \
  --vegetation-holdout whc-966 --vegetation-holdout whc-1416 \
  --vegetation-holdout whc-1102 --vegetation-holdout whc-33 \
  --vegetation-holdout whc-419 --vegetation-holdout whc-1094 --vegetation-holdout whc-1179 \
  --vegetation-holdout whc-1410 --vegetation-holdout whc-1317 --vegetation-holdout whc-274 \
  --vegetation-holdout whc-8 --vegetation-holdout whc-1505 --vegetation-holdout whc-1013 \
  --vegetation-holdout whc-145 --vegetation-holdout whc-333 \
  --vegetation-holdout whc-1722 --vegetation-holdout whc-1427 \
  --vegetation-holdout whc-682 --vegetation-holdout whc-494 \
  --vegetation-holdout whc-1751 --vegetation-holdout whc-1591 \
  --vegetation-holdout whc-186 --vegetation-holdout whc-368 \
  --vegetation-holdout whc-486 --vegetation-holdout whc-551 --vegetation-holdout whc-854 \
  --vegetation-atlas build/vegetation-atlas/holdout-terrestrial --backend glsl
```

Use `--backend blender --engine eevee` for the matching Blender references.
Add `--vegetation-walks` to render keyframes at the midpoint and end of each
available pinned walk. The driver also renders the start of authored walks
and mapped walks whose start differs from the origin camera. The route
follows the solved support mesh and the keyframes
reuse the same scene coordinates, inputs and camera orientation.
Walk frames also keep the original camera's natural terrain relief window
so its fade and tessellation stay fixed as the eye moves.

For one pinned site or holdout, repeat `--vegetation-walk-sample N` to
render only the selected stations in walking order. Station 0 is the
first solved position. The walk profile's step sets the sample spacing.
Use adjacent stations with `--paired` to inspect short changes.

Doñana covers an interdune hollow, a sandy track and footpath, and spring
inundation at El Rocío. Santa Rosa contrasts two forest views on an unpaved
path in the dry season. Both walking profiles follow mapped footpaths at
eye height. The atlas selection keeps these independent sites together.
[Doñana park guide](https://parquesnacionales.cnig.es/donana) ·
[Santa Rosa sector](https://www.acguanacaste.ac.cr/en/biodevelopment/sectors-program/santa-rosa-sector)

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-685 --holdout whc-928 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-donana-santa-rosa-pins.json \
  --output build/vegetation-atlas/holdout-donana-santa-rosa
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-685 --vegetation-holdout whc-928 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-donana-santa-rosa --backend glsl
```

The Ohrid and Ilulissat holdouts share an atlas selection. At Kaneo the
photographed hillside anchors a path walk and the bank frames bracket the
inferred lake surface. At Sermermiut the valley, heath and fjord views
check the transition from rock and low cover to the glacial shore. The
second walk follows the footway mapped along the boardwalk.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-99 --holdout whc-1149 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-ohrid-ilulissat-pins.json \
  --output build/vegetation-atlas/holdout-ohrid-ilulissat
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-99 --vegetation-holdout whc-1149 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-ohrid-ilulissat --backend glsl
```

The Ounianga holdout spans the Yoa lake rim and mapped footpath, the
mineral shore of hypersaline Teli and a view across dunes to freshwater
Boukou. The Teli cameras use the same fitted surface. The inferred bed
and default attenuation provide a reproducible optical baseline.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1400 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-ounianga-pins.json \
  --output build/vegetation-atlas/holdout-ounianga
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1400 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-ounianga --backend glsl
```

Djoudj covers the landing and a nearby water-relative pair on the
marigot. The floodplain camera repeats the same pose on two Sentinel-2
acquisition dates. The manifest pins the native SCL and true-color
windows by raster offsets and array digest. These observations support
visual comparison of seasonal cover.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-25 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-djoudj-pins.json \
  --output build/vegetation-atlas/holdout-djoudj
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-25 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-djoudj --backend glsl
```

Laponia covers the Aktse mountain meadow and footpath, the approach and
rim at Skierffe, and a pair bracketing the fitted Lájtávrre water level.
The manifest pins dated photos of the meadow, slope and delta.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-774 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-laponia-pins.json \
  --output build/vegetation-atlas/holdout-laponia
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-774 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-laponia --backend glsl
```

Cabo Cruz covers the dry woodland at El Guafe, the limestone terraces,
and the shore and reef lagoon. The holdout manifest records the query and
digest for the independent Allen Coral Atlas benthic polygons around the
paired reef camera.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-889 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-cabo-cruz-pins.json \
  --output build/vegetation-atlas/holdout-cabo-cruz
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-889 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-cabo-cruz --backend glsl
```

Voyageurs National Park replaces Pimachiowin Aki in the boreal woodland
and freshwater margin stratum. The NPS photographs of Brule Narrows South
pin four recorded camera directions from 26 July 2020. The shallows pair
uses the fitted lake, with a 14 m offset from the boat photo to reach
mapped water. The Fort Frances gauge provides the dated lake level in
its declared datum for evaluation. The camera pitch, nearshore bathymetry
and local stage remain inferred.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout nps-voya --check-pins lib/tests/fixtures/vegetation/atlas-holdout-voyageurs-pins.json \
  --output build/vegetation-atlas/holdout-voyageurs
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout nps-voya --backend glsl
```

The archived Artery Lake capture of Pimachiowin Aki pairs geotagged views of
granite, live conifers and post-fire regrowth with the Bloodvein outlet
and a water-relative pair. The manifest pins the independent Ontario
fire perimeter and nearby survey contours for comparison. Granite Contact is
an additional ground view of the mapped rock exposures. The older Forest
Resources Inventory orthophotography supplies their boundaries, and the
Ontario bedrock map supports the granite recipe. The photo replay retains
its original camera.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1415 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-artery-pins.json \
  --output build/vegetation-atlas/holdout-artery
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1415 \
  --vegetation-atlas build/vegetation-atlas/holdout-artery --backend glsl
```

Mount Bintumani in the Loma Mountains reserves the West African montane
grassland and gallery-forest comparison. The south saddle uses one ground
station and two oblique heights. The dated grass-ridge photograph supports
appearance comparisons at massif scale. Keep the Loma capture for final
evaluation. Mount Nimba remains a development replay because the Gouan
Edge comparison informed inferred bedrock material and relief. Its field
stations and mapped Gouéla walk retain their pinned inputs.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout kba-6832 --backend glsl
```

The Okavango capture follows a mapped sand track and brackets one water
station at Third Bridge. The geotagged Xakanaxa comparison uses the
overcast preset.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-155 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-nimba-pins.json \
  --output build/vegetation-atlas/holdout-nimba
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-155 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-nimba --backend glsl
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1432 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-okavango-pins.json \
  --output build/vegetation-atlas/holdout-okavango
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1432 \
  --vegetation-atlas build/vegetation-atlas/holdout-okavango --backend glsl
```

The Sundarbans holdout covers the mapped Katka footpath, exposed sediments and
a water-relative pair on the East Sanctuary creek. The Camp camera uses ground
support at the geotag of the boardwalk photograph.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-798 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-sundarbans-pins.json \
  --output build/vegetation-atlas/holdout-sundarbans
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-798 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-sundarbans --backend glsl
```

The Great Himalayan National Park holdout follows a valley footpath at Rolla
and samples the elevation transition through Shilt, Nada Thach and Rakhundi.
The Nada camera repeats the same pose earlier on the photo date to expose the
forest and meadow structure under a higher sun.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1406 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-great-himalaya-pins.json \
  --output build/vegetation-atlas/holdout-great-himalaya
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1406 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-great-himalaya --backend glsl
```

Eravikulam samples the shola–grassland mosaic and exposed rock from the
Rajamalai photo coordinates, with a walk on a mapped park footway.
Tigrovaya Balka includes three stations on the reserve approach, floodplain
and saline ground views, and a water-relative pair at the reed bank.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1342 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-eravikulam-pins.json \
  --output build/vegetation-atlas/holdout-eravikulam
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1342 --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/holdout-eravikulam --backend glsl
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1685 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-tigrovaya-pins.json \
  --output build/vegetation-atlas/holdout-tigrovaya
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1685 \
  --vegetation-atlas build/vegetation-atlas/holdout-tigrovaya --backend glsl
```

The Lake Malawi anchor uses Thumbi West at the surveyed Mitande strip. Otter
Point remains available by its replay ID with the original inputs and verdict.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-289 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-thumbi-west-pins.json \
  --output build/vegetation-atlas/holdout-thumbi-west
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-289 --vegetation-atlas build/vegetation-atlas/holdout-thumbi-west \
  --backend glsl
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout mw-otter-point-replay --backend glsl
```

The Calakmul, Skaftafell and Kinsakubaru holdouts share a separate atlas
selection for seasonally dry tropical forest, glacial foreland and subtropical
evergreen forest. Calakmul and Skaftafell include footpath walks. The mapped
Kinsakubaru track provides two stationary pedestrian views.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1061 --holdout whc-1604 --holdout whc-1574 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-seasonality-pins.json \
  --output build/vegetation-atlas/holdout-seasonality
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1061 --vegetation-holdout whc-1604 --vegetation-holdout whc-1574 \
  --vegetation-atlas build/vegetation-atlas/holdout-seasonality --vegetation-walks --backend glsl
```

The Lake Gunn east-shore pair uses the lake's solved water level and the
inferred bed. The surface image and the mapped shoreline anchor the above-water
comparison. The paired subsurface frame checks the renderer's water interface.
East Rennell uses the historical mean Secchi depth of Lake Te Nggano for the
Niupani water pair. Its local bed and water level follow the shared terrain
and lake model.

Kerr Bay on Lake Rotoiti is a development comparison for southern beech,
the public forest path and the glacial lake shore. The surface pair uses the
same estimated shallow bed, fitted lake level and surveyed open-water Secchi
mean. The walk follows the solved footpath for 7.2 m.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site nz-lake-rotoiti-kerr-bay \
  --check-pins lib/tests/fixtures/vegetation/atlas-rotoiti-pins.json \
  --output build/vegetation-atlas/rotoiti
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site nz-lake-rotoiti-kerr-bay --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/rotoiti --backend glsl
```

The Monte Pascoal and Plaza Sur holdouts share an atlas selection for the
Atlantic Forest and the dry Galápagos coast. Both have footpath walks. The
Plaza Sur coastal pair uses the mapped ocean surface, the inferred bed and
default water optics.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-892 --holdout whc-1 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-south-american-coasts-pins.json \
  --output build/vegetation-atlas/holdout-south-american-coasts
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-892 --vegetation-holdout whc-1 \
  --vegetation-atlas build/vegetation-atlas/holdout-south-american-coasts --vegetation-walks --backend glsl
```

The Voltzberg capture follows the mapped forest trail to the granite dome.
Acurizal pairs two views at the fitted water level of the surveyed oxbow
and uses an inferred bed below it. Los Fierros uses two stations on the
mapped access track.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1017 --check-pins lib/tests/fixtures/vegetation/atlas-holdout-voltzberg-pins.json \
  --output build/vegetation-atlas/holdout-voltzberg
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1017 --vegetation-atlas build/vegetation-atlas/holdout-voltzberg \
  --vegetation-walks --backend glsl
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-999 --holdout whc-967 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-floodplains-pins.json \
  --output build/vegetation-atlas/holdout-floodplains
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-999 --vegetation-holdout whc-967 \
  --vegetation-atlas build/vegetation-atlas/holdout-floodplains --backend glsl
```

North Turquoise Bay uses a pinned native 10 m bathymetry subset in local mean
sea level. Its reference photo records include the direct image URL and digest.
Build the coastal atlas separately from the terrestrial comparisons.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-1369 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-turquoise-bay-pins.json \
  --output build/vegetation-atlas/holdout-turquoise-bay
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-1369 \
  --vegetation-atlas build/vegetation-atlas/holdout-turquoise-bay \
  --paired --blender build/blender-5.3.1/blender \
  --output build/vegetation-review/2358-independent-water/turquoise-bay
```

Calvi's Alga Bay pairs views above and below the upper Posidonia meadow at a
surveyed station. The coastal survey reads one 1 m IGN78 grid from the Shom
archive and uses the OFB polygons for living meadow. A nearby submerged
station checks root contact and leaf silhouettes after translation.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site fr-calvi-alga-posidonia \
  --check-pins lib/tests/fixtures/vegetation/atlas-calvi-alga-pins.json \
  --output build/vegetation-atlas/calvi-alga
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site fr-calvi-alga-posidonia \
  --vegetation-atlas build/vegetation-atlas/calvi-alga --backend glsl
```

Lake Minnewanka uses the native Alberta Geological Survey ASCII bed grid. Its
archive metadata supplies the horizontal CRS. The manifest pins the Water
Survey of Canada daily records used for both scenario water levels and gives
the limit of the vertical datum alignment.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-304 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-minnewanka-pins.json \
  --output build/vegetation-atlas/holdout-minnewanka
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-304 \
  --vegetation-atlas build/vegetation-atlas/holdout-minnewanka \
  --paired --blender build/blender-5.3.1/blender \
  --output build/vegetation-review/2358-independent-water/minnewanka
```

Boorangoora exercises a historical clarity prior and mapped quartz sand on a
perched lake. Its wading photograph constrains the visible bed from above.
The submerged cameras use the same pinned wet footprint and test the
inferred bed during an underwater advance.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --holdout whc-630 \
  --check-pins lib/tests/fixtures/vegetation/atlas-holdout-boorangoora-pins.json \
  --output build/vegetation-atlas/holdout-boorangoora
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-holdout whc-630 \
  --vegetation-atlas build/vegetation-atlas/holdout-boorangoora --backend glsl
```

## Build the atlas

Install the optional atlas tools into the Python environment used for the
reference library. Run these commands at the repository root.

```sh
nice -n 10 build/blender-python/bin/python -m pip install -e './lib[render,atlas]'
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --fetch --check-pins lib/tests/fixtures/vegetation/atlas-pilot-pins.json
```

The builder retains inputs under `build/vegetation-atlas/sources/`. Run the
second command without `--fetch` to rebuild from the retained inputs. Use
`--output` to write a separate atlas and `--at LAT LON` to build around a
different location. Repeated `--at` values build all selected windows in one
manifest. Use `--site` to select individual captures by ID. Use
`--development` to build all captures from `development.json`.

Kakum pairs a fitted ground-level trail with a forest stand view. The
canopy-walk photograph supplies evidence for stratification and crown
structure. Naivasha pairs a bank view with a shared above- and below-water
station. The Ramsar Secchi range sets the turbid-water comparison and the
2016 survey supplies lake-scale depth context. Use the following commands
to replay both development captures. Repeat the image command with
`--backend glsl` for the matching GLSL views.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site gh-kakum-forest-trail --site ke-naivasha-crescent-littoral \
  --check-pins lib/tests/fixtures/vegetation/atlas-kakum-naivasha-pins.json \
  --output build/vegetation-atlas/kakum-naivasha
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site gh-kakum-forest-trail --vegetation-site ke-naivasha-crescent-littoral \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/kakum-naivasha \
  --backend blender --blender build/blender-5.3.1/blender
```

Build Toreadora and the dry-puna control at Sajama against the same taxon
catalogue and pinned atlas sources.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site ec-cajas-laguna-toreadora --site bo-sajama-quenual-puna \
  --check-pins lib/tests/fixtures/vegetation/atlas-paramo-pins.json \
  --output build/vegetation-atlas/paramo
```

Alerce Costero captures a rooted forest path with coherent ESA tree cover
and a gap in the pinned vector woodland. The atlas reads the 2023 CONAF
Los Ríos inventory from its SHA-256-pinned archive. Adult and regrowth native
evergreen stands supply forest coverage. Dwarf stand records retain their
inventory class. The Coihue bole view turns from the same rooted path
station in diffuse light to resolve stem form, root contact and bark relief.
It shows bryophyte mats seated on the lower bole, and the downward tread
view checks their forest-floor counterparts beside the dirt path.
The path photograph supports a local exposure window. Within it, the recipe
extends roots from nearby procedural Coihue stems across the fitted dirt tread.
The walk samples the exposed ridges and their forks alongside the original
terrain mesh. The diffuse downward view shows thin, patchy leaf litter
resting on dirt and exposed wood.
The Gran Abuelo view checks a separate, individually recorded Fitzroya
at the versioned OSM point. Rebuild the atlas to include the specimen
record. The camera stands on the fitted dirt route and looks toward the
large, fibrous bole and flared base.
The Biogradsko
capture pairs the mapped autumn path and a summer bank with a shared wet
station just south of the published LB1 survey anchor. The water poses use
the same fitted stage and aim at the same inferred bed patch. The site
records describe the photo poses and field evidence.

Add `--fetch` for the first atlas build. The CONAF RAR archive is extracted
with BSD tar (`bsdtar` from `libarchive-tools` on Debian or Ubuntu, or the
system tar on macOS).

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site cl-alerce-costero-root-trail --site me-biogradsko-lake-forest \
  --check-pins lib/tests/fixtures/vegetation/atlas-alerce-biograd-pins.json \
  --output build/vegetation-atlas/alerce-biograd-conaf
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site cl-alerce-costero-root-trail --vegetation-site me-biogradsko-lake-forest \
  --vegetation-walks --vegetation-atlas build/vegetation-atlas/alerce-biograd-conaf \
  --backend blender --blender build/blender-5.3.1/blender
```

Cocora's palm-pasture atlas uses the retained OpenStreetMap way and the
usual land-cover and soil windows. The published plot 3 station supplies
the pasture and canopy comparison views.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site co-cocora-wax-palm-pastures \
  --check-pins lib/tests/fixtures/vegetation/atlas-cocora-pins.json \
  --output build/vegetation-atlas/cocora-wax-pasture
```

Arthur McElhone Reserve uses the retained City of Sydney tree inventory (CC BY 4.0). The
atlas carries the individual Kentia palms and their survey dimensions from
each selected window. The paired cameras show the feather crown and the
planting on the reserve slope.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site au-sydney-arthur-mcelhone-kentia \
  --check-pins lib/tests/fixtures/vegetation/atlas-arthur-mcelhone-pins.json \
  --output build/vegetation-atlas/arthur-mcelhone
```

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --development \
  --check-pins lib/tests/fixtures/vegetation/atlas-development-pins.json
```

Add `--fetch` when populating the source cache. Use
`--vegetation-atlas build/vegetation-atlas/development` to render these sites
with the selected atlas.

The Lácara capture pairs a 12 m walk on the mapped footpath with a nearby
dehesa view. The dated photograph shows winter ground cover and the tread
edge. The pinned Extremadura forest extract supplies stand-scale tree cover,
oak composition, herb cover and shrub formations with cover and height.
The lavender and broom classes guide the shrub layer. The atlas interprets
the regional survey's encina as `Quercus rotundifolia` and retains the separate
cork oak share.
Add `--fetch` when the forest extract or existing atlas inputs are missing.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site es-lacara-dehesa-trail \
  --check-pins lib/tests/fixtures/vegetation/atlas-lacara-pins.json \
  --output build/vegetation-atlas/lacara
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site es-lacara-dehesa-trail --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/lacara --backend glsl
```

The Nordkette capture uses dated photo positions above Seegrube and on the
Goetheweg, a 12 m walk along the mapped trail and the published coordinates
of a historical dwarf shrub plot. The terrain reference in the site record
pins a separate 0.5 m Tirol lidar window. The rendering uses the shared
terrain and pinned Mapterhorn details.

```sh
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site at-nordkette-seegrube-goetheweg \
  --check-pins lib/tests/fixtures/vegetation/atlas-nordkette-pins.json \
  --output build/vegetation-atlas/nordkette
nice -n 10 build/blender-python/bin/python -m lib.tests.render_places \
  --vegetation-site at-nordkette-seegrube-goetheweg --vegetation-walks \
  --vegetation-atlas build/vegetation-atlas/nordkette --backend glsl
```

`outshine.vegetation.atlas.VegetationAtlas` opens the output under
`build/vegetation-atlas/pilot/`. Use `sample(latitude, longitude)` for the
source layers or `sample_local(scene.source, xy)` to include mapped cover in a
Python reference scene. Each tile stores the input and output digests in
`atlas.json`.

Pass `--vegetation-atlas build/vegetation-atlas/pilot` to the image driver to
enable atlas-driven open-habitat vegetation. The Python `render_png` entry
point takes the same directory as `vegetation_atlas`.

The WorldCover grid uses geographic cells at 1/12,000 degree spacing.
SoilGrids fields retain their 250 m source resolution and provide a coarse
substrate prior. The builder reads new windows from ISRIC's WebDAV rasters and
retains georeferenced subsets with their origin and digest. Existing WCS
subsets keep their original bytes and pins. When fetching a pinned atlas,
the pin records select the appropriate service for each soil layer. Source
gaps return empty fields. Botanical regions provide candidate species from
the packaged WCVP catalogue. Plant abundance and actual presence require
site-level evidence.
[ISRIC WebDAV](https://docs.isric.org/globaldata/soilgrids/WebDav.html)

Global Mangrove Watch 2020 v4.0.19 supplies positive mangrove extent on
request. The builder verifies the release archive and pins the resampled
windows. Add `--fetch` for the initial source acquisition. Run the same
command from the cache to verify the pinned Jozani and Bako windows.
[Global Mangrove Watch release](https://doi.org/10.5281/zenodo.12756047)

```bash
nice -n 10 build/blender-python/bin/python -m lib.tests.fixtures.vegetation.build_atlas \
  --site tz-jozani-mangrove-creek --site my-bako-telok-assam-mangroves \
  --global-mangrove-watch --check-pins lib/tests/fixtures/vegetation/atlas-jozani-bako-mangrove-pins.json \
  --output build/vegetation-atlas/jozani-bako-gmw
```

The Irish Peat Soils Map contributes lowland Atlantic and mountain blanket
peat to the geology evidence layer. The builder retains the original 100 m
classes when sampling atlas windows. Use `--site ie-connemara-owengarve-blanket-bog`
with `--fetch` on the first build. The runtime uses mapped open cover and
water to constrain the peat and vegetation recipe.
[Irish Peat Soils Map](https://data.gov.ie/dataset/irish-peat-soil-map)

The Connemara atlas also retains the intersection of the Geological Survey
Ireland outcrop and Letterfrack granodiorite layers. The atlas manifest
checksums the original query responses and the derived WKB footprint.
[Geological Survey Ireland bedrock data](https://www.gsi.ie/data-and-maps/bedrock/)

In Chile the builder also joins the 2017 vegetation belts of Luebert and
Pliscoff. `potential_community` reports that regional source separately from
mapped or satellite-observed cover. It is empty outside the supplied layer.
[Geoportal de Chile](https://geoportal.cl/geoportal/catalog/32581/Pisos%20vegetacionales%20de%20Luebert%20y%20Pliscoff%202017)

The Hidden Valley windows also include the park's observed vegetation
associations and geological units. `observed_vegetation` reports the mapped
cover and height classes. `geology` identifies the mapped parent material.
Both sources describe areas and leave individual plant and boulder positions
to the procedural recipes.
[NPS geology](https://irma.nps.gov/DataStore/Reference/Profile/2209598) ·
[Park vegetation inventory](https://www.nps.gov/im/vmi-jotr.htm)

The volcanic windows use mapped units to distinguish cinders, general
basalt, block lava and mapped pāhoehoe. The atlas retains the original unit
and scale. WorldCover limits the recipes to exposed or lightly vegetated
ground. The pāhoehoe recipe supplies folded crust, while block lava supports
larger angular fragments than general basalt. The western Sunset Crater
`Qbsb` polygon uses a block-lava prior from Bonito field evidence. The map
groups different flow textures. Chã das Caldeiras uses the UAV survey's
2014–2015 flow footprint and a general mafic lava recipe. The survey
outline leaves older caldera surfaces available to their own evidence.
[Inferno Cone GRI](https://irma.nps.gov/DataStore/Reference/Profile/2306759) ·
[INEGI H1201](https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/espanol/bvinegi/productos/geografia/tematicas/Geologia_hist/1_250_000/702825675424_s.zip) ·
[USGS DS 961](https://pubs.usgs.gov/publication/ds961) ·
[Chã das Caldeiras survey](https://doi.org/10.5281/zenodo.4718520)

The Bonito views also share a pinned 512 × 512 m native window of the
2019 USGS 3DEP bare-earth DEM. Its metre samples constrain the flow fronts
and trail grade. Fine fragments and the arrangement of loose clasts
remain procedural. [Window and project metadata](https://www.sciencebase.gov/catalog/item/60679a43d34edc0435c0b132)

The two Idaho captures also use `CRMO-VMI` plant communities from the 2009
NPS release based on 2007 aerial imagery. These units distinguish limber pine
and antelope bitterbrush stands from barren cinders. Individual plants are
placed procedurally on solved ground between mapped routes and loose blocks.
[NPS vegetation inventory](https://irma.nps.gov/DataStore/Reference/Profile/2233271)

`shore-substrates.json` associates a mapped water body with documented
mineral shore material. The reference uses the solved shoreline contact for
moisture, deposits and the adjacent plant exclusion.

The White Sands windows include NPS vegetation map units. The atlas derives
and hashes a gypsum footprint from the surveyed dune and interdune classes.
`sand-tiles.json` links the Sigatoka beach and exposed dunes to their pinned
OpenFreeMap features. The two sources select procedural sand profiles across
the local and regional terrain and in the horizon cover.
[NPS White Sands vegetation inventory](https://irma.nps.gov/DataStore/Reference/Profile/2253430)
