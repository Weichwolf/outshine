# Outshine research references

Primary sources are listed with their relevance, use in Outshine and
transfer limits. The current direction and acceptance criteria live in
[AGENTS.md](../../AGENTS.md) and the [roadmap #1972](https://github.com/Weichwolf/outshine/issues/1972).
Entries within each level are ordered by current use.

| Relevance | Meaning |
|---|---|
| High | Directly informs a current bottleneck or gap in the image. |
| Medium | Applicable with adaptation or later integration. |
| Low | Special case or unfavorable result in the current path. |
| Outside scope | The method does not fit the available inputs, goal or cost. |

## Starting points

The only external sources for world generation are elevation data,
OpenStreetMap and weather. OSM supplies buildings, infrastructure and
hydrography including coastlines. Generate natural cover procedurally from
terrain, weather and resolved contacts. Use the research below during development to
calibrate procedural recipes, distributions and materials and to evaluate
renders. Extract transferable statistics and parameters. Keep reference
imagery, survey coordinates and geographic overlays in the development and
validation workflow. Entries describing their direct use in an existing
replay or experiment document legacy behavior.
[World input and placement rules](procedural/outshine-generation.md#world-inputs-and-development-references)

| Area | Methods and primary sources |
|---|---|
| Managed field and terrace mosaics #2226 | Use the World Heritage descriptions to distinguish the stone risers of Konso from the irrigated beds and narrow bunds of Batad. Dated images at San Quirico, the Palouse, Millaa Millaa and Uco extend the comparisons to tilled soil, pasture edges and planted rows. Crop stage, field boundaries and irrigation need local observations. [Konso](https://whc.unesco.org/en/list/1333/) · [Batad](https://whc.unesco.org/en/list/722/) · [La Consulta field station](https://www.argentina.gob.ar/inta/cr-mendoza-sanjuan/eea-la-consulta) |
| Alpine surface transitions #2226 / #2699 | Use the Langtang repeat photographs at Kyanjin Ri and Lirung Moraine to check exposed glacial debris, patchy alpine cover and snow extent from dated field stations. The rounded survey coordinates constrain station placement. Historical ice thickness, local snow depth and individual plant cover require separate evidence. [Nüsser et al., Table 2 and Figures 9 and 19](https://doi.org/10.1016/j.dib.2026.112703) · [Open full-text archive](terrain/2026-nuesser-langtang-repeat-photography.xml) |
| Glacial granite exposures #2229 | Use Ontario Geological Survey unit 15 to select the pale granite material at Artery Lake. Digitized historical orthophotography supplies the exposed slab boundaries. The 2024 ground photo shows the rock and vegetation margin. Outline and lithology evidence have different spatial scales. [Ontario bedrock geology](https://data.ontario.ca/dataset/1250-000-scale-bedrock-geology-of-ontario) · [Ontario Forest Resources Inventory imagery](https://geohub.lio.gov.on.ca/documents/lio::forest-resource-inventory-fri-2007-2011-orthophotography/about) |
| Canadian Shield woodland #2228 | Use SCANFI v2 crown closure by species and canopy height to place jack pine and black spruce in conifer-dominated cells. Treat the 30 m estimates as stand-scale evidence. The 2025 layer is a proxy for the July 2024 cameras after the mapped 2021 fire. [Natural Resources Canada dataset](https://open.canada.ca/data/en/dataset/07653869-f303-46c2-a04e-9ab479b73cbf) · [SCANFI v2 methods](vegetation/forests/2026-guindon-scanfi-v2.pdf) · [Pimachiowin Aki vegetation](https://pimaki.ca/the-land-that-gives-life/plants/) |
| Taiwanese montane openings #2063 | The Hehuanshi plots support local Yushan cane communities. Taiwan Forestry describes the short exposed form and clustered leaves. The Tataka stands bound plausible culm densities. Use open land cover and elevation as habitat evidence. Local density and the extent of bamboo within each opening remain inferred. [Hehuanshi watershed survey, p. 6](https://exp-forest.nchu.edu.tw/Download.aspx?dir=Archive&file=13-51-8D-4C-EA-3D-46-03-73-32-5B-5F-B4-3B-96-04.PDF&filename=Vegetation+Classification+and+Mapping+of+Hehuanshi+WatershedZhi-Hao+Chen%2C+Ming-Yih+Chen%2C+Wen-Min+Chen+and+En-Lun+Chen+1-16&sn=792#page=6) · [Taiwan Forestry species account](https://subjectweb.forest.gov.tw/species/twtrees/book5/206.htm) · [Pan et al., 2023, §2.1](https://doi.org/10.1016/j.jag.2023.103487) |
| Taiwan subalpine forest #2063 | Use the forest-formation map and the Hehuanshi survey to select Taiwan fir in mapped subalpine woodland. Confirm surveyed openings with satellite low cover. The formation polygons and plots support community identity. Individual heights and stems remain procedural. [Taiwan vegetation map](https://data.gov.tw/en/datasets/9930) · [Chen et al., 2009](https://exp-forest.nchu.edu.tw/Front/Quarterly/journals031/journals031-1/Archive.aspx?id=%2FTsMrsWbtvw%3D&lang=en) · [Taipei botanical description](https://future.url.tw/plant/view/231) |
| Goal and roadmap #1974 / #1972 | [Outshine generation methods and Python reference](procedural/outshine-generation.md) |
| Demand and assets #1958 / #1968 / #1977 | [Cesium and MapLibre selection](engine/visibility-driven-demand.md), [DDC, Zen, R*Tree and WAL](engine/asset-database.md) |
| Group impostors and panorama #1975 / #1976 | [Hierarchical Image Caching, LDI and Impostor Baker](geometry/image-based-distance.md) |
| Terrain #1957, Python relief #2699 | [Geometry Clipmaps 2004](terrain/siggraph/2004-geometry-clipmaps.pdf), [terrain contacts and height reconstruction](procedural/outshine-generation.md#ground-and-material-detail) |
| Evaporite margins #2226 / #2229 / #2359 | Distinguish the soda evaporites of Magadi from the gypsum, halite and shallow benthic mats of Tebenquiche. Use the Tebenquiche stations for bed comparisons and the MA2 specimen in Figure 1 for the qualitative surface and mineral grains. Local coverage, submillimetre relief, in-situ reflectance and historical water levels require separate evidence. [Magadi drilling survey](https://pubs.usgs.gov/of/2015/1092/pdf/ofr2015-1092.pdf#page=149) · [Fernández et al. 2016, Tebenquiche](https://doi.org/10.3389/fmicb.2016.01284) |
| Geothermal substrates and vegetation #2226 / #2228 / #2229 | Compare the wet carbonate rims at Mammoth, silica and iron-rich deposits at Waimangu, and altered rock with silvergrass at Xiaoyoukeng. Use dated views to bound exposed deposits and the adjacent vegetation. Water film thickness, vent activity and the exact cover boundaries vary. [Mammoth terraces](https://home.nps.gov/places/000/mammoth-hot-springs-lower-terraces.htm) · [Waimangu field survey](https://www.doc.govt.nz/documents/science-and-technical/drds281entire.pdf#page=56) · [Yangmingshan plants](https://www.ymsnp.gov.tw/en/sglarticle/plant-variety) |
| Sandstone fin relief #2699 | Use the native USGS 3DEP bare-earth window to constrain the shape and spacing of the Garden of the Gods ridges. The projected elevation grid supplies heights in NAVD88. Overhangs, exposed lithology and vegetation require additional evidence. [USGS tile metadata](https://www.sciencebase.gov/catalog/item/6480140ed34eac007b56ac4f) · [3DEP project report](https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/metadata/CO_EasternColorado_2018_A18/USGS_CO_EasternColorado_2018_A18_Project_Report.pdf) · [CGS 1:24,000 geology](https://coloradogeologicalsurvey.org/publications/geologic-map-manitou-springs-quadrangle-el-paso-teller-colorado/) |
| Bedded coastal cliffs #2933 | The Geoscience Australia surface map locates Tumblagooda sandstone and the Tamala limestone cover. The field sections describe warm sandstone beds, wave-cut ledges and a calcreted coastal cap. Use these for relief and material differences on the fitted cliff. Individual recesses, the buried contact and the detached stack summit require finer surveys. [Surface Geology of Australia](https://services.ga.gov.au/gis/rest/services/GA_Surface_Geology/MapServer/11) · [Shillito and Davies 2020, excerpts from pp. 1939–1940 and 1950–1951, CC BY 4.0](terrain/2020-shillito-davies-tumblagooda-excerpt.pdf) · [Full article](https://doi.org/10.1017/S0016756820000199) · [GSWA field guide](https://www.cgg.wa.gov.au/Profiles/cgg/Assets/ClientData/Documents/GGG_Library_2019/Regional_development/Geology_of_the_Northern_Perth_Basin.pdf#page=25) |
| Foliated shore rock #2699 | Cao maps quartz–chlorite greenschist around Zaratiegui and describes the regional west-northwest to east-southeast foliation. Use the strike as a prior for ledges and joints in the exposed rock. The aerial envelope locates the western outcrop. Dip, local heights and the submerged extent need a detailed survey. [Cao 2019, Chapter III](https://repositoriodigital.uns.edu.ar/handle/123456789/4543) · [Park management plan](https://sib.gob.ar/archivos/Plan_de_Gestion_del_Parque_Nacional_Tierra_del_Fuego_2021-2030.pdf#page=110) · [Dated shore photo](https://commons.wikimedia.org/wiki/File:Ensenada_Zaratiegui_trail_beach,_National_Park_Tierra_del_Fuego,_Argentina.jpg) |
| Detached coastal rock #2933 | Use the mapped base width as a scale for the Island Rock skyline in the dated photographs. The horizon constrains the pitch and the sea-level projection. The observations bracket the summit height and show the terrace form from the south. The far side, individual ledges and skyline registration are inferred. [Takver, 2006](https://commons.wikimedia.org/wiki/File:Kalbarri_Island_Rock.jpg) · [Tørrissen, 2008](https://commons.wikimedia.org/wiki/File:Kalbarri_NP_Coastal.jpg) · [Michankow, 2012](https://commons.wikimedia.org/wiki/File:Kalbarri_Cliffs.jpg) |
| Kalbarri clifftop heath #2939 | Beard's Zuytdorp polygons constrain the broad community range. The Natural Bridge voucher documents *Westringia dampieri* with salt-tolerant low associates. Nearby coastal transects support *Frankenia pauciflora* and *Scaevola crassifolia* as plausible associates. Conn describes the compact growth and narrow rosemary leaves. Use clear Landsat fractions to constrain open substrate at 30 m resolution. Individual plants, patch boundaries and flowering on the photographed dates remain inferred. [DPIRD vegetation map](https://catalogue.data.wa.gov.au/en/dataset/pre-european-dpird-006) · [Natural Bridge herbarium voucher](https://avh.ala.org.au/occurrences/141fb8f9-e7c0-4def-aedd-7cded018bc9f) · [Kalbarri transects, survey excerpt](https://doczz.net/doc/7439757/kalbarri---florabase) · [Conn 1988](https://library.dbca.wa.gov.au/Journals/080057/080057-06.020.pdf) · [DEA Fractional Cover](https://knowledge.dea.ga.gov.au/data/product/dea-fractional-cover-landsat/) |
| Exposed coastal breakers #2942 | Use ERA5 wave height, period and bearing to set the incident sea state. Depth-limited breaking motivates where crests lose height and form aerated wash. The offshore resolution leaves cliff-scale exposure, bed relief and individual crests to the local model. [Copernicus ERA5](https://doi.org/10.24381/cds.adbb2d47) · [Battjes and Janssen](https://doi.org/10.1061/9780872621909.034) · [Rendering method](water/game-water-rendering.md#coastal-breakers) |
| Front Range red sandstone #2229 | Use the four-band NAIP orthoimage to identify exposed red fins over the 3DEP support. Surveyed slope constrains shaded flanks. The mask distinguishes exposed rock from the broader geologic units, and dated ground photographs guide the procedural colour and surface detail. Shadow boundaries, mineral concentrations and individual fractures remain inferred. [NAIP image record](https://planetarycomputer.microsoft.com/api/stac/v1/collections/naip/items/co_m_3810401_se_13_030_20231010_20240104) · [CGS geology](https://coloradogeologicalsurvey.org/publications/geologic-map-manitou-springs-quadrangle-el-paso-teller-colorado/) |
| Clay badland relief #2699 | The [CAM management survey](https://www.cam.gov.co/media/filer_public/e4/1d/e41d5fd0-fb8b-4218-adbc-bf04bcc738f2/pma_drmi_la_tatacoa_final_31ene2025.pdf#page=34) describes exposed red clay and branching gullies at El Cuzco. [Souza et al., original pp. 1, 3, 5 and 7, CC BY](terrain/2022-souza-tatacoa-drainage-excerpt.pdf) link regional terrain and drainage. Use the evidence for the landform and runoff pattern. Individual gully locations, depths and lithologic boundaries need finer surveys. [Full article](https://doi.org/10.3389/feart.2022.808718) |
| Dryland substrate contacts #2226 / #2229 | Compare dune sand and ephemeral pond margins at [Hunder](terrain/2019-hunder-dunes.md). Use the regional mineral evidence to distinguish [Keetmanshoop dolerite](https://www.mme.gov.na/files/publications/5cf_A4_Dolerite%20Hills_en.pdf), [Ille-sur-Têt eroded sediments](https://www.les-orgues-ille.fr/les-coulisses-des-orgues/genese-dun-paysage/), [Schulman Grove dolomite](https://research.fs.usda.gov/feis/species-reviews/pinlon), [Nambung calcarenite](https://storymaps.arcgis.com/stories/41c0d20be6cb4937bb1383a5a67a5cf4) and [Purmamarca strata](https://whc.unesco.org/uploads/nominations/1116.pdf#page=109). Photographs guide visible structure and cover. Exact contacts, individual plants and the photographed pond stage require local surveys. |
| Weathered basalt slabs #2699 | [GSJ's Fuji geologic map and Takahashi et al.](terrain/2004-takahashi-aokigahara-lava.md) provide the mapped flow extent and the slab and fissure morphology. Use them for procedural relief and exposed basalt between litter patches. Individual shelves, cavities and moss cover require finer observations. |
| Volcanic terrain and pioneer vegetation #2226 / #2228 / #2699 | Compare open scoria and young flows at Fogo, bare tuff with early cover at Capelinhos, and forest patches on older lava at Bonito, Sakurajima and Rangitoto. The Fogo UAV survey locates the 2014–2015 deposit and distinguishes it from the cinders in front of the photo station. Field transects and park inventories constrain key species and stand structure. Individual roots and the current margins of plant patches require finer evidence. [Vieira et al., survey excerpt, CC BY 4.0](terrain/2021-vieira-fogo-lava-survey-excerpt.pdf) · [Full study](https://doi.org/10.5194/essd-13-3179-2021) · [Neff on Capelinhos](https://doi.org/10.18055/Finis18523) · [Sakurajima geological map](https://gbank.gsj.jp/volcano/Act_Vol/sakurajima/text/eng/exp01-3e.html) · [Bonito flow and vegetation](https://home.nps.gov/sucr/learn/nature/geology.htm) · [Rangitoto succession](https://www.doc.govt.nz/parks-and-recreation/places-to-go/auckland/places/rangitoto-island/nature-and-conservation/) |
| Bonito flow front #2699 | Use the native 2019 USGS 3DEP bare-earth cells for the height, position and relief of the lava front near the trail. The project report gives flight dates and work-package vertical accuracy. The 1 m grid leaves individual clinkers, overhangs and sub-metre pits unresolved. [USGS project summary](terrain/2020-usgs-coconino-2019-lidar-project-summary.pdf) · [Native DEM metadata](https://www.sciencebase.gov/catalog/item/60679a43d34edc0435c0b132) |
| Bouldery glacial till #2357 | [Geological Map of New Zealand](https://doi.org/10.21420/5XTJ-5718) maps the regional extent and mixed sediment of Holocene glacial deposits at Tasman Lake. The dated photographs in the [development corpus](../../lib/tests/fixtures/vegetation/development.json) constrain exposed clast form and the grey gravel matrix. The generator infers individual positions inside the mapped deposit. © GNS Science 2023, CC BY 4.0. |
| Open-ground establishment #2227 / #2228 | Qi et al. measured differences in surface and deeper soil moisture across dune crests, hollows and slopes. Use the surface response to inform the relative establishment of shallow-rooted cover on exposed and sheltered ground. The measurements describe semi-fixed dunes in one arid region. Transfer the topographic mechanism while treating the response strength and inferred rooting conditions as priors. [Qi et al. 2024, CC BY](vegetation/botany/2024-qi-semi-fixed-dune-moisture.pdf) · [DOI](https://doi.org/10.3390/su16166971) |
| Exposed coastal scrub #2227 / #2228 | Victoria's 1:100,000 EVC map distinguishes dune scrub, sand heathland, shore and woodland across Leonard Bay. The regional benchmarks describe sparse, low overstory above a shrub layer in both Coast Banksia Woodland and Granitic Hills Woodland. Use the geotagged shore and elevated photographs to check visible stature. Exact patch edges, individual stems and local species mixtures require field evidence. [Victoria EVC map](https://discover.data.vic.gov.au/dataset/native-vegetation-modelled-2005-ecological-vegetation-classes-with-bioregional-conservation-sta) · [Coast Banksia benchmark](https://www.environment.vic.gov.au/__data/assets/pdf_file/0026/48761/WPro_EVCs_combined.pdf#page=1) · [Granitic Hills benchmark](https://www.environment.vic.gov.au/__data/assets/pdf_file/0026/48761/WPro_EVCs_combined.pdf#page=39) · [Shore photo](https://commons.wikimedia.org/wiki/File:Wilsons_Promontory_National_Park_-_Squeaky_Beach.jpg) · [Elevated photo](https://commons.wikimedia.org/wiki/File:Wilsons_Promontory_National_Park_(AU),_Squeaky_Beach_--_2019_--_1644.jpg) |
| Open restinga #2913 | Herb-layer quadrats inform bare openings, litter and the local mix of bromeliads, cacti and creeping bindweed. Botanical accounts guide leaf form in *Neoregelia cruenta* and *Ipomoea imperati* and basal and lateral branching in *Pilosocereus arrabidae*. The field photograph constrains visible scale and substrate. Individual roots and the opening boundary are inferred. [Pereira et al. 2004](vegetation/botany/2004-pereira-jurubatiba-herb-layer.pdf) · [UFRJ bromeliad account](https://www.museunacional.ufrj.br/hortobotanico/restinga/neoregeliacruenta.html) · [Freitas et al. 2020](vegetation/botany/2020-freitas-rio-cactaceae.pdf#page=11) · [Kew bindweed account](https://powo.science.kew.org/taxon/60442184-2/general-information) · [Field photograph](https://commons.wikimedia.org/wiki/File:Parque_Nacional_da_Restinga_de_Jurubatiba_18.jpg) |
| Sandy restinga lagoon #2918 | Caliman et al. report site-specific variability in filtered 430 nm absorbance. Use the Garças observations and the dated shore photograph to guide warm shallow-water transmission and pale sand through the wet margin. Setubal et al. report the maximum depth used to limit the inferred bed. The slope, RGB optical parameters, sand width, wind and submerged camera pair are inferred. [Optical study, table 1](water/2010-caliman-coastal-lagoons.pdf#page=3) · [DOI](https://doi.org/10.1590/S1519-69842010000400011) · [Depth, chapter 6](https://www.gov.br/cnpq/pt-br/centrais-de-conteudo/publicacoes/Dimensoes_ecologicas_ebook_lowres.pdf#page=148) · [Shore photograph](https://commons.wikimedia.org/wiki/File:Vegeta%C3%A7%C3%A3o_de_restinga_e_lagoa_-_Jurubatiba.jpg) |
| Creeping restinga plants #2924 | The Rio de Janeiro survey records *Ipomoea pes-caprae* and *Remirea maritima* in Jurubatiba. Arruda et al. measured the leaf anatomy of both at Ipitangas, where the sedge is listed as *Miegia maritima*. Use the blade profiles and waxy surfaces for the species recipes, and the dated Garças photo for their apparent footprint and stature. Attribution of individual plants in the photo is inferred. WCVP treats the sedge as *Cyperus pedunculatus*. [Survey record](https://agris.fao.org/search/en/providers/125918/records/6995871be6c33ba92ad56e06) · [Arruda et al. 2009, CC BY](vegetation/botany/2009-arruda-restinga-leaf-anatomy.pdf) · [DOI](https://doi.org/10.1590/2175-7860200960207) · [Kew](https://powo.science.kew.org/taxon/305500-1) |
| Broken foam at sandy banks #2921 | Field observations track breaking-wave foam in the advancing swash. Use the geometry of the connected sandy contact to place interrupted foam and use the Garças photo to judge its visual scale. The photo does not resolve runup timing or wave height. [Field observations](https://doi.org/10.1175/JTECH-D-24-0156.1) · [Rendering method](water/game-water-rendering.md#thin-film-on-sandy-shores) |
| Wind waves in shallow basins #2927 | Young and Verhagen's Lake George measurements give the variance and peak frequency as functions of fetch, depth and wind. Apply the finite-depth fits to the mapped upwind path and a representative depth. Use convergence on the brightest crests and the oceanic whitecap coverage relation as an appearance prior. The shore photograph constrains the visible chop. Photo-time wind, mean depth and fractional foam coverage are inferred. [Wave growth](https://doi.org/10.1016/S0378-3839(96)00006-3) · [Crest convergence](https://liris.cnrs.fr/Documents/Liris-5812.pdf) · [Coverage fit](https://doi.org/10.13025/24106) · [Rendering method](water/game-water-rendering.md#fetch-limited-wind-waves) |
| Lindis Pass snow tussock #2930 | LCDB tall tussock polygons bound the mapped habitat at the 2012/13 epoch. The reserve inventory records *Chionochloa rigida*. The flora describes narrow, sweeping blades and dry sheaths and includes a Lindis voucher. The Longslip survey constrains relative cover on cool and exposed slopes. Use the dated landscape photo for visible spacing and colour. Crown sizes, foliage colour, positions and ground cover fractions are inferred. [LCDB v5](https://lris.scinfo.org.nz/layer/104400-lcdb-v50-land-cover-database-version-50-mainland-new-zealand-deprecated/) · [Lindis reserve inventory](https://www.doc.govt.nz/Documents/about-doc/role/policies-and-plans/canterbury-cms/canterbury-cms-volume-2.pdf#page=68) · [Flora](https://floraseries.landcareresearch.co.nz/taxa/293a2593-ba4e-47ed-992a-c997c5c08980) · [Longslip survey](https://www.linz.govt.nz/sites/default/files/cp/longslip-con-res.pdf#page=5) · [Field photograph](https://commons.wikimedia.org/wiki/File:Lindis_Pass_002.jpg) |
| Independent canopy height comparison #2227 / #2228 | [WRI/Meta CHMv2](https://registry.opendata.aws/dataforgood-fb-forestsv2/) estimates top-of-canopy height from satellite imagery. Its acquisition metadata supports comparison with dated field photographs. Use corroborated nonzero values to check stand stature. Zero returns are ambiguous and the raster is not an inventory of individual stems. [Model and validation](https://doi.org/10.48550/arXiv.2603.06382) |
| Open argan agroforestry #2063 / #2228 | Compare the generated woodland with the canopy height window at Essaouira for the distributions of crown size, spacing and gaps. Local field measurements support low forks and broad crowns in managed stands of *Sideroxylon spinosum*. Management affects density and shape, so use the orchard photographs to assess its open structure. [Field morphology, Table 3](https://www.agriscigroup.us/articles/GJE-6-144.pdf#page=5) · [Crown structure survey](https://doi.org/10.3389/fenvs.2022.896703) · [Dated field photo](https://commons.wikimedia.org/wiki/File:Argan_trees_Morocco.jpg) |
| Low cover in open argan woodland #2228 | Lahssinate's grazed, stony orchard and the 2015 field photograph support dispersed groups of herbs and grass separated by exposed soil. Preserve the distinction from more densely covered coastal matorral. Satellite grass labels establish a candidate habitat. The proportions, low forms and seasonal colour within individual patches are inferred. [El Keroumi et al., study sites and Figure 1](https://doi.org/10.1673/031.012.9401) · [Essaouira field classifications](https://doi.org/10.1155/2021/6679914) · [Dated field photo](https://commons.wikimedia.org/wiki/File:Argan_trees_Morocco.jpg) |
| Clear freshwater shores #2226 / #2358 / #2359 | Use Tahoe's 2010 Secchi mean as a basin-scale transparency prior. Use the TRPA orthophoto for Sand Harbor block outlines and the ground photos for texture and shape. Block heights and submerged positions remain inferred. Use the 2015 substrate classes to distinguish the sand cove from the boulder headland. The Sand Harbor grain-size survey constrains the sediment family. The fitted shoreline and historical lake stages limit registration. Rio Sucuri field work documents rooted *Potamogeton illinoensis* in scattered reaches of a shallow carbonate stream. Use the survey for occurrence and the regional flora for submerged leaf shape and size. Dated imagery guides patch structure and the local envelope is inferred. The Towada surveys distinguish macrophyte-bearing shallows from steep caldera margins. The photographs constrain visible appearance and the water gauges, local bed depths and community envelopes require separate evidence. [UC Davis Tahoe report](https://tahoe.ucdavis.edu/sites/g/files/dgvnsk4286/files/inline-files/StateOfTheLake2011_0.pdf#page=73) · [TRPA 2018 orthophoto](https://maps.trpa.org/server/rest/services/2018_Imagery/MapServer/info/iteminfo) · [TRPA substrate survey](https://maps.trpa.org/server/rest/services/LTInfo_Monitoring/MapServer/104) · [Lake Tahoe sediment measurements](https://doi.org/10.1029/2018WR023742) · [Rio Sucuri flora](https://www.alice.cnptia.embrapa.br/handle/doc/1174266) · [Illinois pondweed morphology](https://linnet.geog.ubc.ca/Atlas/Atlas.aspx?noTransfer=1&sciname=Potamogeton+illinoensis) · [Rio Sucuri depth and substrate](https://www.scielo.cl/scielo.php?pid=S0716-078X2012000300012&script=sci_arttext) · [Lake Towada aquatic flora](https://www.jstage.jst.go.jp/article/rikusui/84/2/84_127/_pdf) |
| Sand Harbor pine canopy #2063 / #2228 | Compare canopy height, crown diameter and opening sizes with the difference between the aligned August 2010 bare-earth and surface rasters. The park description supports Jeffrey pine. USFS silvics and the shore photograph guide open branch tiers and exposed stems. Use the flora for needle length and fascicle size. Lidar measures height and footprint. Species identity and age within individual crowns remain inferred. [OpenTopography Tahoe Basin LiDAR](https://doi.org/10.5069/G9PN93H2) · [Nevada State Parks](https://parks.nv.gov/parks/lake-tahoe-nevada-state-park) · [USFS Silvics](https://www.srs.fs.usda.gov/pubs/misc/ag_654_vol1.pdf#page=369) · [September 2010 shore photograph](https://commons.wikimedia.org/wiki/File:Trees_over_Sand_Harbor,_Lake_Tahoe,_NV_9-10a_%2814899593535%29.jpg) · [Kew accepted name](https://powo.science.kew.org/taxon/1215899-2) · [Needles and fascicles](https://worldfloraonline.org/taxon/wfo-0000481099) |
| Montane open ground and curing #2227 | The Tahoe Basin vegetation descriptions support variable understory in open Jeffrey pine stands, including grasses and forbs. The September Sand Harbor photograph shows exposed sand and granite next to more sheltered growth. Use the photograph for exposed shore surfaces and the basin descriptions for habitat ranges. Grass curing studies distinguish live foliage from retained dry matter. Local root density and the change in blade dimensions remain procedural estimates. [Tahoe Basin management plan](https://www.fs.usda.gov/sites/nfs/files/legacy-media/laketahoebasin/Final%20LMP%20-%20July%202016.pdf#page=34) · [Sand Harbor trail photograph](https://commons.wikimedia.org/wiki/File:Sand_Harbor,_Lake_Tahoe_9-10_(14708783414).jpg) · [Grass curing field study](https://doi.org/10.1071/WF19193) |
| Sand Harbor rock periphyton #2359 | Hackley et al. report patchy attached algae on wave-wetted granite near and just above the lake surface during an August 2008 site visit. Use that observation to constrain the splash-zone association and the USGS lake image for the appearance of covered and bare faces. Cover strength, splash height and September 2010 composition are inferred. [Hackley et al., 2010](https://tahoe.ucdavis.edu/sites/g/files/dgvnsk4286/files/inline-files/2010_LakeTahoeWaterQualityInvestigations.pdf#page=65) · [Local report copy](water/2010-tahoe-water-quality-investigations.pdf) · [USGS underwater reference](https://www.usgs.gov/media/images/underwater-view-periphyton-rocks-and-lake-tahoe-shoreline-0) |
| Distant forest structure #2229 | Use Lydersen et al. for the separation of crowns, groups and openings. Vary the stocking of the same procedural stand in geometry and filtered canopy cover. Average the projected crown weights and the ground seen through gaps. The mixed-conifer plots describe local history. Their gap fractions are development evidence for the needleleaf prior. [Lydersen et al. (2013)](vegetation/forests/2013-lydersen-tree-groups-and-gaps.pdf) · [USFS copy](https://www.fs.usda.gov/psw/publications/north/psw_2013_north001_lydersen.pdf) |
| Unconsolidated carbonate beds #2229 | The Sucuri samples distinguish calcite-rich micrite from mixed grains and organic matter. Use these components for the pale sediment and patch-scale variation on the shared river bed. Dated photographs guide visible appearance. Reflectance, relief and local deposit boundaries remain inferred. [Almeida et al., fluvial carbonate survey](https://doi.org/10.1016/j.jsames.2026.106242) · [2016 underwater photograph](https://commons.wikimedia.org/wiki/File:Peixes_no_Rio_Sucuri_Bonito_MS.jpg) |
| Emergent river margins #2359 | Use the Sucuri inventory and local voucher for *Gomphrena elegans*. The morphology account guides inclined, branched stems, opposite crossed leaves and dense groups at the waterline. Use the regional guide for leaf size and the 2016 bank photo for visible gaps. Local density and patch boundaries remain inferred. [River inventory](https://www.alice.cnptia.embrapa.br/handle/doc/1174266) · [Field morphology, Fig. 1–6](https://www.imasul.ms.gov.br/wp-content/uploads/2025/02/33-Manejo_de_Gomphrena_elegans.pdf#page=55) · [Regional flora](https://ecoa.org.br/wp-content/uploads/2016/12/Nos-Jardins-Submersos-da-Bodoquena.pdf#page=35) · [2016 bank photo](https://commons.wikimedia.org/wiki/File:Rio_Sucuri_Bonito_MS_2.jpg) |
| Inland alkali transitions #2226 / #2228 | Use Lekhubu's field tree measurements for baobab stature and the lower vegetation limit at the exposed pan. In Hortobágy, the regional transects separate low sward from wetter meadows. The grazed-plot surveys distinguish short perennial grasses, forbs and exposed ground after disturbance. The Sentinel-2 windows constrain broad cover distribution at 10 m. Pan wetness and the species mixture at the camera stations remain uncertain. [Lekhubu tree measurements](https://doi.org/10.3112/erdkunde.2017.01.02) · [Sua Pan vegetation limit](https://doi.org/10.1016/j.quaint.2011.02.040) · [Hortobágy transects](https://doi.org/10.1016/j.gecco.2024.e03132) · [Grazed-plot surveys](https://doi.org/10.1002/ldr.4314) · [Sentinel-2 observation](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2B_34TET_20180505_0_L2A) |
| African baobab #2063 | Use Slotta et al.'s Table 1 for Lekhubu stem positions, girths and photo-estimated heights. The dated photo and regional flora guide the swollen, irregular bole, stout forks and open dry-season crown. The identification in the survey is tentative. Branch geometry and wet-season leaf density are inferred. [Slotta et al.](https://doi.org/10.3112/erdkunde.2017.01.02) · [Kew accepted name](https://powo.science.kew.org/taxon/558628-1) · [SANBI flora](https://pza.sanbi.org/adansonia-digitata) · [May 2008 photograph](https://commons.wikimedia.org/wiki/File:KubuIsland_02.jpg) |
| Seasonal grass and scrub on Lekhubu granite #2228 | Use the field description and dated photograph for patchy cured grass and low shrubs in shallow soil. The Sua Pan flora, Botswana herbarium material and SANBI morphology support regional tussock and shrub recipes. Local species fractions and placement are inferred. [Habitat and plant forms](vegetation/2017-lekhubu-grass.md) |
| Sua Pan evaporites and weathered granite #2229 | Use the terrestrial laser scans to set salt-ridge relief and polygon scale. Two 2023 Sentinel-2 scenes constrain exposed salt around the granite promontory. The 2009 ground photo shows shallow tyre wear interleaved with intact crust. Use it for wear distribution and infer the axes from the GPS station and viewing direction. Exact rut shape, historical water levels and local reflectance remain uncertain. [Nield et al.](https://doi.org/10.1002/esp.3860) · [Riedel et al.](https://doi.org/10.1016/j.quaint.2011.02.040) · [September Sentinel-2](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2B_35KLS_20230909_0_L2A) · [October Sentinel-2](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2B_35KLS_20231019_0_L2A) · [October 2009 photograph](https://commons.wikimedia.org/wiki/File:Kubu_Island_In_The_Salt_Flats_(190899107).jpeg) |
| Argan woodland mineral soil #2229 | Use SoilGrids texture and coarse fragments to select the regional clay loam. Sentinel-2 surface reflectance bounds its colour at the Essaouira development site. Use exposed clods in the field photo to guide relief at gravel scale and pigment variation at finer scales. Check their balance at grazing view angles. Satellite bands sample mixtures of soil, dry plants and shadow. [Copernicus product specification](https://sentinels.copernicus.eu/documents/d/sentinel/sentinel-2-products-specification-document-15_1#page=433) · [Source scenes and field photo](../../lib/tests/fixtures/vegetation/development.json) · [SoilGrids](https://docs.isric.org/globaldata/soilgrids/) |
| Ochre road shoulders #2229 / #2209 | Footage of the Ounagha–Essaouira corridor shows a distinct paved edge beside pale mineral shoulders. Use compacted local aggregate between exposed soil and the edge of the fitted pavement. The camera segment and precise shoulder dimensions at the fixture remain unresolved. [Corridor footage](https://www.youtube.com/watch?v=xfTP0l4715M) · [Regional construction photographs](https://makyol.com.tr/en/projects/marrakech-agadir-motorway-construction-of-rn8-chichaoua-section) |
| Mount St. Helens regrowth #2063 / #2228 | Birchfield's permanent plots support a young conifer cohort around Mount St. Helens. Use the Johnston Ridge photographs and canopy window to constrain local stature and patch structure. Species proportions from the Pumice Plain and individual stem locations remain uncertain on the ridge. [Birchfield, 2011](https://hdl.handle.net/2376/102531) · [USFS disturbance zones and recovery](https://www.fs.usda.gov/pnw/pubs/science-update-19.pdf#page=3) |
| Mount St. Helens deadwood #2228 | Use the Johnston Ridge photos for short, stripped stumps and the 1980 disturbance record for presence. Figure 37 documents weathered trunks lying nearly parallel to the ridge along the western Boundary Trail. Fit their underside to the USGS 3DEP ground. Positions, lengths, diameters and densities remain inferred. [Mount St. Helens Science and Learning Center](https://www.mshslc.org/gallery/lateral-blast/) · [USGS field guide, Fig. 37](https://pubs.usgs.gov/sir/2017/5022/f/sir20175022f_.pdf#page=56) |
| Mount St. Helens low vegetation #2228 | Use aligned NAIP and CHMv2 windows to separate assessed low cover from taller vegetation and shadow. Documented early colonists justify a generic mixture of grasses and broadleaf herbs. The local photographs constrain appearance. Species and exact 2016 fractions remain inferred. [USFS succession studies](https://www.fs.usda.gov/pnw/pubs/science-update-19.pdf#page=3) · [Permanent vegetation plots](https://doi.org/10.1890/09-2357.1) |
| Global seasonal context #2226 / #2227 | NASA's [Blue Marble monthly composites](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-map/) support checks of broad vegetation patterns and the timing of greening and snow cover. The 2004 imagery resolves up to 500 m per pixel. Use finer land-cover sources for local fractions and dated site imagery for colour calibration. The [topography and bathymetry version](https://science.nasa.gov/earth/earth-observatory/blue-marble-next-generation/base-topography-bathymetry/) includes relief shading. |
| Root-zone weather normals #2227 | Use NASA POWER MERRA-2 monthly precipitation and temperatures from 2001–2020 for a recurring soil water balance and seasonal curing. Estimate evaporative demand with the FAO-56 Hargreaves approximation. The 0.5° by 0.625° grid gives regional climate. Infer local storage, exposure and drainage from the support. [NASA POWER data and attribution](https://power.larc.nasa.gov/docs/services/aws/) · [Data licence](https://nasa-power.s3.us-west-2.amazonaws.com/LICENSE.txt) · [FAO-56 meteorological methods](https://www.fao.org/4/X0490e/x0490e07.htm) |
| Weather reference height #2227 | Use the matching MERRA-2 surface geopotential to adjust monthly temperature and its contribution to evaporative demand for local terrain elevation. A representative lapse rate approximates the height effect. Unresolved inversions and local precipitation remain uncertain. [MERRA-2 constant model parameters](https://doi.org/10.5067/ME5QX6Q5IGGU) |
| Dry-summer montane woodland #2227 | Use measured extraction of stored water from weathered rock to inform representative deep-root uptake in seasonal woodland. The study is one granitic site and does not give a global rooting depth or a map of available storage. [Hubbert et al.](vegetation/forests/2001-hubbert-bedrock-water.pdf) · [Primary source](https://research.fs.usda.gov/treesearch/43408) |
| Forest and grassland margins #2227 | Use the Chirinda transects to consider soil depth, moisture and slope together when inferring forest establishment. Local geology and fire also affect the observed boundary. Probe radii and anchorage response are procedural estimates. [Mapaure (2012)](https://academicjournals.org/journal/IJBC/article-abstract/24DFF7E10462) |
| Montane forest and grassland mosaics #2227 | Use the Western Ghats study to check whether the generated woodland favours suitable valleys over exposed crests across several scales. The relationships vary with elevation, climate and aspect. Use the observations for acceptance of the predicted contrasts. [Das et al. (2015)](vegetation/forests/2015-das-western-ghats-forest-grassland.pdf) · [Primary source](https://doi.org/10.1371/journal.pone.0130566) |
| Open-ground bunchgrasses #2228 | Use GrassBase descriptions and the Mount Nimba voucher to check the height, tuft form and raised seed heads of open-ground grasses. The generic growth form has an inferred share from heat, water uptake, rooting and canopy light. Exact taxa and seed-head abundance need separate regional evidence. [Kew, GrassBase description](https://powo.science.kew.org/taxon/urn%3Alsid%3Aipni.org%3Anames%3A407613-1/general-information) · [MNHN specimen P01069723](https://science.mnhn.fr/institution/mnhn/collection/p/item/p01069723) |
| Front Range woody cover #2228 | Use archived USGS 3DEP first returns above the matching bare-earth grid for woody patch extent and stature at Garden of the Gods. Check vegetation against near-infrared imagery where shadow hides it in RGB. The park restoration survey describes local oak and juniper communities. Steep terrain, individual stems and species require finer evidence. [3DEP point cloud](https://registry.opendata.aws/usgs-lidar/) · [El Paso point collection](https://usgs-lidar-public.s3.amazonaws.com/CO_Eastern_ElPaso_2018/ept.json) · [NAIP image record](https://planetarycomputer.microsoft.com/api/stac/v1/collections/naip/items/co_m_3810401_se_13_030_20231010_20240104) · [Park restoration survey](https://www.brucebyersconsulting.com/wp-content/uploads/2011/08/Garden-of-the-Gods-Restoration-Report-2000.pdf#page=43) |
| Fractional coastal cover #2227 / #2228 | Digital Earth Australia estimates green vegetation, non-green vegetation and exposed ground within 30 m Landsat pixels. Use clear land samples and the unmixing residual to guide coarse scrub openings, then generate individual shrubs procedurally. A bare fraction can include soil, sand or rock. [DEA Fractional Cover](https://knowledge.dea.ga.gov.au/data/product/dea-fractional-cover-landsat/) · [Screening and interpretation](https://knowledge.dea.ga.gov.au/notebooks/DEA_products/DEA_Fractional_Cover/) |
| Wilsons Promontory granite #2229, #2357 | Use mapped rocky shore to bound exposed granite platforms and detached blocks. Local geological observations describe rounded tors, detached slabs and sheet joints. The dated close photograph shows orange crust above the darker wash zone. The coarse habitat map constrains the exposure envelope. Individual faces, block dimensions and crust patterns are inferred. [Victoria EVC map](https://discover.data.vic.gov.au/dataset/native-vegetation-modelled-2005-ecological-vegetation-classes-with-bioregional-conservation-sta) · [CRC LEME field observations](https://crcleme.org.au/Educ/rgg/6-squeaky_beach/) · [Marine park geology](https://www.parks.vic.gov.au/-/media/project/pv/main/parks/documents/get-into-nature/conservation-and-science/technical-series/pvts-111-hydroacoustic-mapping-of-wilsons-promontory-marine-national-park.pdf#page=65) · [2019 photograph](https://commons.wikimedia.org/wiki/File:Orange_rocks_at_Squeaky_Beach,_Wilsons_Promontory.jpg) |
| Wilsons Promontory headland relief #2699 | Use the Geoscience Australia bare-earth lidar for the parent ridges and banks at Squeaky Beach. Use the geomorphology survey for the scale of sheet and vertical joints on the exposed granite. Their local positions, orientations and openings are inferred. The fitted shoreline and mean-sea-level scenario supply the water contact. [Dataset](https://doi.org/10.26186/89644) · [Jointing and application](terrain/2014-kennedy-wilsons-promontory.md) |
| Lekhubu jointed granite and grus #2357 / #2229 | Use the mapped eastern granite envelope for placement. The geological account and dated photograph guide joint-bounded slabs, weathered fragments and shallow soil pockets. Regional analogue studies guide the residual gravel at soil contacts. Individual joints, clasts and sediment grading remain inferred. [Geology, weathering and photograph](terrain/2023-schmidt-makgadikgadi-granite.md) |
| Huelgoat terrain and rounded granite #2699 / #2357 | Use the 5 m IGN RGE ALTI grid for the slopes below the cave trail and the 2024 IGN orthophoto for the plan extent of visible blocks. IGN records aerial image correlation for this window. The geological account and 2008 ground photograph guide rounding and exposed relief. Individual treads, block heights, burial and overhangs remain inferred. [IGN terrain model](https://geobretagne.fr/geonetwork/srv/api/records/IGNF_RGE-ALTI) · [IGN orthophotography](https://geobretagne.fr/geonetwork/srv/api/records/IGNF_BD-ORTHO) · [Geopark Armorique](https://www.geopark-armorique.fr/chaos-et-foret-dhuelgoat/) · [Ground photograph](https://commons.wikimedia.org/wiki/File:Huelgoat_-_pr%C3%A8s_de_la_grotte_du_diable.JPG) |
| Huelgoat cave entries #2357 / #2210 | Use the BRGM inventory to separate the main entrance from Trou à Chop ic. The mapped stair axis locates the main approach. Freshokinesta's photograph shows the stair descent between rock faces. GaMip's geotagged interior image shows a separate southwestern vantage and constrains the overhead contact and open joints. The camera poses, section heights and hidden block contacts require local registration. [BRGM inventory](https://infoterre.brgm.fr/rapports/RP-58122-FR.pdf#page=78) · [Mapped stairs](https://www.openstreetmap.org/way/837057439) · [Stair photograph](https://commons.wikimedia.org/wiki/File:Huelgoat_15.jpg) · [Southwest rock aperture](https://commons.wikimedia.org/wiki/File:Huelgoat_-_dans_l%27entr%C3%A9e_de_la_grotte_du_diable.JPG) |
| Moss on sheltered stone #2228 | Use the Huelgoat inventory for humid granite woodland and the dated ground photograph for the spacing and profile of moss mats, crusts and exposed faces. The habitat guide supports shade, moisture and substrate as placement inputs. The bryological species account illustrates extensive mats on hard supports. Colony height, extent and species at the site remain inferred. [Huelgoat inventory](https://inpn.mnhn.fr/docs/ZNIEFF/znieffpdf/530002094.pdf) · [Bryophyte microhabitats](https://www.anbg.gov.au/bryophyte/ecology-habitats-micro.html) · [Hypnum cupressiforme](https://www.bibsbryology.org/learning/species-finder/hypnum-cupressiforme/) |
| Aokigahara conifers and moss #2063, #2228 | [Tohyama's forest transects, botanical morphology and habitat photographs](vegetation/botany/1965-tohyama-fuji-lava-forest.md) inform hinoki and hemlock heights, foliage form and patchy moss in sheltered woodland. The transects cover two small plots. Individual trees and moss colonies across the mapped lava flow are inferred. |
| Materials and lighting #1962 / #1965 | [Frostbite PBR](lighting/siggraph/2014-frostbite-pbr-course-notes.pdf), [Surface Gradients](materials/jcgt/2020-surface-gradient-bump-mapping.pdf), [Clustered Shading](lighting/hpg/2012-clustered-shading.pdf), [sun and contact shadows](lighting/established-lighting.md) |
| Wet shoreline materials #2229 / #2358 | Soil and beach measurements show how moisture lowers reflectance. Quartz sand has limited contrast in visible light. Use these results to guide a gradual material response. The wetting width, colour change and roughness of individual shore soils require local evidence. [Lobell and Asner](https://doi.org/10.2136/sssaj2002.7220) · [Nolet et al., CC BY](materials/2014-nolet-coastal-sand-moisture.pdf) · [Publication](https://doi.org/10.1371/journal.pone.0112151) |
| Architecture and vegetation #2210 / #1964 / #1963 / #1961 | [Generator methods and research gaps](procedural/outshine-generation.md), [transport references](transport/README.md) |
| Terrain, substrate and growth #2225 / #2227 / #2228 / #2229 | [Outshine layers and interfaces](procedural/outshine-generation.md#surface-and-vegetation-layers), [surface sampling and growth](#surface-sampling-and-growth) |
| Seasonal open grass #2228 | [Li and Guo](vegetation/ecography/2012-li-guo-mixed-prairie-phenology.pdf) constrain green-up and senescence in Canadian mixed prairie. [Caesariantika et al.](https://doi.org/10.3759/tropics.20.45) describe the monsoon calendar and contrasting open and woody plots at Bekol. Use these sources for seasonal timing. Grass cover, reflectance and historical moisture at individual stations remain inferred. [Prairie study publication](https://doi.org/10.3390/rs4010120) |
| Temperate deciduous crown season #2228 | Peaucelle et al. describe how background climate governs spatial variation in spring unfolding. Gill et al. describe changes in the influence of temperature and photoperiod on northern autumn senescence. Use the studies to bound the calendar prior for ordinary deciduous crowns. Local leaf-out dates, actual annual weather and autumn pigment changes require separate evidence. [Peaucelle et al., archived PDF](vegetation/forests/2019-peaucelle-spring-phenology.pdf) · [Publication](https://doi.org/10.1038/s41467-019-13365-1) · [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) · [Gill et al.](https://doi.org/10.1093/aob/mcv055) |
| Rocky Mountain aspen and spruce–fir #2063 / #2227 | LANDFIRE Existing Vegetation Type gives the 30 m stand classes. USDA Silvics describes upright stems, leaf and bark characteristics, and conifer associations. The 2023 map constrains the stand mosaic as a proxy for the photographed years. Stem locations, local heights, spruce-to-fir proportions and annual leaf-out and leaf-drop dates remain inferred. [LANDFIRE EVT](https://www.landfire.gov/vegetation/evt) · [Quaking aspen](https://research.fs.usda.gov/silvics/quaking-aspen) · [Engelmann spruce](https://research.fs.usda.gov/silvics/engelmann-spruce) |
| German forest composition and canopy loss #2227 / #2228 / #2229 | DLR's 10 m dominant tree groups guide procedural crowns and their filtered foliage materials. The monthly change layer and confidence mask identify sustained losses for dated views. The 2022 map is a composition proxy for earlier scenes. Heights, surviving stems and the rate of recovery remain inferred. [Tree groups](https://a.geoservice.dlr.de/web/datasets/treespecies_de_2022) · [Monthly canopy loss](https://download.geoservice.dlr.de/FCCL/files/README.txt) |
| West Coast strandveld flowers #2063 / #2228 | The [2018 SANBI vegetation map](https://metadata.sanbi.org/srv/api/records/c6aa4ee1-8f13-49d1-980d-2b74cad4b77b) bounds potential granite and limestone strandveld. [SANParks](https://www.sanparks.org/parks/west-coast/explore/fauna-flora/vegetation) identifies local habitats and flowering seasons. Use the botanical descriptions for the contrasting growth forms and flower proportions. Local flower density and individual plant positions are inferred. [Elandsvy morphology](https://pza.sanbi.org/carpobrotus-acinaciformis) · [Rain daisy morphology](https://pza.sanbi.org/dimorphotheca-pluvialis) · [Rain daisy floral characters](https://www.worldfloraonline.org/taxon/wfo-0000127997) |
| Water and weather #1966 / #1967 / #2358 | [Waves and water optics](water/game-water-rendering.md), [atmosphere](atmosphere/egsr/2020-production-ready-atmosphere.pdf), [clouds](clouds/siggraph/2015-horizon-volumetric-cloudscapes.pdf) |
| Dated cloud altitude #2226 | Use nearby ASOS observations of temperature and dew point to estimate the condensation altitude for a photographed overcast replay. Compare the reported cloud cover and the photograph before selecting a preset. Airport observations constrain regional conditions and leave local cloud geometry unresolved. [Iowa Environmental Mesonet ASOS archive](https://mesonet.agron.iastate.edu/request/download.phtml) |
| Focused sunlight under water #2358 | Gege separates the refracted solar path from diffuse downwelling. This guides depth-dependent caustic contrast using a flat mean interface. [Water optics](water/game-water-rendering.md#water-clarity-and-the-interface) · [Gege, 2012](https://elib.dlr.de/75266/1/Gege_2012_Ed.pdf#page=2) |
| Ichetucknee spring clarity #2226 / #2358 | The 2018 survey bounds horizontal visibility at Blue Hole Spring. Use it to constrain the spring run's beam attenuation through a contrast assumption. The report gives no spectral coefficients for the photographed station. [Florida Springs Institute, figure 25](https://floridaspringsinstitute.org/wp-content/uploads/2020/03/SFR_Phase2_Quarter1_Final.pdf#page=34) |
| Spring and littoral habitat #2226 / #2358 / #2359 | Use the park and reserve records to distinguish exposed lacustrine chalk, clear spring runs with submerged macrophytes, cold spring pools with bryophytes and extensive emergent totora. The records constrain habitat and material selection. Local bed heights and plant densities require finer observations. [Zelenci](https://www.tnp.si/en/visiting-park/landmaks/zelenci/) · [Ichetucknee](https://www.floridastateparks.org/learn/springs-ichetucknee) · [Te Waikoropupū](https://www.tasman.govt.nz/my-region/environment/environmental-management/water/water-management/freshwater-management-units-2/takaka-fmu/te-waikoropupu-springs-wco-information-and-data) · [Titicaca](https://www.gob.pe/institucion/sernanp/informes-publicaciones/1749491-reserva-nacional-del-titicaca) |
| Coastal bathymetry #2226 / #2358 | [Lebrec et al.](water/2021-north-west-shelf-bathymetry.pdf) and [AusSeabed](https://doi.org/10.26186/144600) supply coastal bed elevations. The native 10 m crop supports North Turquoise Bay review. [Kobryn et al.](water/2013-ningaloo-benthic-habitats.pdf) document Ningaloo sand, reef and vegetation. |
| Shallow sediment relief #2699 | [Hanes et al., USGS report text and figures](water/2007-usgs-sax04-bedforms-excerpt.pdf) describe measured ripple height, spacing and orientation in coastal sand. [Becker et al.](https://doi.org/10.1029/2005JC003451) describe shore-parallel relief in a shallow sandy pocket beach. Both inform the scale and direction of inferred detail where local soundings are missing. [Complete USGS report](https://pubs.usgs.gov/of/2007/1232/of-2007-1232.pdf) |
| Quartz sand at the waterline #2229 | A measured Ottawa quartz spectrum provides a dry reflectance prior. Laboratory measurements of wet quartz give a wetting scale. The common recipe transfers to mapped shores and adjoining inferred beds. Site grain mineralogy and measured RGB remain unresolved. [USGS GDS74](https://pubs.usgs.gov/of/2003/ofr-03-395/DESCRIPT/M/quartz_gds74.html) · [Kühl and Jørgensen, 1994](https://doi.org/10.4319/lo.1994.39.6.1368) |
| Australian intertidal support #2358 | Geoscience Australia supplies an annual shoreline at modelled mean sea level and exposed intertidal elevations. Use the shoreline to fit the shared water contact at Squeaky Beach and the elevation window to constrain its shallow bed. The products describe a yearly shoreline and a multi-year elevation epoch. Instantaneous tides, centimetre-scale swash and deeper bathymetry require separate evidence. [DEA Coastlines](https://knowledge.dea.ga.gov.au/data/product/dea-coastlines/) · [DEA Intertidal](https://knowledge.dea.ga.gov.au/data/product/dea-intertidal/) |
| Leonard Bay shoreface #2358 / #2699 | Use numeric samples from Victoria's 5 m bathymetry to set the submerged bar and constrain the continuation from the first wet sounding to the DEA waterline. Surf-zone gaps and the nominal alignment of AHD zero with local mean sea level limit the precision of the shallowest depths. [CoastKit bathymetry](https://biod-gis.mapshare.vic.gov.au/arcgis/rest/services/CoastKit/Bathymetry/MapServer/15) · [Australian Height Datum](https://www.ga.gov.au/scientific-topics/positioning-navigation/positioning-australia/geodesy/ahdgm/ahd) |
| Sandy beach swash #2358 | Deng et al. (2022) compare runup, water depth and recession over laboratory beaches with different slopes. Use the observed progression to guide a bounded film on the fitted terrain. SWAN describes dissipation from breaking and bottom friction in shallow water and motivates depth-dependent short-wave damping beside the film. Site tide, wave period and runup require local evidence. [CC BY excerpt, pp. 1, 8–9](water/2022-deng-bore-driven-swash-excerpt.pdf) · [Publication](https://doi.org/10.3389/fmars.2022.956379) · [SWAN shallow-water physics](https://swanmodel.sourceforge.io/settings/settings.htm) |
| Carbonate seabed #2226 / #2229 | [AusBathyTopo](https://doi.org/10.4225/25/5a207b36022d2) provides elevations. [GBR10](https://researchdata.edu.au/great-barrier-reef-gbrmp-benthic/2294994) maps sand, rubble and hard substrate at Heron Reef. [Reflectance spectra](https://doi.org/10.1594/PANGAEA.804589), [CIE 1931](https://doi.org/10.25039/CIE.DS.xvudnb9b) and [D65](https://doi.org/10.25039/CIE.DS.hjfjmt59) support linear RGB conversion for sand and algae. [Georeferenced photographs](https://doi.org/10.1594/PANGAEA.792619) show transitions. |
| Lake bathymetry #2226 / #2358 | [Alberta Geological Survey bed grid](https://ags.aer.ca/publications/all-publications/dig-2008-0470) from digitized contours and [Canadian stage history](https://wateroffice.ec.gc.ca/report/data_availability_e.html?parameter_type=Level&station=05BD003&type=historical) support above- and below-water views at Lake Minnewanka. [Gauge datum](https://wateroffice.ec.gc.ca/report/datum_faq_e.html) |
| Brackish water #2226 / #2358 | [Oreihaka](water/2001-oreihaka-lake-tegano.md) provides historic mean Secchi depth at Lake Te Nggano. The World Heritage nomination describes shoreline limestone and central basin mud. |
| Tidal margins #2226 / #2358 / #2359 | Inventories establish the extent of marsh, intertidal flats and barrier sand. Use dated imagery for exposed substrate and cover. At Mont Saint-Michel, DYNALIT lidar establishes surveyed ground in IGN69. SHOM's Saint-Malo gauge provides a regional stage proxy. The local tide, submerged depths and exact aquatic cover remain unresolved. [Notsuke Ramsar inventory](https://rsis.ramsar.org/RISapp/files/RISrep/JP1552RIS_2406_en.pdf) · [Mont Saint-Michel Ramsar inventory](https://inpn.mnhn.fr/docs/espacesProteges/ramsar/FR720000919931208.pdf) · [DYNALIT survey](https://doi.org/10.12770/8d6d9239-ad6b-498a-bf19-9909aa3a6a4a) · [SHOM gauge](https://services.data.shom.fr/maregraphie/service/completetidegauge/410) · [Laguna de Rocha monitoring](https://www.ambiente.gub.uy/oan/snap/laguna-de-rocha/) |
| Rocky river drops #2226 / #2358 / #2699 | The geotope and park records establish the form and scale of river steps and confined channels. Kelloff's two Kaieteur plots constrain stem-size distribution and composition for plateau forest. Use the plots alongside dated views to distinguish the wooded plateau from exposed sandstone and the splash basin. Water levels, narrow bed profiles and vegetation at the cliff face require site evidence. [Rheinfall geotope](https://data.geo.admin.ch/ch.swisstopo.geologie-geotope/PDF/geotope-CH_039.pdf) · [Huka Falls channel](https://www.doc.govt.nz/parks-and-recreation/places-to-go/central-north-island/places/taupo-area/things-to-do/huka-falls-lookout-walk/) · [Kaieteur field study](vegetation/forests/2008-kelloff-kaieteur-riparian-forest.pdf) · [Smithsonian source](https://naturalhistory.si.edu/sites/default/files/media/file/kaieteurnatlparkguyana.pdf) |
| Ground cover on rock and timber #2226 / #2228 / #2229 / #2357 | Use the Huelgoat inventory for moss and fern habitat on humid granite, the Bear Rocks preserve description for exposed sandstone among heath, and CONAF's Chiloé inventory for the wooded tepual. Compare bark, rock, litter and built surfaces with dated views. The records establish habitat and parent material. Patch boundaries, attachment strength and local species counts require finer observations. [Huelgoat inventory](https://inpn.mnhn.fr/docs/ZNIEFF/znieffpdf/530002094.pdf) · [Bear Rocks Preserve](https://www.nature.org/en-us/get-involved/how-to-help/places-we-protect/bear-rocks-preserve/) · [CONAF, Chiloé](https://www.conaf.cl/parque_nacionales/parque-nacional-chiloe/) |
| Bear Rocks plateau rim #2699 | Use the USGS 3DEP bare-earth elevation window to fit the escarpment, rock shelves and trail grades at Bear Rocks. Dated views constrain exposed sandstone and heath. The elevation surface describes the height of the terrain. Individual block faces, overhangs and material boundaries require separate observations. [USGS 3DEP data](https://www.usgs.gov/3dep-product-news) · [Bear Rocks Preserve](https://www.nature.org/en-us/get-involved/how-to-help/places-we-protect/bear-rocks-preserve/) |
| Bear Rocks sandstone exposure #2229 | Use the NPS description of flat-lying sandstone to select the substrate. Persistent pale patches in two orthophotos locate the exposed ledges. Apply procedural mineral grain, weathering and crust over the fitted relief. Infer exposed ground conservatively near shadows, heath shrubs and pale roads. The imagery constrains coverage and leaves physical reflectance and hidden rock dimensions unmeasured. [NPS excerpt](terrain/2020-nps-bear-rocks-natural-landmark-excerpt.pdf) · [NPS brief](https://home.nps.gov/subjects/policy/upload/NNL_Proposals_September_2020_Mtg.pdf#page=1) · [NAIP 2011](https://services.wvgis.wvu.edu/arcgis/rest/services/Imagery_BaseMaps_EarthCover/wv_imagery_NAIP_2011_1m/MapServer) · [NAIP 2022](https://services.wvgis.wvu.edu/arcgis/rest/services/Imagery_BaseMaps_EarthCover/wv_imagery_NAIP_2022_60cm/MapServer) |
| Bear Rocks detached slabs #2357 | Use USGS/FEMA returns and dated ground photos to calibrate slab dimensions, the distribution of bedding angles, exposed relief and gap sizes. The sources leave buried sides and small cracks uncertain. [USGS point-cloud project](https://usgs-lidar-public.s3.amazonaws.com/WV_FEMAHQ_B3_2018/ept.json) · [November 2010 ground photo](https://commons.wikimedia.org/wiki/File:FlagFormedRedSpruceDollySodsWilderness.JPG) |
| Central Appalachian heath barrens #2228 | Use the 30 m West Virginia habitat map to locate upland grass and shrub barrens. The agency inventory distinguishes low deciduous heath from taller evergreen stands and wet shrubland. At the plateau rim, dated aerial and ground images refine the mapped boundary. The habitat class constrains the mixture and leaves individual shrub positions and seasonal cover inferred. [WVDNR inventory](vegetation/2020-wvdnr-heath-barrens.pdf) · [Inventory source](https://wvdnr.gov/wp-content/uploads/2021/07/Wild-Vegetation-of-West-Virginia-Heath-Barrens.pdf) · [Habitat map](https://wvgis.wvu.edu/data/dataset.php?ID=465) · [Lowbush blueberry morphology](https://biorepo.neonscience.org/portal/taxa/index.php?taxauthid=1&taxon=14233) |
| Wind-exposed red spruce #2228 | Use red spruce silvics to calibrate habitat suitability. The Dolly Sods account and dated photo guide the low, wind-pruned branch whorls and the lee-side crown. Use orthophotos and height above bare earth to estimate crown size, spacing and cover statistics. Individual wind exposure remains uncertain. [USDA Forest Service](https://research.fs.usda.gov/silvics/red-spruce) · [West Virginia Encyclopedia](https://www.wvencyclopedia.org/entries/1885) · [November 2010 ground photo](https://commons.wikimedia.org/wiki/File:FlagFormedRedSpruceDollySodsWilderness.JPG) |
| Otway tree ferns #2063 / #2228 | Use the Otway flora for co-occurring soft and rough tree ferns in wet forest. The species profiles constrain the root-clad trunk, persistent stipe bases and dark divided fronds of *Dicksonia antarctica*. Dated Melba Gully photos guide crown height and overlap beside the path. Individual species identities and stem positions in the photos are unresolved. [Otway Range flora](https://vicflora.rbg.vic.gov.au/pages/otway-range) · [Kew species profile](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:17082540-1/general-information) · [PlantNET morphology](https://plantnet.rbgsyd.nsw.gov.au/cgi-bin/NSWfl.pl?page=nswfl&lvl=sp&name=Dicksonia~antarctica) |
| Lake and lagoon optics #2226 / #2358 / #2359 | [Ojdanič et al.](water/2023-bohinj-littoral-macrophytes.pdf) report a measured 9.2 m Secchi depth at Lake Bohinj and survey macrophytes across 28 shore transects. [Domingues and Barbosa](water/2023-ria-formosa-light-attenuation.pdf) give a 0.4 m⁻¹ example of diffuse attenuation in Ria Formosa. Outshine uses these as optical priors. RGB coefficients, the photographed tide and the local bed remain inferred. [Bohinj DOI](https://doi.org/10.3390/d15111115) · [Ria Formosa DOI](https://doi.org/10.3390/w15162966) |
| Clear perched lakes #2226 / #2358 / #2359 | Hadwen et al. supply the historical clarity prior for Boorangoora. Yule records sand, litter along the margin and *Lepironia* at the surveyed shore. Use the field survey to check the distinction between open sand and vegetated margins. Camera-date clarity, spectral attenuation and nearshore bathymetry remain unresolved. [Hadwen et al., 2004, Table 5](https://research-repository.griffith.edu.au/bitstreams/937d00c4-a9a9-4e83-9365-84daddd9318d/download#page=27) · [Yule, 2019 survey, Table 1](https://finia.org.au/wp-content/uploads/2020/08/kgari-wetland-survey-nov-2019-report.pdf#page=7) |
| Glacial lake bathymetry #2226 / #2358 | The January 2019 reconnaissance gives separate basin depths for Chinancocha and Orconcocha from the 2014 national inventory. Use the lower basin figure as context for Chinancocha. The report leaves the local littoral profile and camera-date level unresolved. [INAIGEM reconnaissance, p. 2](https://sigrid.cenepred.gob.pe/sigridv3/documento/14896/descargar#page=2) |
| Aquatic vegetation #2359 | [Asperner See, Tampa Bay and Lake Malawi](water/game-water-rendering.md#water-clarity-and-the-interface) cover depth zones, floating leaves, reed beds, seagrass and periphyton. The Mitande transect illustrates shallow rock, sand and sparse macrophytes. [California, Actaeon Island, Rocky Bay and Kau Point](water/game-water-rendering.md#giant-kelp-on-mapped-reefs) cover frond structure, reef attachment and depth limits, including shallow rocky habitat and grazed gaps in Wellington Harbour. [Hoppe](https://hhoppe.com/proj/svdlod/) gives screen-error geomorphs. |
| Lake Titicaca totora #2359 | Collot and colleagues distinguish tall emergent totora from shallower and deeper submerged communities. Their transects constrain root depth and its variation with lake level. The Chucuito plots give culm dimensions and stand density as morphology guides. Puno–Chucuito interviews place seasonal yellowing in May and June for many respondents. The field records inform the mixture of green and yellow culms. Their proportion at the replay station, local bed and shoot density remain inferred. [Collot et al.](https://horizon.documentation.ird.fr/exl-doc/pleins_textes/cahiers/hydrob-trop/15484.pdf#page=1) · [Water-level comparison](https://horizon.documentation.ird.fr/exl-doc/pleins_textes/divers15-08/37968.pdf#page=278) · [Casas Yupanqui](https://repositorio.unap.edu.pe/handle/20.500.14082/20671) · [ALT phenology, §4.1.3](https://alt-perubolivia.org/wp-content/uploads/2023/09/19_Perturbacion_Totora.pdf#page=20) · [Kew taxonomy](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:229810-2) |
| Mediterranean seagrass #2359 | [Alga Bay, Calvi](water/game-water-rendering.md#water-clarity-and-the-interface) documents leaf dimensions, meadow extent and exposed rhizome mats on a surveyed seabed. |
| Shallow brown algae #2359 | Kau Bay field observations and the Kau Point shallow-marker photos guide patchy *Carpophyllum* below giant kelp. The NIWA guide gives frond and vesicle shape. The photographs identify recruits to genus and leave stand density unresolved. [Kau Point reference use](water/game-water-rendering.md#giant-kelp-on-mapped-reefs) · [WoRMS 373377](https://www.marinespecies.org/aphia.php?p=taxdetails&id=373377) |
| West African moist forest #2226 / #2063 / #2228 | [Wiafe](https://doi.org/10.11648/j.eeb.20160102.12) and [Pappoe et al.](https://ir.ucc.edu.gh/xmlui/bitstream/handle/123456789/5237/composition%20and%20stand%20structure%20of%20a%20tropical%20moist.pdf?sequence=1) provide stem size classes. The inventory bounds sapling abundance at plot scale. The [Kakum canopy walkway photo](https://commons.wikimedia.org/wiki/File:Canopy_walkway_at_Kakum_National_Park_2025.jpg) shows crown overlap and foliage layers. [WRI/Meta CHMv2](https://registry.opendata.aws/dataforgood-fb-forestsv2/) supports checks of canopy stature and continuity around the trail. [Addo-Fordjour and Rahmad](https://doi.org/10.1080/21513732.2015.1041159) distinguish climbing mechanisms and host trees. The [park inventory](https://reddsis.fcghana.org/admin/controller/consultations/2019%20-%20Kakum%20HIA%20-%20Implementation%20and%20Monitoring%20report.pdf#page=43) supports epiphytic ferns on trees. The [Kew flora](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:17038780-1/general-information) supplies the native range and strap-frond morphology of *Asplenium africanum*. |
| Turbid freshwater #2226 / #2358 / #2359 | [Lake Naivasha Ramsar sheet](https://rsis.ramsar.org/RISapp/files/RISrep/KE724RIS_2405_en.pdf) provides the Secchi range and describes transitions from riparian forest and papyrus to floating plants and open water. [Maina et al.](https://doi.org/10.1111/lre.12247) provide acoustic depth and level context. |
| Free-floating freshwater plants #2359 | The Naivasha field survey describes water hyacinth mat density and movement, including reaches towards Crescent Island. Sentinel-2 shows large mats in the western bay on 7 January 2025. Kew botanical descriptions give the rounded leaf dimensions and inflated petiole form. Use these sources for species presence, growth form and coverage context. Exact August occupancy and mat position are unresolved. [Mironga et al., §§3.1–3.3](https://isdsnet.com/ijds-v3n10-1.pdf#page=8) · [Copernicus Sentinel-2](https://eu-space.europa.eu/components/earth-observation-copernicus/image-of-the-day/water-hyacinth-plagues-lake-naivasha-kenya) · [Kew POWO](https://powo.science.kew.org/taxon/urn%3Alsid%3Aipni.org%3Anames%3A310928-2/general-information) |
| Floating canopy form #2359 | Richards and Lee measured light inside water hyacinth mats and found that the low red-to-far-red ratio induced long, thin petioles. Use local predicted density as a proxy for the change from spreading plants with inflated petioles to the narrower stalks of the crowded interior. Local spectra and density thresholds remain unmeasured. [Richards and Lee, 1986](https://doi.org/10.1002/j.1537-2197.1986.tb09705.x) |
| Rooted camalote #2359 | Use the Laguna Iberá survey for the occurrence of *Pontederia azurea*. Pantanal field measurements and the flora treatment guide the submerged stem, slender petioles and rounded raised leaves. The Secchi observations from Datilcito Lagoon provide regional context. Exact stand extent, bathymetry and water clarity at the camera remain unresolved. [Momo et al.](https://doi.org/10.1007/s10661-006-1078-5) · [Leandro et al.](https://doi.org/10.1590/0102-33062020abb0278) · [Flora of North America](https://efloras.org/florataxon.aspx?flora_id=1&taxon_id=220004607) · [Sabater et al.](https://doi.org/10.1590/0001-3765202220210965) |
| Emergent junco at Iberá #2359 | The field account describes *Schoenoplectus californicus* at the contact between marsh and open water, with a depth range of 0.3–1.5 m on sandy or sandy-silty beds. Figure 11 shows the stature and density of an Iberá stand. The plant descriptions guide the nearly bladeless culms and branched panicles. Exact western-shore occupancy and sediment are unresolved. [Neiff and Casco, §2.1.5 and Fig. 11](https://repositorio.unne.edu.ar/bitstream/handle/123456789/28242/RIUNNE_FACENA_CL_Neiff-Casco.pdf?isAllowed=y&sequence=1#page=10) · [Vascular Plants of Williamson County](https://w3.biosci.utexas.edu/prc/K12/pages/Schoenoplectus%20californicus.html) |
| Laguna Mayor marsh mosaic #2359 | The vegetation map distinguishes cattail stands, junco, and mixed saltgrass near the lagoon. Use the field account for stature and zonation and for the occurrence of *Paspalum vaginatum* with *Schoenoplectus americanus*. The floras guide the cattail spike gap, two-ranked saltgrass leaves and the low creeping paspalum mat with paired racemes. The map supports approximate community envelopes. The water stage, coverage and stand boundaries at the dated camera remain approximate. [Vegetation map](https://www.scielo.cl/pdf/gbot/v78n2/0717-6643-gbot-78-02-184.pdf#page=3) · [Habitat survey](https://www.scielo.org.pe/scielo.php?pid=S2413-32992018000200019&script=sci_arttext) · [Kew cattail morphology](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:836837-1/general-information) · [Kew saltgrass morphology](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:82343-2/general-information) · [Kew paspalum morphology](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:184742-2/general-information) |
| Iberá stage and bank fitting #2699 | INA supplies gauge readings for the replay date. The historical gauge-zero revision gives an approximate absolute stage to compare with the elevation-derived fallback. The current zero and its tie to the terrain datum remain unverified. The regional slope study characterizes the wetland plain and leaves the camera-scale bank profile unresolved. [INA series 6893](https://alerta.ina.gob.ar/pub/datos/datos&timeStart=2026-04-15&timeEnd=2026-04-18&seriesId=6893&format=json) · [Ferrati et al., p. 45](https://users.exa.unicen.edu.ar/~wetland/Wetland/publicaciones/Asociadas/La_Inundacion_silenciosa_castellano.PDF#page=45) · [Ferrati et al., 2005](https://www.sciencedirect.com/science/article/abs/pii/S0304380005000347) |
| Peat swamp and brackish marsh #2226 / #2359 | The Okefenokee habitat descriptions distinguish sphagnum rafts, rooted floating leaves, emergent vegetation and open water. The Ichkeul field survey distinguishes sheltered sago pondweed and tasselweed beds from the exposed, historically unvegetated center. Use these sources for the expected mix of supports and growth forms. Exact cover at the camera dates remains unresolved. [USFWS refuge plan, wetland habitats](https://www.fws.gov/sites/default/files/documents/Okefenokee_CCP.pdf#page=51) · [USGS vegetation association](https://data.usgs.gov/usnvc-explorer/unitDetails/856872) · [Casagranda and Boudouresque, 2007](https://doi.org/10.1127/1863-9135/2007/0168-0243) |
| Measurement #1956 / #1960 | [GPU timestamps and Python/GLSL comparisons](engine/profiling.md) |
| Sandbox and NPCs #1969 / #1978 | [Navigation, steering and physics](animation/autonomous-actors.md), [spatial audio](audio/bounded-spatial-audio.md) |
| Coordination #1971 | [Shared project and reference rules](../../AGENTS.md) |

World selection first reads small metadata for surrounding coverage. View,
movement and gameplay requirements determine which independently readable
products are needed. Parents remain until children cover the same region.
Track render, functional and simulation demand separately, including occluded
content that influences visible shadows or play.
[#10](https://github.com/Weichwolf/outshine/issues/10) · [#12](https://github.com/Weichwolf/outshine/issues/12) · [#915](https://github.com/Weichwolf/outshine/issues/915) · [#2](https://github.com/Weichwolf/outshine/issues/2)

Measure IO latency and batching, decoding, copies, shared bandwidth, physical
residency and GPU update work. Count shared pages once. Measure copy behavior
and peak memory directly. Account for compressed and unpacked data,
transitions, render targets and scratch storage. Budget demand before load
and decode. Prepared LODs then bound detail work while preserving coverage,
average light response and contacts. Record the execution configuration with
benchmark results.

## Core engine references

| Stage | Established method | Application and limits |
|---|---|---|
| Prepared spatial assets | [Unreal DDC, World Partition and HLOD](engine/unreal/prepared-assets.md) | Regenerable products, cells and prepared proxies. Persist accepted recipes and world decisions separately. |
| Demand before content IO | [Cesium Native Selection](engine/visibility-driven-demand.md#cesium-native-selection) | Hierarchy, screen-space error and parent coverage. Track material, interaction and simulation criteria separately. |
| Distant presentation | [Hierarchical Image Caching, LDI and Impostor Baker](geometry/image-based-distance.md) | Group images, valid view ranges, reuse and depth reprojection. Choose resolution, layers and refresh from visual impact and total cost. |
| Selection of resident draws | [GPU-Driven Rendering Pipelines 2015](geometry/siggraph/2015-gpu-driven-rendering-pipelines.pdf) | Instance and cluster selection, compaction and indirect submission on Metal and Vulkan. Measure earlier IO, decode and upload separately. |
| Moving heightfield and regional terrain joins | [Geometry Clipmaps 2004](terrain/siggraph/2004-geometry-clipmaps.pdf) | Nested grids inform shared sampling at regional tile edges. Toroidal reuse, bounded edge updates and coarse fallback apply to the native moving heightfield. |
| Terrain tessellation and LOD | [ROAM 1997](https://doi.org/10.1109/VISUAL.1997.663860) ([PDF](transport/visualization/1997-roaming-terrain.pdf)), [Terragen subdivision](https://docs.planetside.co.uk/wiki/Render_Subdiv_Settings), [Shewchuk 1996](https://www.cs.cmu.edu/~quake/tripaper/triangle0.html) ([PDF](terrain/1996-shewchuk-triangle.pdf)) | ROAM motivates compact triangles and testing error at finer scales before keeping a coarse mesh. Outshine's regional probes cover candidate edges. Terragen motivates adapting subdivision to displaced surfaces and matching shared edges. Shewchuk describes planar quality refinement and the limits imposed by acute input corners. Outshine also checks angles after displacement in 3D. |
| Drainage and slope relief | [Cordonnier et al. 2016](https://inria.hal.science/hal-01262376) ([PDF](terrain/2016-cordonnier-fluvial-erosion.pdf)), [Zhangye geological description](https://whc.unesco.org/en/tentativelists/6841/) | The stream graph motivates deriving nested runoff features from contributing area and slope. Outshine uses the fitted elevation as the starting surface and applies bounded incision. The Zhangye description supports contrasting rounded interfluves and incised gullies in soft sedimentary strata. |
| Slope substrate | [Roering et al. 1999](terrain/1999-roering-hillslope-transport.md) | Nonlinear sediment transport motivates gradual changes in substrate mix with slope and landform. Use a neutral mineral default and share the inferred rock and fragments with rooting and distant materials. The study concerns soil-mantled hillslopes. Local rock identity and mineral fractions remain inferred. |
| Exposed rock and fractures #2229 | [Eppes et al. 2024](https://doi.org/10.5194/esurf-12-35-2024) ([PDF, CC BY 4.0](terrain/2024-eppes-fracture-field-methods.pdf)) | Compare joint spacing, persistence, connectivity and weathering within coherent outcrop faces. Use the measurement categories to assess the neutral rock recipe. The field methods supply no universal dimensions or locations for procedural fractures. |
| Bedrock landform #2699 | [DiBiase, Rossi and Neely 2018](terrain/2018-dibiase-bedrock-relief.md) | Check relief on exposed faces at multiple scales and keep soil-mantled slopes as a control. The two study landscapes do not establish the fracture positions or relief amplitudes used by a worldwide procedural default. |
| Loose hillside debris #2357 | [Draebing et al. 2026](terrain/2026-draebing-alpine-talus.md) · [Giupponi et al. 2023](terrain/2023-giupponi-alpine-limestone-scree.pdf) | Use a broad size distribution and patchy exposure. The studies relate rockwall fractures to clast sizes and contrast active scree with stabilized, vegetated patches. Global defaults infer the exposed fraction from terrain. Local fracture spacing and transport history remain uncertain. |
| Physical appearance | [Frostbite PBR, Revision 3](lighting/siggraph/2014-frostbite-pbr-course-notes.pdf) | Material, lighting and camera units with reference comparisons. Remeasure pass and buffer costs. |
| Submerged sediment relief #2229 | [Sigg and Hadwiger, Fast Third-Order Texture Filtering](https://developer.nvidia.com/gpugems/gpugems2/part-iii-high-quality-rendering/chapter-20-fast-third-order-texture-filtering) | Reconstruct magnified texture heights with a cubic B-spline for continuous slopes. Blend back to mipmapped heights as the projected grain loses resolution. The filter addresses sampling artifacts. Grain scale and pigment still depend on field evidence. |

The sources establish methods. Reference acceptance uses current Python/GLSL
scenes and visual comparisons. Simulation, audio, scripting and persistence follow
their roadmap packages. [Source and figure review #1225](https://github.com/Weichwolf/outshine/issues/1225#issuecomment-6410933180)

## PDF library

Versioned PDFs are grouped by topic and venue under `doc/references/`.
Each entry identifies its source and any missing full text. Keep experiments
and measurements in their GitHub issues. The library contains references.
Code, surface assets and training datasets follow separate decisions.

[Vegetation #1](https://github.com/Weichwolf/outshine/issues/1) ·
[Transport #11](https://github.com/Weichwolf/outshine/issues/11) ·
[Roads and water #3](https://github.com/Weichwolf/outshine/issues/3) ·
[Terrain #13](https://github.com/Weichwolf/outshine/issues/13) ·
[Contacts #14](https://github.com/Weichwolf/outshine/issues/14)

## High relevance

- **Karbonattürme am Mono Lake**. Die geologische Geländeaufnahme des USGS
  und die Beschreibung des Schutzgebiets erklären den Übergang von
  trockenem, hellem Tufa zu flach überdecktem Sediment am alkalischen See.
  Die Pegelreihe ergänzt die historischen Uferbilder. Ein Vergleich mit
  Geländehöhen braucht den vertikalen Bezugsrahmen beider Quellen.
  [USGS, Geländeaufnahme](https://www.usgs.gov/volcanoes/long-valley-caldera/science/long-valley-caldera-field-guide-mono-lake) ·
  [California State Parks](https://www.parks.ca.gov/?page_id=514) ·
  [Monatliche Pegelreihe](https://www.monobasinresearch.org/data/levelmonthly.php)

- **Strudeltöpfe am Blyde–Treur-Zusammenfluss**. Der Bericht des südafrikanischen
  Department of Water and Sanitation ordnet die Kolke der Black Reef
  Quartzite Formation zu. Die datierten Nahbilder unterscheiden nassen,
  gewachsenen Fels von gerundeten, losen Blöcken. Die Aufnahmen stützen
  die Formen und den Kontakt an der Wasserlinie.
  [Hydrogeologischer Bericht](https://www.dws.gov.za/ghreport/reports/GH4169.pdf#page=44)

- **Vulkanischer Kratersee Kawah Ijen**. Die Lotungen beschreiben die
  Morphologie des stark sauren Sees. Die Sentinel-2-Aufnahme zeigt die
  türkisblaue Wasserfläche als großräumigen Farbvergleich. Kraterfotos
  ergänzen Maßstab, Felsoberfläche und lückigen Bewuchs. Farb- und
  Tiefenbelege stammen aus unterschiedlichen Jahren.
  [Akustische Bathymetrie](https://www.sciencedirect.com/science/article/pii/S037702730400068X) ·
  [Caudron et al., Vulkanübersicht, Auszug](terrain/2015-caudron-kawah-ijen-volcanic-activity-excerpt.pdf) ([Volltext](https://doi.org/10.1007/s00445-014-0885-8), CC BY 4.0) ·
  [ESA, Sentinel-2](https://www.esa.int/media/spooky-sights-from-space-world-s-largest-acidic-lake)

- **Seegras und Araukarien auf der Île des Pins**. Die Kartierung von
  Kanuméra erfasst die Seegrasfläche im Jahr des Uferfotos. Die Feldberichte
  beschreiben einen gemischten Bestand auf Korallensand südlich des Felsens.
  Das Orthofoto von 2007 grenzt den rekonstruierten Ausschnitt auf der
  südwestlichen Sandbank ein. Die Florenbeschreibungen liefern gezähnte
  Blattbänder für *Oceana serrulata* und runde Blattquerschnitte für
  *Syringodium isoetifolium*. Die Luftbildgrenzen der Teilfläche sind abgeleitet.
  Die Lotungen von Gouvernement de la Nouvelle-Calédonie und SHOM stützen
  das großräumige Bodenrelief zwischen benachbarten Messstellen. Der Bezug
  zur mittleren Wasserhöhe verwendet den benachbarten Pegel Baie de Kuto
  (SHOM RAM 330). Der Pegelbezug liefert einen mittleren Höhenversatz für
  das Modell. Die Wassertiefe zum Zeitpunkt des Luftbilds bleibt unbekannt.
  Die Untersuchung der neukaledonischen Araukarien verbindet *Araucaria
  columnaris* mit angehobenen Kalkplattformen.
  [Seegraskarte von 2007](https://www.province-sud.nc/sites/default/files/Page%20algues/ETUDES%20ANNEXES/Herbier%20Deva/Etude_Herbier_Deva_Phase2_Final_dynamique%20et%20substitution%20herbiers%20GD%20et%20Kanum%C3%A9ra%20DENV.pdf#page=64) ·
  [Feldberichte und Unterwasserbilder](https://www.province-sud.nc/sites/default/files/Page%20algues/ETUDES%20ANNEXES/Herbier%20Deva/Etude_Herbier_Deva_Phase1_Final_Poe_Kanumera_Synthese_Biblio_CAPSE_CORTEX_Hily.pdf#page=49) ·
  [DIMENC, Küstenentwicklung auf DITTT-Orthofoto von 2007](https://dimenc.gouv.nc/geologie/evaluer-les-risques-naturels/littoral/programme-evolution-recente-et-future-des-systemes) ·
  [Kew, Oceana](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:77183513-1/general-information) ·
  [Kew, Syringodium](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:699866-1/general-information) ·
  [Araukarien und Substrate](https://doi.org/10.3732/ajb.1100321) ·
  [SHOM-Lotungen und Lagunenisobathen](https://carto10.gouv.nc/public/rest/services/bathymetrie_lagons_shom/MapServer/layers) ·
  [SHOM, Références altimétriques maritimes](https://doi.org/10.17183/MAREE_COURANTS_RAM)

- **Vegetationsatlas und natürliche Böden**. RESOLVE-Ökoregionen geben den
  regionalen Rahmen. ESA WorldCover liefert die lokale Landbedeckung. WGSRPD
  verbindet einen Ort mit regionalen Vorkommenskandidaten aus dem WCVP.
  Die kartografische Provinzgrenze von Statistics Canada ergänzt fehlende
  WGSRPD-Zuordnungen auf kartiertem Land in British Columbia.
  SoilGrids liefert grobe Hinweise auf das mineralische Substrat und organischen
  Kohlenstoff. Der ESA-Kachelindex kennzeichnet Gebiete ohne WorldCover-Evidenz,
  darunter Lord Howe Island. Zusammenhängende Baumdeckungszellen der Klasse 10
  ergänzen lückenhaft kartierte Waldränder und liefern einen Fallback für
  fehlende Waldflächen, wenn auch die weitere Nachbarschaft Baumdeckung zeigt.
  Die Klasse umfasst auch Plantagen. Zusammenhängende Gras- und
  Strauchzellen der Klassen 20 und 30 erhalten Offenflächen innerhalb
  grob kartierter, untypisierter Wälder. Klasse 60 begrenzt den geschätzten
  Bewuchs im Fernmaterial auf zehn Prozent. Artenmischung, Stammdichte und
  der konkrete Untergrund brauchen zusätzliche Ortsbelege.
  [RESOLVE](https://doi.org/10.1093/biosci/bix014) ·
  [ESA WorldCover](https://esa-worldcover.org/en/data-access) ·
  [WorldCover-Produkthandbuch, S. 15](https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/docs/WorldCover_PUM_V2.0.pdf#page=15) ·
  [ESA-Kachelindex 2021](https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/esa_worldcover_grid.geojson) ·
  [WGSRPD](https://github.com/tdwg/wgsrpd) ·
  [Statistics Canada Provinzgrenzen 2021](https://www150.statcan.gc.ca/n1/pub/92-160-g/92-160-g2021002-eng.htm) ·
  [WCVP](https://powo.science.kew.org/about-wcvp) ·
  [SoilGrids](https://docs.isric.org/globaldata/soilgrids/)

- **NASA Blue Marble Next Generation**. The monthly 2004 composites show
  broad regional patterns of vegetation, exposed land and snow. Use them
  for continental land-cover plausibility checks. Local photos and
  registered cover patches supply the evidence for colour calibration.
  [August 2004 composite with topography](https://neo.gsfc.nasa.gov/view.php?datasetId=BlueMarbleNG-TB&date=2004-08-01)

- **Feuchte Klippen auf Kauaʻi**. Die Landbedeckungskarte des Carbon
  Assessment verortet die heimische feuchte Strauchvegetation am Kalalau-Rand
  im 30-m-Raster. Der Managementplan beschreibt ʻUluhe als Teil der
  Bodendecke. Die Flora der Hawaiʻi-Inseln liefert die Größenordnungen
  der schmalen Fiederabschnitte. Die University of Hawaiʻi dokumentiert
  die wiederholt gegabelten, aus kriechenden Rhizomen wachsenden Wedel.
  Die Kartierung des Kalalau-Rands verknüpft ʻŌhiʻa mit Mischsträuchern
  und Farnbeständen. Die Flora und das Bishop Museum beschreiben
  gegenständige Blätter und die Wuchsformen, die das Rezept für
  exponierte Standorte verwendet.
  [USGS-Landbedeckung](https://doi.org/10.5066/F7DB80B9) ·
  [Hawaiʻi DLNR](https://dlnr.hawaii.gov/wildlife/files/2020/05/Appendix-A_Kahuamaa_Management_Plan-3-8-20.pdf#page=15) ·
  [Smithsonian Flora](https://naturalhistory2.si.edu/botany/hawaiianflora/speciesdescr.cfm?genus=Dicranopteris&species=linearis) ·
  [University of Hawaiʻi](https://manoa.hawaii.edu/lifesciences/faculty/carr/gleicheni.htm) ·
  [Vegetationskartierung Kalalau](https://files.hawaii.gov/dbedt/erp/EA_EIS_Library/1997-09-23-KA-FEA-Kalalau-Rim-Endangered-Plant-Exclosure.pdf#page=27) ·
  [ʻŌhiʻa-Blätter in der Smithsonian Flora](https://naturalhistory2.si.edu/botany/hawaiianflora/speciesdescr.cfm?genus=Metrosideros&species=polymorpha) ·
  [ʻŌhiʻa-Belege des Bishop Museum](https://www.plantsofhawaii.org/detail/%7B8AA1EF0B-8E46-4CB5-A7DA-E8D7E35C3A6D%7D)

- **Küstenwälder im pazifischen Nordwesten**. Das Forstinventar von British
  Columbia erfasst die Artenmischung und Höhe kartierter Bestände. Bei älteren
  Beständen sind die Artenanteile nach Grundfläche bemessen. Die USDA-Profile
  beschreiben die hoch ansetzende Krone der Küstendouglasie, die schmale Krone
  der Westamerikanischen Hemlocktanne und die flachen Zweigfächer des
  Riesen-Lebensbaums. Florenbeschreibungen geben die Größenordnung einzelner
  Nadeln für die prozedurale Streu und die Nahgeometrie. Die Nahgeometrie
  folgt der spiraligen Nadelstellung der Küstendouglasie und der flachen,
  überwiegend zweireihig wirkenden Anordnung der Westamerikanischen Hemlocktanne.
  Die Beschreibung der Küstendouglasie stützt den Erhalt tiefer Astquirle bei
  jungen Bäumen und die Unterscheidung von älteren Kronen. Die Oregon State
  University dokumentiert hängende untere und ansteigende obere Äste der
  Küstendouglasie sowie hängende Äste mit aufwärts gerichteten Spitzen beim
  Riesen-Lebensbaum. Die Beschreibungen stützen artspezifische Astansätze und
  Krümmungsverläufe nach Kronenhöhe.
  Die USDA-Übersicht dokumentiert die unterschiedliche Zersetzung von Nadeln
  und Holzfragmenten.
  [BC Vegetation Resources Inventory](https://open.canada.ca/data/en/dataset/2ebb35d8-c82f-4a17-9c96-612ac3532d55) ·
  [Inventarmethode](https://www2.gov.bc.ca/assets/gov/farming-natural-resources-and-industry/forestry/stewardship/forest-analysis-inventory/forest-cover-inventories/photo-interpretation/standards/vri_photo_interpretation_procedures_version_38.pdf#page=93) ·
  [Küstendouglasie](https://research.fs.usda.gov/feis/species-reviews/psemenm) ·
  [Asthaltung der Küstendouglasie](https://landscapeplants.oregonstate.edu/plants/pseudotsuga-menziesii) ·
  [Westamerikanische Hemlocktanne](https://research.fs.usda.gov/feis/species-reviews/tsuhet) ·
  [Hemlocknadeln in Flora of North America](https://www.efloras.org/florataxon.aspx?flora_id=1&taxon_id=233501322) ·
  [Riesen-Lebensbaum](https://research.fs.usda.gov/feis/species-reviews/thupli) ·
  [Asthaltung des Riesen-Lebensbaums](https://landscapeplants.oregonstate.edu/plants/thuja-plicata) ·
  [Nadelabmessungen in Flora of North America](https://www.efloras.org/florataxon.aspx?flora_id=1&taxon_id=200005380) ·
  [USDA zur Zersetzung von Waldstreu](https://research.fs.usda.gov/download/treesearch/3073.pdf#page=47)

- **Western redcedar branching**. The Illustrated Flora of British Columbia
  describes spreading limbs that may droop and rise at the tips, and flattened
  fans of branchlets. Outshine uses those traits for the main limbs and their
  lateral sprays. Limb lengths and spray spacing are procedural estimates.
  [E-Flora BC](https://linnet.geog.ubc.ca/Atlas/Atlas.aspx?sciname=Thuja)

- **Mikrorelief offener Böden**. Abban et al. unterscheiden Bodenkörner und
  feine Aggregate von gröberen Schollen und dokumentieren die Höhenstreuung
  selbst auf einer eingeebneten Versuchsfläche. Die Größenordnungen stützen
  getrennte Reliefskalen für offenes Erdreich und verdichtete Wegsohlen.
  Die Messwerte stammen aus einem landwirtschaftlichen Versuch und dienen
  als Größenordnung für das Materialrezept.
  [Abban et al., PDF](terrain/2017-abban-soil-microroughness.pdf) ·
  [DOI](https://doi.org/10.5194/npg-24-569-2017)

- **Kakum, Übergang von der Wegsohle zum Waldboden**. Die am 23. August
  2025 auf Komoot eingestellte Aufnahme am Kronenweg zeigt eine verdichtete,
  körnige Wegmitte. Am Rand häufen sich Laub und Holz, einzelne Stücke
  reichen in die Laufspur. Das Foto stützt den weichen, unregelmäßigen
  Übergang und die Trennung der Reliefskalen. Die Aufnahmeposition und der
  Aufnahmezeitpunkt sind nicht dokumentiert.
  [Kakum National Park Canopy Walkway, Foto 92684300](https://www.komoot.com/highlight/7800816)

- **Kakum, woodland relief beside the canopy-walk approach.** Use the
  dated photo for hollows, loose litter and exposed earth beside the
  stone steps. Empirical trail studies support varying runoff and soil
  loss with grade, slope alignment and drainage. The photograph's pose
  and the dimensions of individual cuts are unresolved.
  [ArabaDankwa, 30 May 2019](https://commons.wikimedia.org/wiki/File:Kakum_Forest.jpg) ·
  [Olive and Marion, 2009](https://pubs.usgs.gov/publication/5224916)

- **Laubstreu im Tieflandregenwald von Danum**. Robin Haywards Feldfoto von
  markierten Keimlingen zeigt einzelne gekrümmte Blätter zwischen dunkler,
  zersetzter Streu und Zweigen. Die Aufnahme dient als Nahreferenz für die
  aufliegenden Blätter, ihren Zerfallszustand und den Übergang zur feinen
  Bodenschicht.
  [Hayward, Dissertation, Kapitel 4](https://dspace.stir.ac.uk/bitstream/1893/34444/1/HaywardRobin_PhD.pdf#page=125)

- **Küstenregenwald in Alerce Costero**. González, Lara, Urrutia-Jalabert,
  Bustos-Salazar, Ruiz-Gómez und Aravena (2022) vergleichen Inventuren von
  *Fitzroya cupressoides*-Beständen der chilenischen Küstenkordillere und
  der Anden. Die Bestandsdaten stützen Größenordnungen für Baumdimensionen,
  Altersstruktur und Totholz. Der CONAF-Kataster klassifiziert den
  Pfadabschnitt als immergrünen Naturwald mit dem Untertyp Coihue de
  Chiloé. Der Atlas nutzt die Bestandsklasse für die Waldabdeckung und
  gibt die zugehörigen Wuchsformen aus. Die Pfadaufnahme zeigt freiliegende
  Wurzeln, rostfarbene Streu und Bewuchs an den Stammbasen. Die sichtbaren
  Wurzeln dienen als Vorlage für verzweigte, stellenweise bedeckte
  Holzrücken auf der begehbaren Fläche. Kleine Blattfragmente lagern sich
  am Wegrand und auf demselben geformten Untergrund ab. Die feuchten
  Stammbasen im Foto dienen als Vorlage für fleckige Moospolster auf
  Borke und benachbartem Waldboden.
  [González et al., PDF, CC BY](vegetation/forests/2022-gonzalez-fitzroya-stands.pdf) ·
  [DOI](https://doi.org/10.3389/ffgc.2022.960429) ·
  [CONAF-Kataster Los Ríos 2001–2023](https://geoportal.cl/geoportal/catalog/41779/Cartograf%C3%ADa%20tem%C3%A1tica%20del%20Cambio%20de%20Uso%20de%20la%20Tierra%20para%20la%20Regi%C3%B3n%20de%20los%20R%C3%ADos%20periodo%202001-2023%2C%20Escala%201%3A50.000) ·
  [Pfadfoto von Yiyo Zamorano](https://commons.wikimedia.org/wiki/File:Sendero_Alerces_Milenarios.jpg)

- **Gran Abuelo, Alerce Costero**. Truong et al. (2026) vermessen das
  Einzelexemplar mit 4,70 m Brusthöhendurchmesser und 30 m Höhe. Outshine
  übernimmt diese Maße für das versioniert kartierte Exemplar und legt
  den Wurzelanlauf auf den gelösten Hang. Das datierte Stammfoto zeigt
  tiefe Längsfurchen, helle Holzfasern und Bewuchs am Stammfuß. Die botanische
  Beschreibung des Royal Botanic Garden Edinburgh stützt die kurzen,
  beschuppten Zweige der lückigen Krone.
  [Truong et al., PDF, CC BY](vegetation/forests/2026-truong-alerce-abuelo.pdf) ·
  [DOI](https://doi.org/10.1007/s10531-026-03277-0) ·
  [OSM-Knoten, Version 16](https://www.openstreetmap.org/node/3855696279/history/16) ·
  [Stammfoto](https://commons.wikimedia.org/wiki/File:%22El_Gran_Abuelo%22._Alerce_Milenario_de_3.500_a%C3%B1os_aprox.jpg) ·
  [Artbeschreibung](https://threatenedconifers.rbge.org.uk/conifers/fitzroya-cupressoides)

- **Hautfarne im valdivianischen Küstenregenwald**. Die Revision von Larsen,
  Ponce und Scataglini (2013, Abb. 24) stützt Größe und Teilung der schmalen
  Wedel von *Hymenophyllum umbratile*. Ein Herbarbeleg verortet die Art im
  Schutzgebiet Alerce Costero. Outshine verwendet beide Quellen für die
  Form und die regionale Auswahl, die Verteilung am einzelnen Stamm
  wird prozedural abgeleitet.
  [Revision, PDF, bildkomprimiert](vegetation/botany/2013-larsen-hymenophyllum.pdf) ·
  [DOI](https://doi.org/10.4067/S0717-66432013000200009) ·
  [Verlagslizenz CC BY-NC 4.0](https://gayanabotanica.cl/index.php/gb/about) ·
  [Artbeschreibung mit Herbarbeleg](https://clasificacionespecies.mma.gob.cl/wp-content/uploads/2019/10/Hymenophyllum_umbratile_RES_10RCE_PAC_02.pdf#page=1)

- **Coihue de Chiloé (*Nothofagus nitida*)**. Mathiasen et al. (2017)
  dokumentieren Form und Glanz der immergrünen Blätter sowie vergleichsweise
  glatte, dunkelgraue Borke. Die Artbeschreibung ergänzt helle Lentizellen und
  Risse in älterer Borke. Das Foto der Akzession BCCG 1010 und der Herbarbeleg
  zeigen die Blattform.
  Outshine nutzt diese Merkmale für Blattgeometrie, Lichtdurchlässigkeit und
  das Relief der Stammoberfläche. Der CONAF-Bestandstyp begrenzt zusammen
  mit dem heimischen Vorkommen die Platzierung.
  [Mathiasen et al., PDF](vegetation/forests/2017-mathiasen-nothofagus-nitida.pdf) ·
  [DOI](https://doi.org/10.4067/S0717-92002017000300004) ·
  [Lizenz der Zeitschrift](https://revistabosque.org/index.php/bosque/copyright) ·
  [Flora arbórea de Chile](https://www.chilebosque.cl/fac/fac_nothofagus_nitida.html) ·
  [Herbar CONC](https://www.herbariodigital.cl/catalog/details/5250/) ·
  [Artbeschreibung und Akzession BCCG 1010](https://www.treesandshrubsonline.org/articles/nothofagus/nothofagus-nitida/)

- **Mischwald und Wasserpflanzen in Biogradska Gora**. Die Waldinventur
  von Motta et al. dokumentiert Buche, Weißtanne und Fichte sowie die
  Struktur alter Bestände. Schneider et al. liefern sechs verortete
  Ufertransekte und erklären, wie mehrmeterige Pegelschwankungen den
  untergetauchten Bewuchs beeinflussen. Die historische Transparenzmessung
  im Nordwestbecken dient als optische Größenordnung für den Wasservergleich.
  [Motta et al.](https://doi.org/10.1080/11263504.2014.945978) ·
  [Schneider et al., Tabelle 1](https://www.acta-zoologica-bulgarica.eu/002370.pdf#page=3) ·
  [Historische Beckenmessungen](https://gorskeoci.me/index.php/2018-03-04-14-29-18/2018-04-08-16-32-57/2018-02-22-18-48-13)

- **Savannen und Waldinseln in Los Fierros**. Die Feldbeschreibungen
  unterscheiden dichtes Cerradão, lockeres Campo Cerrado und saisonal
  überflutete Grasbestände. Fotos und Geländebeschreibungen dienen der
  Vegetations- und Bodenabnahme am straßennahen Übergang. Die gemessene
  Phänologie brasilianischer Cerrado-Bestände stützt den saisonalen Wechsel
  zwischen frischen und trockenen Halmen in Vordergrund und Ferne.
  [Smithsonian, Habitatkapitel](https://repository.si.edu/server/api/core/bitstreams/6559e2f2-04dd-4747-9997-58c4cf4846b6/content) ·
  [Feldführer zur Savannenvegetation](https://assets.publishing.service.gov.uk/media/57a08cdae5274a27b2001495/R7475_-_VegSabanas-1A.pdf) ·
  [Landsat-Phänologie des Cerrado](https://pmc.ncbi.nlm.nih.gov/articles/PMC5953907/)

- **Feuchte Veredas im Jalapão**. Geländetransekte und der Managementplan
  belegen feuchte Grasfluren, lückige Buriti-Palmen und Gehölze an den
  Dünensäumen. Eine Sentinel-2-Aufnahme aus der Trockenzeit grenzt den
  grünen, feuchten Saum am Córrego da Areia ein. Die RGB-Ausschnitte
  derselben Aufnahme stützen den Vergleich von Dünenkontur und
  Vegetationsverteilung bei 10 m Bodenauflösung.
  Die Darstellung des Satellitenprodukts begrenzt den direkten Farbvergleich.
  Die ungesättigten Rot- und Nahinfrarotbänder stützen die Abgrenzung
  sonniger Dünenflächen und bewachsener Einschlüsse. Die sichtbaren
  Reflexionsbänder geben eine Größenordnung für die warme Sandfarbe.
  Kew und Flora do Brasil stützen Verbreitung und gefaltete Fächerblätter
  von *Mauritia flexuosa*.
  Das Artenrezept setzt die Palmen in den feuchteren Kern. Kronenpositionen,
  Unterwuchs und Substratreflexion werden prozedural aus den Habitatdaten
  abgeleitet.
  [Santana et al., Bodentransekte](vegetation/botany/2015-santana-jalapao-vereda-soils.pdf) ([DOI](https://doi.org/10.1590/01000683rbcs20140364), CC BY 4.0) ·
  [Managementplan Jalapão](https://documentacao.socioambiental.org/ato_normativo/UC/2506_20170131_164559.pdf#page=83) ·
  [Sentinel-2 L2A, 3. Juli 2023](https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items/S2A_T23LLJ_20230703T132237_L2A) ·
  [Kew](https://powo.science.kew.org/taxon/668158-1) ·
  [Flora do Brasil](https://www.worldfloraonline.org/taxon/wfo-0000238075)

- **Grasnarbe und Trittbelastung am Farofa-Weg**. Bodenprofile und
  Penetrometermessungen belegen die Verdichtung der Wegsohle. Die
  Vegetationsaufnahme erfasst Gräser am Wegrand und in der angrenzenden
  Fläche. Beide Quellen stützen die Platzierung der niedrigen Grasdecke
  am Wegrand und zwischen aus der Wegachse abgeleiteten Fahrspuren.
  [Figueiredo et al., Bodenprofile und Verdichtung](terrain/2012-farofa-trail-soil-quality.pdf) ([DOI](https://doi.org/10.11137/2012_1_199_208), CC BY 4.0) ·
  [Andrade et al., Vegetationsaufnahme](https://www.ipef.br/publicacoes/scientia/nr94/cap03.pdf)

- **Dilleniaceae am Farofa-Weg und in der Chiquitanía**. Herbarbelege und
  Artbeschreibungen aus der Serra do Cipó stützen die prozeduralen Formen
  von *Curatella americana* und *Davilla elliptica*. Stammkrümmung,
  abblätternde Borke und breite Blätter prägen den Baum. Der niedrige
  Strauch wächst aufrecht und trägt kleinere, fein gezähnte Blätter.
  Der Feldführer ergänzt Lebensräume und Wuchsgrößen für die Savannen
  der Chiquitanía.
  [Bruniera und Groppo, Flora da Serra do Cipó](https://doi.org/10.11606/issn.2316-9052.v28i1p59-67) ·
  [Museo Noel Kempff Mercado, Feldführer Chiquitanía](https://www.cerradosdebolivia.museonoelkempff.org/docs/guia_darwin_plantas_cerrados_chiquitania.pdf)

- **Quarzitrücken der Serra do Cipó**. Das Kartenblatt Baldim im
  Maßstab 1:100.000 liefert die Grenzen der Galho-do-Miguel-Formation
  und der quarzitischen Lithofazies der Macaúbas-Gruppe. Die Fotos und
  Profile am Mirante do Bem und am Farofa-Wasserfall zeigen Felsbänder,
  Bewuchs und die alluviale Talsohle. Hangneigung und Landbedeckung
  steuern die prozedural geschätzte Felsexposition auf dem Geländemodell.
  [Tuller et al., Kartenblatt Baldim](https://rigeo.sgb.gov.br/handle/doc/10915) ·
  [GeoSGB-Vektordaten](https://geoportal.sgb.gov.br/server/rest/services/geologia/litoestratigrafia_100000/MapServer/0) ·
  [Ruchkys et al., ICMBio 2025, Auszug](terrain/2025-icmbio-serra-do-cipo-excerpt.pdf) ([Original](https://www.gov.br/icmbio/pt-br/assuntos/centros-de-pesquisa/cavernas/publicacoes/20250127_tcce-ferropuro_cipo_montanhas-de-geodiversidade_web_compressed-1.pdf), Nachdruck mit Quellenangabe gemäß Impressum)

- **Wasserpflanzen im Pantanal**. Pott und Kollegen verorten Pflanzeninventare
  im Acurizal-Altarm und in weiteren Auengewässern. Gewässertyp, Anschluss an
  den Fluss und Überflutung helfen bei der Auswahl von Schwimmblattpflanzen
  und Ufergesellschaften für #2359.
  [Pott et al., 2011](https://doi.org/10.1590/S1519-69842011000200004)

- **Lava forest and tidal mangrove references**. Yamanashi documents
  Aokigahara's lava substrate and humid conditions for bryophytes. The
  Fugaku photos serve as references for root contacts and moss on the
  lava surface. Forest plots provide canopy composition and a range of
  stand structure for hinoki cypress and Japanese hemlock.
  Sarawak documents tidal access at Bako. Budeng's Telok Assam samples
  constrain native mangrove selection. The photos support cover and
  route clearance checks. Tide, underwater clarity and bed relief need
  separate evidence.
  [Yamanashi, Aokigahara forest](https://www.yamanashi-kankou.jp/english/recover/aokigahara-forest.html) ·
  [Japan Tourism Agency, Fugaku](https://www.mlit.go.jp/tagengo-db/en/R1-00157.html) ·
  [Moriwaki et al., stand structure](https://www.mfri.pref.yamanashi.jp/mfr/pdf/no16/2022-p1-40.pdf) ·
  [Ohtsuka et al., forest plot](https://doi.org/10.15031/vegsci.25.95) ·
  [Sarawak Tourism Board, Bako](https://www.sarawaktourism.com/web/things-to-do/thing-view/nature/national-parks-wildlife-reserves/bako-national-park) ·
  [Budeng, Bako mangrove plots](https://researchonline.jcu.edu.au/39930/1/39930-budeng-2014-thesis.pdf#page=146)

- **Indo-West Pacific mangrove forms**. The Telok Assam plot supports
  *Rhizophora apiculata*, *Avicennia alba* and *Avicennia marina* in the
  same stand. WCVP checks eligible native ranges. The species accounts
  constrain leaf dimensions and distinguish stilt roots from
  pneumatophores. WorldCover supplies the mapped mangrove footprint.
  The age mix and tree positions are procedural. A tidal level or
  inundation history requires separate evidence.
  [Budeng, Telok Assam plot](https://researchonline.jcu.edu.au/39930/1/39930-budeng-2014-thesis.pdf#page=146) ·
  [WCVP](https://doi.org/10.34885/egs6-cp24) ·
  [NParks, Rhizophora apiculata](https://www.nparks.gov.sg/florafaunaweb/flora/3/2/3265) ·
  [NParks, Avicennia alba](https://www.nparks.gov.sg/florafaunaweb/flora/3/2/3263) ·
  [World Flora Online, Avicennia marina](https://www.worldfloraonline.org/taxon/wfo-0000303022)

- **Western Indian Ocean mangrove extent**. Global Mangrove Watch provides a
  10 m map for checking tidal forest footprints where WorldCover's tree class
  is ambiguous. The Zanzibar field survey locates a separate mangrove
  station at Jozani. Use mapped patches and dated field evidence together
  to check the photo station and its surroundings. The atlas samples the
  positive 2020 v4.0.19 extent into a separate layer for mangrove placement
  and keeps the WorldCover fallback. The extent raster leaves species,
  individual roots, channel depth and tide stage open. The biodiversity
  inventory gives regional candidates for the stilt-rooted and aerating-root
  forms. The dated photo in the mapped stand constrains stem spacing and
  prop-root overlap.
  [Global Mangrove Watch, 2020 extent](https://doi.org/10.5281/zenodo.12756047) ·
  [Zanzibar field survey, p. 32](https://documents1.worldbank.org/curated/en/099052824111036693/pdf/P1695611b9d2090a18e111b266a10ec142.pdf#page=32) ·
  [Jozani biodiversity inventory](https://coastalforests.tfcg.org/pubs/Jozani%20biodiversity%20inventory%20report%202002.pdf#page=40) ·
  [Mapped stand photograph](https://commons.wikimedia.org/wiki/File:Mangroves,_Jozani_Chwaka_Bay_National_Park,_Kusini_DC,_South_Zanzibar,_Tanzania.jpg)

- **Zanzibar Mapping Initiative orthomosaics**. The Commission for Lands
  and Revolutionary Government of Zanzibar provide georeferenced drone
  coverage around Jozani. Use the western window to check the landscape
  at the reported photo position. Use the eastern windows to locate
  the visible creek fork and separate canopy from open water. Canopy
  hides some reaches, and the photographs have coarse position estimates.
  [Western orthomosaic metadata](https://oin-hotosm-temp.s3.amazonaws.com/5ae38a540b093000130aff1b/0/5ae38a540b093000130aff1c_meta.json) ·
  [Eastern orthomosaic metadata](https://oin-hotosm-temp.s3.amazonaws.com/5ae38a540b093000130aff19/0/5ae38a540b093000130aff1a_meta.json)

- **Jozani mangrove stand and tidal context**. Said et al. report regional
  stand density and canopy closure from the Zanzibar woody biomass inventory.
  Use that range alongside the orthomosaic to constrain dense mangrove
  interiors. The tide observations describe the surrounding bays and forest.
  The exact stem density and water level at the visible fork require local
  measurements.
  [Said et al., Chwaka and Uzi bays](vegetation/wetlands/2016-said-jozani-tidal-trends.pdf)
  ([publisher](https://doi.org/10.11648/j.ajaf.20160406.15), CC BY 4.0)

- **Loop-root mangrove morphology**. Njana et al. excavated root systems in
  Tanzania. Their figures constrain the spread and branching of exposed stilt
  roots for the *Rhizophora mucronata* recipe. Regional flora descriptions
  give the leaf proportions, petiole length and decussate pairs clustered
  at shoot ends. WCVP v16 supplies accepted
  identity and native ranges. Stand density and the local age mix remain
  procedural estimates informed by the photographed habitat.
  [Njana et al., root excavation and morphology](https://www.suaire.sua.ac.tz/handle/20.500.14820/4096) ·
  [Flora descriptions via World Flora Online](https://www.worldfloraonline.org/taxon/wfo-0001131556) ·
  [Kerala Agricultural University, shoot and leaf morphology](https://data.kau.in/node/773) ·
  [World Checklist of Vascular Plants](https://doi.org/10.34885/egs6-cp24)

- **Mangrove floor sediment and litter**. Chwaka Bay field samples support
  spatial variation in organic sediment within mangrove creeks. Bay sediments
  generally contain more carbonate away from the mangrove fringe. Use the
  georeferenced stand photo to compare the dark floor and scattered debris
  under the canopy. These sources guide the contrast between sheltered floor
  and adjoining mineral ground. Local water levels and sediment water content
  require fitting or measurement.
  [Mohammed and Johnstone, Chwaka Bay sediment sampling](vegetation/wetlands/2002-mohammed-chwaka-mangrove-sediments.pdf)
  ([publisher](https://doi.org/10.65085/2507-7961.2073), CC BY 4.0) ·
  [Chwaka Bay physical and geological surveys](https://www.wiomsa.org/wp-content/uploads/2020/10/ChwakaBook-Chapter2.pdf#page=9) ·
  [Mnazini, Jozani stand photo, 2023](https://commons.wikimedia.org/wiki/File:Mangroves,_Jozani_Chwaka_Bay_National_Park,_Kusini_DC,_South_Zanzibar,_Tanzania.jpg)

- **Floodplain grass and Caatinga rock contacts**. Pozer and Nogueira
  measured vegetation responses to seasonal flooding and grazing in the
  northern Pantanal. Their sampling supports a mix of low sward, taller
  graminoids and seasonal dead foliage on exposed floodplain ground.
  WorldCover supplies the herbaceous wetland footprint. Historical stage
  and the exact species mixture require separate local evidence.
  The Geological Survey of Brazil locates and describes the
  Pedra Furada sandstone arch. ICMBio describes the Caatinga cover and
  the trail approaches. Use those sources for escarpment scale and the
  contrast between woody cover and bare rock. Local shrub density and
  the geometry of the arch opening require finer evidence.
  [Pozer and Nogueira, 2004, CC BY-NC 4.0](vegetation/botany/2004-pozer-nogueira-pantanal-flooded-pastures.pdf) ·
  [Publication](https://www.scielo.br/j/bjb/a/gSn79vdssXs3thBSRXgx6sk/?lang=en) ·
  [SGB, Pedra Furada](https://rigeo.sgb.gov.br/bitstream/doc/23924/1/relatorio_serra_da_capivara_pi.pdf#page=39) ·
  [ICMBio, Serra da Capivara](https://www.gov.br/icmbio/pt-br/assuntos/unidade-de-conservacao/unidades-de-biomas/caatinga/lista-de-ucs/parna-da-serra-da-capivara/informacoes-sobre-visitacao-2013-parna-da-serra-da-capivara)

- **Northern Pantanal woodland**. Schöngart et al. measured canopy height,
  stem size and density along a flood gradient. The plots constrain the
  range of plausible stand forms. The GLAD 2019 canopy-height map and
  WorldCover support local checks of woodland extent and stature. The
  WorldCover tree-cover class includes flooded freshwater forest and can
  refine broad mapped wetland. GLAD models canopy height on roughly 30 m
  cells. The June 2016 Landsat frame checks the historical vegetation
  mosaic. Species, stems and flood stage at an individual camera require
  finer observations.
  [Schöngart et al., 2011, CC BY 3.0](vegetation/botany/2011-schongart-northern-pantanal-wetland-forests.pdf) ·
  [ESA WorldCover class definitions](https://worldcover2021.esa.int/data/docs/WorldCover_PUM_V2.0.pdf#page=15) ·
  [GLAD canopy height](https://glad.geog.umd.edu/dataset/gedi) ·
  [Landsat 8 scene](https://planetarycomputer.microsoft.com/api/stac/v1/collections/landsat-c2-l2/items/LC08_L2SP_227071_20160613_02_T1)

- **Global Surface Water monthly history**. The EC JRC/Google Landsat
  product locates observed open surface water at about 30 m resolution.
  Use the monthly water, land and missing-observation classes alongside
  dated shoreline photographs. Day-specific levels, narrow openings and
  water beneath vegetation require finer evidence. Preserve the dataset
  edition and spatial window for comparisons.
  [JRC dataset and guide](https://global-surface-water.appspot.com/download) ·
  [Pekel et al., 2016](https://doi.org/10.1038/nature20584)

- **Saisonale Überflutung der Marisma von Doñana**. Die Estación
  Biológica de Doñana dokumentiert den Überflutungsverlauf 2025 mit
  Satellitenbildern. Der offene Hidromet-Katalog verortet Pegelstationen
  und führt Zeitreihen mit Messintervallen und Einheiten. Die Quellen
  dienen zum Abgleich von Überflutungsgrenzen und Pegeln für historische
  Szenariozeiten.
  [EBD-CSIC, Überflutung 2025](https://www.ebd.csic.es/en/outreach/news/donana-enters-summer-exceptional-marshland-flooding) ·
  [Hidromet-Datenschnittstelle](https://datos-automaticos.icts-donana.es/api/v1/docs/)

- **Ufer und Unterwasservegetation im Ohridsee**. Talevska erfasst
  Gefäßpflanzen an zwei Stationen bei Kaneo. Lindhorsts Mehrstrahl- und
  Seitensichtsonar dokumentiert Terrassen und Vegetationssignaturen in der
  Bucht. Das Pflanzeninventar stützt die Auswahl regionaler Wasserpflanzen.
  Die Maßstäbe der publizierten Karten reichen für den Vergleich der
  Uferform und der Tiefenzonen.
  [Talevska, Feldinventar](https://www.mes.org.mk/PDFs/2nd%20Congress%20Poceedings/Talevska_Pregled.pdf) ·
  [Lindhorst et al., Sonarkartierung](water/2010-lindhorst-ohrid-bathymetry.pdf) ([DOI](https://doi.org/10.5194/bg-7-3531-2010), CC BY 3.0)

- **Retaining wall at Nußdorf weir.** Use the dated photo to compare
  the spacing and length of crest-fed runoff marks, the narrow dark
  waterline and the pale band above it. The historical water level,
  composition of the deposits and identity of any growth are uncertain.
  [C.Stadler/Bwag, 29. Mai 2018](https://commons.wikimedia.org/wiki/File:Wien_-_Nu%C3%9Fdorfer_Wehr_(1).JPG)

- **Silfra basalt banks and surface growth.** Use the park map for the
  fissure and shallow exit bay. The 2 m ArcticDEM window supplies bank
  relief above water. IceGeoid ties it to ISH2004. The DEM mosaic smooths
  water surfaces, so the shared terrain model supplies the fitted level.
  The Jóhannesson bedrock map establishes regional basic lava. The dated
  shore photo constrains the scale of partially embedded blocks and
  ledges, and the placement of pale lichen and raised moss cushions.
  Individual shelf positions, block positions and species remain inferred.
  The Icelandic lava-heath description supports low moss and lichen at the
  regional scale. Silfra samples from Ólafsdóttir et al. support attached
  diatoms, cyanobacteria and green algae in cold oligotrophic water. The
  samples leave area-wide cover and optical coefficients unresolved.
  [Nationalpark Þingvellir, Karte und Gelände](https://www.thingvellir.is/fraedsla/ornefni/s/silfra/) ·
  [Polar Geospatial Center, ArcticDEM](https://www.pgc.umn.edu/data/arcticdem/) ·
  [Landmælingar Íslands, IceGeoid](https://github.com/OSGeo/PROJ-data/tree/master/is_lmi) ·
  [Náttúrufræðistofnun, Grundgebirgskarte 2014](https://www.natt.is/en/resources/geospatial-data/geological-maps) ·
  [Náttúrufræðistofnun, Fléttuhraunavist](https://www.natt.is/is/grodur/vistgerdir/land/flettuhraunavist) ·
  [Diego Delso, Uferfoto 2014](https://commons.wikimedia.org/wiki/File:Ca%C3%B1%C3%B3n_Silfra%2C_Parque_Nacional_de_%C3%9Eingvellir%2C_Su%C3%B0urland%2C_Islandia%2C_2014-08-16%2C_DD_054.JPG) ·
  [Ólafsdóttir et al., Feldstudie](water/2019-olafsdottir-silfra-groundwater-fissures.pdf) ([DOI](https://doi.org/10.1002/ece3.5213), CC BY 4.0)

- **Salzseen und Schilfränder in Ounianga**. Die Echolotprofile von
  Yoa und Téli belegen unterschiedliche Beckenformen. Leitfähigkeit,
  Wasserproben und Feldaufnahmen unterscheiden das stark salzhaltige
  Téli vom Süßwassersee Boukou mit seinen Schilfrändern. Diese Beobachtungen
  begrenzen die Auswahl von Unterwasserhabitaten und stützen den Vergleich
  von Salzkrusten, Wasserflächen und Ufervegetation. Die Leitfähigkeit
  beschreibt die Hydrochemie und ersetzt keine Messung der Sichttiefe.
  [Bourma et al., Echolot und Hydrochemie](https://doi.org/10.5897/IJWREE2017.0735) ·
  [Van der Meeren et al., Feldmessungen und Gewässerkarten](https://horizon.documentation.ird.fr/exl-doc/pleins_textes/divers21-03/010076335.pdf) ·
  [Kröpelin, Hydrologie und Schilfmatten](https://www.uni-koeln.de/sfb389/sonstiges/kroepelin/239%202007%20Atlas%20Kroepelin%20Ounianga%20Serir.pdf)

- **Wasserpflanzen und Überschwemmungsflächen in Djoudj**. Die
  Bestandsaufnahmen unterscheiden die Flora von Marigot, Kanälen und
  Seen. Im Marigot sind unter anderem *Nymphaea lotus* und
  *Ceratophyllum demersum* belegt. Die Aufnahmen stützen die Wahl von
  Schwimmblatt- und Unterwasserpflanzen. Der Parkmanagementplan
  beschreibt die Überflutungssteuerung und Vegetationszonen. Datierte
  Sentinel-2-Aufnahmen ergänzen den Vergleich der saisonalen
  Bodenbedeckung. Die Szenenklassifikation liefert grobe Deckungsklassen.
  [Ndour et al., Flora](vegetation/wetlands/2021-ndour-djoudj-aquatic-flora.pdf)
  ([Verlagsseite](https://www.agrimaroc.org/index.php/Actes_IAVH2/article/view/918), CC BY-NC-SA 4.0) ·
  [Parkmanagementplan](https://whc.unesco.org/document/219214) ·
  [Sentinel-2 Level-2A](https://sentinels.copernicus.eu/sentinel-data-access/sentinel-products/sentinel-2-data-products/collection-1-level-2a)

- **Emergent marsh and saltgrass in the Pantanos de Villa**. Flores et al.
  map Totoral, Juncal and Gramadal using satellite imagery and field visits.
  Use the map to place vegetation communities beside Laguna Mayor. Stand
  density, species mixtures and the 2023 water level remain estimated.
  [Flores et al., Fig. 2](vegetation/wetlands/2020-flores-pantanos-de-villa-vegetation.pdf#page=12)
  ([Publisher](https://www.scielo.org.pe/scielo.php?pid=S2413-32992020000100303&script=sci_arttext))

- **Southern cattail stand structure on the central Peruvian coast**.
  Quispe-López et al. describe mature Totoral height and cover at the
  Pantanos de Villa. Use the Medio Mundo field plots to bound shoot density
  within dense patches. Clump spacing and density at the lookout are inferred.
  [Quispe-López et al.](vegetation/wetlands/2021-quispe-lopez-pantanos-de-villa-habitat.pdf#page=3)
  ([Publisher](https://doi.org/10.12933/therya-21-1096), CC BY-NC 4.0) ·
  [Alcántara Morales](vegetation/wetlands/2025-alcantara-medio-mundo-cattail.pdf)
  ([Primary source](https://hdl.handle.net/20.500.12996/7007), CC BY-NC-ND 4.0)

- **Fjällbirkenwald, Geröll und Lagunen in Laponia**. Die
  Schutzgebietsverwaltung beschreibt den Fjällbirkenwald zwischen
  Nadelwald und offenem Fjäll. Karlsson kartiert Gefäßpflanzen an
  Felswänden und auf Schutthalden nach Exposition, Feuchte und Substrat.
  Waldemarson Jensén dokumentiert die Abfolge aus Birkenwald,
  Weidengebüsch, Seggen und Wasserpflanzen anhand von Transekten und
  Pegeln. Andréns Sedimentkerne beschreiben die Körnung im See.
  Die Arbeiten stützen den Vergleich von Vegetationsgrenzen,
  Geröllbewuchs und Sediment im Ráhpaädno-Delta. Historische Pegel und
  Sedimentkerne geben regionalen Kontext für datierte Ansichten.
  [Laponiatjuottjudus, Biotope](https://laponia.nu/en/biotopes-and-species/) ·
  [Karlsson (1973), Fels- und Geröllflora](https://www.diva-portal.org/smash/get/diva2%3A1615422/FULLTEXT01.pdf) ·
  [Waldemarson Jensén (1979), Lagunenvegetation](https://www.diva-portal.org/smash/get/diva2%3A565362/FULLTEXT01.pdf) ·
  [Andrén (1994), Delta und Seesedimente](https://www.diva-portal.org/smash/get/diva2%3A1212285/FULLTEXT01.pdf)

- **Kalkterrassen, Trockenwald und Rifflagune bei Cabo Cruz**. Iturriaga
  et al. beschreiben den kleinblättrigen halblaubwerfenden Wald und den
  Übergang zum trockenheitsangepassten Küstengebüsch bei El Guafe.
  Authemayou et al. kartieren die gestuften Kalkterrassen. Cala et al.
  belegen *Thalassia testudinum* und *Syringodium filiforme* in der
  Rifflagune. Der Allen Coral Atlas unterscheidet Sand, Seegras,
  Kalkfelssubstrat, Geröll sowie Korallen und Algen als gemeinsame
  Klasse. Der Kartenausschnitt dient dem Vergleich der Bodenbedeckung
  im Flachwasser. Pegel und Sichttiefe an der Kamera bleiben offen.
  [Iturriaga et al. (2020), Geländeerhebung](vegetation/botany/2020-iturriaga-cabo-cruz-habitats.pdf)
  ([Verlagsseite](https://novitatescaribaea.do/index.php/novitates/article/view/226), CC BY-NC 4.0) ·
  [Authemayou et al. (2025), Terrassenkartierung](https://doi.org/10.1016/j.tecto.2025.230789) ·
  [Cala et al. (2013), Rifflagune](https://proceedings.gcfi.org/wp-content/uploads/2018/10/GCFI_65-82.pdf) ·
  [Allen Coral Atlas, Methodik](https://allencoralatlas.org/methods/)

- **Borealer Wald, Feuerflächen und Felsufer in Pimachiowin Aki**.
  Der Managementplan für den Woodland Caribou Provincial Park
  beschreibt Kiefern-Fichten-Wälder auf flachgründigen Böden und
  die Wiederbesiedlung nach Bränden. Ontarios Brandflächen liefern
  den großräumigen Kontext für georeferenzierte Vergleiche von
  erhaltenem Wald, Totholz und Neuaustrieb. Historische Tiefenlinien
  am Artery Lake geben Vergleichswerte für den Ufergradienten.
  Einzelbaumzustand und tagesaktueller Wasserstand brauchen eigene
  Beobachtungen.
  [Ontario Parks, Managementplan](https://files.ontario.ca/environment-and-energy/parks-and-protected-areas/mnr_bpp0407.pdf) ·
  [Ontario, Brandflächen](https://data.ontario.ca/dataset/83d09a07-542a-4d52-97b2-2e475c808806) ·
  [Ontario, Tiefenlinien](https://data.ontario.ca/dataset/bathymetry-lines)

- **Berggrasland und Galeriewald am Mount Nimba**. Die Stationen von
  Boireau et al. verorten Hochgrasland, Galeriewaldränder und
  regenerierenden Sekundärwald. Das Herbier National de Guinée
  beschreibt ferralitische Bergböden und die bedrohten Habitate.
  Herbarbelege und die aktuelle Nomenklatur stützen die Wahl von
  *Loudetia kagerensis* und *Protea madiensis* subsp. *occidentalis*
  für den regionalen Vegetationsvergleich.
  [Boireau et al., Geländestationen](https://doi.org/10.32475/bsef_2200) ·
  [Herbier National de Guinée, Nimba](https://www.herbierguinee.org/uploads/2/6/3/0/26303479/16._tipas_report_nimba_en_new_final.pdf) ·
  [Gosline et al., Gefäßpflanzen Guineas](vegetation/botany/2023-gosline-guinea-vascular-plants.pdf)
  ([Verlagsseite](https://doi.org/10.1038/s41597-023-02236-6), CC BY 4.0) ·
  [Kew, Protea-Nomenklatur](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:705934-1)

- **Sandsohle und Uferbewuchs im Okavango-Delta**. Der Bericht
  von Perkins und Ramberg beschreibt an Third Bridge den schmalen,
  schnell fließenden Sandkanal mit Papyrus und niedrigeren Seggen.
  Xakanaxa umfasst flache Lagunen mit Wasserlilien und organischem
  Sediment sowie trübe Becken mit mächtiger Detritusauflage. Diese
  Habitate stützen den Vergleich von Bewuchs, Wasser und Sohlenmaterial.
  [Okavango Report Series 2, Ortsbeschreibungen in Abschnitt 4.2](https://the-eis.com/elibrary/sites/default/files/downloads/literature/Environmental%20Monitoring%20of%20Tsetse%20Fly%20Spraying%20Impacts%20in%20the%20Okavango%20Delta%202_2002.pdf)

- **Mangroven und Gezeitensediment der Sundarbans**. Rahman et al. verbinden
  Feldinventare mit Kronenhöhen und Vegetationskarten für das östliche
  Schutzgebiet. Die Daten stützen den Vergleich von Uferzonen und
  Beständen mit *Heritiera fomes*, *Excoecaria agallocha* und *Sonneratia apetala*.
  Hale, Wilson und Bomer messen Korngröße und Schwebstofffracht in einem
  weiter landeinwärts gelegenen Gezeitenarm. Ihre Ergebnisse geben den regionalen
  Maßstab für Schlick und saisonal wechselnde Trübung.
  [Rahman et al., Bestände im östlichen Schutzgebiet](https://doi.org/10.1002/rse2.105) ·
  [Hale, Wilson und Bomer, Gezeitensediment](vegetation/wetlands/2019-hale-sundarbans-tidal-sediment.pdf)
  ([Verlagsseite](https://doi.org/10.3389/feart.2019.00211), CC BY)

- **Höhenstufen im Great Himalayan National Park**. Der Managementplan
  verortet Geländestationen im Tirthan-Tal. Das Parkinventar gibt die
  Obergrenze geschlossener Wälder je nach Hangexposition mit 3.300 bis
  3.600 m an. Die Studie von Das et al. vergleicht Wuchsformen entlang
  des Höhengradienten. Diese Quellen
  stützen den Vergleich von Talwald, subalpinen Gehölzen und offenen
  Wiesen am Übergang zu Fels und Schutt.
  [Managementplan, Transekt T1](https://whc.unesco.org/uploads/nominations/1406rev.pdf) ·
  [Parkinventar, Flora](https://greathimalayannationalpark.org/biodiveristy/flora-overview/) ·
  [Das et al., Wuchsformen nach Höhenstufe](https://doi.org/10.6165/tai.2020.65.154)

- **Shola-Wald und Berggrasland in Eravikulam**. Das Feldinventar des
  Wildlife Institute of India beschreibt die Gräser offener Berghänge und
  Waldränder. Jose et al. vergleichen Boden, Feuchte und Bestandsstruktur
  in geschützten Senken und an exponierten Hängen. Beide stützen die Wahl
  von Wuchsformen und den Vergleich der Übergänge zwischen Gras, Wald und Fels.
  [WII, Graslandinventar](https://digitalrepository.wii.gov.in/items/5d605771-cd04-4f03-95a7-d2dc7505239e) ·
  [Jose et al., Vegetation und Böden](https://doi.org/10.1016/0378-1127(94)90176-7)

- **Tugay-Auenwald und Salzböden in Tadschikistan**. Der Nominierungsbericht
  beschreibt den Übergang von Pappeln, Tamarisken und Röhricht zu offenen
  Salzböden und trockenen Sandflächen. Die Vegetationsaufnahmen von Nowak
  et al. stützen die regionalen Pflanzengesellschaften und die Wahl von
  *Populus pruinosa*, *Elaeagnus angustifolia* und *Tamarix ramosissima*.
  [Nominierungsbericht, Abschnitte 2a und 5h](https://whc.unesco.org/document/192674) ·
  [Nowak et al., Vegetationstypen](vegetation/ecography/2024-nowak-tajikistan-vegetation-types.pdf)
  ([Verlagsseite](https://doi.org/10.5586/asbp/191675), CC BY)

- **Zwergstrauchheide in Sermermiut**. GEUS beschreibt für georeferenzierte
  Standorte trockene Zwergstrauchheide auf Fels, niedrige Weiden in
  Erosionsrinnen und nasses Grasland in Senken. Die Standorte dienen zum
  Prüfen der Vegetationshöhe und der Übergänge zwischen Fels, Heide und
  wasserbeeinflusstem Boden.
  [GEUS-Bericht 2006/88, Teil 3, S. 18–22](https://data.geus.dk/pure-pdf/26503_GEUS_R_2006_88_opt.pdf)

- **Arktische Bodenbedeckung und Feuchtegradienten**. CALU unterscheidet
  im 10-m-Raster Feuchtgebiete, Vegetationswuchsformen und teilweise
  kahle Standorte. Feldaufnahmen stützen die Interpretation der Klassen.
  Der Datensatz dient als Vergleichsquelle für räumliche Feuchte- und
  Deckungswechsel bei gleicher WorldCover-Klasse.
  [Bartsch et al., Methode und Klassenlegende](vegetation/ecography/2024-bartsch-circumarctic-land-cover-excerpt.pdf) ([DOI](https://doi.org/10.5194/hess-28-2421-2024), Auszug S. 2421, 2426 und 2429, CC BY 4.0) ·
  [CALU v2 und Produktleitfaden](https://doi.org/10.5281/zenodo.14235736) (Datensatz CC BY-NC-ND 4.0)

- **Subtropische Inselvegetation auf Lord Howe Island**. Die
  NSW-Gesellschaftsbeschreibungen verorten Kentia-Palmenwälder auf kalkhaltigem
  Küstensubstrat und beschreiben Bestände mit *Pandanus forsteri* samt
  Unterwuchs. Die Vegetationskartierung VIS 4450 lokalisiert Bestände und
  dient zusammen mit Ortsfotos zum Vergleich von Waldstruktur und
  Küstenübergängen. Die Klassifikation liefert Bestandsflächen, keine
  Einzelbaumpositionen.
  [NSW-Gesellschaftsbeschreibungen](vegetation/ecography/2008-nsw-lord-howe-island-plant-communities.pdf) ([Primärquelle](https://www.environment.nsw.gov.au/sites/default/files/lord-howe-island-biodiversity-management-plan-communities-appendix-070469.pdf)) ·
  [Vegetationskarte VIS 4450](https://data.nsw.gov.au/data/dataset/lordhoweislandveg2016-vis4450)

- **Trockener Seeboden und Lunette am Lake Mungo**. NSW National Parks
  beschreibt den trockenen Beckenboden und die erodierten Schichten aus
  Sand und Feinsediment. Die datierten Aufnahmen zeigen die lückige
  Vegetation auf der Lunette und den Übergang der unversiegelten Straße
  zum trockenen Beckenboden. In Outshine belegen sie den Zustand des
  zeitweise wasserführenden Beckens an den Vergleichstagen. Das
  photogrammetrische Höhenmodell von NSW Spatial Services liefert die
  großräumige Form der Lunette am Aussichtspunkt. Luftbild, Querprofil
  und die Feldkartierung von Fitzsimmons, Stern und Murray-Wallace belegen
  Rinnen, stehengebliebene Rücken und wechselnde sandige und tonige Schichten.
  Zwei Ausschnitte der datierten NSW-Orthofotografie helfen, Vegetationsmosaik,
  offene Sedimente und die Ausdehnung des Straßenkorridors zu vergleichen.
  Outshine verfeinert das Gelände auf kartierten Sandhängen in Gefällerichtung
  und lässt die modellierten Einschnitte tonigen Sand freilegen. Die Position
  einzelner Rinnen und die Mächtigkeit der Deckschicht sind modelliert.
  [NSW National Parks](https://www.nationalparks.nsw.gov.au/get-inspired/stories/mungo-national-park-the-land-frozen-in-time) ·
  [NSW Spatial Services, 5-m-Höhenmodell](https://maps.six.nsw.gov.au/arcgis/rest/services/public/NSW_5M_Elevation/ImageServer) ·
  [NSW Spatial Services, Luftbild](https://maps.six.nsw.gov.au/arcgis/rest/services/public/NSW_Imagery/MapServer) ·
  [NSW Spatial Services, Aufnahmeblöcke](https://data.nsw.gov.au/data/en/dataset/nsw-imagery-date-web-service) ·
  [Geologisches Querprofil an der Lunette](https://www.environment.nsw.gov.au/sites/default/files/mungo-national-park-conservation-management-cultural-tourism-plan-030134.pdf#page=81) ·
  [Fitzsimmons et al. (2014)](https://doi.org/10.1016/j.jas.2013.08.004) ·
  [Lunette, 2013](https://commons.wikimedia.org/wiki/File:MungoNationalParkWallsOfChina.jpg) ·
  [Walls Road, 2025](https://commons.wikimedia.org/wiki/File:Walls_Road_(Lake_Mungo_Scenic_Drive)_@_Mungo_National_Park_2025-02-16_11-41-09.jpg)

- **Gravel and sediment on Walls Road**. The NSW drive audit documents
  compacted unsealed ground and loose gravel. The aerial photo constrains
  the cross-section of the pale corridor and its shoulders. The road photo
  shows irregular pale wheel paths. Outshine blends compacted gravel,
  loose aggregate and local substrate on the fitted road and terrain.
  The amount of loose gravel decreases in the wheel paths along the mapped axis.
  [NSW drive audit](https://www2.environment.nsw.gov.au/sites/default/files/mungo-conservation-management-cultural-tourism-plan-appendix-G-030134.pdf#page=3) ·
  [Walls Road, 2025](https://commons.wikimedia.org/wiki/File:Walls_Road_(Lake_Mungo_Scenic_Drive)_@_Mungo_National_Park_2025-02-16_11-41-09.jpg)

- **Unsealed shoulders beside Victorian paved roads**. The photographs
  show an irregular seal edge beside loose gravel and vegetation. The
  VicRoads guide distinguishes loose aggregate, breaks and constructed
  kerbs. Use these as regional references for mineral transfer onto the
  pavement margin while keeping the seal identifiable. Width, colour and
  condition at the Squeaky Beach road camera remain inferred.
  [Surf Coast Shire inspection photographs](https://www.surfcoast.vic.gov.au/files/assets/public/v/1/01-about-us/council/council-meetings-and-minutes/council-agendas-amp-minutes/2018/27-november-2018/council-meeting-agenda-27-november-2018.pdf#page=153) ·
  [VicRoads, unsealed shoulders and kerbs](https://www.vicroads.vic.gov.au/~/media/files/technical-documents-new/miscellaneous-guidelines/making-roads-motorcycle-friendly.pdf#page=13)

- **Salzton im trockenen Mungobecken**. Der Managementplan beschreibt ein
  Mosaik grauer und roter Tone in den ehemaligen Seebecken. Outshine
  verwendet die trocken belegte Wasserfläche für die Ausdehnung des
  Tonbodens und die kartierte Salzstrauchgesellschaft als regionalen
  Hinweis. Die Farbvariation folgt prozeduralen Flecken. Am Straßenrand
  liegt sie unter dem bereits modellierten Kies und seiner Streuung.
  [Managementplan, Playas and Basins](https://visitmungo.com.au/downloads/Mungomgmtplan.pdf#page=17) ·
  [Willandra Lakes, australisches Umweltministerium](https://www.dcceew.gov.au/parks-heritage/heritage/places/world/willandra)

- **Niedrige Salzsträucher am Lake Mungo**. Westbrooke und Miller
  unterscheiden Bluebush- und Bladder-Saltbush-Bestände von einjährigem
  Salzkraut auf offenen Tonflächen. Outshine nutzt die NSW-Vegetationskarte
  für die Lage der Bestände und die Feldstudie für die Artwahl.
  PlantNET und die Flora of South Australia stützen die Wuchsformen und
  Blattmaße der prozeduralen Rezepte. Beim Black Bluebush verwenden beide
  Detailstufen denselben verzweigten Bauplan. Die Fernstufe bündelt die
  kleinen Blätter nach Lage und Ausrichtung und erhält ihre Blattfläche.
  Die Beobachtungen an der Fowlers Gap Research Station stützen die
  dichte Verzweigung und die graugrüne Blattfarbe.
  Beim Vergleich der Straßenränder stützen die NSW-Luftbilder die
  Verteilung der Flecken. Aus der Luft umfasst deren Helligkeit sowohl
  Pflanzen und Schatten als auch den freiliegenden Boden.
  [Westbrooke und Miller, PDF](vegetation/botany/1995-westbrooke-mungo-vegetation.pdf) ·
  [Zeitschriftenarchiv und Lizenz CC BY-NC-SA 4.0](https://www.biodiversitylibrary.org/page/62047014) ·
  [NSW-Vegetationskarte, CC BY](https://data.nsw.gov.au/data/dataset/nsw-state-vegetation-type-map/resource/2ce3631a-782a-4a41-b8e7-41da23583bd2) ·
  [Maireana pyramidata](https://plantnet.rbgsyd.nsw.gov.au/cgi-bin/NSWfl.pl?lvl=sp&name=Maireana~pyramidata&page=nswfl) ·
  [Flora of South Australia, Chenopodiaceae](https://spapps.environment.sa.gov.au/SeedsOfSA/Flora5/Chenopodiaceae.html) ·
  [Feldaufnahme von Bluebush-Beständen](https://spapps.environment.sa.gov.au/SeedsOfSA/Flora5/Chenopodiaceae/small/Chenopodiaceae_Plate_12D.jpg) ·
  [Fowlers Gap, Black Bluebush](https://crcleme.org.au/Educ/plantdb/bbb.html) ·
  [Atriplex vesicaria](https://plantnet.rbgsyd.nsw.gov.au/cgi-bin/NSWfl.pl?lvl=sp&name=Atriplex~vesicaria&page=nswfl) ·
  [Atriplex lindleyi](https://plantnet.rbgsyd.nsw.gov.au/cgi-bin/NSWfl.pl?lvl=sp&name=Atriplex~lindleyi&page=nswfl)

- **Kalkstein und Strandsand bei Castlepoint**. Das neuseeländische
  Department of Conservation belegt das fossile Kalksteinriff und den
  Küstenpfad. Die datierten Fotos stützen den Übergang zwischen
  freiliegendem Fels, windgeprägter Vegetation und offenem Sand.
  Outshine verwendet sie für den Vergleich vom Pfad und vom Strand.
  [Schutzgebiet und Pfad](https://www.doc.govt.nz/parks-and-recreation/places-to-go/wairarapa/places/castlepoint-scenic-reserve/) ·
  [IUGS, Geologie](https://iugs-geoheritage.org/geoheritage_sites/accretionary-prism-of-castlepoint/) ·
  [Bucht, 2021](https://commons.wikimedia.org/wiki/File:Deliverance_Cove_and_Castlepoint_lighthouse.jpg) ·
  [Strand, 2007](https://commons.wikimedia.org/wiki/File:Deliverance_Cove_beach,_Castlepoint.jpg)

- **Cape Peninsula fynbos at Platteklip Gorge**. SANBI's National
  Vegetation Map provides the potential footprints of peninsula sandstone,
  granite and shale fynbos. WorldCover and mapped ground use constrain
  inferred present-day growth. SANParks and SANBI describe the shrub and
  restio growth forms. The trail photographs constrain visible proportions
  of shrub cover, bare bedding and stone treads. The city's LiDAR-derived
  contours constrain the broad relief and the Council for Geoscience map
  constrains lithology at regional scale. Individual tread stones and
  exposed bedding profiles require procedural interpretation.
  [SANBI map through Western Cape GIS](https://gis.westerncape.gov.za/server2/rest/services/SpatialDataWarehouse/Conservation/MapServer/20) ·
  [SANParks vegetation](https://www.sanparks.org/parks/table-mountain/explore/fauna-flora/vegetation) ·
  [SANBI Kirstenbosch habitat descriptions](https://www.sanbi.org/gardens/kirstenboch/safety-on-the-mountain/nursery-ravine/kirstenbosch-natural-vegetation/) ·
  [Cape Town elevation contours](https://gis.westerncape.gov.za/server2/rest/services/SpatialDataWarehouse/Elevation/MapServer/0) ·
  [Council for Geoscience map](https://dpmegis.dpme.gov.za/arcgis/rest/services/Geology/MapServer/5) ·
  [University of Cape Town geology](https://science.uct.ac.za/department-geological-sciences/geology-cape-town-0)

- **Jointed shore rock and arid granite**. The Giant’s Causeway geology
  and conservation records distinguish attached basalt columns, exposed
  intertidal shelves and plants on sheltered ledges and in crevices. Use
  Boles et al. for the diameter and calcite-filled fractures of individual
  concretions on the Moeraki strand. The Spitzkoppe field studies distinguish
  exposed convex granite, detached blocks and grus. Burke's vegetation map
  constrains the regional shrub and grass communities at 1:100,000.
  Dated ground photographs support local shape and cover comparisons.
  Photographs and regional maps leave exact rock positions and submerged
  profiles unresolved.
  [British Geological Survey](https://www.bgs.ac.uk/discovering-geology/maps-and-resources/office-geology/the-giants-causeway-and-causeway-coast/) ·
  [North Antrim Coast habitats](https://sac.jncc.gov.uk/site/UK0030224) ·
  [Boles, Landis and Dale, Moeraki concretions](https://doi.org/10.1306/212F86E3-2B24-11D7-8648000102C1865D) ·
  [Gross Spitzkoppe erosion measurements](https://www.sciencedirect.com/science/article/abs/pii/S0169555X13003152) ·
  [Burke's Spitzkoppe vegetation survey](https://the-eis.com/elibrary/search/6695)

- **Koekohe Beach elevations**. The 2021 Otago Coastal Catchments LiDAR
  supplies a 1 m projected terrain and intertidal elevation window in
  NZVD2016. Use its common grid for the bluff, the supported trail and the
  same-bed water pair. The survey constrains the wet bed only inside
  valid coverage. Local mean sea level, historical tides and water clarity
  require separate sources.
  [LINZ Data Service, Otago Regional Council, CC BY 4.0](https://data.linz.govt.nz/layer/109627-otago-coastal-catchments-lidar-1m-dem-2021/)

- **Dolomite Point coastal relief**. LINZ's 1 m BS19 terrain raster supplies
  the exposed heads and channels in NZTM2000 and NZVD2016. Use the measured
  height variation within the fitted dry supports. The offshore values
  include a flat surface and require separate bathymetric evidence. The
  October 2013 photo constrains visible rock form and cover.
  [LINZ 1 m DEM](https://data.linz.govt.nz/layer/121859-new-zealand-lidar-1m-dem/) ·
  [Bernard Spragg photo](https://commons.wikimedia.org/wiki/File:Pancake_Rocks_New_Zealand._%2810096566285%29.jpg)

- **Bastei sandstone relief**. The GeoSN 1 m DGM1 reconstructs tower and
  gully heights on the ETRS89/UTM33 grid in DHHN2016. Use both adjacent
  windows for the natural support. The dated photograph guides crown
  cover and the visible profile of ledges. The terrain model leaves
  overhangs and the masonry deck to other observations.
  [GeoSN DGM1, Datenlizenz Deutschland – Namensnennung 2.0](https://www.geodaten.sachsen.de/downloadbereich-digitale-hoehenmodelle-4851.html) ·
  [J.-H. Janßen photograph](https://commons.wikimedia.org/wiki/File:Nationalpark_Saechsische_Schweiz_Bastei_31.jpg)

- **Castildetierra erosion relief**. Use the 2017 Navarra LiDAR terrain
  model to locate the tower and main drainage channels. The geological
  guide explains the resistant sandstone cap above the eroded apron. The
  2 m grid leaves fine flutes and caprock edges to photographic evidence.
  [Navarra terrain model, CC BY 4.0](https://datosabiertos.navarra.es/dataset/spasitnaelevac_ras_mdt_2m_ve2017-xml) ·
  [Bardenas Reales geological guide](https://bardenasreales.es/wp-content/uploads/2022/09/Bardenas-Reales-Geologia-Guia-del-Visitante-CASTELLANO.pdf#page=24)

- **Zhangye sedimentary exposure**. The nomination describes folded,
  weathered siltstone, sandstone and mudstone cut by seasonal runoff. Use
  the dated photograph to constrain the exposure, channel hierarchy and
  shallow relief across contacts. The procedural section estimates local
  bed orientation and boundaries.
  [Zhangye Colorful Hills nomination](https://whc.unesco.org/en/tentativelists/6841/) ·
  [Silva photograph](https://commons.wikimedia.org/wiki/File:Zhangye_Danxia_National_Geopark_-_55358345978.jpg)

- **Ridge and valley spacing**. Perron, Kirchner and Dietrich relate valley
  spacing to the balance of fluvial incision and hillslope diffusion.
  This motivates separate channel scales and smoothly graded banks in
  the regional relief. Site imagery and terrain supply the parameters.
  [Perron et al. 2009](https://doi.org/10.1038/nature08174)

- **Substrate classification**. Use BGS lithology for bedrock names,
  Udden–Wentworth for loose sediment grain sizes and WRB for supported soil
  groups and horizons. Mapping scale and missing qualifiers constrain the
  recipe detail. Keep weathering and water exposure as local properties.
  [BGS Rock Classification Scheme](https://www.bgs.ac.uk/technologies/bgs-rock-classification-scheme/) ·
  [USGS sediment nomenclature](https://pubs.usgs.gov/of/2003/of03-001/htmldocs/nomenclature.htm) ·
  [IUSS World Reference Base](https://wrb.isric.org/documents.html)

- **Sandstone forest and exposed rock in the Saxon Switzerland National
  Park**. The habitat descriptions distinguish open silicate faces, rock
  crevices and pine woodland at forest margins. Use them to constrain
  which growth forms can occupy faces and ledges. Individual plants and
  rooting depths require site observations.
  [National park habitats](https://nationalpark-saechsische-schweiz.de/lebensraeume) ·
  [LfULG silicate rock habitat](https://www.natura2000.sachsen.de/silikatfelsen-mit-felsspaltenvegetation-24124.html)

- **Koekohe coastal scrub**. The matching 2021 surface model supplies the
  canopy height above bare earth. The Waitaki orthophoto helps delineate the
  coastal belt and check exposed slumps and canopy patches. The district
  habitat report identifies a mixture of scrub and remnant woodland. The
  observations resolve patch structure. Stem locations and the composition
  of individual crowns are inferred.
  [LINZ surface model, Otago Regional Council, CC BY 4.0](https://data.linz.govt.nz/layer/109628-otago-coastal-catchments-lidar-1m-dsm-2021/) ·
  [Waitaki coastal environment assessment, Kaihinaki](https://www.waitaki.govt.nz/files/assets/public/v/1/files/our-council/consultation/2025/pdp/technical-reports/ce_coastal-environment-technical-report-1.pdf#page=117)

- **Arthur’s Pass woodland openings**. Use aligned 1 m West Coast LiDAR
  surface and bare-earth rasters to distinguish short scrub, bare patches
  and taller crowns inside mapped indigenous forest. The source constrains
  patch height and extent. Species, individual stems and conditions on the
  date of the trail photo remain inferred.
  [LINZ West Coast surface model, West Coast Regional Council, CC BY 4.0](https://nz-elevation.s3.ap-southeast-2.amazonaws.com/west-coast/west-coast_2020-2022/dsm_1m/2193/collection.json) ·
  [Department of Conservation, Avalanche Peak route](https://www.doc.govt.nz/parks-and-recreation/places-to-go/canterbury/places/arthurs-pass-national-park/things-to-do/tracks/avalanche-peak-route/)

- **Koekohe Beach concretion positions**. The 2021 Waitaki orthophoto at
  0.3 m per pixel supports digitizing individual visible boulders and bare
  gaps between groups. Outshine fits those positions to the solved terrain
  and uses dated ground photos for exposed height, rind and septarian joints.
  The swash trace and the LiDAR elevations constrain a separate low-water
  comparison at the stage visible in the orthophoto.
  The orthophoto resolves horizontal position and approximate visible width.
  Burial, vertical form and the exact tide level remain inferred.
  [LINZ imagery tile, Environment Canterbury, CC BY 4.0](https://nz-imagery.s3-ap-southeast-2.amazonaws.com/canterbury/waitaki_2021_0.3m/rgb/2193/CC18_5000_1005.json)

- **Moist beach sand**. Nolet et al. measure how spectral reflectance
  changes with the moisture content of one beach sand. Outshine uses the
  darkening response for sand on a graded foreshore and calibrates the
  width and colour of the transition against the Waitaki orthophoto.
  Mineralogy and light vary across beaches. The laboratory measurements
  supply a response shape and the local imagery supplies the site bounds.
  [Paper](materials/2014-nolet-coastal-sand-moisture.pdf) ·
  [Publication](https://doi.org/10.1371/journal.pone.0112151)

- **Granite and sand at Anse Source d’Argent**. The La Digue outcrops
  in the sea-level proxy survey and the dated shore photographs constrain
  the placement and shape of granite at the sand and vegetation edge.
  Dronepicr's geotagged aerial photographs constrain the block groups,
  fluting and the sand openings between them. Use the mapped coast to
  register the photographs and the shore views to check the silhouettes.
  Trace the visible wet edge in the northern aerial to refine the local
  bank and share it with the bed, sand and vegetation. The photographs
  show the visible water colour at their capture times. Use separate
  sources for bathymetry and tide height.
  [Regional field synthesis](https://essd.copernicus.org/articles/13/1633/2021/index.html) ·
  [University of Hamburg, La Digue](https://www.unesco.uni-hamburg.de/en/research-focus/seychelles/snapshot-seychelles-no-2.html) ·
  [Northern headland aerial](https://commons.wikimedia.org/wiki/File:Beach_Anse_Source_d%27Argent_aerial_La_Digue_Seychelles_%2839616965691%29.jpg) ·
  [Sand pocket aerial](https://commons.wikimedia.org/wiki/File:Anse_Source_d%27Argent_beach_aerial_La_Digue%2C_Seychellen_%2839587432402%29.jpg)

- **La Digue coastal elevations.** The Seychelles Centre for GIS publishes
  a grayscale terrain cache from its 2011 orthophoto project. Its low
  elevation band constrains the coastal shelf beneath the sand, pathways
  and strand vegetation. Metric heights use a calibrated estimate from
  the visible relief and modeled shoreline level. The published tiles
  provide 8-bit display values, and the calibration does not establish a
  survey vertical datum.
  [La Digue terrain cache, CC BY 4.0](https://www.gis.gov.sc/portal/home/item.html?id=f1409f441e9f48128a530b300b3594d9)

- **Coastal strand vegetation on La Digue**. The Seychelles coastal
  vegetation inventory and the Anse Caiman trail guide identify coconut
  palms and sea cabbage on the island. Reuse the dated aerials to constrain
  the palm and shrub fringes at the sand and granite edge. The WCVP treats
  coconut as introduced in the Seychelles and resolves the guide's
  `Scaevola sericea` to the accepted `Scaevola taccada`. Use the floras to
  size the curved stipe, pinnate crown and fleshy obovate shrub leaves.
  The photographs bound where growth belongs and individual roots are
  inferred on solved ground.
  [Seychelles coastal vegetation inventory](https://unfccc.int/resource/docs/natc/sycnc2.pdf#page=204) ·
  [Anse Caiman trail guide](https://www.spga.gov.sc/sites/default/files/2022-03/leaflet-la-digue-anse-caiman.pdf) ·
  [Smithsonian coconut morphology](https://naturalhistory2.si.edu/botany/hawaiianflora/speciesdescr.cfm?genus=Cocos&species=nucifera) ·
  [Flora of Australia shrub morphology](https://profiles.ala.org.au/opus/foa/profile/Scaevola%20taccada)

- **Pale beach sand at Anse Source d’Argent**. Use the 2017 aerials to
  distinguish the fine pale beach, its darker wet margin and mixed sand
  at the backshore. Match the exposed sediment to the OpenFreeMap beach
  feature and derive wetness from the solved water contact. The photographs
  support the relative colour and placement of the material bands. The
  regional inventory describes reef-derived carbonate grains. Local mineral
  fractions are undetermined.
  [Seychelles coastal habitats](https://environment.gov.sc/seychelles-clearing-house-mechanism/ecosystems/) ·
  [Northern headland aerial](https://commons.wikimedia.org/wiki/File:Beach_Anse_Source_d%27Argent_aerial_La_Digue_Seychelles_%2839616965691%29.jpg) ·
  [Sand pocket aerial](https://commons.wikimedia.org/wiki/File:Anse_Source_d%27Argent_beach_aerial_La_Digue%2C_Seychellen_%2839587432402%29.jpg)

- **Allen Coral Atlas Partnership and Arizona State University, shallow
  reef habitat maps**. The benthic classes constrain sand, rubble, rock,
  coral/algae and seagrass cover in the La Digue lagoon. The geomorphic
  classes distinguish the shallow reef flat and crest from the outer
  slope. Use them to constrain the inferred bed and compare its visible
  cover against the dated aerial photographs for #2358. The classes do
  not supply tide heights, local soundings or species identification.
  [Dataset and classes](https://developers.google.com/earth-engine/datasets/catalog/ACA_reef_habitat_v2_0) ·
  [Data access and CC BY 4.0 attribution](https://allencoralatlas.org/resources/) ·
  [Geomorphic class reference](water/allen-coral-atlas-geomorphic-classes-v3.pdf)

- **Serra-Sandstein in Gariwerd**. Die geologische Karte im Maßstab 1:50.000
  liefert den Gesteinstyp für die prozedurale Oberfläche. Vicmap kartiert den
  anstehenden Fels im Maßstab 1:25.000. Die überlappenden Flächen stützen auch
  auf schwach geneigtem Gelände den Sandstein am Fußweg. Das Vicmap-Höhenmodell
  mit 10 m Rasterweite und australischem Höhenbezug AHD stützt Hangform,
  Felsflanke und Wegkontakt. Einzelne Stufen und Überhänge brauchen feinere
  Geländemessungen.
  [Geological Survey of Victoria](https://discover.data.vic.gov.au/dataset/geological-units-represented-as-two-dimensional-polygons-1-50000) ·
  [Vicmap Ground Type Polygon](https://discover.data.vic.gov.au/dataset/vicmap-elevation-ground-type-polygon) ·
  [Vicmap-Höhenmodell](https://discover.data.vic.gov.au/dataset/vicmap-elevation-dem-10m)

- **Kentia-Palmen in Sydney**. Die NSW Flora beschreibt die schlanken Stämme
  und ausladenden Fiederblätter von *Howea forsteriana*. Fotos kultivierter
  Exemplare aus dem Botanischen Garten zeigen Blattsilhouette und Ringnarben.
  Das städtische Baumkataster liefert Einzelstandorte, Gesamthöhe, Nord-Süd-
  Kronenbreite und Stammdurchmesser für kultivierte Palmen.
  [NSW Flora](https://plantnet.rbgsyd.nsw.gov.au/cgi-bin/NSWfl.pl?page=nswfl&lvl=sp&name=Howea~forsteriana) ·
  [Krone](https://commons.wikimedia.org/wiki/File:Gardenology.org-IMG_0949_rbgs10dec.jpg) ·
  [Stamm](https://commons.wikimedia.org/wiki/File:Gardenology.org-IMG_0955_rbgs10dec.jpg) ·
  [City of Sydney, Trees, CC BY 4.0](https://data.cityofsydney.nsw.gov.au/datasets/15c4713a688a48fcb604fc343118af05_0/about) ·
  [Arthur McElhone Reserve](https://www.cityofsydney.nsw.gov.au/parks/arthur-mcelhone-reserve)

- **Taxonomie mariner Algen**. WoRMS führt den akzeptierten Namen und die
  Aphia-ID für marine Algenrezepte. Für den Riesenkelp ist
  *Macrocystis pyrifera* mit Aphia-ID 232231 hinterlegt. Ökologie und
  Bestandsdichte folgen den jeweiligen Ortsquellen.
  [WoRMS](https://www.marinespecies.org/aphia.php?p=taxdetails&id=232231)

- **Quindío-Wachspalmen im Cocora-Tal**. Sanín und Galeano beschreiben
  Stammmaße, Wachsschicht und hängende Fiedern für das Pflanzenrezept.
  Bernal und Sanín zählen adulte Palmen auf unterschiedlich dichten
  Weideflächen und belegen die seltene natürliche Verjüngung dort.
  Der OSM-Umriss grenzt die benannte Weide ein. Die Palmenpositionen und die
  kleinräumige Dichte innerhalb der Fläche bleiben prozedurale Schätzungen.
  [Botanische Revision](vegetation/botany/2011-sanin-galeano-andean-wax-palms.pdf) ([Primärquelle](https://www.mapress.com/phytotaxa/content/2011/f/pt00034p064.pdf)) ·
  [Feldstudie](vegetation/ecography/2013-bernal-sanin-cocora-wax-palms.pdf) ([Primärquelle](https://revistas.udistrital.edu.co/index.php/colfor/article/view/3959)) ·
  [OSM-Weide](https://www.openstreetmap.org/way/625655033)

- **Nassprärie und Zypressen im Big Cypress National Preserve**. Die
  Florida Cooperative Land Cover Map lokalisiert Glades Marsh,
  Buschfeuchtland und Zypressenwald für die Bestandsplatzierung. Im
  Kirby-Storter-Ausschnitt ergänzt das National Wetlands Inventory zwei
  Mischklassen mit laubabwerfenden niedrigen Nadelgehölzen. Die Schnittflächen
  grenzen die möglichen Standorte der Zwergzypressen ein. Die Kartencodes
  enthalten keine Einzelbaumpositionen, Artanteile oder Kronendichten. Die
  FNAI-Beschreibung der Mergelprärie beschreibt niedrige, knorrige Teichzypressen
  mit schmalen Stämmen und ausgeprägten Stammfüßen. Die
  NPS-Kartierung beschreibt die dominanten Pflanzengesellschaften auf einem
  50-m-Raster. Die Februaraufnahmen vom Kirby Storter Boardwalk zeigen
  winterkahle Zwergzypressen und gerippte Stammfüße im Altbestand.
  Zwischen den Stammfüßen liegen dunkle organische Streu und einzelne Äste.
  Die Artbeschreibung des US Forest Service belegt die laubabwerfenden
  Nadeltriebe und die Wuchsform für das Taxodium-Rezept.
  Die räumliche Auflösung gilt für Bestände. Der saisonale Wasserstand
  braucht eine eigene Quelle.
  [Florida Cooperative Land Cover](https://myfwc.com/research/gis/wildlife/cooperative-land-cover/) ·
  [NWI-Daten](https://www.fws.gov/program/national-wetlands-inventory/wetlands-data) ·
  [FGDC-Klassifikation](vegetation/wetlands/2013-fgdc-wetlands-classification.pdf) ([Primärquelle](https://www.fgdc.gov/standards/projects/wetlands/nwcs-2013)) ·
  [FNAI-Mergelprärie](vegetation/wetlands/2010-fnai-marl-prairie.pdf) ([Primärquelle](https://www.fnai.org/PDFs/NC/Marl_Prairie_Final_2010.pdf)) ·
  [NPS-Kartierung](vegetation/wetlands/2020-prats-western-big-cypress-vegetation-map.pdf) ·
  [Primärquelle](https://doi.org/10.36967/nrr-2278240) ·
  [US Forest Service](https://research.fs.usda.gov/silvics/baldcypress) ·
  [Präriefoto](https://etc.usf.edu/clippix/picture/long-boardwalk-running-through-low-grass-and-dwarf-bald-cypress-trees.html) ·
  [Stammfoto](https://etc.usf.edu/clippix/picture/trunks-of-swamp-cypress-trees-close-up.html)

- **Afrikanischer Stachelbaumfarn**. Bekele-Tesemma beschreibt den schlanken,
  oft geneigten Stamm, die haftenden Blattbasen und die zwei bis drei Meter
  langen, überhängenden Wedel. Die Aufnahmen aus dem Bunga Forest vom
  31. Oktober 2003 zeigen die Fiederung, die Kronenform und die Oberflächen
  des Stamms. Die Aberdare-Flora liefert einen lokalen Höhenbereich für
  feuchten Bergwald und Bachufer. Das Nyungwe-Dossier beschreibt
  Fernbestände an Flüssen im westlichen Nationalpark.
  [Artprofil](vegetation/botany/2007-bekele-tesemma-spiny-tree-fern.pdf) ·
  [Bunga Forest](https://www.zimbabweflora.co.zw/speciesdata/species-record.php?record_id=7601) ·
  [Aberdare-Flora](https://doi.org/10.3897/phytokeys.149.48042) ·
  [Nyungwe](https://whc.unesco.org/document/192665)

- **Befestigte Straßenränder im Nyungwe-Wald**. Die Fotos der RTDA von der
  Pindura–Bweyeye-Straße zeigen schmale mineralische Randstreifen, den
  Übergang zum bewachsenen Waldboden und gefasste Entwässerungsrinnen.
  Sie dienen als Materialreferenz für Asphalt, Gesteinskörnung und Erde am
  Straßenrand. [Fertigstellung](https://www.rtda.gov.rw/updates/news-details/rtda-completes-the-upgrade-of-pindura-bweyeye-road-project) ·
  [Bauphase](https://www.rtda.gov.rw/updates/news-details/default-89ba21778e)

- **Irische Torfböden und Deckenmoore**. Die Irish Peat Soils Map liefert
  die Ausdehnung von atlantischem und montanem Deckenmoor für den
  Vegetationsatlas. Offenland und kartierte Wasserflächen begrenzen
  daraus abgeleitete Torf-, Moos- und Grasflächen. Die 100-Meter-Klassen
  geben keinen Aufschluss über kleine Wasserstände oder einzelne Pflanzen.
  Die Habitatbeschreibung für Connemara belegt die Bedeutung von
  Pfeifengras und den Wechsel von feuchten Niederungen zu Bergdeckenmooren.
  [Irish Peat Soils Map](https://data.gov.ie/dataset/irish-peat-soil-map) ·
  [Connemara National Park](https://www.nationalparks.ie/connemara/nature-conservation/)

- **Feuchtgebiete und Wasserflächen in Ontario**. Ontarios Feuchtgebietsinventar
  liefert die kartierten Fen- und Swamp-Klassen für die Verteilung von
  Schwarzfichten, niedrigem Moorbewuchs und saisonaler Torfdeckung. Das
  Ontario Hydro Network liefert fehlende Flächen des Sunday Creek für die
  gemeinsame Ufer- und Höhenanpassung. Die Karten enthalten weder genaue
  Pflanzenstandorte noch gemessene Wasserstände für das Szenario.
  [Feuchtgebietsinventar](https://data.ontario.ca/en/dataset/wetlands) ·
  [Ontario Hydro Network](https://data.ontario.ca/en/dataset/ontario-hydro-network-waterbody) ·
  [Schwarzfichte](https://research.fs.usda.gov/silvics/black-spruce) ·
  [Lederblatt](https://efloras.org/florataxon.aspx?flora_id=1&taxon_id=220002665)

- **Aufschlüsse und Felsblöcke in Connemara**. Geological Survey Ireland
  liefert die Aufschlussflächen und den Letterfrack-Granodiorit. Ihre
  Schnittfläche begrenzt die Platzierung verwitterter Blöcke und kleiner
  Steine. Die Parkbeschreibung belegt eiszeitlich abgelagerte Blöcke in
  der Region. Für Lage und Größe einzelner Blöcke liefert die Karte keine
  Vermessung. [GSI Bedrock Outcrops](https://data.gov.ie/dataset/gsi-bedrock-outcrop) ·
  [GSI Bedrock Geology](https://data.gov.ie/dataset/bedrock-geology-1100000-ireland-roi-itm) ·
  [Connemara National Park](https://www.nationalparks.ie/connemara/nature-conservation/)

- **Stein- und Korkeichen-Dehesa bei Lácara**. Die Waldkarte für Extremadura
  beschreibt Kronendeckung, dominante Baumarten und die Strauch- und
  Krautdeckung je Bestand. Sie dient als Referenz für die Dichte offener
  Eichenbestände und ihren Übergang zur Weide. Das datierte Ortsfoto zeigt
  Kronenform, tiefen Astansatz und den fließenden Übergang vom körnigen
  Wegbelag zu Gras und offenem Boden. Roig Gómez et al. verwenden
  Inventurplots zur Beschreibung von Baumdichte und Stammdurchmesser.
  Andreu et al. messen Baumhöhe, Astansatz und Kronenbreite sowie die
  jahreszeitliche Änderung der Krautschicht. Die Messungen begrenzen die
  Größenwahl der prozeduralen Eichen.
  [Waldkarte, MITECO](https://services1.arcgis.com/nCKYwcSONQTkPA4K/ArcGIS/rest/services/Mapa_Forestal_de_Extremadura/FeatureServer) ·
  [Roig Gómez et al. (2007), PDF, CC BY-NC 3.0](vegetation/botany/2007-roig-gomez-iberian-dehesa.pdf)
  ([Verlag](https://secforestales.org/publicaciones/index.php/cuadernos_secf/article/view/9597)) ·
  [Andreu et al. (2018), Feldmessungen](https://doi.org/10.3390/rs10040567) ·
  [Kew, Quercus rotundifolia](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:296696-1) ·
  [JRC, Quercus suber](https://forest.jrc.ec.europa.eu/media/atlas/Quercus_suber.pdf) ·
  [Ortsfoto vom 16. Februar 2018](https://commons.wikimedia.org/wiki/File:Camino_por_la_dehesa_que_lleva_al_dolmen_de_L%C3%A1cara_%28Extremadura%2C_Espa%C3%B1a%29.jpg)

- **Strauchschicht iberischer Dehesas**. Die Waldkarte für Extremadura
  erfasst Strauchformation, Deckungsgrad und mittlere Höhe. In Lácara
  dienen diese Felder der Platzierung niedriger Lavendel- und
  Ginsterbestände. Flora Iberica beschreibt die kleinen, blass behaarten
  Winterblätter von *Lavandula pedunculata* und die dünnen grünen
  Triebe von *Retama sphaerocarpa*. Die Feldaufnahme in Aprisco ergänzt
  einen regionalen Vergleich für die Höhe der Strauchschicht und
  die Verteilung des Ginsters.
  [Flora Iberica, Lavandula](https://www.floraiberica.es/floraiberica/texto/pdfs/12_140_37_Lavandula.pdf) ·
  [Flora Iberica, Retama](https://www.floraiberica.es/floraiberica/texto/pdfs/07_11%20Retama.pdf) ·
  [O’Brien et al. (2022), PDF, CC BY 4.0](vegetation/botany/2022-obrien-aprisco-dehesa.pdf)
  ([DOI](https://doi.org/10.1093/jpe/rtac061)).

- **Kalkrasen, Zwergsträucher und Schutt an der Nordkette**. Die
  Innsbrucker Feldaufnahme beschreibt Höhenstufen, Wuchshöhen und
  kleinräumige Deckung von Latsche und Bewimperter Alpenrose. Krainer und
  Meyer belegen den Wettersteinkalk am Hafelekar. Die datierten Fotos
  zeigen Kalkschutt, anstehenden Fels und bewachsene Rinnen am
  Goetheweg sowie die aufgelockerte Baumgrenze an der Seegrube. Das
  Tiroler Laserscan-DGM dient als unabhängige Kontrolle der Hangform.
  Die Tiroler Waldflächenkarte grenzt Hochwald von forstlichen
  Strauchflächen ab. Latschen und Grünerlen teilen sich dort eine Klasse.
  [Feldaufnahme, Abschnitt 3.2](https://dafne.at/content/report_release/22edb5ce-3891-43a9-9f84-5be35ae32848_1.pdf) ·
  [Regionale Geologie](https://www.natura.museum/wp-content/uploads/2020/05/GeoAlp_013_0215-0228.pdf) ·
  [Goetheweg](https://commons.wikimedia.org/wiki/File:Innsbruck_seen_from_Goetheweg_LSG_Nordkette_2023-09-25_01.jpg) ·
  [Seegrube](https://commons.wikimedia.org/wiki/File:Station_Seegrube_Innsbruck_2023-09-25_01.jpg) ·
  [Tiroler DGM](https://www.data.gv.at/datasets/0454f5f3-1d8c-464e-847d-541901eb021a) ·
  [Tiroler Waldflächenkarte](https://www.datahub.tirol/leistungen/datenkatalog&genericpageid=4340)

- **Vegetationsdeckung auf alpinem Kalkschutt**. Luca Giupponi, Valeria
  Leoni, Davide Pedrali, Marco Zuccolo und Alessio Cislaghi beschreiben am
  Monte Cavallo wechselnde Anteile von Bewuchs und Geröll sowie den
  Zusammenhang mit Korngröße und Bodenstabilität. Die Studie dient als
  Referenz für gemischte Schutt- und Grasflächen. Die Breite einzelner
  Übergänge wird durch die örtlichen Bilder und Geländedaten beurteilt.
  [Originalartikel](https://doi.org/10.1007/s11104-022-05760-3) ·
  [Unverändertes PDF](terrain/2023-giupponi-alpine-limestone-scree.pdf) ·
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

- **Pflanzengesellschaften in White Sands**. Muldavin et al. ordnen den
  kartierten Gipsdünen, Dünensenken und alluvialen Strauchflächen ihre
  Pflanzenassoziationen zu. Outshine nutzt die Tabellen zur Auswahl von
  Yucca, Sträuchern und Horstgräsern. Die Kartiereinheiten beschreiben
  Mischbestände. Outshine bestimmt die einzelnen Wuchspositionen prozedural.
  [Tabellenauszug](vegetation/botany/2019-white-sands-vegetation-map-tables.pdf) ·
  [Vollständiger Bericht](https://irma.nps.gov/DataStore/Reference/Profile/2260027) ·
  [NPS-Wuchsformen der Soaptree-Yucca](https://www.nps.gov/whsa/learn/nature/plant-survival-strategies.htm)

- **Kalklichtungen in Tennessee**. Die NPS-Kartierung trennt offene
  annuelle Grasfluren von Gebüsch und Mischbeständen aus Rotwacholder.
  Outshine nutzt die offenen Kartiereinheiten für die Kronenplatzierung
  und den Übergang von verwittertem Kalkstein zu bewachsenem Boden.
  Cartwright und Hui belegen, wie Bodentiefe, Feuchte und Vegetationsdeckung
  innerhalb der Lichtungen variieren. Der US Forest Service beschreibt die
  dichten Jugendkronen, breiteren Altkronen und anliegenden Schuppenblätter
  des Virginischen Wacholders. Die USNVC-Assoziation ordnet ihn den
  kartierten Wacholderbeständen zu.
  [NPS-Vegetationskartierung](https://irma.nps.gov/DataStore/Reference/Profile/2233396) ·
  [Cartwright und Hui](vegetation/botany/2015-cartwright-hui-cedar-glades.pdf) ·
  [US Forest Service](https://research.fs.usda.gov/feis/species-reviews/junvir) ·
  [USNVC CEGL007124](https://data.usgs.gov/usnvc-explorer/unitDetails/683735)

- **Äolische Sande und feuchte Ufersäume**. Die Namib-Dokumentation
  beschreibt eisenoxidgefärbte Quarzkörner und die stärkere Rotfärbung
  landeinwärts. Die IUCN dokumentiert die hellen Dünen und saisonalen
  Lagunen der Lençóis Maranhenses. Outshine nutzt diese Belege zur
  Farbwahl für kartierte Sande. Die optischen Messungen von Twomey et al.
  begründen die geringere diffuse Reflektanz auf feuchtem Sand neben
  der gelösten Uferlinie. Die NPS-Kartierung grenzt in White Sands Gipsdünen
  und ihre Zwischenflächen ab. Die Herkunft der Sande von Sigatoka aus
  verwittertem Vulkangestein stützt dort ein dunkleres Küstensandprofil.
  Die Nahaufnahme des NPS aus White Sands zeigt wechselnde Rippelabstände,
  Verzweigungen und glattere Bereiche. Sie dient der Kalibrierung der
  Rippelform. Die Auckland-Aufnahme zeigt Ablagerungen und Strandsäume in
  Karekare aus der Luft. Der Begleittext belegt schwarzen Eisensand und
  lückigen Grasbewuchs auf den Vordünen. Die Strandaufnahme von 2010 dient
  dem Vergleich von Sandfarbe und Feuchtesaum auf Augenhöhe. Die Fotos
  geben keine Messwerte für Reflektanz oder Gezeitenstand vor.
  [Namib-Sandmeer](https://whc.unesco.org/uploads/nominations/1430.pdf) ·
  [IUCN-Evaluierung Lençóis Maranhenses](https://whc.unesco.org/document/208457) ·
  [Twomey et al.](https://opg.optica.org/ao/abstract.cfm?uri=ao-25-3-431) ·
  [NPS-Kartierung White Sands](https://irma.nps.gov/DataStore/Reference/Profile/2253430) ·
  [NPS-Rippelaufnahme, 2011](https://npgallery.nps.gov/AssetDetail/fea4a9f4-155d-451f-677f-79d82b5e112e) ·
  [Auckland Council, Karekare, 2019](https://www.tiakitamakimakaurau.nz/discover-tamaki-makaurau/learn-about-your-area/bfa-karekare-dunes/) ·
  [Karekare Beach, 2010](https://commons.wikimedia.org/wiki/File:Karekare_Beach_in_2010.jpg) ·
  [Dickinson, Sigatoka](https://www.sciencedirect.com/science/article/pii/0037073868900316)

- **Wegspuren in den Dünen von Karekare**. Die Aufnahme am Zion-Hill-Rundweg
  zeigt, wie Tritt und Fahrspuren im dunklen Eisensand durch Relief und
  Verdichtung sichtbar bleiben. Outshine nutzt die Aufnahme für die
  Materialwirkung am Sandkontakt. Den Verlauf des Fußwegs liefert die
  kartierte Route. Die Stärke der Verdichtung wird anhand der Aufnahme
  angenähert.
  [Zion Hill Track, Dünenaufnahme](https://freewalks.nz/auckland/mt-zion-walking-track/track/)

- **Dünenpflanzen in Karekare**. Auckland Council belegt Kōwhangatara
  und Pīngao für die aktiven Vordünen. Flora of New Zealand beschreibt
  die kriechenden Ausläufer, schmalen Blätter und kugeligen weiblichen
  Fruchtstände von Kōwhangatara. Die NZPCN-Beschreibung stützt die
  aufrechten, im trockenen Zustand goldenen Blätter von Pīngao und
  dessen Vorkommen auf bewegtem Sand. Outshine verwendet diese Angaben
  für Wuchsformen und Standortwahl. Einzelpositionen und Dichte bleiben
  aus Sand, Bewuchs und Uferverlauf abgeleitet.
  [Auckland Council](https://www.tiakitamakimakaurau.nz/discover-tamaki-makaurau/learn-about-your-area/bfa-karekare-dunes/) ·
  [Flora of New Zealand](https://www.nzflora.info/factsheet/taxon/Spinifex-sericeus.html) ·
  [Spinifex-Fruchtzeit](https://www.nzpcn.org.nz/flora/species/spinifex-sericeus/) ·
  [Pīngao, NZPCN](https://www.nzpcn.org.nz/flora/species/ficinia-spiralis/)

- **Quarzsand und klares Wasser auf K’gari**. Queensland Parks
  beschreibt Boorangoora als hochliegenden Dünensee mit einer stauenden
  Schicht aus organischem Material und Sand. Die datierten Aufnahmen
  zeigen den breiten hellen Ufersaum und den durch flaches Wasser
  sichtbaren Sandboden. Sie dienen der Prüfung von Ufermaterial,
  Untergrundsicht, Lichtlinien auf flachem Sandgrund und Übergang zum Küstenwald.
  [Queensland Parks](https://parks.qld.gov.au/parks/kgari-fraser/about/culture) ·
  [Strand, Mai 2006](https://commons.wikimedia.org/wiki/File:Fraser_island_Lake_McKenzie_inland_beach_-_panoramio.jpg) ·
  [Sicht auf den Sandboden, Oktober 2020](https://commons.wikimedia.org/wiki/File:Lake_Mackenzie_water.jpg)

- **Grundsicht in saisonalen Dünenlagunen**. Die Aufnahme der Lagoa Azul
  zeigt hellen Sand durch flaches Wasser bis in den Übergang zum tieferen
  Becken. Die Aufnahme vom November zeigt freigelegten Boden bei niedrigem
  Wasserstand. Die beiden Ansichten dienen als Referenz für Grundsicht und
  saisonal wechselnde Übergänge in den Lençóis Maranhenses.
  [Lagoa Azul, Juni 2014](https://commons.wikimedia.org/wiki/File:Lagoa_Azul_de_Barreirinhas.jpg) ·
  [Dünenlagune, November 2024](https://commons.wikimedia.org/wiki/File:Sand_to_lagoon_in_sanddunes,_Len%C3%A7%C3%B3is_Maranhenses.jpg)

- **Tonpfannen im Namib-Sandmeer**. Feder et al. unterscheiden anhand von
  Feldbeobachtungen und Fernerkundung feinkörnige Ablagerungen in den
  Senken, fluvial umgelagerte Sedimente und aktiven Dünensand. Die
  Ergebnisse stützen die Materialtrennung im Deadvlei. Eine datierte
  Nahaufnahme ergänzt Maßstab und Form der Trockenrisse.
  [Publikation](https://doi.org/10.1080/17445647.2018.1526719) ·
  [PDF, CC BY 4.0](terrain/jom/2018-sossusvlei-sedimentary-facies.pdf) ·
  [Bodenaufnahme vom 7. Oktober 2009](https://commons.wikimedia.org/wiki/File:Dead_Vlei_Kalkkruste.jpg)

- **Unabhängige Standorte für die Vegetationsabnahme**. Die Welterbeliste
  der UNESCO liefert amtliche Koordinaten und dauerhaft referenzierbare
  Gebiete. Outshine nutzt sie, um Kontrollgebiete nach Kontinent und Habitat
  auszuwählen. Begehbare Kamerapositionen und datierte Bildbelege kommen
  aus der jeweiligen Ortsrecherche.
  [UNESCO World Heritage List](https://data.unesco.org/explore/assets/whc001/)

- **Lokale Habitate mit ähnlicher Satellitenbedeckung**. Nepals
  Nationalparkbehörde kartiert Grasflächen und ihre Entstehung in der
  Rapti-Aue. Der Cajas-Managementplan unterscheidet Páramo-Grasland und
  weitere Höhenhabitate. Die Pflanzenliste von Zealandia hilft bei der
  Auswahl der Wuchsformen im regenerierenden Wald. Outshine nutzt diese
  Belege für die Standortabnahme und zur Einordnung der Atlasdaten.
  [Chitwan-Graslandkartierung](https://dnpwc.gov.np/media/publication/GRASSLAND_HABITAT_MAPPING_CNP.pdf) ·
  [Cajas-Managementplan](https://www.ambiente.gob.ec/wp-content/uploads/downloads/2018/03/ACUERDO-001-ANEXO-PAQUE-NACIONAL-CAJAS.pdf) ·
  [Zealandia-Pflanzenliste](https://www.visitzealandia.com/learn/nature-and-wildlife/plants/)

- **Laubstreu in den Polylepis-Hainen am Páramo**. Pinos et al. untersuchten
  Laubfall und Zersetzung in Beständen von *Polylepis reticulata* im
  Cajas-Nationalpark. Die Feldbelege stützen organisches Streurelief in den
  Hainen. Outshine kombiniert dort die montane Biomklasse mit örtlich
  erfasster Baumbedeckung und der gelösten Waldbodenfläche. Die genaue
  Höhe und Verteilung der Mulden bleiben Modellannahmen. Die
  Bestandsmessungen aus dem Inneren der Waldinseln liefern außerdem
  Vergleichswerte für Stammabstand und Blattfläche. Die kartierte
  Waldgrenze bestimmt den Übergang zu lichteren Rändern.
  [Pinos et al.](https://doi.org/10.1659/MRD-JOURNAL-D-16-00004.1)

- **Polylepis-Kronen und Papierborke am Páramo**. Die Belege 1108 und 5402
  von der Laguna Toreadora geben Wuchshöhen und Merkmale von
  *Polylepis reticulata* vor. Die Monografie dokumentiert gefiederte
  Blätter, helle Blattunterseiten und die Rinde. Bestandsstudien im Cajas
  geben Größenordnungen für Stammdichte und Blattfläche. Die Wegfotos
  zeigen die Biegung der Stämme aus Fußgängerperspektive. Outshine nutzt
  *P. reticulata* als Wuchsform für den belegten Habitattyp. Der Bestand
  im Park kann auch *P. simpsoniae* enthalten.
  [Herbarbeleg 1108](https://herbario.uazuay.edu.ec/muestras/polylepis-reticulata-1108) ·
  [Herbarbeleg 5402](https://herbario.uazuay.edu.ec/muestras/polylepis-reticulata-5402) ·
  [Boza Espinoza und Kessler, CC BY 4.0, Auszug S. 1 und 129–132](vegetation/botany/2022-boza-kessler-polylepis-reticulata-excerpt.pdf) ·
  [Bestandsstudie](https://bibliotecadigital.exactas.uba.ar/download/ecologiaaustral/ecologiaaustral_v028_n01bis_p249.pdf) ·
  [Wegfotos](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Rippenfarn im Polylepis-Bestand an der Laguna Toreadora**. Herbarbeleg
  5492 dokumentiert einen terrestrischen *Blechnum loxense* mit rotbrauner
  Blattspindel. Die Oyacachi-Flora beschreibt ledrige, einfach gefiederte
  Wedel mit schmalen, eingerollten Fiedern und dichtere Gruppen am
  Waldrand. Das Rezept nutzt diese Merkmale mit der WCVP-Verbreitung
  und dem gelösten Waldboden. Die Bestandsdichte vor Ort bleibt eine Annahme.
  [Herbario Azuay](https://herbario.uazuay.edu.ec/muestras/blechnum-loxense-5492) ·
  [Romoleroux et al., S. 30](https://repositorio.puce.edu.ec/server/api/core/bitstreams/81d438c7-f5e1-4bf0-9c36-3a3c6cc64b8c/content#page=30) ·
  [Kew](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:77186436-1)

- **Wegoberflächen am Übergang vom Páramo zum Polylepis-Wald**. Die
  Fotostrecke zu Toreadora und Lagunas Unidas zeigt dunkle Erde, eingebettete
  kantige Steine und unterschiedlich bewachsene Ränder entlang der Route.
  Die Aufnahmen dienen zur Kalibrierung des steinigen Trittmaterials.
  [Fotostrecke im Cajas-Nationalpark](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Eingebettete vulkanische Gerölle bei Toreadora**. Der Parkplan
  nennt rhyolithische und rhyodazitische Tuffe sowie Brekzien der
  Chulo-Einheit am See. Navarrete et al. ordnen den See der glazialen
  Landschaft zu. Die Wegfotos belegen flache, kantige Gerölle und
  gröbere Blöcke unter Polylepis. Sie bestimmen das Größenverhältnis
  und die verwitterte Oberfläche für das geometrische Modell.
  [Parkplan](https://www.ambiente.gob.ec/wp-content/uploads/downloads/2018/03/ACUERDO-001-ANEXO-PAQUE-NACIONAL-CAJAS.pdf#page=30) ·
  [Navarrete et al., Auszug aus S. 1 und 12](terrain/2022-navarrete-cajas-geosites-excerpt.pdf) ·
  [Wegfotos](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Flechten und Moose auf Stein im Cajas-Nationalpark**. Granda Macas
  erfasst Flechten und Moose auf Gestein, Waldboden und Bäumen in
  Polylepis-Beständen. Der Substratnachweis stützt die Eignung geschützter
  Steinflächen am Boden. Die Wegfotos zeigen freiliegende Bruchflächen
  und bodennahen Bewuchs nebeneinander. Sie dienen zur Kalibrierung von
  Verwitterungsrelief und lückigem Bewuchs auf einzelnen Geröllen.
  [Granda Macas und Benítez Chávez](https://dspace.utpl.edu.ec/handle/20.500.11962/23203) ·
  [Wegfotos](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Bryophytenmatten auf Waldboden im andinen Páramo**. Das Cajas-Inventar
  belegt terrestrische Bryophyten. Gradstein und León-Yánez dokumentieren
  unterschiedliche Mattenformen in andinen Wäldern mit verschiedenem
  Feuchteklima. Die Wegfotos aus Cajas zeigen kleine grüne Polster im
  Wechsel mit offener Streu und Stein. Outshine verwendet diese Schichtung
  für bodennahe Matten mit feinem Relief. Welche Arten die einzelnen
  Polster im Foto bilden, bleibt offen.
  [Cajas-Inventar](https://dspace.utpl.edu.ec/handle/20.500.11962/23203) ·
  [Gradstein und León-Yánez, CC BY-NC 4.0](https://doi.org/10.1080/23766808.2020.1809273) ·
  [Wegfotos](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Horstgras im andinen Páramo**. Ansaloni et al. grenzen die
  Horstgrasfluren von Feuchtflächen, Fels und Polylepis-Wald ab. Der
  Herbarbeleg 8399 bestätigt *Cinnagrostis intermedia* bei Toreadora.
  Die illustrierte Flora beschreibt eingerollte Blätter und Horstmaße
  für das prozedurale Modell. Kew führt *Calamagrostis intermedia*
  als Synonym.
  [Ansaloni et al., CC BY 4.0](vegetation/botany/2022-ansaloni-cajas-paramo-flora.pdf) ·
  [Herbarbeleg](https://herbario.uazuay.edu.ec/muestras/calamagrostis-intermedia-8399) ·
  [Illustrierte Flora](https://www.mobot.org/mobot/ParamoCajas/results.aspx?taxname=Calamagrostis+intermedia) ·
  [Kew](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:77206631-1)

- **Humus und Streu zwischen den Páramo-Horsten**. Die Cajas-Flora
  beschreibt die organikreichen Andosole der Region. SoilGrids liefert
  die räumliche Vorinformation zum Kohlenstoffgehalt. Die Wegaufnahmen
  zeigen freiliegenden dunklen Boden und trockene Pflanzenreste an den
  Horsten. Outshine nutzt diese Belege für Bodenfarbe, flaches Relief und
  kleinräumige Streubedeckung.
  [Cajas-Flora](vegetation/botany/2022-ansaloni-cajas-paramo-flora.pdf) ·
  [SoilGrids](https://docs.isric.org/globaldata/soilgrids/) ·
  [Wegaufnahmen](https://kbmisc.com/blog/cajas-national-park-ecuador/)

- **Kiokio in Neuseeland**. Die Artenliste von Karori belegt Kiokio für
  das Schutzgebiet. Die NZPCN-Beschreibung dient als Vorlage für
  sterile und fertile Wedel, Fiederung und feuchte Standorte. Outshine
  verknüpft den dort verwendeten Namen *Parablechnum novae-zelandiae*
  mit dem akzeptierten Namen *Blechnum novae-zelandiae* aus WCVP v16.
  [Artenliste Karori](https://www.nzpcn.org.nz/publications/plant-lists/lists/karori-sanctuary-and-nursery-karn/printer-friendly/) ·
  [NZPCN-Artbeschreibung](https://www.nzpcn.org.nz/flora/species/parablechnum-novae-zelandiae/)

- **Waldweg in Zealandia**. Die Aufnahme vom Karori Trail zeigt lose
  Blattstreu am gepflegten Weg und unregelmäßige, mit Farnen bewachsene
  Ränder. Sie dient als Vergleich für den Übergang zum Waldboden.
  Die Höhe kleiner Mulden und Humuspolster bleibt eine Modellannahme.
  [Karori Trail, 15. Juni 2008](https://commons.wikimedia.org/wiki/File:Karori_Trail_-_Flickr_-_Teacher_Traveler_(1).jpg)

- **Rotbuchenwald und Ufer von Kerr Bay am Lake Rotoiti**. Das Department
  of Conservation beschreibt neuseeländische Rotbuchen am Bellbird Walk und Seggen,
  Binsen, Farne und Moose in der feuchten Senke. Das Wegfoto dient als
  Vergleich für die Waldschichten und den hellen Feinkies am gepflegten
  Weg. Die datierte Uferaufnahme zeigt den durchgehenden Waldrand und niedrigen Nebel über
  ruhigem Wasser. Der mittlere Secchi-Wert von 10,4 m bei Novis und
  Schallenberg liefert eine Ausgangsgröße für die Seeoptik. Die lokalen
  Sichtverhältnisse und das Flachwasserprofil bleiben Schätzungen.
  [DOC, Kerr Bay Walks](https://www.doc.govt.nz/parks-and-recreation/places-to-go/nelson-tasman/places/nelson-lakes-national-park/things-to-do/tracks/lake-rotoiti-kerr-bay-walks/) ·
  [Kerr Bay, 19. Mai 2010](https://commons.wikimedia.org/wiki/File:View_of_Lake_Rotoiti_from_Kerr_Bay_in_St_Arnaud_(4671533263).jpg) ·
  [Novis und Schallenberg, Tabelle 1](https://www.envirolink.govt.nz/assets/Envirolink/2101-TSDC170-Risk-assessment-for-the-development-of-mucilage-events-lake-snow-in-Lakes-Rotoiti-and-Rotoroa-Tasman-District.pdf)

- **Mulden und Humuspolster in gemäßigten Laubwäldern**. Die
  Geländeaufnahmen von Kooijman et al. belegen unregelmäßiges Relief von
  wenigen Zentimetern. Für Nelson und North Westland beschreibt Webster
  Aufbau und Stärke der organischen Auflage in Buchenwäldern. Outshine
  nutzt diese Quellen für die Größenordnung des groben Streureliefs und
  lässt es zu den gelösten Weg- und Uferkontakten auslaufen.
  [Kooijman et al.](https://doi.org/10.1016/j.scitotenv.2019.05.285) ·
  [Webster, unveröffentlichter Bericht](https://digitallibrary.landcareresearch.co.nz/digital/api/collection/p20022coll6/id/134/download)

- **Geländeform in Zealandia**. Das 1-m-Geländemodell von 2025 ergänzt
  die Form von Böschungen und Mulden in der Python-Referenz. Outshine
  verwendet einen gepinnten Ausschnitt in NZTM2000 und NZVD2016 und
  blendet am Rand und an kartierten Wegkorridoren zum gröberen
  Geländemodell über. Die Höhen des
  Reservoirs kommen aus dem separaten Wasserprofil. Die Auflösung
  reicht für die Geländeform. Blattstreu und feines Relief werden
  prozedural ergänzt. Auf kartierten Waldflächen steuert die Differenz zum
  zeitgleichen Oberflächenmodell die Höhe und Platzierung niedriger Kronen.
  Sie beschreibt Kronenfelder als Grundlage für regional plausible Wuchsformen.
  Vermessung durch Aerial Surveys für Wellington
  City Council. Datenbezug über Toitū Te Whenua Land Information New
  Zealand unter CC BY 4.0.
  [LINZ, Wellington City LiDAR 1m DEM](https://data.linz.govt.nz/layer/123727-wellington-city-lidar-1m-dem-2025/) ·
  [LINZ, Wellington City LiDAR 1m DSM](https://data.linz.govt.nz/layer/123728-wellington-city-lidar-1m-dsm-2025/)

- **Küstenmammutbäume und Schwertfarne am Prairie Creek**. Die Parkkartierung
  grenzt alten Küstenmammutbaumwald und alte Sitkafichtenbestände räumlich ab.
  Messungen an Waldbeständen stützen die Größenordnung der Stämme, die hoch
  angesetzten Kronen und die Schwertfarne im Unterwuchs. Outshine nutzt die
  Karte für die Bestandswahl und die Messungen für prozedurale Baumformen.
  Die Flora of North America beschreibt die bogigen Wedel, den unbefiederten
  Stielansatz und die gesägten Fiedern mit basalem Öhrchen. Diese Merkmale
  bestimmen das Rezept für *Polystichum munitum*. Der NPS belegt die Art im
  feuchten Redwood-Unterwuchs. Einzelpflanzen und ihre lokale Dichte bleiben
  prozedurale Annahmen.
  [NPS Park Atlas](https://irma.nps.gov/DataStore/Reference/Profile/2316675) ·
  [Van Pelt et al., Bestandsstruktur](vegetation/botany/2016-coast-redwood-stand-structure.pdf)
  ([DOI](https://doi.org/10.1016/j.foreco.2016.05.018), [CC BY-NC-ND 4.0](https://creativecommons.org/licenses/by-nc-nd/4.0/)) ·
  [USFS Silvics](https://research.fs.usda.gov/silvics/redwood) ·
  [Flora of North America](https://efloras.org/florataxon.aspx?flora_id=1&taxon_id=200004619) ·
  [NPS, Common Ferns of Redwoods](https://www.nps.gov/redw/planyourvisit/upload/Common_Native_Ferns-with-black-bar-508.pdf)

- **Redwood-Sauerklee in schattigen Küstenwäldern**. Der NPS nennt
  *Oxalis oregana* als häufigen Bodendecker unter Mammutbäumen. Die Flora
  of North America beschreibt die gestielten, dreiteiligen Blätter mit
  verkehrt herzförmigen Fiederblättchen. Outshine verwendet diese Merkmale
  für die Nahgeometrie und das bei Kew belegte natürliche Areal für die
  Platzierung. Koloniegrenzen und lokale Deckung sind abgeleitet.
  [NPS, Plants](https://home.nps.gov/redw/learn/nature/plants.htm) ·
  [Flora of North America](https://efloras.org/florataxon.aspx?flora_id=1&taxon_id=250101502) ·
  [Kew, Plants of the World Online](https://powo.science.kew.org/taxon/178283-2)

- **Feuchte Wälder in Lynn Canyon und Shiratani**. Das datierte Panorama
  aus Lynn Canyon zeigt offene Nadelstreu und Moos an Stammbasen. Die
  Aufnahmen aus Shiratani zeigen Moos auf Granit, Wurzeln am Weg und
  Lücken zwischen den bewachsenen Blöcken. Die Standortbeschreibungen
  stützen die Zuordnung zu den Waldgesellschaften und zum Substrat.
  Die Renderkameras und die einzelnen Steine und Pflanzen sind abgeleitet.
  [Lynn Canyon, Panorama von frostnova](https://commons.wikimedia.org/wiki/File:Lynn_Canyon_forest.jpg) ·
  [Lynn Canyon Ecology Centre, Wege](https://ecologycentre.ca/trail-information/) ·
  [Shiratani, Detailaufnahme von David Stanley](https://commons.wikimedia.org/wiki/File:Moss-Covered_Rocks_(32190383762).jpg) ·
  [Japanisches Umweltministerium, Shiratani](https://www.env.go.jp/en/park/yakushima/ywhcc/route/destination.html)

- **Yakushima granite ravines**. The GSJ Seamless Digital Geological Map
  of Japan V2 gives the granite extent at 1:200,000. Outshine combines it
  with mapped open channels and solved terrain to infer bank block sites.
  Forestry Agency descriptions and dated photos constrain visible forms.
  Individual blocks, stream width and water level require finer evidence.
  [Geological Survey of Japan, AIST](https://gbank.gsj.jp/seamless/use_en.html) ·
  [Japan Forestry Agency, Shiratani](https://www.rinya.maff.go.jp/e/national_forest/recreation_forest/yakushima_shiratani.html)

- **Small ferns on humid stone**. The dated Shiratani close-up shows small,
  pinnate fronds hanging from moss-covered rock. It guides the stature
  and orientation of the inferred rock fern layer. Species, root
  microsites and cover at the render camera remain unresolved.
  [David Stanley, Shiratani, 2016](https://commons.wikimedia.org/wiki/File:Moss-Covered_Rocks_(32190383762).jpg)

- **Astform in Küsten-Douglasien**. Ishii und Wilson vermessen lebende und
  abgestorbene Äste alter Küsten-Douglasien in den westlichen Kaskaden.
  Die starke Streuung der Astgrößen in der unteren Krone dient als Vorlage
  für unterschiedlich lange Äste innerhalb eines Quirls. Das Lynn-Canyon-Panorama
  zeigt abfallende Astbögen mit teilweise aufwärts gerichteten Enden. Es
  dient als Formreferenz für die gekrümmten Hauptachsen. Krümmung,
  Astlängen jüngerer Bäume und Ausrichtung der Seitentriebe sind Rezeptparameter.
  [Kronenstruktur nach Ishii und Wilson](https://www.fsl.orst.edu/rna/Documents/publications/crown%20structure%20of%20old-growth%20douglas%20fir%20in%20pub2835.pdf) ·
  [Lynn Canyon, Panorama von frostnova](https://commons.wikimedia.org/wiki/File:Lynn_Canyon_forest.jpg)

- **Western hemlock branch form**. The species descriptions guide the spreading
  attachment of main limbs and the downward sweep of their outer axes and sprays.
  Cameron et al. relate branch reach above crown contact to height in
  Vancouver Island stands. Outshine uses the distinction between the crown's
  widest region and its lower limbs to shape young trees. Ishii et al.
  measured many short laterals interspersed with longer ones in Washington
  stands. Their branch diagrams and understory photograph guide the irregular,
  flattened sprays of the young form, with shorter proximal shoots and longer
  forks farther out. Individual limb lengths, angles and curvature are
  procedural estimates.
  [Cameron et al. (2020), CC BY 4.0](vegetation/botany/2020-cameron-western-hemlock-crown-profile.pdf) ·
  [Publication](https://doi.org/10.3390/f11030281) ·
  [Ishii, Ford and Sprugel (2003), figures 4 and 8](https://eprints.lib.hokudai.ac.jp/repo/huscap/all/22165/6%282%29_P99-109.pdf) ·
  [Natural Resources Canada](https://tidcf.nrcan.gc.ca/en/trees/factsheet/119) ·
  [Burke Herbarium](https://burkeherbarium.org/imagecollection/taxon.php?Taxon=Tsuga+heterophylla)

- **Kronenschichtung im Tieflandregenwald Borneos**. Milodowski et al. verbinden
  Waldinventuren mit LiDAR. Die beiden Danum-Parzellen liefern Größenordnungen
  für das obere Kronendach und die Blattdichte der unteren Schichten.
  Outshine nutzt sie für Stammhöhen und Kronenschichten der prozeduralen
  Tieflandformen. Die Studie beschreibt Bestände auf Parzellenebene.
  [PDF](vegetation/botany/2021-milodowski-borneo-canopy-structure.pdf) ·
  [Publikation](https://doi.org/10.1111/1365-2664.13895)

- **Flache Seitenwurzeln an ausgewachsenen Laubbäumen**. Devine und
  Harrington haben Wurzelsysteme der Oregon-Weiß-Eiche in
  Schmelzwassersedimenten freigelegt und vermessen. Die beobachteten
  Seitenwurzeln und ihre ungleichmäßige Ausrichtung stützen die Form
  der prozeduralen Wurzeln am Stammfuß. Die sichtbare Freilegung und
  die Verhältnisse in anderen Waldtypen bleiben lokale Annahmen.
  [PDF](vegetation/botany/2005-devine-harrington-oregon-white-oak-roots.pdf) ·
  [US Forest Service](https://research.fs.usda.gov/treesearch/27162)

- **Atlantische Mangroven am Gezeitenrand**. Die Habitatbeschreibung für
  Tampa Bay belegt den Gradient vom wasserwärts gelegenen Rotmangrovensaum
  zur höher stehenden Schwarzmangrove. Die Quellen unterscheiden seitliche
  Stützwurzeln und senkrechte Atemwurzeln. Outshine nutzt den Küstenabstand
  als Näherung für den Gradient innerhalb der kartierten Mangrovenflächen
  und setzt sichtbare Wurzeln auf den gelösten Boden.
  [Florida Fish and Wildlife Conservation Commission](https://gis.myfwc.com/boating_guides/Tampa_Bay/pages/native_habitats.html) ·
  [ERDC, Mangroven an der Küste](vegetation/botany/2021-erdc-mangrove-coastal-protection.pdf)

- **Pflanzengesellschaften in japanischen Hochmooren**. Die Vegetationskarte
  des japanischen Umweltministeriums liefert abgegrenzte Moor- und
  Grasgesellschaften. Das Feuchtgebietsinventar beschreibt Pfeifengras und
  Torfmoose für Yashimagahara. Outshine nutzt die Karte zur Platzierung
  offener Vegetation und das Inventar für die prozedurale Moos- und Torfdecke.
  [Vegetationskarte](https://www.biodic.go.jp/kiso/vg/vg_kiso.html) ·
  [Feuchtgebietsinventar](https://www.env.go.jp/nature/important_wetland/wetland/w239.html) ·
  [Lizenz und Namensnennung](https://www.biodic.go.jp/copyright/terms_of_service.html)

- **Mehrstämmige Bergbirken im skandinavischen Fjäll**. Messungen bei Abisko
  stützen die Zahl und Stärke der Stämme einer Bergbirke. Die Feldschicht
  enthält Heidelbeere, Preiselbeere und Krähenbeere. Outshine nutzt die
  Messungen für Wuchsformen und Unterwuchs in kartierten Waldflächen der
  skandinavischen Birkenwald-Ökoregion.
  [Friggens et al., Bergbirkenwald](vegetation/botany/2022-friggens-mountain-birch-understorey.pdf) ·
  [Feldinventar am Njakajaure-Weg](https://www.stationlinne.se/sv/forskning-research/the-swedish-malaise-trap-project-smtp/traps/trap-id-50-abisko-birch-forest/)

- **Zedern und immergrüne Eichen im Mittleren Atlas**. Die Kartierung bei
  Azrou belegt Zedernbestände und Mischwälder mit immergrünen Eichen. Sie
  stützt die Auswahl der Wuchsformen und den Vergleich von Rein- und
  Mischbeständen im Entwicklungskorpus um Ifrane.
  [Kartierung bei Azrou](vegetation/botany/2017-map-atlas-cedar-azrou.pdf) ·
  [DOI](https://doi.org/10.3390/ijgi6090275)

- **Macchie auf Kalkhängen am Ichkeul-See**. Kirk, Hébert und Goldsmith
  erfassen Kräuter und Gehölze auf 78 Probeflächen entlang der Feuchte- und
  Beweidungsgradienten am Djebel Ichkeul. Die Erhebung stützt die
  unabhängige Prüfung der Vegetationsstruktur auf den Hängen.
  Die UNESCO-Gebietsbeschreibung belegt den saisonalen Wechsel von
  Wasserstand und Salzgehalt im angrenzenden Feuchtgebiet.
  [Kirk et al. (2019), PDF](vegetation/botany/2019-kirk-ichkeul-maquis.pdf) ·
  [Erhebungsdaten](https://catalogue.ceh.ac.uk/documents/4e36cdfa-0281-423f-99a8-e7c331b2e0d1) ·
  [UNESCO-Gebietsbeschreibung](https://whc.unesco.org/en/list/8/)

- **Immergrünes Gebüsch an den Hängen des Cap Bon**. Die tunesische
  Vegetationsbeschreibung unterscheidet Bestände mit Berberthuja, Wacholder
  und Kermeseiche auf der Halbinsel. Die Feldaufnahmen zeigen rundliche,
  bodennahe Kronen, Lücken und Fels zwischen den Sträuchern. Sie dienen als
  Vorlage für Wuchsformen und für die Übergänge zwischen niedrigem Gebüsch
  und höherem Wald. Ein Herbarbeleg vom Djebel Korbous dokumentiert das
  Horstgras *Ampelodesmos mauritanicus* in der Macchie. GrassBase liefert
  Blattlänge und -breite für das schmalblättrige Horstgrasrezept. Die
  Erosionskartierung beschreibt offene Felsflächen und Unterschiede der
  Hangvegetation. Sie stützt die kleinräumige Mischung aus Horsten und
  offenem Boden. Die Belege lokalisieren keine einzelnen Horste.
  [Vegetation der tunesischen Gebirge](https://forumibnkhaldoun.org/wp-content/uploads/2023/10/Les-Montagnes-de-Tunisie-Pub.pdf) ·
  [Herbarbeleg MPU025333](https://science.mnhn.fr/institution/um/collection/mpu/item/mpu025333) ·
  [GrassBase bei Kew](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:387257-1/general-information) ·
  [Erosionskarte Nordosttunesiens](https://horizon.documentation.ird.fr/exl-doc/pleins_textes/pleins_textes_7/tunisie/pour_fdi/02945.pdf) ·
  [Korbous am Hang](https://commons.wikimedia.org/wiki/File:Jebel_Korbous.jpg) ·
  [Korbous an der Küste](https://commons.wikimedia.org/wiki/File:Korbous_tunisia.jpg)

- **Niedriger Bewuchs auf zeitweise überfluteten Flächen in der Camargue**.
  Die Beobachtungen von Tour du Valat im Marais du Verdier belegen
  niedrige Gräser auf zeitweise überfluteten, beweideten Salzflächen.
  Die Feldaufnahme bei Pont de Gau dient als Vergleich für Wuchshöhe,
  Lücken und den Übergang von offenem Mineralboden zur Vegetationsdecke.
  [Tour du Valat, Marais du Verdier](https://tourduvalat.org/en/actions/the-verdier-marshes-concerted-management-of-a-marsh-in-the-camargue/) ·
  [Feldaufnahme bei Pont de Gau](https://commons.wikimedia.org/wiki/File:20170425_036_037_038_Camargue_(34303623202).jpg)

- **Saguaros und Strauchschicht im Arizona Upland**. Die Feldstichproben im
  Tucson Mountain District liefern Höhenverteilung und Bestandsdichte. Die
  ältere Erhebung belegt die Unterschiede im Armwuchs zwischen Standorten.
  Outshine nutzt diese Werte für Größenklassen und Platzierungsdichte. Die
  Vegetationsklassifikation stützt Palo Verde und *Ambrosia deltoidea* als
  Begleiter auf steinigen Hängen und Schwemmfächern. Die Quellen beschreiben
  Bestände und lassen die Position einzelner Pflanzen offen.
  [NPS, Armwuchs](vegetation/botany/1983-saguaro-branching-excerpt.pdf) ([Vollbericht](https://npshistory.com/series/science/17/report.pdf)) ·
  [NPS, Dichte und Höhenklassen](vegetation/botany/2018-saguaro-surveys-excerpt.pdf) ([Vollbericht](https://irma.nps.gov/DataStore/FileSource/Get/2249834?filename=SAGU_Saguaro-Surveys_Outreach_final_02-07-2018_508.pdf)) ·
  [USGS, Vegetationsklassifikation](https://data.usgs.gov/usnvc-explorer/unitDetails/833228)

- **Offene Grasvegetation in Seronera und Tongariro**. Die Feldstudie von de
  Jonge et al. beschreibt die Grasschicht und die Regenzeiten der zentralen
  Serengeti. Das neuseeländische Department of Conservation beschreibt
  Tussock-Gras und niedrige Vegetation am Tongariro. In Outshine begründen
  diese Quellen die regionalen Unterschiede in Wuchs und Deckung.
  [Feldstudie](https://pure.rug.nl/ws/portalfiles/portal/253679653/Remote_Sens_Ecol_Conserv_2022_Jonge_Camera_traps_enable_the_estimation_of_herbaceous_aboveground_net_primary.pdf) ·
  [Tongariro](https://www.doc.govt.nz/tongariro-flora-and-fauna)

- **Schirmakazien in der zentralen Serengeti**. Die Flora of Tropical East
  Africa belegt die breite Krone, die rissige Rinde und die kleinen Fiederblättchen
  von *Vachellia tortilis*. Die Seronera-Feldstudie belegt ihr Vorkommen in der
  Grassavanne zusammen mit *Commiphora trothae*. In Outshine stützen diese
  Quellen die Baumform und ihre regionale Auswahl. Die lokale Dichte bleibt
  eine Schätzung aus Landbedeckung und datierten Bildreferenzen.
  [Kew](https://powo.science.kew.org/taxon/urn:lsid:ipni.org:names:77087190-1/general-information) ·
  [Feldstudie](https://doi.org/10.1002/jwmg.70037)

- **Unbefestigte Fahrwege in Seronera**. Der Bericht der Tanzania Association
  of Tour Operators dokumentiert die Instandsetzung der Parkwege. Eine
  datierte Aufnahme aus Seronera zeigt den verdichteten Fahrstreifen und
  den Übergang ins Gras. In Outshine kalibrieren diese Belege die prozeduralen
  Oberflächen und ergänzen die kartierten OSM-Belagsangaben. SoilGrids
  liefert den regionalen Hinweis auf die mineralische Zusammensetzung.
  [Parkwege und Instandsetzung](https://tatotz.org/serengeti-road-maintenance-project/) ·
  [Seronera-Aufnahme vom 23. Februar 2014](https://www.butterblume-in-afrika.de/tansania-nord-uganda-2014/23-02-14-seronera-serengeti/)

- **Betonwege und Anschluss an offenen Boden**. Die FHWA beschreibt feine
  Zuschläge als Quelle der Mikrostruktur von Betonoberflächen. In Outshine
  strukturieren feine Körnung und Poren das Gehwegmaterial. Eine Staubschicht
  aus dem Bodenmaterial läuft an realen Kontakten aus. Die Breite und Stärke
  dieser Schicht sind Parameter der Darstellung. Parks Australia unterscheidet
  befestigte oder verdichtete Wege und den felsigen Anstieg am Ubirr.
  [FHWA, Oberflächenrauheit](https://www.fhwa.dot.gov/pavement/t504036.cfm) ·
  [Parks Australia, Ubirr](https://kakadu.gov.au/things-do/activities/walks/ubirr-walk/)

- **Sandsteinstufen und Geländeauflösung am Ubirr**. Das LiDAR-Geländemodell
  von Geoscience Australia dient als Referenz für die Form und Neigung der
  Sandsteinflanken. Outshine nutzt dafür höher aufgelöste Mapterhorn-Kacheln
  und behält einen gemeinsamen Höhenbezug für Boden und Wege.
  [Geoscience Australia, 5-m-LiDAR](https://ecat.ga.gov.au/geonetwork/srv/api/records/22be4b55-2466-4320-e053-10a3070a5236) ·
  [Mapterhorn, Abdeckung](https://mapterhorn.com/coverage/)

- **Quarzsandstein im Kakadu-Nationalpark**. Die Geologiekarte von Geoscience
  Australia ordnet die Mamadawerre-Formation auf regionaler Ebene zu. Für die
  Darstellung bestimmen Geländeform und WorldCover, wo Gestein freiliegt.
  Die Feldaufnahmen kalibrieren die Größe der Schichtfugen und die Verwitterung
  im Gesteinsmaterial.
  [Geoscience Australia, Oberflächengeologie](https://services.ga.gov.au/gis/rest/services/GA_Surface_Geology/MapServer/11) ·
  [Feldaufnahmen, Tarbett-Buckley, S. 163–165](https://ris.cdu.edu.au/ws/portalfiles/portal/68621707/Thesis_CDU_Tarbett_Buckley_C.pdf#page=189)

- **Sandsteinblöcke und Schutt am Hangfuß**. Die Beschreibung der
  Alligator-Rivers-Region verbindet geklüfteten Sandstein mit abgestuften
  Felswänden und Schutthängen. Outshine nutzt diese Hangform zur Platzierung
  loser, kantiger Platten und kleinerer Bruchstücke im gelösten Gelände.
  Die Ubirr-Feldaufnahmen stützen Form und Maßstab der sichtbaren Bruchflächen.
  [Alligator Rivers Region, Geländeformen](https://www.agriculture.gov.au/sites/default/files/documents/alligator-rivers-region.pdf) ·
  [Ubirr-Feldaufnahme vom August 2019](https://ris.cdu.edu.au/ws/portalfiles/portal/68621707/Thesis_CDU_Tarbett_Buckley_C.pdf#page=189)

- **Gesteinsformen und Bewuchs in unabhängigen Feldaufnahmen**. Cancha de
  Bochas zeigt runde Konkretionen in offenem Sediment mit lückigem Bewuchs.
  Am Stevns Klint zeigen die Aufnahmen den Kontakt zwischen Kreide, losem
  Strandmaterial und Vegetation an der Kliffkante. Die Fotos dienen der
  Abnahme von Gesteinsform, sichtbarer Schichtung und Standortübergängen.
  [Cancha de Bochas](https://commons.wikimedia.org/wiki/File:Cancha_de_bochas_-_Ischigualasto_-_panoramio.jpg) ·
  [Stevns Klint, Strand](https://commons.wikimedia.org/wiki/File:Stevns_klint_strand.jpg) ·
  [Stevns Klint, Treppenzugang](https://commons.wikimedia.org/wiki/File:Stevns_Klint_stairs.jpg) ·
  [Stevns Klint, Kliffrand bei Højerup](https://commons.wikimedia.org/wiki/File:H%C3%B8jerup_Gamle_Kirke_Stevns_1.jpg)

- **Alpines Geröll am Segnespass**. Das georeferenzierte Panorama unter
  dem Martinsloch zeigt kantige Steine im Vordergrund und den Übergang
  zu spärlichem Bewuchs hangabwärts. Die Sommeraufnahmen vom Aufstieg
  ergänzen die Nahwirkung von feinem Geröll unter Felswänden und neben
  Schneefeldern. Die Bilder dienen der unabhängigen Abnahme von
  Korngröße, Dichte und Bodenkontakt kartierter Geröllflächen.
  Das Foto vom unteren Segnesboden zeigt einzelne Blöcke und anstehenden
  Fels als Gegenbeispiel für eine durchgehende Gerölldecke.
  [Panorama Richtung Elm](https://commons.wikimedia.org/wiki/File:Panorama_towards_Elm_from_below_Martinsloch.jpg) ·
  [Sommeraufnahme am Segnespass](https://commons.wikimedia.org/wiki/File:Segnespass_in_2020_06.jpg) ·
  [Unterer Segnesboden](https://commons.wikimedia.org/wiki/File:Flem,_Plaun_Segnas_Sut_and_Tschingelhoerner.jpg) ·
  [UNESCO, Tektonikarena Sardona](https://whc.unesco.org/en/list/1179/)

- **Geröll und alpine Vegetation am Rawson Pass**. Die Begehung des
  Main Range Track zeigt kantige Steine und halb eingebettete Blöcke
  zwischen Graspolstern und feinem Material. Das Panorama vom
  Kosciuszko-Gipfel zeigt, wie sich offene Flächen und Bewuchs am Hang
  verteilen. Die Aufnahmen dienen als Vergleich für Größe, Bodenkontakt
  und Dichte der prozeduralen Steine sowie für die Körnung zwischen den
  größeren Blöcken. Der befestigte Trittbereich der Wegaufnahme liefert
  einen Vergleich für den Anschluss der natürlichen Seitenflächen.
  [Main Range Track, Feldaufnahmen vom November 2020](https://allthegearbutnoidea.blogspot.com/2020/11/mount-kosciuszko-via-main-range-track.html) ·
  [Panorama Richtung Rawson Pass](https://commons.wikimedia.org/wiki/File:View_from_Mt_Kosciuszko,_looking_towards_Rawson_Pass_-_panoramio.jpg)

- **Peridotit und Schutt in den Tablelands, Neufundland**. Die Fotos zeigen
  rostfarben verwitterte Felsflanken, kantige Blöcke am Bach und einen
  feinkörnigeren Weg mit lückig bewachsenem Rand. Sie dienen der unabhängigen
  Abnahme der Übergänge zwischen Fels, Schutt, Kies und niedriger Vegetation.
  [Parks Canada, Geologie](https://parks.canada.ca/pn-np/nl/grosmorne/nature/enviro/geo) ·
  [Feldaufnahme am Bach](https://commons.wikimedia.org/wiki/File:Tablelands_at_Gros_Morne_National_Park,_NL.jpg) ·
  [Feldaufnahme vom Weg](https://commons.wikimedia.org/wiki/File:Tablelands_Trail_-_Gros_Morne_National_Park,_Newfoundland_2019-08-17_(01).jpg)

- **Sandsteindome und trockenes Offenland in Purnululu**. Die Feldaufnahme
  verbindet die horizontale Bänderung der steilen Sandsteinflanken mit
  trockenen Gräsern und lückigen Sträuchern am Hangfuß. Sie dient der
  unabhängigen Abnahme von Silhouette, Gesteinsoberfläche und Bewuchs.
  [UNESCO, Geologie und Entstehung der Bänder](https://whc.unesco.org/en/list/1094/) ·
  [Feldaufnahme vom Domes Walk](https://commons.wikimedia.org/wiki/File:The_Domes_Walk,_Purnululu_National_Park.jpg)

- **Totholz und Unterwuchs im Tiefland-Mischwald von Białowieża**. Die
  Frühlingsaufnahmen zeigen stehendes und liegendes Totholz, unterschiedlich
  starke Stämme und dichten, laubigen Unterwuchs. Sie dienen der unabhängigen
  Abnahme von Waldstruktur und Bodenbedeckung.
  [UNESCO, Waldstruktur](https://whc.unesco.org/en/list/33/) ·
  [Standortaufnahme](https://commons.wikimedia.org/wiki/File:Bia%C5%82owie%C5%BCa_National_Park,_Poland_(4663865391).jpg) ·
  [Totholz im Bestand](https://commons.wikimedia.org/wiki/File:Bia%C5%82owie%C5%BCa_National_Park,_Poland_(4664010761).jpg)

- **Shade-tolerant forest herbs**. Use the mixed-forest plots in western
  Hungary to distinguish the light responses of sun, gap and shade
  specialists. The observations describe local composition and cover.
  Use site moisture, rooting and season to estimate cover elsewhere.
  [Tinya et al. (2009)](https://doi.org/10.1007/s11258-008-9566-z)

- **Wood sorrel and sweet woodruff**. Temperate mixed-forest plots support
  using both herbs in the same regional ground-cover recipe. Use flora
  descriptions for basal three-part wood sorrel leaves and whorled woodruff
  foliage. Plot composition cannot resolve individual roots or justify
  extending the recipe throughout either species' native range.
  [Białowieża vegetation plots](https://doi.org/10.3390/f11050545) ·
  [Wood sorrel flora](https://www.worldfloraonline.org/taxon/wfo-0000387238) ·
  [Sweet woodruff flora](https://www.worldfloraonline.org/taxon/wfo-0000969693)

- **Unbefestigte Fußwege in Isalo und Los Escullos**. In Isalo zeigen
  freiliegender Sandstein, Boden und lückiger Bewuchs den natürlichen
  Materialwechsel am Weg. Auf der Küstenroute bei Los Escullos geht der
  helle Kies stellenweise in lose Steine und Pflanzen am Wegrand über.
  Die Fotos dienen als Referenz für Übergänge vom Trittbereich zur
  benachbarten Oberfläche.
  [Feldaufnahme aus Isalo](https://commons.wikimedia.org/wiki/File:Isalo_National_Park,_Madagascar_(4042685496).jpg) ·
  [Küstenroute Los Escullos](https://commons.wikimedia.org/wiki/File:Ruta_Los_Escullos_-_San_Jose_-_panoramio.jpg)

- **Unbefestigte Fahrspuren in trockenen Offenlandschaften**. Die
  Aufnahmen aus Hustai zeigen freiliegenden Boden in den Radspuren und
  stellenweise Gras in der Mitte. In Bulgan fächern sich die Spuren in mehrere
  Fahrkorridore mit unterschiedlich stark abgetragenem Bewuchs auf. Bei Saikhan
  zeigt die Dorfzufahrt breitere offene Bodenstreifen mit bewachsenem
  Mittelstreifen. Im Wadi Rum zeichnen sich flache Rinnen und aufgeworfener
  Sand im selben Material wie das Gelände ab. Nahe Lawrence Spring
  überlagern sich Spuren unterschiedlicher Breite. Der Talblick zeigt, wie
  einzelne Rinnen in der Sandfläche auslaufen. Die NPS-Aufnahmen aus Death Valley
  zeigen helles Feinmaterial in den Radspuren und dunkle Steine dazwischen.
  Im Twenty Mule Team Canyon zeigt das NPS-Foto eine durchgehende
  Erdfahrbahn mit erkennbarem Rand. Auf der geschotterten Zufahrt im Valle de
  la Luna und auf der namibischen C24 sind Körnung und Straßenkante sichtbar.
  Die Fotos dienen als Referenz für Spurtiefe,
  Bewuchs, Randübergänge und die Wahl eines eigenen Belags.
  [Hustai-Feldaufnahme](https://commons.wikimedia.org/wiki/File:Hustai_National_Park_20.JPG) ·
  [Hustai, sandiger Abschnitt](https://commons.wikimedia.org/wiki/File:Hustai_National_Park_14.JPG) ·
  [Bulgan, Fahrkorridore](https://www.flickr.com/photos/151887236@N05/25711728318/) ·
  [Saikhan, Dorfzufahrt 2015](https://commons.wikimedia.org/wiki/File:Dirt_Road_in_Mongolia.JPG) ·
  [Wadi Rum, Spuren bei Lawrence Spring](https://commons.wikimedia.org/wiki/File:Wadi_Rum_BW_15.JPG) ·
  [Wadi Rum, Nahaufnahme](https://commons.wikimedia.org/wiki/File:Wadi_Rum_BW_10.JPG) ·
  [Wadi Rum, Talblick](https://commons.wikimedia.org/wiki/File:View_down_Rum_Valley_with_tire_tracks.jpg) ·
  [Wadi Rum, unterschiedlich stark befahrene Sandspuren](https://commons.wikimedia.org/wiki/File:Tire_tracks_in_the_Wadi_Rum_valley.jpg) ·
  [Death Valley, NPS-Fotopaar zur Wiederherstellung der Steinwüste](https://www.nps.gov/deva/learn/no-driving-off-designated-roads.htm#Management) ·
  [Death Valley, Erdfahrbahn im Twenty Mule Team Canyon](https://www.nps.gov/places/twenty-mule-team-canyon.htm) ·
  [Valle de la Luna, Chile Travel](https://chile.travel/en/blog/visiting-moon-valley/) ·
  [Geschotterte Zufahrt, Feldaufnahme](https://commons.wikimedia.org/wiki/File:Valle_de_La_Luna_6.jpg) ·
  [Namibia, C24 mit Kiestragschicht 2012](https://commons.wikimedia.org/wiki/File:C24_westlich_von_Rehoboth.JPG)

- **Erdfahrwege im Queen Valley**. Auf den NPS-Aufnahmen hat die offene
  Fahrbahn einen ähnlichen Farbton wie der sichtbare Boden zwischen den
  Sträuchern. Die Talansichten helfen, den Farbkontrast und die unterbrochenen
  Übergänge vom Fahrweg in die Mojave-Strauchlandschaft zu beurteilen.
  [NPS-Aufnahme vom 27. Januar 2015](https://commons.wikimedia.org/wiki/File:Bighorn_Pass_Road_crosses_Queen_Valley_(16358564426).jpg) ·
  [NPS, Backcountry Roads](https://home.nps.gov/jotr/planyourvisit/backcountry-roads.htm)

- **Steppengras und Fahrspuren in Korgalzhyn**. Das Feldfoto zeigt zwei
  eingeschnittene Radspuren mit bewachsener Mitte. Die Feldaufnahmen der
  Eurasischen Nationaluniversität zeigen niedriges Gras und fleckige höhere
  Bestände. Die Aufnahme vom Sultankeldy-See zeigt den Röhrichtsaum. Für die
  unabhängige Abnahme liefern die Bilder Maßstäbe für Spurform, Wuchshöhe
  und Übergänge zwischen offenem Boden, Bewuchs und Wasser.
  [Feldweg in Korgalzhyn](https://commons.wikimedia.org/wiki/File:%D0%94%D0%BE%D1%80%D0%BE%D0%B3%D0%B8_%D0%9A%D0%BE%D1%80%D0%B3%D0%B0%D0%BB%D0%B6%D1%8B%D0%BD%D0%B0.jpg) ·
  [Feldaufnahmen aus dem Reservat](https://enu.kz/en/news/5020) ·
  [Ufer des Sultankeldy-Sees](https://guide.kz/files/SaryarkaGB_RU.pdf#page=45)

- **Pflanzengesellschaften auf Lava und Schlacke in Idaho**. Die NPS-Karte
  trennt lichten Kiefern-Bitterstrauch-Bestand von schütter bewachsenen
  und kahlen Schlackenflächen. Die Kartiereinheit gibt die Artenwahl und
  den Rahmen für die Deckung vor. Die Quellen zur Pflanzenform belegen
  fünf Nadeln pro Bündel der Biegsamen Kiefer und die kleinen dreizipfligen
  Blätter des Antilopen-Bitterstrauchs.
  [NPS-Vegetationskartierung](https://irma.nps.gov/DataStore/Reference/Profile/2233271) ·
  [Rust et al., Pflanzengesellschaften (2008)](vegetation/botany/2008-craters-of-the-moon-plant-communities.pdf) ·
  [Biegsame Kiefer, NPS](https://home.nps.gov/crmo/learn/nature/limber-pine.htm) ·
  [Antilopen-Bitterstrauch, USDA](https://research.fs.usda.gov/feis/species-reviews/purtri)

- **Blocklava am Devils Orchard Trail**. Kuntz et al. beschreiben
  dunkelgraue, raue Blocklava neben glatteren Strömen. Der National Park
  Service zeigt kantige Fragmente und feine Schlacke entlang eines
  gepflasterten Pfads. Das Kartenblatt eignet sich für die Materialgrenze
  und die Fotos für Form, Größenstreuung und Bodenkontakt der Einzelblöcke.
  [USGS, Begleitheft zur Karte von Kuntz et al. (2007)](terrain/2007-usgs-craters-of-the-moon-geology.pdf) ·
  [USGS, Originalpublikation](https://pubs.usgs.gov/publication/sim2969) ·
  [NPS, Devils Orchard Trail](https://www.nps.gov/thingstodo/hike-devils-orchard.htm) ·
  [NPS-Foto vom 22. März 2013](https://commons.wikimedia.org/wiki/File:Devil%27s_Orchard_%288580797150%29.jpg)

- **Schlackenkegel und Basaltflächen**. Die geologische Karte des Inferno
  Cone unterscheidet Schlackenkegel von Lavaflüssen. In der NPS-Aufnahme
  liegt der Weg im selben dunklen Material wie seine Umgebung. Das
  INEGI-Blatt H1201 grenzt älteren und jüngeren Basalt von Schwemmland
  und Dünensand ab und dient als regionaler Untergrundhinweis für El Pinacate.
  [NPS, Inferno Cone 1:24.000](https://irma.nps.gov/DataStore/Reference/Profile/2306759) ·
  [Datierte Aufnahme vom Inferno Cone](https://commons.wikimedia.org/wiki/File:View_from_Inferno_Cone_in_Craters_of_the_Moon_National_Monument_and_Preserve,_Idaho,_US.jpg) ·
  [INEGI, Blatt H1201 1:250.000](https://www.inegi.org.mx/contenidos/productos/prod_serv/contenidos/espanol/bvinegi/productos/geografia/tematicas/Geologia_hist/1_250_000/702825675424_s.zip)

- **Basalt und Pionierbewuchs im Enclos Fouqué**. Der Nationalpark
  beschreibt Basaltplatten auf der Querung und kantige Lava am Aufstieg.
  Die Fotos zeigen offene, gefaltete Lava mit einzelnen Strauchinseln und
  dichteren Bewuchs am Kraterrand. Die Aufnahmen eignen sich für den Vergleich
  von Lavaformen und Bewuchs im Übergang zwischen Kraterwand und Boden.
  [Parc national de La Réunion](https://randotectec.reunion-parcnational.fr/itineraire/ascension-du-cratere-dolomieu/) ·
  [Lavafeld, Rémih 2026](https://commons.wikimedia.org/wiki/File:Sentier_du_Crat%C3%A8re_Dolomieu_Enclos_Fouqu%C3%A9_@_Rempart_de_Bellecombe.jpg)

- **Pāhoehoe und Blocklava in Idaho**. Die GRI-Karte hält die
  zusammenhängende Lavakruste und blockreiche Ströme getrennt. Die
  Feldaufnahmen zeigen gebogene Falten, Bruchfugen und dunkle Kruste am
  North Crater Flow Trail. Die gemessenen Wellenlängen in hawaiischer
  Pāhoehoe geben den Maßstab der kleinen und großen Falten vor.
  [NPS, Geologiebericht, Auszug](terrain/2018-nps-craters-of-the-moon-lava-excerpt.pdf) ·
  [Vollständiger NPS-Bericht](https://www.npshistory.com/publications/crmo/nrr-2018-1783.pdf) ·
  [Cashman et al., LiDAR-Messungen](https://doi.org/10.1130/GES00706.1) ·
  [North Crater Flow Trail, 2015](https://commons.wikimedia.org/wiki/File:Craters_of_the_Moon_NM.jpg)

- **Terrassengras und Bergwald in Machu Picchu**. Die georeferenzierten
  Fotos zeigen kurz gehaltenes Gras auf schmalen Stufen, freiliegendes
  Mauerwerk und dicht bewaldete Hänge. Sie eignen sich für den Vergleich
  der Vegetationshöhe und der Kontaktlinien zwischen Weg, Mauer und Gras.
  [Schutzgebiet, UNESCO](https://whc.unesco.org/en/list/274/) ·
  [Terrassen 2018](https://commons.wikimedia.org/wiki/File:Machu_Picchu_terraces.jpg) ·
  [Terrassen 2025](https://commons.wikimedia.org/wiki/File:Terraces_at_Machu_Picchu_1.jpg)

- **Fahrspuren, Lava und Dünensand in El Pinacate**. Die Aufnahme am
  Tecolote zeigt verdichtete Spuren im dunklen vulkanischen Schutt.
  Die Bilder bei Schuk Toak zeigen dunkle Lavazungen, eingetragenen
  hellen Sand und lückige Sträucher. Sie dienen der unabhängigen Abnahme
  von Farbe, Korn und Übergängen zwischen Fahrspur, Lava und Dünensand.
  [Fahrspur am Tecolote](https://www.flickr.com/photos/bongoinc/53355523595/) ·
  [Schuk Toak](https://www.flickr.com/photos/bongoinc/53356067245/) ·
  [Feldaufnahmen vom Dünenweg](https://www.wikiloc.com/hiking-trails/dunas-de-arena-en-el-altar-el-pinacate-12499798) ·
  [CONANP, Besucherzentrum auf dem Lavastrom](https://conanp.gob.mx/conanp/dominios/pinacate1/centro_de_visitantes.php)

- **Horstgräser in der kasachischen Steppe**. Baumann et al. beschreiben
  *Stipa*, *Festuca* und *Koeleria* als prägende Horstgräser und erfassen
  Grünland und Ackerflächen getrennt. Die Aufnahmen von Arshaly und Astana
  ergänzen die Studie um Wuchshöhe, Lücken und die sichtbare Strohfärbung.
  Outshine verwendet diese Merkmale für die Grasdecke und das Nachwachsen
  zwischen den Fahrspuren auf kartiertem Offenland.
  [Baumann et al. (2020), PDF](vegetation/botany/2020-baumann-eurasian-steppe.pdf) ·
  [DOI](https://doi.org/10.1111/ddi.13110) ·
  [Arshaly im November](https://commons.wikimedia.org/wiki/File:Arshaly_District,_Kazakhstan_-_panoramio.jpg) ·
  [Astana im August](https://commons.wikimedia.org/wiki/File:Wildflowers_in_the_steppe_of_Akmola_region.jpg)

- **Windgeformte Felsrücken in der Lut-Wüste**. Die UNESCO beschreibt
  die Kaluts als zusammenhängende, vom Wind geformte Rücken. Die datierten
  Fotos am westlichen Rand belegen steile Flanken, freiliegende Schichten
  und blanke Korridore. Outshine verwendet die Ansichten als unabhängigen
  Vergleich für Relief, Materialwechsel und sehr geringe Vegetationsdeckung.
  [UNESCO-Gebietsbeschreibung](https://whc.unesco.org/en/list/1505/) ·
  [Kalut-Rücken im Januar 2020](https://commons.wikimedia.org/wiki/File:2020-01-02_Iran,_Kerman,_Dasht-e_Lut_DSC_9872_DxO_PS.jpg) ·
  [Nordwestblick im Januar 2020](https://commons.wikimedia.org/wiki/File:2020-01-02_Iran,_Kerman,_Dasht-e_Lut_DSC_9873_DxO.jpg)

- **Bergregenwald in Bwindi**. Die Vegetationskarte ordnet den Höhenstufen
  des Albertinischen Grabens verschiedene Waldgesellschaften zu. Die
  datierte Fotoserie zeigt geschlossenen Wald, kleinräumige
  landwirtschaftliche Freiflächen und Baumfarne unter hohen Kronen. Diese
  Merkmale dienen der unabhängigen Prüfung in Uganda.
  [UNESCO, Vegetationskarte](https://whc.unesco.org/document/107148) ·
  [Talblick](https://commons.wikimedia.org/wiki/File:Bwindi_Impenetrable_National_Park_07.jpg) ·
  [Wald und Baumfarne](https://commons.wikimedia.org/wiki/File:Bwindi_Impenetrable_National_Park_10.jpg)

- **Kalkkarst und Trockenwald in Ankarana**. Die Karten der Andrefana-
  Welterbestätte grenzen Ankarana als eigenes Teilgebiet ab. Das
  georeferenzierte Foto zeigt offene Kalknadeln, tiefe Klüfte und
  Gehölze dazwischen. Es dient dem unabhängigen Vergleich von Relief,
  Gesteinsoberfläche und Vegetationsverteilung.
  [UNESCO, Übersicht und Teilgebiete](https://whc.unesco.org/en/list/0494/maps) ·
  [Kalkkarst und Vegetation, 20. April 2015](https://commons.wikimedia.org/wiki/File:Tsingys_d%27Ankarana.jpg)

- **Regenwald am Paku-Pfad in Gunung Mulu**. Der Feldführer belegt
  die Waldpflanzen entlang der Wege und verbindet die Beobachtungen mit
  kartierten Pfaden. Die Fotos von Bernard Dupont zeigen breitblättrigen
  Unterwuchs am Paku-Pfad und bewachsene, feuchte Felsen am Wasserfall.
  Die Aufnahmen helfen, Wuchsformen und Deckung unabhängig zu prüfen.
  Ihre Geotags begrenzen die Genauigkeit des Kameravergleichs.
  [Feldführer des ASEAN Centre for Biodiversity](https://www.aseanbiodiversity.org/wp-content/uploads/JAIF/ACBFG3_Deer-Cave-Trail_GMNP-Sarawak.pdf) ·
  [Feldfoto am Pfad](https://commons.wikimedia.org/wiki/File:Trail_to_Paku_Waterfall_(22907380194).jpg) ·
  [Feldfoto am Wasserfall](https://commons.wikimedia.org/wiki/File:Paku_Waterfall_(23168644089).jpg)

- **Hangschutt am Djebel Korbous**. El Aroui dokumentiert geklüftete
  Felsbänke, Hangabsätze und abgelagerte Blöcke. Geländefotos zeigen kantige
  Blöcke und kleinere Bruchstücke zwischen Gebüsch. Outshine verwendet die
  oligozäne Einheit der IGME-Karte als grobe räumliche Eingrenzung und das
  Geländeprofil für die Verteilung. Der Kartenmaßstab von 1:5 Mio. erlaubt
  keine Zuordnung einzelner Blöcke oder Sandsteinbänke.
  [El Aroui (2020)](https://www.geoecotrop.be/uploads/publications/pub_444_10.pdf) ·
  [IGME 5000 bei Macrostrat](https://macrostrat.org/maps/147) ·
  [Feldfoto am Djebel Korbous](https://commons.wikimedia.org/wiki/File:Jebel_Korbous.jpg)

- **Sandstein und Talfüllung im Wadi Rum**. Migoń und Goudie ordnen
  Schichtstufen, Felsstürze und Verwitterung den jeweiligen Gesteinseinheiten
  zu. Die Schutzgebietskartierung beschreibt die mit Sand gefüllten Täler
  und deren lückige Vegetation. Georeferenzierte Sentinel-2-Aufnahmen stützen
  die Abgrenzung von Talfüllung und Felsrücken im Atlas. Die Abgrenzung gilt
  für Geländeformen. Schichtung, Hangschutt und Farbton der Materialien
  lassen sich anhand der Feldfotos prüfen. Vertikale Klüfte und
  Verwitterungsspuren prägen Material und Geometrie. Kartierter Fels und
  das Gefälle im Höhenmodell begrenzen Schichtstufen und Klüfte auf den
  Flanken. Das Gefälle zum Hangfuß begrenzt die Verteilung modellierter
  Blöcke. Die Aufnahmen liefern Form und Maßstab für diese Ergänzungen.
  Das native Copernicus-Raster liefert den Höhenverlauf des Felsrückens
  über Lawrence Spring. EXIF-Brennweite und Sensorgröße bestimmen den
  Bildwinkel für den Vergleich der Ansicht mit dem Foto.
  [Paper von Migoń und Goudie](terrain/2014-south-west-jordan-sandstone-geomorphology.pdf) ·
  [Primärquelle](https://doi.org/10.2478/quageo-2014-0035) ·
  [Lizenz CC BY-NC-ND 3.0](https://creativecommons.org/licenses/by-nc-nd/3.0/) ·
  [Schutzgebietskartierung](https://whc.unesco.org/document/167434) ·
  [Copernicus DEM GLO-30 und Nutzungsbedingungen](https://doi.org/10.5270/ESA-c5d3d65) ·
  [Pentax K10D Sensordaten](https://www.ricoh-imaging.co.jp/english/products/digital/k10d/spec.html) ·
  [Felswand und Hangschutt, 11. November 2009](https://commons.wikimedia.org/wiki/File:Wadi_Rum_BW_15.JPG) ·
  [Block und Bruchstücke am Felsfuß, 11. April 2009](https://commons.wikimedia.org/wiki/File:Large_rock_at_Lawrence_Spring,_Wadi_Rum,_Jordan.jpg) ·
  [Sentinel-2 vom 10. November 2024](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2A_36RYT_20241110_0_L2A) ·
  [Sentinel-2 vom 30. November 2024](https://earth-search.aws.element84.com/v1/collections/sentinel-2-l2a/items/S2A_36RYT_20241130_0_L2A)

- **Sträucher auf den Sandflächen im Wadi Rum**. Taifour et al. und der
  Schutzgebietsplan stützen die Auswahl von Weißsaxaul (*Haloxylon persicum*)
  und Wüstenginster (*Retama raetam*). Die Feldfotos liefern Vorbilder für
  den Aufbau der holzigen Achsen, die feinen grünen Triebe und die
  lückige Deckung im Tal. Die Artenliste von Kew begrenzt den
  Einsatz der prozeduralen Rezepte auf belegte Herkunftsgebiete.
  [Paper von Taifour et al.](vegetation/botany/2022-jordan-vegetation-map.pdf) ·
  [Primärquelle](https://doi.org/10.3390/conservation2010012) ·
  [Lizenz CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ·
  [Schutzgebietsplan, Abschnitt 3.5.2](https://whc.unesco.org/document/167433) ·
  [Feldaufnahme Weißsaxaul](https://commons.wikimedia.org/wiki/File:Haloxylon_persicum_kz05.jpg) ·
  [Feldaufnahme Wüstenginster](https://commons.wikimedia.org/wiki/File:Retama_raetam_kz21.jpg)

- **Grasdeckung der mongolischen Waldsteppe**. Wallis de Vries, Manibazar
  und Dugerlham beschreiben Federgrasbestände und kurzrasige Bergsteppe.
  Die Aufnahme aus Hustai im September zeigt das Verhältnis von grünem
  Gras, trockenen Halmen und höheren Büscheln. Die Feldstudien zum
  Beweidungseinfluss begründen die variable Deckung. Outshine koppelt
  das Gras an beobachtetes Offenland und hält die Radspuren frei.
  [Wallis de Vries et al., Waldsteppe](https://doi.org/10.1007/BF00044694) ·
  [Suzuki et al., Park und Pufferzone](https://doi.org/10.15031/vegsci.30.85) ·
  [Septemberaufnahme](https://commons.wikimedia.org/wiki/File:Mongolie_Reserve_Khustain_Nuruu_National_Park_(7).jpg)

- **Offene Weiden der Selenge-Orkhon-Waldsteppe**. Die mongolische
  Weideerhebung zeigt die niedrige Grasnarbe in Zuunturuu. Kakinuma und
  Takatsuki beschreiben den Übergang von höheren Gräsern und Kräutern zu
  kurzen, schmalblättrigen Beständen unter Beweidung. Die Quellen begründen
  eine geschlossene niedrige Schicht mit einzelnen höheren Horsten auf
  kartiertem Grasland. Das Foto aus Saikhan zeigt freiliegende Erde und
  stellenweisen Bewuchs zwischen den Fahrspuren.
  [Mongolische Weideerhebung 2018, Auszug](vegetation/botany/2018-mongolia-rangeland-forest-steppe.pdf) ·
  [Kakinuma und Takatsuki 2012, PDF](vegetation/botany/2012-kakinuma-takatsuki-bulgan-grazing.pdf) ·
  [Saikhan, Juli 2015](https://commons.wikimedia.org/wiki/File:Dirt_Road_in_Mongolia.JPG)

- **Evaporithaltiges Sediment im Valle de la Luna**. Die Geologiekarte ordnet
  den regionalen Sedimentkörper zu. Die Beschreibung der Cordillera de la
  Sal und die Feldaufnahme stützen die Mischung aus rötlicher mineralischer
  Matrix, kantigem Schutt und örtlich hellen Krusten. WorldCover grenzt
  freiliegendes Substrat ein. Die kleinräumigen Krusten werden prozedural
  verteilt.
  [SERNAGEOMIN, Geología Base](https://lineasdebasepublicas.mma.gob.cl/datos_abiertos/dataset/geologia-base) ·
  [Pananont et al., Cordillera de la Sal](https://doi.org/10.1029/2003TC001595) ·
  [Feldaufnahme vom 24. Dezember 2016](https://commons.wikimedia.org/wiki/File:Valle_de_la_Luna-CTJ-IMG_6533.jpg)

- **Küstenfels bei Playa La Mina, Paracas**. Die Geologiekarte von INGEMMET
  (1:50.000, Quadrant 28k3) trennt den Ambo-Sandstein, die Yumaque-Tonsteine
  und die lockeren Deckschichten. Die Messpunkte 28K31445 und 28K31446
  liefern den örtlichen Schichteinfall für die prozeduralen Felsmaterialien.
  Die Feldprofile von Aleman et al. (2008, S. 33–35) stützen die dunklen
  Schiefereinlagen und die wechselnde Schichtmächtigkeit des Ambo-Sandsteins.
  Die datierten Fotos dienen zum Vergleich von Aufschluss, Lockersand und
  Fels im Brandungsbereich.
  [INGEMMET, Lithologie](https://geocatminnube.ingemmet.gob.pe/arcgis/rest/services/SERV_GEOLOGIA_50K_INTEGRADA/MapServer/7) ·
  [INGEMMET, Feldmesspunkte](https://geocatminnube.ingemmet.gob.pe/arcgis/rest/services/SERV_GEOLOGIA_50K_INTEGRADA/MapServer/0) ·
  [Feldprofile und Aufschlüsse, Abb. 26–27](https://www.gpgservicesec.com/download/pisco/Guia-de-Campo-Excursion-Geologia-Cuenca-Pisco-2008.pdf#page=34) ·
  [Strand, 15. November 2025](https://commons.wikimedia.org/wiki/File:Playa_de_la_Mina,_Paracas,_Per%C3%BA.jpg) ·
  [Aufschluss, 30. Juli 2021](https://commons.wikimedia.org/wiki/File:Cueva_playa_La_Mina_-_Paracas_(Per%C3%BA).jpg)

- **Salzgebundene Fahrbahn im Norden von Paracas**. Die Fotos im
  SERNANP-Wartungsbericht von 2023 zeigen verklumptes mineralisches
  Tragschichtmaterial, freigelegte Sandflecken und ein lockeres Bankett.
  Der geologische Führer beschreibt die Befestigung mit Salz. Das
  Tourismusinventar belegt den Fahrweg nach La Mina. Zusammen stützen die
  Quellen das Materialrezept und den Übergang zum Sand am kartierten
  Zufahrtsabschnitt. Die Aufnahme am Parkplatz zeigt verdichteten Sand
  als Referenz für die kurze Parkplatzgasse.
  [SERNANP-Fotos, S. 6–7](https://tramite.sernanp.gob.pe/upload/2023/013364/00000021_1694036283069.pdf#page=6) ·
  [Zavala (2009), INGEMMET](https://hdl.handle.net/20.500.12544/374) ·
  [MINCETUR, Zugang zu La Mina](https://consultasenlinea.mincetur.gob.pe/fichaInventario/index.aspx?cod_Ficha=11262) ·
  [Parkplatz bei La Mina, Foto 05](https://reservanacionalparacas.wordpress.com/2017/12/29/primera-entrada-del-blog/)

- **Eukalyptuswald im Top End**. Der Kakadu-Managementplan stützt die Auswahl
  von *Eucalyptus miniata* und *Eucalyptus tetrodonta* für offene Tieflandbestände
  mit Grasunterwuchs. EUCLID beschreibt die Blattformen und den artspezifischen
  Wechsel von faseriger Stammrinde zu heller, glatter Rinde bei *E. miniata*.
  Feldmessungen liefern den Maßstab für Stammdurchmesser und Blattfläche.
  [Kakadu-Managementplan](https://www.legislation.gov.au/F2016L00002/asmade/2016-01-04/text/original/epub/OEBPS/document_1/document_1.html) ·
  [EUCLID, E. miniata](https://apps.lucidcentral.org/euclid/text/entities/eucalyptus_miniata.htm) ·
  [EUCLID, E. tetrodonta](https://apps.lucidcentral.org/euclid/text/entities/eucalyptus_tetrodonta.htm) ·
  [Feldmessungen in Kakadu](https://doi.org/10.1071/BT99026) ·
  [Blattflächenmessungen im Top End](https://doi.org/10.1071/BT99022)

- **Saisonaler Krautbewuchs in den peruanischen Lomas**. Die Dauerflächen
  von Tovar et al. in Lachay begrenzen die lokale Interpolation im Atlas
  und stützen den Wechsel zwischen dichter Krautschicht und weitgehend
  offenem Boden. Der SERFOR-Florenführer beschreibt die Blätter und die
  Wuchsform der kletternden *Sicyos baderoa* und der aufrechten Kräuter
  der Lomas. Die Karte von Moat et al. dient der Auswahl weiterer
  Vergleichsorte an der Pazifikküste.
  [Tovar et al. (2018), PDF, CC BY](vegetation/botany/2018-tovar-lomas-lachay.pdf) ·
  [DOI und Aufnahmebögen](https://doi.org/10.1371/journal.pone.0190572) ·
  [SERFOR-Florenführer (2015)](https://repositorio.serfor.gob.pe/handle/SERFOR/484) ·
  [Moat et al. (2021), Karte und Methoden](https://github.com/gistin/fog-oases/blob/fa1d6bac8206096925cf0c6df997651ae7c32081/README.md)

- **Patagonische Gebüsche und Horstgrassteppen**. Die chilenische Karte von
  Luebert und Pliscoff ergänzt den Vegetationsatlas um potenzielle
  Pflanzengesellschaften. WorldCover und OSM liefern die heutige Bedeckung
  und Grenzen offener Flächen. Die Klassen geben den Rahmen für die
  prozeduralen Anteile von Gras, Gebüsch und Boden in der Landschaftsansicht.
  Flora und Feldbelege stützen die schmalen
  Blätter von *Chiliotrichum diffusum* und die Horstform der regionalen Gräser.
  [Vegetationskarte](https://geoportal.cl/geoportal/catalog/32581/Pisos%20vegetacionales%20de%20Luebert%20y%20Pliscoff%202017) ·
  [Chilenisches Umweltministerium](https://simbio.mma.gob.cl/Ecosistemas/Details/128) ·
  [Flora von Chile](https://catalogoplantas.udec.cl/?q=node%2F1991) ·
  [Argentinische Nationalparks](https://sib.gob.ar/especies/chiliotrichum-diffusum)

- **Mineralischer Ufersaum an Laguna Amarga**. Die Studie belegt
  karbonatische Ablagerungen in der Lagune. Das datierte Ortsfoto zeigt
  feuchtes dunkles Sediment, helle Ablagerungen und einen offenen Rand.
  In Outshine begründen beide Quellen die Auswahl des Ufermaterials und
  die Aussparung des schmalen mineralischen Saums bei der Bepflanzung.
  [Solari et al.](https://doi.org/10.1016/j.palaeo.2010.07.016) ·
  [Uferfoto vom 29. Dezember 2012](https://commons.wikimedia.org/wiki/File:Torres_del_Paine,_Laguna_Amarga.jpg)

- **Granit und Zwerggebüsch am Kinabalu**. Die Höhenzonierung grenzt die
  freiliegende Gipfelzone ab. Whitman et al. belegen die Bindung der Flora an
  den Untergrund und zeigen offenen Granit mit lückigem Bewuchs. Die
  geologische Feldbeschreibung stützt glatte Platten mit einzelnen Fugen.
  Outshine leitet daraus das prozedurale Felsmaterial und die geringe
  Pflanzendichte in geschützten Senken ab.
  [Rafiqpoor und Nieder](https://doi.org/10.3112/erdkunde.2006.04.06) ·
  [Whitman et al., Korrekturfahne](vegetation/ecography/2021-kinabalu-edaphic-specialization.pdf) ·
  [Stauffer](https://doi.org/10.7186/bgsm01196707) ·
  [Ortsfoto vom 1. Juni 2010](https://commons.wikimedia.org/wiki/File:Borneo_Mount_Kinabalu_Mountain_Top.jpg)

- **Joshua Trees und Mojave-Yuccas in Hidden Valley**. Der U.S. Fish and
  Wildlife Service beschreibt Wuchsform und Blattmaße des westlichen Joshua
  Tree. Der National Park Service zeigt die längeren, breiteren Blätter der
  Mojave-Yucca sowie beide Arten am selben Standort. Outshine leitet daraus
  die verzweigte Form mit endständigen Rosetten und die niedrige Form mit
  breiten Schwertblättern ab. Das Ortsfoto stützt die Wahl der sichtbaren
  Körnung und Farbe. Die USGS-Karte ordnet die granitischen Aufschlüsse ein.
  [USFWS](https://www.fws.gov/sites/default/files/documents/2023%20Final%20Revised%20Joshua%20Tree%20SSA_0.pdf) ·
  [National Park Service](https://home.nps.gov/jotr/learn/nature/jtrees.htm) ·
  [Aufnahme vom 14. November 2023](https://commons.wikimedia.org/wiki/File:Hidden_Valley_Landscape_(53333022118).jpg) ·
  [USGS-Geologie](https://www.usgs.gov/publications/geology-joshua-tree-national-park-geodatabase)

- **Kartierte Pflanzengesellschaften in Hidden Valley**. Die Parkkartierung
  unterscheidet Blackbrush mit Mojave-Yucca, lichten Kiefern- und
  Wacholderbestand und Felsaufschlüsse. In Outshine bestimmt sie, wo das
  Blackbrush-Rezept eingesetzt werden kann und welche Flächen offen bleiben.
  Die Deckungsklasse beschreibt die gesamte damalige Vegetation. Das
  USDA-Artenprofil stützt die niedrige Wuchsform und die fein verzweigten
  Triebe des Strauchs.
  [NPS-Inventar](https://www.nps.gov/im/vmi-jotr.htm) ·
  [Kartendatensatz und Klassen](https://filelib.wildlife.ca.gov/public/BDB/GIS/BIOS/metadata/DS0730.html) ·
  [USDA-Artenprofil](https://research.fs.usda.gov/feis/species-reviews/colram)

- **Einblättrige Kiefern und Muller-Eichen in der Mojave**. Die NPS-Klasse
  10161 beschreibt die Kiefern in der Baumschicht und die immergrüne
  Muller-Eiche in der Strauchschicht. Die Bestandsbeschreibung stützt ihre
  Mischung. Das USDA-Artenprofil belegt kurze Einzelnadeln, ausladende
  Äste und abgerundete Kronen. Die helle, behaarte Blattunterseite der Eiche
  begründet die beidseitige Reflexion im gemeinsamen Materialrezept.
  [NPS-Bestandsbeschreibung](https://pubs.nps.gov/eTIC/INTE-LACL/JOTR_156_120323_0002_of_0839.pdf) ·
  [USDA-Kiefernprofil](https://research.fs.usda.gov/feis/species-reviews/pinmon) ·
  [Kiefernfoto aus Hidden Valley](https://commons.wikimedia.org/wiki/File:Pinyon_Pine_at_Hidden_Valley_(37449978012).jpg) ·
  [Eichenfoto vom Barker Dam Trail](https://commons.wikimedia.org/wiki/File:Muller_oak_(Quercus_cornelius-mulleri);_Barker_Dam_Trail.jpg)

- **Granodiorit-Aufschlüsse und Verwitterungsboden in Hidden Valley**. Die
  Geologiekarte unterscheidet anstehenden Granodiorit von seinem
  Verwitterungsboden. Zusammen mit der kartierten offenen Felsfläche steuert
  sie Material und Dichte der prozeduralen Blöcke. Die NPS-Beschreibung der
  Klüftung und Kantenverwitterung begründet die abgerundeten Blockformen und
  ihre gemeinsame Ausrichtung. Datierte Ortsaufnahmen geben Maßstab und
  Farbwirkung vor.
  [Geologiekarte](https://irma.nps.gov/DataStore/Reference/Profile/2209598) ·
  [Klüftung und Verwitterung](https://www.nps.gov/jotr/learn/nature/geologicformations.htm) ·
  [Aufnahme aus Hidden Valley vom 26. September 2017](https://commons.wikimedia.org/wiki/File:Pinyon_Pine_at_Hidden_Valley_(37449978012).jpg)

- **Hierarchical Image Caching for Accelerated Walkthroughs of Complex Environments**,
  Shade / Lischinski / Salesin / DeRose / Snyder, SIGGRAPH 1996.
  [Autorenprojekt](https://pages.cs.huji.ac.il/danix-lab/cglab/research/wa/) ·
  [Autoren-PDF](https://grail.cs.washington.edu/projects/hic/walkthru/www/Shade96.pdf) ·
  [PDF](geometry/siggraph/1996-hierarchical-image-caching.pdf).

  - **Einsatz:** Hierarchische Gruppenbilder; bildabhängige Wiederverwendung; amortisierte Erzeugungs-/Darstellungskosten.
  - **Grenzen:** Statische Geometrie, historischer BSP-/Hardwarepfad; aktuelle Bewegungs-/Licht-/Speicherkosten messen.
  - **Bezüge:** [Übertragung](geometry/image-based-distance.md), #1958/#1975/#1976.

- **GigaVoxels: Ray-Guided Streaming for Efficient and Detailed Voxel Rendering**,
  Crassin et al., I3D 2009.
  [Quelle](https://www-sop.inria.fr/reves/Basilic/2009/CNLE09/CNLE09.pdf) ·
  [PDF](geometry/i3d/2009-gigavoxels-ray-guided-streaming.pdf).

  - **Relevanz: Hoch — Streaming / #10, #12, #915.**
  - **Einsatz:** Sicht-/LOD-Traversierung; Requests erst bei Bedarf; Elternersatz; gebündelte
    Misses; Auswahl vor Fine-IO/Decode.
  - **Grenzen:** Keine Voxelwelt-Entscheidung; Feedback-/Baumzugriffs-/Miss-Kosten; historische
    HDD-/VRAM-Stufen nicht auf SSD/UMA übertragbar.

- **Conservative Visibility Preprocessing using Extended Projections**, Durand / Drettakis /
  Thollot / Puech, SIGGRAPH 2000.
  [Publikation](https://doi.org/10.1145/344779.344891) ·
  [Autoren](https://people.csail.mit.edu/fredo/PUBLI/Sig2000/index.htm) ·
  [PDF](geometry/siggraph/2000-conservative-visibility-extended-projections.pdf).

  - **Relevanz: Hoch — Verdeckung / #12, #915.**
  - **Einsatz:** Konservative Kamerazell-Verdeckung vor Detail-IO; Occluder-Innenprojektion,
    Ziel-Außenprojektion, konservative Tiefe.
  - **Grenzen:** Nur qualifizierte opake Flächen; keine AABB-/Lochschluss-/veralteten
    Bewegungsoccluder; Vorberechnung, Zellwechsel, Invalidierung; unbekannt bleibt sichtbar.

- **Geometry Clipmaps: Terrain Rendering Using Nested Regular Grids**, Losasso / Hoppe,
  SIGGRAPH 2004. [Quelle](https://hhoppe.com/geomclipmap.pdf) ·
  [PDF](terrain/siggraph/2004-geometry-clipmaps.pdf).

  - **Relevanz: Hoch — Terrain / #13, #10, #915.**
  - **Einsatz:** Verschachtelte Gitter; toroidale Wiederverwendung; grob-vor-fein; begrenzte
    Randupdates bei Bewegung; unabhängig lesbare Höhen-/Materialstufen.
  - **Grenzen:** SSD-Latenz, Decode, UMA-Schreibbandbreite; Höhenfeld statt allgemeinem
    Gebäude-/Straßen-LOD; keine automatische Krümmungs-/Verdeckungs-/Fehlergarantie.

- **Simplification Envelopes**, Cohen et al., SIGGRAPH 1996.
  [Quelle](https://www.cs.umd.edu/gvil/papers/simp_env.pdf) ·
  [PDF](geometry/siggraph/1996-simplification-envelopes.pdf).

  - **Relevanz: Hoch — Formfehler / #12, #14, #915.**
  - **Einsatz:** Begrenzende Hüllen; überprüfbarer räumlicher LOD-Fehler; Eltern-/Kindauswahl und
    Kontaktverträglichkeit.
  - **Grenzen:** Topologie-/Regularitätsannahmen; Aufbaukosten; Distanznähe allein weder sicherer
    Occluder noch Befahrbarkeit.

- **GPU-Driven Rendering Pipelines**, Haar / Aaltonen, SIGGRAPH-Kurs 2015.
  [Quelle](https://advances.realtimerendering.com/s2015/aaltonenhaar_siggraph2015_combined_final_footer_220dpi.pdf) ·
  [PDF](geometry/siggraph/2015-gpu-driven-rendering-pipelines.pdf).

  - **Relevanz: Hoch — Renderauswahl / #48, #844, #12.**
  - **Einsatz:** Instanz-/Cluster-Culling; kompakte Listen; indirekte Submission; grobe vorhandene
    Occluder als Bedarfshilfe.
  - **Grenzen:** GPU-Culling nach Upload spart kein Fine-IO; Tiefenpass, Reprojektion, Kompaktion,
    Änderungen auf Metal/Vulkan messen; alte PS4-Zahlen/unsichere History keine SSD-/UMA-Freigabe.

- **Procedural Modeling of Buildings**, Müller et al., SIGGRAPH 2006.
  [Source](https://peterwonka.net/Publications/pdfs/2006.SG.Mueller.ProceduralModelingOfBuildings.final.pdf) ·
  [PDF](buildings/siggraph/2006-procedural-modeling-of-buildings.pdf).

  - **High relevance · Building plans / #8, #33, #915.**
  - **Use.** Hierarchical shape plans for footprints, volumes, roofs and
    shared modules at multiple detail levels.
  - **Limits.** Use supplied class and height plus bounded inference.
    Select relevant shape rules. Independent LOD pages and shape-error
    bounds need their own design.

- **Grammar-based Encoding of Facades**, Haegler et al., EGSR 2010.
  [Source](https://peterwonka.net/Publications/pdfs/2010.EGSR.Haegler.GrammarBasedEncoding.pdf) ·
  [PDF](buildings/egsr/2010-grammar-based-encoding-of-facades.pdf).

  - **High relevance · Façades / #6, #8, #33.**
  - **Use.** Compact rules and reusable elements for procedural façade
    products. The paper decodes per pixel with additional buffers.
  - **Limits.** Measure grammar depth, divergence, scratch storage and
    filtering. Near silhouettes, reveals and rooms need geometry.
    Use original procedural data and measure on the target backend.

- **Synthetic Texturing Using Digital Filters**, Feibush / Levoy / Cook, SIGGRAPH1980.
  [Quelle](https://graphics.stanford.edu/papers/texture-filtering/) ·
  [PDF](materials/siggraph/1980-synthetic-texturing-using-digital-filters.pdf).

  - **Relevanz: Hoch — Pixelfilter / #6, #306, #899.**
  - **Einsatz:** Gemeinsame Integration von projizierter Pixelfläche, sichtbarem Polygonanteil und
    Texturfilter; Coverage-/Subpixelreferenz; unabhängiges Polygon-Clipping-Orakel.
  - **Grenzen:** Kein historischer Scanline-/Dateiladepfad; Referenzkorrektheit ohne Beleg für
    günstigen Runtime-Filter oder unabhängig ladbare Fernprodukte.

- **Frequency Domain Normal Map Filtering**, Han / Sun / Ramamoorthi / Grinspun,
  SIGGRAPH / TOG 2007. [Autorenquelle](https://www.cs.columbia.edu/cg/normalmap/) ·
  [PDF](vegetation/siggraph/2007-frequency-domain-normal-filtering.pdf).

  - **Relevanz: Hoch — Normalenfilter / #6, #422, [#44](https://github.com/Weichwolf/outshine/issues/44).**
  - **Einsatz:** Normalenverteilung statt Mittelrichtung; Glanzstruktur bei Verkleinerung;
    Blatt-/Relief-Mips und Fernmaterialien.
  - **Grenzen:** SH-/vMF-Koeffizienten, Fits, Sampling; eigene Fehlerbelege für schmale/mehrgipflige
    Verteilungen und korrelierte Farbe/Materialien; kein universeller kleiner GGX-Ersatz.

- **Realistic Modeling and Rendering of Plant Ecosystems**, Deussen et al., SIGGRAPH 1998.
  [Quelle](https://algorithmicbotany.org/papers/ecosys.sig98.pdf) ·
  [PDF](vegetation/siggraph/1998-plant-ecosystems.pdf).

  - **Relevanz: Hoch — Bestände / #1, #12, #915.**
  - **Einsatz:** Bestandsplan, Pflanzenform, Darstellung getrennt; geteilte Prototypen/Instanzen;
    kompakte Bestands-/Fernprodukte vor Nahdetail.
  - **Grenzen:** Quantisierung/Artenmischung gegen Deckung/Lichtantwort; Offline-Bestand kein
    Echtzeitbeleg; Wind, Schatten, Overdraw, Übergangspeaks.

- **A Scalable and Production Ready Sky and Atmosphere Rendering Technique**, Hillaire,
  EGSR 2020. [Quelle](https://sebh.github.io/publications/egsr2020.pdf) ·
  [PDF](atmosphere/egsr/2020-production-ready-atmosphere.pdf).

  - **Relevanz: Hoch — Atmosphäre / #7, #4.**
  - **Einsatz:** Kompakte Transmission-/Mehrfachstreuungs-/Himmels-/Luftperspektiv-LUTs; Boden,
    Flug, Orbit; vorhandene SkyStage; physikalisch begrenzte Fernsicht.
  - **Anwendungsfall im Lichtvergleich #1965.** Blender und GLSL nutzen für das
    direkte Sonnenlicht dieselbe RGB-Transmission aus Rayleigh-Streuung,
    Ozonabsorption und Aerosol-Extinktion. Das liefert für beide Renderer
    dieselbe Sonnenfarbe bei wechselndem Sonnenstand.
    [#1965](https://github.com/Weichwolf/outshine/issues/1965)
  - **Grenzen:** LUT-Auflösung/Updates und Sonnen-/Geländeschatten gegen Referenz; approximierte
    Streuung; Wetterparameter weder gemessene Aerosole noch Wolkenlösung.

- **The Distribution of Raindrops with Size**, Marshall und Palmer, 1948.
  Die exponentielle Tropfengrößenverteilung liefert für #2375 die
  größenintegrierte Extinktion bei gegebener Regenrate. Die Python-Referenz
  kombiniert sie mit geometrisch-optischer Extinktion und einem
  höhenabhängigen Profil unterhalb der Wolkenbasis. Regionale Regenrate
  und modelliertes Profil begrenzen Aussagen zur Sichtweite vor Ort.
  Der Volltext ist über den Verlag verlinkt.
  [Primärquelle](https://doi.org/10.1175/1520-0469%281948%29005%3C0165%3ATDORWS%3E2.0.CO%3B2)

- **Polarimetric Radar Relations for Estimation of Visibility in Aggregated
  Snow**, Bukovčić et al., 2021. Die Messungen stützen die Extinktion über
  die projizierte Teilchenfläche und zeigen die Spannweite nach
  Aggregatdichte und Teilchenform. #2375 verwendet für die Python-Referenz
  einen repräsentativen Aggregatdurchmesser und eine Fallgeschwindigkeit
  zur Ableitung einer Sichtweitennäherung aus der Schneefallrate.
  [Primärquelle](https://doi.org/10.1175/JTECH-D-20-0088.1) ·
  [Volltext im NOAA-Archiv](https://repository.library.noaa.gov/view/noaa/31653/noaa_31653_DS1.pdf)

- **The size of the auroral belt during magnetic storms**, Yokoyama et al., 1998.
  Die Dst-Beziehung begrenzt die Ausdehnung des Polarlichtovals zum Äquator bei
  starken Stürmen. Die Beziehung beschreibt das Sturmminimum nahe magnetischer
  Mitternacht. Position und Bewegung einzelner Bögen entstehen im Modell
  entlang magnetischer Feldlinien.
  [Primärquelle](https://doi.org/10.1007/s00585-998-0566-z) ·
  [PDF](atmosphere/space-weather/1998-auroral-belt-dst.pdf)

- **A multiband map of the natural night sky brightness including Gaia and
  Hipparcos integrated starlight**, Masana et al., 2021. Abschnitt 6 und
  Tabelle 4 liefern die Geometrie der Emissionsschicht und die mittlere
  Helligkeit im V-Band für #1965. Die Modellwerte schwanken mit Sonnenaktivität
  und Messort. Die Referenz nutzt einen repräsentativen Pegel.
  [Primärquelle](https://doi.org/10.1093/mnras/staa4005) ·
  [Autorenfassung](https://arxiv.org/abs/2101.01500)

- **PALACE v1.0: Paranal Airglow Line And Continuum Emission model**, Noll et al.,
  2025. Das veröffentlichte Testspektrum liefert eine repräsentative RGB-Farbe
  für die Emissionsschicht in #1965. Paranal ist der Messstandort. Die
  wellenlängen- und höhenabhängigen Veränderungen gehen als mittlere Farbe
  in die Referenz ein.
  [Primärquelle](https://doi.org/10.5194/gmd-18-4353-2025) ·
  [PDF](atmosphere/space-weather/2025-paranal-airglow.pdf) ·
  [Testspektrum](https://doi.org/10.5281/zenodo.14064022)

- **High temporal- and spatial-resolution photographs of the “Christmas”
  red-green auroras taken over Germany during a main phase of the 10–11 May
  2024 superstorm**, Tsurutani et al., 2026. Die datierten Beobachtungen
  dokumentieren gemeinsame feldparallele Strahlen in hoher roter und tiefer
  grüner Emission. Sie liefern Winkel- und Farbvergleiche für #2376. Die
  absolute Flächenhelligkeit ist aus den Fotos nur eingeschränkt ableitbar.
  [Primärquelle](https://doi.org/10.5194/angeo-44-1201-2026) ·
  [PDF](atmosphere/space-weather/2026-red-green-auroras-may-2024.pdf)

- **Surface Gradient-Based Bump Mapping Framework**, Mikkelsen, JCGT 9(3), 2020.
  [Quelle](https://jcgt.org/published/0009/03/04/paper.pdf) ·
  [PDF](materials/jcgt/2020-surface-gradient-bump-mapping.pdf).

  - **Relevanz: Hoch — Bump-Komposition / #6.**
  - **Einsatz:** Gemeinsamer Gradientenraum für UV-/Projektionsrelief; einmalige
    Normalenrekonstruktion; vorhandene Materialkomposition.
  - **Grenzen:** Lokalkonstante Triplanar-Gewichte als Näherung; keine
    Silhouetten-/Kontakt-/Normalenvarianz-/GGX-Filterlösung; Detailtextur-/Samplebudget.

- **Moving Frostbite to Physically Based Rendering**, Lagarde / de Rousiers,
  SIGGRAPH-Kurs 2014, Kursnotizen Revision 3 (2015).
  [Quelle](https://seblagarde.wordpress.com/wp-content/uploads/2015/07/course_notes_moving_frostbite_to_pbr_v32.pdf) ·
  [PDF](lighting/siggraph/2014-frostbite-pbr-course-notes.pdf).

  - **Relevanz: Hoch — Lichtkalibrierung / #4, #6.**
  - **Einsatz:** Gemeinsame Kalibrierung von BRDF-Energie, Rauheit, Lichtgrößen, Exposition; flache
    Tag-/Nachtantwort und dunkles Glas; getrennte Referenz-/Runtime-Prüfung.
  - **Grenzen:** Keine unveränderte Passkettenübernahme; IBL, HDR-/Schattenziele und gleichzeitige
    Lebensdauer auf beiden Geräten messen.

- **Real Shading in Unreal Engine 4**, Karis, SIGGRAPH-Kurs 2013.
  [Quelle](https://blog.selfshadow.com/publications/s2013-shading-course/karis/s2013_pbs_epic_notes_v2.pdf) ·
  [PDF](materials/siggraph/2013-unreal-engine-4-shading.pdf).

  - **Relevanz: Hoch — GGX und IBL / #4, #6.**
  - **Einsatz:** GGX; kompakte Materialparameter; vorgefiltertes Environment/Split-Sum; vorhandener
    gemeinsamer Shader; weniger BRDF-Auswertungen durch Parameterblend.
  - **Grenzen:** Parameterblend keine exakte Ergebnismischung; Split-Sum und n=v als Näherungen;
    keine direkten Roughness-Remaps für IBL; Atlas-/Mipbytes und Updates.

- **A Survey of Temporal Antialiasing Techniques**, Yang / Liu / Salvi, CGF / Eurographics 2020.
  [Autoren](https://research.nvidia.com/labs/rtr/publication/yang2020survey/) ·
  [Verlags-PDF](https://diglib.eg.org/server/api/core/bitstreams/53732e70-b64d-46f4-bbae-865eb7673a35/content) ·
  [PDF](presentation/cgf/2020-temporal-antialiasing-survey.pdf).

  - **Relevanz: Hoch — Bewegungsstabilität / #4, #16.**
  - **Einsatz:** Reprojektion, History-Prüfung, Rekonstruktion; LOD-Wechsel, neue Geometrie, Wind,
    Wasser, Ursprungssprünge; ungültige History verwerfen.
  - **Grenzen:** Clamping: Geisterbilder/Detailverlust; zusätzliches RGBA16F bei 1280×720: 7,03125
    MiB reine Texeldaten ohne Padding/weitere Puffer; keine automatische Raster-/Assetersparnis.

- **Clustered Deferred and Forward Shading**, Olsson / Billeter / Assarsson, HPG 2012.
  [Quelle](https://www.cse.chalmers.se/~uffe/clustered_shading_preprint.pdf) ·
  [PDF](lighting/hpg/2012-clustered-shading.pdf).

  - **Relevanz: Hoch — Lokale Lichtauswahl / #4.**
  - **Einsatz:** Räumliche Tiefencluster; kleine Fragmentlisten für tausende lokale Lichter;
    Nacht-/Innenraumlicht; einfacher Pfad bei kleinen Lichtmengen.
  - **Grenzen:** Aufbau, Listenbytes, Überlauf, Änderungen; keine Asset-Verdeckung vor IO oder
    Schattenkarte pro sichtbarem Fenster.

- **Real-time Realistic Rendering and Lighting of Forests**, Bruneton / Neyret, Eurographics 2012.
  [Publikation](https://doi.org/10.1111/j.1467-8659.2012.03016.x) ·
  [Autoren-PDF](https://maverick.inria.fr/Publications/2011/BN11a/article.pdf) ·
  [PDF](vegetation/eg/2012-real-time-forests.pdf).

  - **Relevanz: Hoch — Fernvegetation / #1, #12, #899.**
  - **Einsatz:** Bestandsdeckung und Blick-/Lichtkorrelation für Fernwald; geteilte Prototypen;
    bedarfsabhängige Seeds/Coverage statt Einzelbaum-/Blattarbeit.
  - **Grenzen:** Z-Felder, Tabellen, Artenmischung samt Bytes/Bandbreite; keine ungeprüfte
    Vollübernahme; Wind/Änderungen/Simulation separat; Dichtekarte kein opaker Occluder.

- **Stochastic transparency**, Enderton et al., IEEE TVCG 2011.
  [Publication](https://doi.org/10.1109/TVCG.2010.123) ·
  [Authors' paper](https://www.nvidia.com/docs/IO/88888/StochasticTransparency_I3D2010.pdf).

  - **Relevance.** Depth sampling estimates the cumulative visibility of overlapping translucent surfaces.
  - **Use.** Sample diffuse foliage transmission in the local skylight atlas.
  - **Limits.** The atlas uses luminance and a finite filter footprint. Colour shifts and indirect scattering
    require their own transport estimates.

- **A climate-based model to predict potential treeline position around the globe**,
  Paulsen and Körner, Alpine Botany 2014.
  [Publication](https://doi.org/10.1007/s00035-014-0124-0) ·
  [Authors' PDF](vegetation/forests/2014-paulsen-korner-treeline.pdf).

  - **Relevance.** Growing-season temperature and duration constrain potential treelines worldwide.
  - **Use.** Check the direction of the generic woodland response to colder uplands against contrasting sites.
  - **Limits.** The current recipe uses monthly weather and a local elevation proxy. The study estimates
    potential climatic treeline using daily data. It leaves moisture, disturbance and local species to other evidence.

- **Actual evapotranspiration and deficit**, Nathan L. Stephenson, Journal of Biogeography 1998.
  [Publication](https://doi.org/10.1046/j.1365-2699.1998.00233.x) ·
  [USGS record](https://pubs.usgs.gov/publication/1007897).

  - **Relevance.** The timing of water supply and unmet evaporative demand constrain potential vegetation.
  - **Use.** Estimate recurring water stress and available supply for woodland and low vegetation from monthly weather and rooting depth.
  - **Limits.** Outshine uses representative storage, coarse weather and procedural terrain adjustments.
    Local rooting depth, groundwater and plant tolerances require separate evidence.

- **Light regimes beneath closed canopies and tree-fall gaps in temperate and tropical forests**,
  Canham et al., Canadian Journal of Forest Research 1990.
  [Publication and authors](https://andrewsforest.oregonstate.edu/publications/1134) ·
  [PDF](vegetation/forests/1990-canham-understory-light.pdf).

  - **Relevance.** Crown geometry and gap size affect light within and beside woodland openings.
  - **Use.** Assess the continuous light response for grasses and short foliage beneath generated crowns.
  - **Limits.** Seasonal direct light depends on solar angles and sunflecks. The diffuse crown proxy and
    generic growth curves still need calibration against dated stands.

- **Physically based modelling of spectral transmittance through forest canopies**,
  Hovi et al., Methods in Ecology and Evolution 2024.
  [Publication](https://doi.org/10.1111/2041-210X.14402) ·
  [PDF](vegetation/forests/2024-hovi-canopy-transmittance.pdf).

  - **Relevance:** Light scattered by needles can hit other needles in the same shoot.
  - **Use:** Derive shared visible-band reflectance for aggregated conifer foliage and the forest ground material.
  - **Limits:** The study models spectral transmittance. Its shoot clumping assumption does not supply an RGB
    roughness, specular weight, or local stand closure.

- **Evaluation of leaf-level optical properties employed in land surface models**,
  Majasalmi and Bright, Geoscientific Model Development 2019.
  [Publication](https://doi.org/10.5194/gmd-12-3923-2019) ·
  [PDF](vegetation/botany/2019-majasalmi-bright-leaf-optics.pdf).

  - **Relevance:** The grass spectra show variation within photosynthetic groups and distinguish leaf and canopy measurements.
  - **Use:** Bound pigment and light-scattering priors for shared grass materials and evaluate aggregated sward reflectance.
  - **Limits:** Solar-weighted broadband values require spectral conversion before RGB use. Grass transmittance and local canopy geometry need separate evidence.

- **Rendering Grass in Real Time with Dynamic Lighting**, Boulanger et al., IEEE CG&A 2009.
  [Publication](https://doi.org/10.1109/MCG.2009.14) · [Abstract](https://pubmed.ncbi.nlm.nih.gov/19363956/).

  - **Relevance and use:** Illuminated volumetric slices preserve grass parallax and per-pixel lighting between blades and the distant surface. Use them as a reference for a low-vegetation handoff.
  - **Limits:** Each volume represents a sampled grass structure. Other vegetation and substrate mixtures require their own response.

- **Light scattering by leaf layers with application to canopy reflectance modeling**, Verhoef, Remote Sensing of Environment 1984.
  [Publication and full text](https://research.utwente.nl/en/publications/light-scattering-by-leaf-layers-with-application-to-canopy-reflec/).

  - **Relevance and use:** SAIL relates directional canopy response to leaf area, leaf inclinations and view and sun angles. Use it to structure calibrated canopy parameters over soil.
  - **Limits:** A layer model averages spatial structure. Explicit patches, clumps, gaps and silhouettes require geometric evidence.

- **Forest Structure Characterization in Germany**, Kacic et al., Remote Sensing 2023.
  [Publication](https://doi.org/10.3390/rs15081969) ·
  [PDF](vegetation/forests/2023-kacic-german-forest-structure.pdf).

  - **Relevance:** Dated upper-canopy height and cover at stand scale.
  - **Use:** Fit conifer stature and the corresponding distance transition where the canopy is mapped.
    [DLR Forest Structure Germany](https://web.geoservice.dlr.de/web/datasets/forest_structure).
  - **Limits:** The GEDI and Sentinel model estimates stand properties on a nominal 10 m grid.
    Its cover estimates tend to be lower than the European optical estimates. Individual stem
    heights, species and spacing need separate evidence.

- **Historical orthophotos of Baden-Württemberg**, LGL.
  [Historical colour orthophoto service](https://www.geoportal.de/info/4cf0d49d-1d24-40e7-94d6-c3969b159254).

  - **Relevance:** Overhead reference for the distribution of crowns, clearings and forest margins.
  - **Use:** Compare rendered stands and mapped openings within the same geodetic window.
  - **Limits:** The closest available year may differ from the scene date. Shadows and seasonal foliage change the visible cover.

## Medium relevance

- **Surface Simplification Using Quadric Error Metrics**, Garland / Heckbert, SIGGRAPH 1997.
  [Quelle](https://www.cs.cmu.edu/~garland/Papers/quadrics.pdf) ·
  [PDF](geometry/siggraph/1997-quadric-error-metrics.pdf).

  - **Relevanz: Mittel — Geometrie-LOD / #12, #899, #915.**
  - **Einsatz:** Quadrikpriorisierte lokale Kontraktionen; vorgefertigte Mesh-LODs.
  - **Grenzen:** Paaraggregation kann getrennte Teile verbinden; Zusatzregeln für
    Straßenkontakte/Verdeckung; kein kontinuierlicher Hausdorff-/Coveragebeweis; Fine-Aufbau vor
    Reduktion spart keinen Miss-Cook.

- **Procedural Generation of Roads**, Galin / Peytavie / Maréchal / Guérin, Eurographics 2010.
  [Source](https://perso.liris.cnrs.fr/egalin/Articles/2010-roads.pdf) ·
  [PDF](transport/eurographics/2010-procedural-generation-of-roads.pdf).

  - **Medium relevance · Road profiles / #3, #14, #18.**
  - **Use.** Shared trajectory, cross-section and terrain adaptation.
    Separate models for bridges, tunnels, cuts and embankments.
    Functional contacts and consistent render levels.
  - **Limits.** Fit the existing OSM graph. Verify joins, clearance and
    crossings beyond the paper's sampled elevation thresholds.
    [Code references and limits](transport/README.md)

- **Interactive Procedural Street Modeling**, Chen et al., SIGGRAPH 2008.
  [Source](https://peterwonka.net/Publications/pdfs/2008.SG.Chen.InteractiveProceduralStreetModeling.pdf) ·
  [PDF](transport/siggraph/2008-interactive-procedural-street-modeling.pdf).

  - **Medium relevance · Network plans / #11, #18.**
  - **Use.** Separate graph edits from road geometry. Use local edits and
    patterns for planning.
  - **Limits.** Preserve supplied OSM connections, levels and profiles.
    Fit structure and terrain contacts. Build distant products from the
    information they need.

- **Instant Architecture**, Wonka et al., SIGGRAPH 2003.
  [Source](https://peterwonka.net/Publications/pdfs/2003.SG.Wonka.InstantArchitecture.high.pdf) ·
  [PDF](buildings/siggraph/2003-instant-architecture.pdf).

  - **Medium relevance · Building recipes / #8, #33.**
  - **Use.** Split and control grammars, attribute assignment and bounded
    recipe selection from supplied volumes and use. Share façade modules.
  - **Limits.** Infer unknown façades within the recipe scope. Budget rule
    choice and modules. Keep envelope, roof and walkable parts in one plan.

- **Mesh Arrangements for Solid Geometry**, Zhou et al., SIGGRAPH 2016.
  [Quelle](https://www.cs.columbia.edu/cg/mesh-arrangements/) ·
  [PDF](buildings/geometry/2016-mesh-arrangements-for-solid-geometry.pdf).

  - **Relevanz: Mittel — Baukörper / #8, #88.**
  - **Einsatz:** Exakte Schnitte; Zell-/Winding-Klassifikation; robuste Baukörper-Booleans;
    Vergleich lokal begrenzter Supportregionen/Überlagerungen.
  - **Grenzen:** Rationale Koordinaten/Arrangement-Aufbau teuer; Ausgaberundung separat prüfen;
    nicht je Fassade/Fernasset erforderlich.
  - **Bezüge:** [#88](https://github.com/Weichwolf/outshine/issues/88).

- **Billboard Clouds for Extreme Model Simplification**, Décoret et al., SIGGRAPH 2003.
  [Autoren](https://graphics.cs.yale.edu/publications/billboard-clouds-extreme-model-simplification) ·
  [PDF-Quelle](https://graphics.cs.yale.edu/sites/default/files/bc03_0.pdf) ·
  [PDF](vegetation/siggraph/2003-billboard-clouds.pdf).

  - **Relevanz: Mittel — Fernrepräsentation / #1, #899.**
  - **Einsatz:** Geometrisch gewählte Ebenen; Kandidat für eigene prozedurale Fernprodukte.
  - **Grenzen:** Ebenenabweichung ohne
    Alpha-/Mip-/GGX-/Tiefen-/Disokklusions-/Schattenfehlergarantie; Texturleerraum/Overdraw,
    Wind-/Lichtänderungen können Meshgewinn aufheben.

- **Maximum Mipmaps for Fast, Accurate, and Scalable Dynamic Height Field Rendering**,
  Tevs / Ihrke / Seidel, I3D 2008.
  [Autorenquelle](https://projects.tevs.eu/www.tevs.eu/files/i3d08_lowres.pdf) ·
  [PDF](terrain/i3d/2008-maximum-mipmaps.pdf).

  - **Relevanz: Mittel — Exakte Terrain-Strahlreferenz / #1237, #515.**
  - **Einsatz:** Maximum-Hierarchie; leere Höhenbereiche überspringen; dynamischer Aufbau;
    Referenz für selektive exakte Abfragen.
  - **Grenzen:** Bilineare Paperfläche statt nativer Dreiecke; LOD-Heuristik keine eigene
    0,5px-Schranke. Lokaler #1237-Gewinn gegen Vollscan kein Renderergewinn: unabhängiger
    Raster billiger; kein direkter nativer Port empfohlen. Hierarchiebytes/Traversal extra;
    alte GPUzeiten kein A18-/Iris-/Welt-/p99-Beleg, keine Fine-IO-Vermeidung.
  - **Bezüge:** [#1239](https://github.com/Weichwolf/outshine/pull/1239) ·
    [#1237](https://github.com/Weichwolf/outshine/issues/1237) ·
    [#515](https://github.com/Weichwolf/outshine/issues/515).

- **LEAN Mapping**, Olano / Baker, I3D 2010, korrigierte Autorenfassung.
  [Autorenquelle](https://userpages.cs.umbc.edu/olano/papers/lean/) ·
  [PDF](vegetation/i3d/2010-lean-mapping.pdf).

  - **Relevanz: Mittel — Filterbare Neigungsstatistik / [#44](https://github.com/Weichwolf/outshine/issues/44), #422.**
  - **Einsatz:** Linear filterbare erste/zweite Neigungsmomente im gemeinsamen Tangentialraum;
    Vergleich vorbereiteter Material-LODs.
  - **Grenzen:** Fünf Momente, Formate/Mips, Rekonstruktion; Beckmann-Gaußmodell/endliche Neigungen;
    kein allgemeiner GGX-/Mikroverdeckungs-/mehrgipfliger Glanzersatz.

- **Layered Depth Images**, Shade / Gortler / He / Szeliski, SIGGRAPH 1998.
  [Publikation](https://doi.org/10.1145/280814.280882) ·
  [Autoren-PDF](https://www.microsoft.com/en-us/research/wp-content/uploads/2016/02/Shade-SG98.pdf) ·
  [PDF](vegetation/siggraph/1998-layered-depth-images.pdf).

  - **Relevanz: Mittel — Parallaxe / [#23](https://github.com/Weichwolf/outshine/issues/23), #899.**
  - **Einsatz:** Mehrere Tiefentreffer; verdeckte Flächen für neue Ansichten; Vergleich gegen flache
    Mattes.
  - **Grenzen:** Schichtbytes/Sampling; begrenzte Wiederverwendung durch feste Ansicht/Abtastung;
    eigene unbeleuchtete PBR-Felder brauchen Material-/Normalfilter und gültige
    Disokklusionsunterstützung.

- **Relief Texture Mapping**, Oliveira / Bishop / McAllister, SIGGRAPH 2000.
  [Publikation](https://doi.org/10.1145/344779.344947) ·
  [Autoren-PDF](https://www.inf.ufrgs.br/~oliveira/pubs_files/RTM_low_res.pdf) ·
  [PDF](geometry/siggraph/2000-relief-texture-mapping.pdf).

  - **Relevanz: Mittel — Parallaxe / #899.**
  - **Einsatz:** Geometrisch verankerte Tiefe; Prewarp; prüfbarer Baustein eigener Reliefprodukte.
  - **Grenzen:** Ein Höhenwert/Texel ohne beliebige Schichtung; Silhouette/neue Flächen/PBR separat;
    eigener Planarschnitt #917 wegen Bild-/Gesamtkosten verworfen; kleine Pixelparallaxe kein
    Welttiefenbeleg.
  - **Bezüge:** [#917](https://github.com/Weichwolf/outshine/issues/917).

- **Procedural Noise using Sparse Gabor Convolution**, Lagae et al., SIGGRAPH 2009.
  [Quelle](https://graphics.cs.kuleuven.be/publications/LLDD09PNSGC/LLDD09PNSGC_paper.pdf) ·
  [PDF](materials/siggraph/2009-sparse-gabor-noise.pdf).

  - **Relevanz: Mittel — Gerichtete Materialfelder / #6, #13.**
  - **Einsatz:** Steuerbares Spektrum; anisotrope Filterung aus Mapping-Jacobian; Fels/Holz ohne
    große Einzeltexturen; gegebenenfalls fertige Stufen cachen.
  - **Grenzen:** Kernel-/Nachbarschafts-/Ableitungskosten gegen einfachere gefilterte Noise; neue
    Frequenzen durch nichtlineare Farb-/Materialabbildung; kein DEM-/Geologienachweis.

- **Crafting a Next-Gen Material Pipeline for The Order: 1886**, Neubelt / Pettineo,
  SIGGRAPH-Kurs 2013.
  [Quelle](https://blog.selfshadow.com/publications/s2013-shading-course/rad/s2013_pbs_rad_notes.pdf) ·
  [PDF](materials/siggraph/2013-the-order-material-pipeline.pdf).

  - **Relevanz: Mittel — Materialrezepte / #6.**
  - **Einsatz:** Wiederverwendbare Materialtemplates; Parameter-/Maskenkomposition; prozedurale
    Baustoffe, Schmutz, Nässe.
  - **Grenzen:** Werkzeug-/Foto-/Bake-Pipeline kein Produktvertrag; keine einzigartigen Maps je
    Objekt; Detailkarten, Runtime-Layer, Normalenfilter mit Speicher-/Samplebudget und gültigen
    Übergängen.

- **Physically Based Shading at Disney**, Burley, SIGGRAPH-Kurs 2012.
  [Quelle](https://media.disneyanimation.com/uploads/production/publication_asset/48/asset/s2012_pbs_disney_brdf_notes_v3.pdf) ·
  [PDF](materials/siggraph/2012-disney-physically-based-shading.pdf).

  - **Relevanz: Mittel — Materialfamilien / #6.**
  - **Einsatz:** Gemessene Reflexionen; wenige Parameter; Vergleich von Metall, Dielektrikum,
    Beschichtung, Fasern; vorhandenen GGX-/Energievertrag erhalten.
  - **Grenzen:** Künstlerische Bedienbarkeit/unphysikalische Parameter keine Kalibrierung;
    Zusatzlobes nur für konkrete Oberflächen mit Filter-/Kostenbeleg.

- **Precomputed Radiance Transfer for Real-Time Rendering in Dynamic,
  Low-Frequency Lighting Environments**, Sloan / Kautz / Snyder, SIGGRAPH 2002.
  [Quelle](https://www.microsoft.com/en-us/research/publication/precomputed-radiance-transfer-real-time-rendering-dynamic-low-frequency-lighting-environments/) ·
  [PDF](lighting/siggraph/2002-precomputed-radiance-transfer.pdf).

  - **Relevanz: Mittel — Aggregierte Lichtantwort / #4, #451.**
  - **Einsatz:** Geometrischer Transfer getrennt vom aktuellen niederfrequenten Umgebungslicht;
    vorbereitete Antworten geteilter Prototypen/Fernbestände.
  - **Grenzen:** Samplevektoren/-matrizen, Vorberechnung, Änderungen; formgebundener
    Transfer/räumlich glattes Licht; Verformung, scharfe lokale Schatten, GGX-Spitzen separat.

- **Real-Time Polygonal-Light Shading with Linearly Transformed Cosines**,
  Heitz / Dupuy / Hill / Neubelt, SIGGRAPH / TOG 2016.
  [Autorenquelle und PDF](https://eheitzresearch.wordpress.com/415-2/).
  [PDF](lighting/siggraph/2016-linearly-transformed-cosines.pdf).

  - **Relevanz: Mittel — Flächenlicht und Referenzintegrale / #4, [#422](https://github.com/Weichwolf/outshine/issues/422).**
  - **Einsatz:** Analytisches Kosinus-Randintegral; LTC-Fits für spätere polygonale Flächenlichter.
  - **Grenzen:** BRDF-/Texturlichtfit-Fehler; Horizont-Clipping/Verdeckung zusätzlich; eigener
    GGX-Kernvergleich nutzt nur Randintegration und scheitert an Resttermen: weder Gesamt-LTC
    verwerfen noch Shaderport ableiten.
  - **Bezüge:** [Archivierter GGX-Kernvergleich](https://github.com/Weichwolf/outshine/blob/d1fbec4fe/test/experiments/render/relief_finite.md).

- **Percentage-Closer Soft Shadows**, Randima Fernando, SIGGRAPH 2005.
  [Lokales PDF](lighting/siggraph/2005-percentage-closer-soft-shadows.pdf) ·
  [Autorenfassung bei NVIDIA](https://download.nvidia.com/developer/presentations/2005/SIGGRAPH/PCSS.pdf).

  - **Relevanz mittel.** Die GLSL-Lichtreferenz nutzt die Blockertiefe, um die
    Breite des Halbschattens auf den beiden lokalen Sonnenkarten zu bestimmen.
  - **Anwendungsfall.** In der Lobau verbreitern sich Kronenschatten mit dem
    Abstand zum Pfad. Stammkontakt und nahe Gebäudekanten am Adlerhof bleiben
    scharf. Die Winkelgröße der Sonne bestimmt die Filterbreite.
  - **Grenzen.** Der Blockerabstand ist auf 64 m begrenzt. Der Filter
    beschreibt direkte Sonnenschatten. Diffuses Himmelslicht braucht eine
    eigene Sichtbarkeitsberechnung. [#1965](https://github.com/Weichwolf/outshine/issues/1965)

- **Moment Shadow Mapping**, Peters / Klein, ACM SIGGRAPH I3D 2015.
  [Autoren/Errata](https://momentsingraphics.de/I3D2015.html) ·
  [korrigierte Autorenfassung](https://momentsingraphics.de/Media/I3D2015/MomentShadowMapping.pdf) ·
  [PDF](lighting/i3d/2015-moment-shadow-mapping.pdf).

  - **Relevanz: Mittel — Filterbare Schatten / #4, #16.**
  - **Einsatz:** Vier Tiefenmomente; breite Filter als PCF-Alternative; Vergleich gegen vorhandenes
    Reverse-Z-PCF.
  - **Grenzen:** 2048×2048 mit vier 16-Bit-Kanälen: 32 MiB reine Texeldaten; Mips/Tiefen-/Blurziele
    nach Lebensdauer; Quantisierung, Bias, Light Bleeding; Lookup/alte GTX-Zeiten ohne
    UMA-Peakgewinnbeleg.

- **Efficient GPU Screen-Space Ray Tracing**, McGuire / Mara, JCGT 2014.
  [Quelle](https://jcgt.org/published/0003/04/04/) ·
  [PDF-Quelle](https://jcgt.org/published/0003/04/04/paper.pdf) ·
  [PDF](lighting/jcgt/2014-efficient-screen-space-rays.pdf).

  - **Relevanz: Mittel — Lokale Reflexionen / #4, #3.**
  - **Einsatz:** Perspektivkorrekte DDA; weniger doppelte Tiefenpixelabfragen; begrenzte
    Wasser-/Glasreflexionen neben IBL.
  - **Grenzen:** Schrittlänge/-zahl, Dicke; fehlende Flächen außerhalb Bild/hinter erster Tiefe;
    zusätzliche Tiefenschichten kosten; kein räumlicher Weltsichtbarkeitsersatz.

- **Creation and Rendering of Realistic Trees**, Weber / Penn, SIGGRAPH 1995.
  [Publikation](https://doi.org/10.1145/218380.218427) ·
  [PDF-Quelle](https://courses.cs.duke.edu/cps124/fall02/resources/p119-weber.pdf) ·
  [PDF](vegetation/siggraph/1995-creation-and-rendering-of-realistic-trees.pdf).

  - **Relevanz: Mittel — Geteilte Baumrezepte / #1.**
  - **Einsatz:** Astordnungen, Elternprofile, kontrollierte Formvarianz; parametrisierbare
    Vergleichsformen; begrenzte gemeinsame Prototypen; ferne Bestände direkt aggregieren.
  - **Grenzen:** Rekursion/Organwachstum; Formparameter ohne
    Lichtkonkurrenz-/Botanik-/Deckungs-/Laufzeitfreigabe; keine vollständige Fernausmodellierung.

- **Self-organizing Tree Models for Image Synthesis**, Pałubicki et al., SIGGRAPH / TOG 2009.
  [Autoren](https://algorithmicbotany.org/papers/selforg.sig2009.html) ·
  [PDF-Quelle](https://algorithmicbotany.org/papers/selforg.sig2009.small.pdf) ·
  [PDF](vegetation/siggraph/2009-self-organizing-trees.pdf).

  - **Relevanz: Mittel — Kronenform / #1.**
  - **Einsatz:** Knospen, Raum-/Lichtkonkurrenz, Wachstumssignale; natürliche lokale Astarchitektur;
    wenige gemeinsame Prototypen gegen direkte Formrezepte vergleichen.
  - **Grenzen:** Wachstumsiterationen und Licht-/Raumfelder; keine Simulation jedes Fernbaums;
    Einzelbaumwachstum ohne kompaktes Fernwaldprodukt oder begrenzte Weltaufbauzeit.

- **Modeling Trees with a Space Colonization Algorithm**, Runions / Lane / Prusinkiewicz,
  Eurographics Workshop on Natural Phenomena 2007.
  [Autoren](https://algorithmicbotany.org/papers/colonization.egwnp2007.html) ·
  [PDF-Quelle](https://algorithmicbotany.org/papers/colonization.egwnp2007.pdf) ·
  [PDF](vegetation/eg/2007-space-colonization.pdf).

  - **Relevanz: Mittel — Kronenplan / #1.**
  - **Einsatz:** Attraktoren, Internodien, freier Kronenraum; Einfluss-/Entfernungsradien für
    Nachbarschaft/Abbruch; begrenzte Nahpläne bei gleichen Eingaben.
  - **Grenzen:** Nachbarsuche, Iterationen, Stillstand protokollieren; keine fertigen Blätter oder
    Fernwaldlösung ohne Einzelbaum-/Organarbeit.

- **Physically Based Real-Time Translucency for Leaves**, Habel / Kusternig / Wimmer,
  EGSR 2007.
  [Quelle](https://www.cg.tuwien.ac.at/research/publications/2007/Habel_2007_RTT/Habel_2007_RTT-Preprint.pdf) ·
  [PDF](vegetation/egsr/2007-real-time-leaf-translucency.pdf).

  - **Relevanz: Mittel — Blattlicht / #1, #6.**
  - **Einsatz:** Vorberechnete Dünnschicht-Streuung; kompakte gerichtete Basis; getrennte
    Reflexion/Transmission; eigene Blattparameter und instanzierbare Lichtantwort.
  - **Grenzen:** Keine fotografische Mess-/Texturakquisition; Vorbereitungsdaten, Dicke, Schatten,
    Fernfilterung; Blattmodell ohne Bestandsdeckungslösung.

- **Physically Guided Animation of Trees**, Habel / Kusternig / Wimmer, Eurographics 2009.
  [Autoren](https://www.cg.tuwien.ac.at/research/publications/2009/Habel_09_PGT/) ·
  [PDF](vegetation/eg/habel-2009-physically-guided-animation.pdf).

  - **Relevanz: Mittel — Wind / #1, #41.**
  - **Einsatz:** Verjüngte Balken; hierarchische Verformung; vorbereitete spektrale Bewegung;
    gemeinsame Astparameter statt Vollphysik je Baum.
  - **Grenzen:** Einspannung, Radiusabhängigkeit, Kräfte kalibrieren; modaler
    Aufbau/Instanzspeicher; eigenes erstes Verschiebungsfeld keine kalibrierte Balkendynamik oder
    vollständige Windlösung.
  - **Bezüge:** [#41](https://github.com/Weichwolf/outshine/issues/41).

- **Stochastic Transparency**, Enderton / Sintorn / Shirley / Luebke, TVCG 2011,
  erweiterte Fassung der I3D-Arbeit 2010.
  [Quelle](https://research.nvidia.com/sites/default/files/pubs/2011-08_Stochastic-Transparency/stochtransp-tvcg.pdf) ·
  [PDF](vegetation/tvcg/2011-stochastic-transparency.pdf).

  - **Relevanz: Mittel — Vegetationsdeckung / #1, #6, #12.**
  - **Einsatz:** Stochastische Samplemasken; Alpha-Mischung im Erwartungswert; begrenzter Speicher;
    gleicher Schatten-/Deckungsvergleich gegen Alpha-Test/Dither.
  - **Grenzen:** Einzelframe-Rauschen; MSAA, Akkumulation, Bewegung samt Zeit/Bandbreite/Stabilität;
    kein automatischer UMA-Gewinner/konservativer Occluder; Castaño-Alpha-Mips bei festem Cutoff,
    kleine diskrete Mips ohne stets exakt gleiche Deckung.
  - **Bezüge:** [Computing Alpha Mipmaps, Castaño](https://www.ludicon.com/castano/blog/articles/computing-alpha-mipmaps/).

- **Computer-Generated Residential Building Layouts**, Merrell / Schkufza / Koltun, SIGGRAPH Asia 2010.
  [Quelle](https://vladlen.info/papers/architecture.pdf) ·
  [PDF](buildings/siggraph/2010-computer-generated-residential-building-layouts.pdf).

  - **Relevanz: Mittel — Innenräume / #8, #31.**
  - **Einsatz:** Gemeinsame Optimierung von Raumprogramm, Adjazenzen, Geschossumrissen;
    Anschlüsse/Zugänglichkeit als Vergleichskriterien.
  - **Grenzen:** Viele stochastische Schritte/Formänderungen; OSM-Außenkörper als Randbedingung; nur
    angeforderte Nah-/Funktionsprodukte, keine Vollinnenräume fürs Fernrendern.
  - **Bezüge:** [#31](https://github.com/Weichwolf/outshine/issues/31).

- **Interactive Furniture Layout Using Interior Design Guidelines**, Merrell et al., SIGGRAPH 2011.
  [Autorenquelle](https://graphics.stanford.edu/~pmerrell/furnitureLayout2.pdf) ·
  [PDF](buildings/siggraph/2011-interactive-furniture-layout.pdf).

  - **Relevanz: Mittel — Nutzbare Räume / #8, #174.**
  - **Einsatz:** Objekt-/Aktivitätsflächen; Konfigurationsraum; erreichbare Nutzungsziele; begrenzte
    Einrichtungssuche; freie Wege/Interaktionsflächen erhalten.
  - **Grenzen:** Visual-LOD kein Ersatz funktionaler Daten; Original-GPU-MCMC/Kosten nicht
    vorausgesetzt; Designregeln weder Baurecht noch Welt-Begehbarkeitsbeleg.
  - **Bezüge:** [#174](https://github.com/Weichwolf/outshine/issues/174).

- **Finding the Maximum Area Axis-Parallel Rectangle in a Polygon**, Daniels / Milenkovic / Roth,
  Autorenpreprint Oktober 1993, später Computational Geometry 1997.
  [Quelle](https://cogcomp.seas.upenn.edu/papers/maaprJ.pdf) ·
  [PDF](buildings/geometry/1993-maximum-area-axis-parallel-rectangle.pdf).

  - **Relevanz: Mittel — Innenkerne / #30, #31.**
  - **Einsatz:** Randkontakte/Zerlegung; innenliegende Rechtecke auch bei Löchern; gültige
    angeschlossene Platzierung fester Treppen-/Kernmaße ausreichend.
  - **Grenzen:** Flächenoptimierung bei fester Achse; keine globale Optimalität des eigenen
    begrenzten Platzierers oder Lösung beliebig gedrehter Raumprogramme.
  - **Bezüge:** [#30](https://github.com/Weichwolf/outshine/issues/30) · [#31](https://github.com/Weichwolf/outshine/issues/31).

- **Wave Particles**, Yuksel / House / Keyser, SIGGRAPH 2007.
  [Quelle](https://www.cemyuksel.com/research/waveparticles/waveparticles.pdf) ·
  [PDF](water/siggraph/2007-wave-particles.pdf).

  - **Relevanz: Mittel — Nahwasser / #3, #14, #7.**
  - **Einsatz:** Begrenzte Partikel/Wellenfront-Überlagerung; lokale Körper-/Uferwirkung ohne
    weltweite Fluidsimulation; Nahbedarf begrenzen, Fernwellen getrennt.
  - **Grenzen:** Dynamische Aufspaltung/Nachbarschaft/Reflexion; linearisiertes Modell ohne
    Quellpegel-/Küstenabschluss-/Strömungs-/Wasser-Bett-Kontaktlösung.

- **L-systems and Beyond**, Prusinkiewicz (Organizer), SIGGRAPH Course 2003.
  [Autorenquelle](https://algorithmicbotany.org/papers/sigcourse.2003.pdf) ·
  [PDF](vegetation/siggraph/2003-l-systems-and-beyond.pdf).

  - **Relevanz: Mittel — Pflanzenrezepte / #1, #36.**
  - **Einsatz:** SIGGRAPH-Kurs; lageabhängige Profile/Teilblätter an gemeinsamen Achsen; begrenzte
    eigene Farn-/Grasrezepte; geteilte Prototypen ohne Vollwachstum je Standort.
  - **Grenzen:** Kein Vollinterpreter nötig; botanische Richtigkeit, Organkosten, Fernaggregation
    separat.
  - **Bezüge:** [#36](https://github.com/Weichwolf/outshine/issues/36).

- **Developmental Models of Plant Architecture**, Prusinkiewicz / Lindenmayer / Hanan,
  SIGGRAPH 1988. [Autorenquelle](https://algorithmicbotany.org/papers/developmental.sig1988.pdf) ·
  [PDF](vegetation/siggraph/1988-developmental-models-of-plant-architecture.pdf).

  - **Relevanz: Mittel — Wuchsform / #1, #105.**
  - **Einsatz:** Entwicklungsregeln/Tropismus; Achsen/Verzweigung; vorbereitete räumliche
    Pflanzenpläne/lageabhängige Formen; Wachstum nur angeforderter gemeinsamer Prototypen.
  - **Grenzen:** Eigene Tangentenprojektion/ODE als begrenzte Konstruktion; heuristischer Tropismus
    ohne mechanischen Gewichts-/Steifheitssolver oder Lichtkonkurrenz.
  - **Bezüge:** [#105](https://github.com/Weichwolf/outshine/issues/105).

- **An Image Synthesizer**, Perlin, SIGGRAPH 1985.
  [Primärquelle](https://doi.org/10.1145/325334.325247) ·
  [PDF](vegetation/siggraph/1985-image-synthesizer.pdf), CMU-Kursarchiv.

  - **Relevanz: Mittel — Prozedurale Materialien / #6, #35.**
  - **Einsatz:** Räumliche Noise/Komposition; kompakte Materialrezepte, etwa Rinde in physischen
    Astkoordinaten; kleine Parameter statt Fototexturen.
  - **Grenzen:** Neue Hochfrequenzen durch Nichtlinearität/Oktaven; Pixelfilter/fertige
    Materialstufen nötig; eigene Achsfelder/Blender-Noise kein Originalcode-Nachbau.
  - **Bezüge:** [#35](https://github.com/Weichwolf/outshine/issues/35).

- **European Atlas of Forest Tree Species**, San-Miguel-Ayanz et al. (Hg.), JRC 2016,
  DOI [10.2788/038466](https://doi.org/10.2788/038466).
  Artspezifische Kapitel für [Picea abies](vegetation/botany/2016-european-atlas-picea-abies.pdf),
  [Pinus sylvestris](vegetation/botany/2016-european-atlas-pinus-sylvestris.pdf),
  [Pinus cembra](vegetation/botany/2016-european-atlas-pinus-cembra.pdf) und
  [Larix decidua](vegetation/botany/2016-european-atlas-larix-decidua.pdf).
  [JRC-Primärquelle](https://forest.jrc.ec.europa.eu/en/european-atlas/atlas-data-and-metadata/).

  - **Relevanz: Mittel — Botanisches Referenzwerk / #1, #131.**
  - **Einsatz:** Vier Artenkapitel für Wuchsform, Nadeln, Rinde und Habitat.
    Waldkiefer und Fichte liefern die Formreferenz für boreale Bestände
    in [#2228](https://github.com/Weichwolf/outshine/issues/2228).
    Zweiernadeln, der längere freie Stamm und die offene Alterskrone
    unterscheiden die Waldkiefer von der Fichte.
    Für die Fichte kalibrieren 10–25 mm lange, vierkantige Einzelnadeln
    und die Stellung der Astquirle das prozedurale Trieb- und Kronenmodell.
    Für das Fernmodell geben die hängenden unteren Äste und die ansteigenden
    oberen Äste die Staffelung der vereinfachten Kronen vor.
    [Fichtentrieb in Sogndal, April 2017](https://commons.wikimedia.org/wiki/File:Picea_abies_shoot_with_buds,_Sogndal,_Norway.jpg)
    Die Waldkiefer nutzt am Stammfuß graubraune Platten mit Längsrissen und
    weiter oben dünnere, wärmere Schuppen als prozedurale Materialreferenz.
    [Grimberg-Nahaufnahme](https://commons.wikimedia.org/wiki/File:Bark_of_Grimberg_natural_monument_Scots_pine_(Pinus_sylvestris).jpg)
  - **Grenzen:** Fotos nur Vergleich; europäische Kapitel ohne Weltabdeckungs-/Allometrienachweis;
    Bestandsverteilung, Formfehler, Fernprodukte separat.
  - **Bezüge:** [#131](https://github.com/Weichwolf/outshine/issues/131) · [Fichte](https://www.infoflora.ch/de/flora/picea-abies.html) · [Wald-Föhre](https://www.infoflora.ch/de/flora/pinus-sylvestris.html) · [Arve](https://www.infoflora.ch/de/flora/pinus-cembra.html) · [Europäische Lärche](https://www.infoflora.ch/de/flora/larix-decidua.html).

- **The Effects of Tree and Stand Traits on the Specific Leaf Area in Managed Scots Pine Forests of Different Ages**,
  Błasiak et al., Forests 2021, DOI [10.3390/f12040396](https://doi.org/10.3390/f12040396),
  [PDF](vegetation/forests/2021-blasiak-scots-pine-needle-area.pdf).

  - **Relevanz: Hoch — Nadelmaße und Kronenschichten der Waldkiefer / #2063.**
  - **Einsatz:** Länge und Breite gescannter Nadeln aus verschiedenen Kronenschichten
    kalibrieren die physischen Zweiernadeln im Nahbereich. Die Nahaufnahme zeigt
    Bündelung, Richtung und sichtbare Zwischenräume am Trieb.
    [Chernilevsky, Oktober 2020](https://commons.wikimedia.org/wiki/File:Pinus_sylvestris_2020_G2.jpg)
  - **Grenzen:** Vermessene Wirtschaftswälder in Nordwestpolen. Nadelmaße
    sind von der Deckung ganzer Kronen und Bestände zu unterscheiden.
  - **Bezüge:** [#2063](https://github.com/Weichwolf/outshine/issues/2063) · [#2228](https://github.com/Weichwolf/outshine/issues/2228).

- **Leaf area index of boreal forests: Theory, techniques, and measurements**,
  Chen et al., JGR 1997, DOI [10.1029/97JD01107](https://doi.org/10.1029/97JD01107).
  [Autorenkopie](https://professorpaul.com/publications/chen_et_al_1997.pdf),
  [PDF](vegetation/botany/1997-leaf-area-index-of-boreal-forests.pdf).

  - **Relevanz: Mittel — Bestandsdeckung / #1, #179.**
  - **Einsatz:** Halbe grüne Gesamtfläche je Grundfläche; getrennte tatsächliche/wirksame LAI und
    Klumpung; Flächenziele/aggregierte Lichtantwort statt Blattzahl.
  - **Grenzen:** Nominale Prototypfläche keine gemessene Bestands-LAI; Klumpung, Blick, Projektion:
    LAI allein weder opake Deckung noch sichere Verdeckung.
  - **Bezüge:** [NASA-Produktdefinition](https://access.earthdata.nasa.gov/collections/C2222147000-LPCLOUD).

- **Modeling the Mighty Maple**, Bloomenthal, SIGGRAPH 1985.
  [Autorenquelle](https://www.unchainedgeometry.com/JBloom/pdf/SIG85-ModelingMightyMaple.pdf) ·
  [PDF](vegetation/siggraph/1985-modeling-the-mighty-maple.pdf).

  - **Relevanz: Mittel — Astflächen / #1, #46.**
  - **Einsatz:** Glatte räumliche Achsen/variable Querschnitte; generalisierte Zylinder; geteilte
    Ast-/Nadelformen; stabile Rahmen statt Frenet-Singularitäten.
  - **Grenzen:** Gerade Teile/Wendepunkte; dichte Ausgabe begrenzen, Stufen vorbereiten; keine
    fotografischen Rinden-/Blatttexturen.
  - **Bezüge:** [#46](https://github.com/Weichwolf/outshine/issues/46).

- **Global and Local Deformations of Solid Primitives**, Barr, SIGGRAPH 1984.
  [Primärmetadata](https://authors.library.caltech.edu/records/99pd2-73028) ·
  [DOI](https://doi.org/10.1145/964965.808573) ·
  [PDF](vegetation/siggraph/1984-global-local-deformations.pdf), Universitätskopie.

  - **Relevanz: Mittel — Deformation / #1, #81.**
  - **Einsatz:** Jacobi-Matrix; inverse-transponierte/Kofaktor-Normalenabbildung; kohärente eigene
    Rinden-/Astdeformation; Ableitungen gegen Differenzen/Normalen gegen unabhängige lineare Lösung.
  - **Grenzen:** Singularitäten/Invertierbarkeit; kein Boolean-Weld oder allgemeiner
    Kollisionsnachweis; geteilte Vorbereitung statt Wiederholung je Instanz.
  - **Bezüge:** [#81](https://github.com/Weichwolf/outshine/issues/81).

- **Computation of Rotation Minimizing Frames**, Wang / Jüttler / Zheng / Liu, TOG 2008.
  [Autorenpreprint](https://www.ag.jku.at/pubs/2007wjzl.pdf) ·
  [PDF](vegetation/tog/2008-rotation-minimizing-frames-preprint.pdf), ungesetzte Vorabfassung.

  - **Relevanz: Mittel — Räumliche Rahmen / #1, #27, #103.**
  - **Einsatz:** Doppelreflexion; twistarme Rahmen regulärer Kurven; Vergleich gegen
    Tangentendrehung gleicher Ast-/Frondachsen: Fehler, Vorbereitung, sichtbare Querschnitte;
    geteilte Rahmen.
  - **Grenzen:** Differentialnormalen passend zur tatsächlichen Kurvenabbildung; lokale Regularität
    ohne Kollisions-/Kraftnachweis.
  - **Bezüge:** [#27](https://github.com/Weichwolf/outshine/issues/27) · [#103](https://github.com/Weichwolf/outshine/issues/103).

- **Efficient Implementation of Marching Cubes' Cases with Topological Guarantees**,
  Lewiner / Lopes / Vieira / Tavares, JGT 2003.
  [Autorenquelle](https://thomas.lewiner.org/pdfs/marching_cubes_jgt.pdf) ·
  [PDF](vegetation/jgt/2003-marching-cubes-topological-guarantees.pdf), Autorenpreprint.

  - **Relevanz: Mittel — Implizite Gabeln / #1, #28.**
  - **Einsatz:** Flächen-/Innerentests für mehrdeutige Zellfälle; Vergleich gemeinsamer
    Astgabeloberflächen.
  - **Grenzen:** Topologiegarantie nur für trilineare Gitterinterpolation, nicht unbekannte
    kontinuierliche Fläche; Abtast-/Speicher-/Kontinuitätsgrenzen; kein Vollgitter je Pflanze oder
    Pflichtzwischenschritt für Fernprodukte.
  - **Bezüge:** [#28](https://github.com/Weichwolf/outshine/issues/28).

- **Interval Arithmetic and Recursive Subdivision for Implicit Functions and
  Constructive Solid Geometry**, Duff, SIGGRAPH 1992.
  [Primärquelle im MIT-Kursarchiv](https://fab.cba.mit.edu/classes/S62.12/docs/Duff_interval_CSG.pdf) ·
  [PDF](vegetation/siggraph/1992-interval-arithmetic-csg.pdf).

  - **Relevanz: Mittel — Feldbedarf / #1, #28.**
  - **Einsatz:** Intervallgrenzen; rekursive Gebiete; unbetroffene Blöcke vor teurer Feldabtastung
    verwerfen; lokale implizite Gabeln.
  - **Grenzen:** Einschluss aller Operationen samt Rundung, keine bloßen Punktproben; begrenzte
    Rekursion/Unterteilung/Scratch; keine kostenlose Weltverdeckung oder szenentiefenunabhängige
    Laufzeit.
  - **Bezüge:** [#28](https://github.com/Weichwolf/outshine/issues/28).

- **Interactive and Robust Mesh Booleans**, Cherchi / Pellacini / Attene / Livesu,
  SIGGRAPH Asia / TOG 2022. [Autorenquelle](https://arxiv.org/abs/2205.14151) ·
  [PDF](vegetation/siggraph/2022-interactive-robust-mesh-booleans.pdf), Autorenpreprint.

  - **Relevanz: Mittel — Gemeinsame Oberflächen / #1, #29, #88.**
  - **Einsatz:** Konforme Oberflächenzerlegung; Innen-/Außenklassifikation; robuste Vergleiche
    vollständiger Ast-/Baukörperflächen; begrenzte vorbereitete Eingaben.
  - **Grenzen:** Exakte/implizite Schnittkoordinaten mit Aufbau-/Speicherkosten; Manifold mit
    eigenem Verfahren; Bibliotheksgarantien ohne Ersatz für lokale Prüfung, organische Ausrundung,
    gültige gerundete Ausgabe.
  - **Bezüge:** [#29](https://github.com/Weichwolf/outshine/issues/29).

- **Embree: A Kernel Framework for Efficient CPU Ray Tracing**, Wald / Woop / Benthin /
  Johnson / Ernst, SIGGRAPH / TOG 2014.
  [Autorenquelle](https://www.sci.utah.edu/~wald/Publications/2014/embree/embree.pdf) ·
  [PDF](vegetation/siggraph/2014-embree-ray-tracing.pdf).

  - **Relevanz: Mittel — CPU-Referenzabfragen / #1, #29.**
  - **Einsatz:** BVH-/SIMD-Strahlabfragen gegen skalare Elternflächenabfragen;
    Astnormalen/Referenzbilder; geteilte statische Beschleunigung.
  - **Grenzen:** Aufbau, Updates, Primitivkopien, Peak; damaliges x86 ohne A18-Faktorbeleg,
    Bibliothekspflicht oder günstiges GPU-Streaming.
  - **Bezüge:** [#29](https://github.com/Weichwolf/outshine/issues/29).

- **Improving Noise**, Perlin, SIGGRAPH2002.
  [Autorenquelle](https://mrl.cs.nyu.edu/~perlin/paper445.pdf) ·
  [PDF](clouds/siggraph/2002-improving-noise.pdf).

  - **Relevanz: Mittel — Prozedurale Felder / #6, #7, #447.**
  - **Einsatz:** Verbesserte Gittergradienten/glattere Interpolation; weniger Ableitungsartefakte;
    kompakte Material-/Wolkendichtefelder.
  - **Grenzen:** Relative/große Weltkoordinaten und Advektion numerisch prüfen; Glattheit keine
    Pixelfilterung; Oktaven-/Sample-/Texturbandbreitengrenzen; keine native Präzisionsabnahme.
  - **Bezüge:** [#447](https://github.com/Weichwolf/outshine/issues/447).

- **The Real-time Volumetric Cloudscapes of Horizon Zero Dawn**, Schneider / Vos,
  SIGGRAPH-Kurs 2015.
  [Quelle](https://advances.realtimerendering.com/s2015/The%20Real-time%20Volumetric%20Cloudscapes%20of%20Horizon%20-%20Zero%20Dawn%20-%20ARTR.pdf) ·
  [PDF](clouds/siggraph/2015-horizon-volumetric-cloudscapes.pdf).

  - **Relevanz: Mittel — Wolken / #7.**
  - **Einsatz:** Geteilte 3D-Noise; Höhen-/Formprofile; Raymarching in sphärischer Wolkenschicht;
    plausible Wolken aus deklariertem Wetter ohne globale Fluidsimulation.
  - **Grenzen:** Dichte-/Lichtproben, Bandbreite, Schatten, zeitliche Stabilität; historische
    PS4-Zahlen/verkleinerter Planetenradius weder Geräteabnahme noch physikalische Skalenvorgabe.

- **Animating Rotation with Quaternion Curves**, Shoemake, SIGGRAPH 1985.
  [Quelle](https://doi.org/10.1145/325165.325242) ·
  [PDF](animation/siggraph/1985-rotation-quaternion-curves.pdf).

  - **Relevanz: Mittel — Kamera/Animation / #2, #811.**
  - **Einsatz:** Quaternionprodukt; sphärische Interpolation; analytische Kamerarotation aus
    Framezeit statt gespeicherter Ansichten.
  - **Grenzen:** Vorzeichen, kurze Bögen, Matrix-/Multiplikationskonventionen gegen unabhängige
    Achsrotationen; keine Gelenk-/Kontaktsteuerung; eigener Kameraweg ohne Splines.

- **XPBD: Position-Based Simulation of Compliant Constrained Dynamics**, Macklin et al.,
  Motion in Games 2016. [Quelle](https://mmacklin.com/xpbd.pdf) ·
  [PDF](physics/mig/2016-xpbd.pdf).

  - **Relevanz: Mittel — Nahe flexible Körper / #2, #41.**
  - **Einsatz:** Zeitschrittbezogene Compliance; fortgeschriebene Multiplikatoren; vergleichbarere
    Steifheit als PBD; begrenzte Seil-/Stoff-/Pflanzenkontakte.
  - **Grenzen:** Kein allgemeiner Weltphysikersatz; Iterationen, Substeps, Kontakte, Fehler;
    Konvergenzkosten; notwendige Funktions-/Simulationsdaten unabhängig vom Render-LOD.

- **Synthesizing Sounds from Rigid-Body Simulations**, O'Brien / Shen / Gatchalian,
  ACM SIGGRAPH Symposium on Computer Animation 2002.
  [Quelle](https://jamesobrien.com/papers/Obrien-SSR-2002-07/Obrien-SSR-2002-07.pdf) ·
  [PDF](audio/sca/2002-rigid-body-sound-synthesis.pdf).

  - **Relevanz: Mittel — Kontaktklang / #2.**
  - **Einsatz:** Kontaktkräfte; vorbereitete elastische Moden; wenige geteilte Moden/analytische
    Zeitantworten; Vergleich für Materialklänge.
  - **Grenzen:** Kleine lineare Schwingungen, Geometrie-/Materialparameter, Modalaufbau; keine
    Vollmesh-Eigenanalyse je Kontakt; Stimmenzahl, hörbarer Gewinn, Spatial-Audio-Kosten separat.

### Surface sampling and growth

- **Väisänen et al., Plant and soil nitrogen in oligotrophic boreal forest habitats
  with varying moss depths** (2021). The Oulanka field plots support metre-scale
  alternation of sheltered feather moss and ericaceous shrubs with drier
  open patches. Use that relationship to place moss, bilberry and lingonberry
  in [#2228](https://github.com/Weichwolf/outshine/issues/2228).
  The study describes one forest type and supplies no stem map or coverage
  targets for the Myllykoski trail.
  [Study, CC BY 4.0](https://doi.org/10.1007/s00442-021-04957-0) ·
  [PDF](vegetation/ecography/2021-vaisanen-oulanka-boreal-floor.pdf)
- **Orange, Saxicolous Lichen and Bryophyte Communities in Upland Britain.**
  JNCC Report 404 surveys rocky habitats across 14 protected areas. Use its
  recorded slope, aspect, shade, runoff, shelter and rock type to inform
  colonization on exposed rock in #2228 and #2229. The survey is regional
  and supports the choice of inputs. Calibrate cover and species mixtures
  against local evidence in other climates and on engineered surfaces.
  [Survey and licence](https://jncc.gov.uk/resources/d61e6d80-5165-438a-8ee9-cdcee51fabe6) ·
  [PDF](vegetation/ecography/2009-jncc-upland-rock-lichens-and-bryophytes.pdf)
- **Microsoft Flight Simulator 2024 SDK.** Use biomes, ecoregions and
  local vegetation and geological overrides as a model for global defaults
  with regional refinements. Separate parameters for artificial surfaces
  connect their use to recipe data. Determine local moss and lichen
  densities from appropriate observations.
  [Biome rules](https://docs.flightsimulator.com/msfs2024/retail/content-configuration/environment/vegetation/biome-xml-properties/) ·
  [Terrain and rock rules](https://docs.flightsimulator.com/msfs2024/retail/devmode/editors/scenery-editor/objects/polygon-objects/)
- **O3DE Vegetation and Unreal PCG Biome Core.** O3DE exposes terrain and
  mesh surface types and filters growth by slope, elevation and weights.
  Unreal demonstrates mesh sampling and hierarchical rock and vegetation
  generation. Apply surface queries to rock, ground and structures for
  #2228. Supply Outshine's own habitat, species and use constraints.
  [O3DE Vegetation](https://www.docs.o3de.org/docs/user-guide/visualization/environments/vegetation/) ·
  [Unreal PCG Biome Core](https://dev.epicgames.com/documentation/unreal-engine/procedural-content-generation-pcg-biome-core-and-sample-plugins-reference-guide-in-unreal-engine)
- **Cesium, Procedurally Spawning Foliage.** Ray queries anchor instances
  to georeferenced tiles. The example documents floating instances after
  support geometry changes. Use it to check stable contact across tile
  and detail transitions.
  [Cesium documentation](https://cesium.com/learn/unreal/unreal-procedural-foliage/)

## Low relevance

- **The Exponential Time Hypothesis is False**, OpenAI, Preprint 2026.
  [Versionierte Primärquelle](https://github.com/openai/math/tree/4eaee87548250b2682affda7d05d947c05554bae/preprints/The-Exponential-Time-Hypothesis-is-False-October-25-2026) ·
  [PDF](procedural/2026-exponential-time-hypothesis-is-false.pdf).
  - **Einsatz:** Reserve für diskrete Rezeptwahl/Zählung; konkrete Reduktions- und
    Parameterprüfung [#1835](https://github.com/Weichwolf/outshine/issues/1835).
  - **Grenzen:** Keine aktuelle Solverübernahme, kontinuierliche Geometrie oder
    Laufzeit-/8-GB-Ableitung. [Archivierter Screen](https://github.com/Weichwolf/outshine/blob/d1fbec4fe/test/experiments/transport/recipe_cnf_screen.md).

- **Tutorial 15: Publish web scenes**, Esri 2013, Produktdokumentation.
  [Quelle](https://resources.arcgis.com/en/help/pdf/cityengine/10.2/tutorial_15_publish_web_scenes.pdf) ·
  [PDF](buildings/esri/2013-interior-floors-web-scenes.pdf).

  - **Relevanz: Gering — Produktdokumentation / #8, #30.**
  - **Einsatz:** Produktdokumentation; Geschosslayer/Schnittansichten als visueller
    Innenraumvergleich.
  - **Grenzen:** Webexport/Bedienung vorhandenen Beispiels, kein automatischer
    Raumplaner/Gültigkeitsbeweis; keine ArcGIS-/Webscene-Produktpipeline;
    Layout-/Zugänglichkeitsquellen aussagekräftiger.
  - **Bezüge:** [#30](https://github.com/Weichwolf/outshine/issues/30).

- **Leaf anatomy of Pinus thunbergii**, Ghimire et al., KJPT 2014.
  [Primärquelle](https://doi.org/10.11110/kjpt.2014.44.2.91) ·
  [PDF](vegetation/botany/2014-pinus-thunbergii-leaf-anatomy.pdf).

  - **Relevanz: Gering — Botanische Nahform / #1, #46.**
  - **Einsatz:** Mikroskopische Querschnitte; flache adaxiale/gekrümmte abaxiale Nadelseiten; eigene
    Sektorflächen als Nahformreferenz.
  - **Grenzen:** Nur ausreichend nahe sichtbar; keine fernen Nadelquerschnitte; artspezifisch statt
    universeller Koniferenform; keine Zellmodellierung/Texturübernahme nötig.
  - **Bezüge:** [#46](https://github.com/Weichwolf/outshine/issues/46).

- **Projection onto the Probability Simplex**, Wang / Carreira-Perpiñán, arXiv 2013.
  [Autorenquelle](https://arxiv.org/abs/1309.1541) ·
  [PDF](vegetation/math/2013-probability-simplex-projection.pdf).

  - **Relevanz: Gering — Mathematischer Teilbaustein / #1, #28.**
  - **Einsatz:** Endliche Sortierprojektion; nichtnegative Gewichte fester Summe; eigene
    symmetrische Feldmischung; unabhängige QP-/Gradientenprüfung.
  - **Grenzen:** Optimalität nur des Projektionsproblems, nicht Astgeometrie/Weltplanung/Kosten;
    kein Vegetations-/SpeedTree-Verfahren; nur bei benötigter Mischung.

- **Modeling and visualization of leaf venation patterns**, Runions et al., SIGGRAPH 2005.
  [Autoren-PDF](https://www.algorithmicbotany.org/papers/venation.sig2005.pdf) ·
  [PDF](vegetation/siggraph/2005-leaf-venation.pdf).

  - **Relevanz: Gering — Blatt-Nahdetail / #1, #42.**
  - **Einsatz:** Attraktoren/Entfernungsregeln; Adernetze/verbundene Radien; wenige geteilte
    Blattrezepte/Materialfelder.
  - **Grenzen:** Eigenes offenes Netz mit fester Kontur ohne Wachstum/geschlossene Maschen; keine
    Wachstumssuche je Blattinstanz; Subpixeladern filtern statt Geometrie/Vollsolver.
  - **Bezüge:** [#42](https://github.com/Weichwolf/outshine/issues/42).

- **DeepMimic: Example-Guided Deep Reinforcement Learning of Physics-Based Character Skills**,
  Peng et al., SIGGRAPH 2018.
  [Quelle](https://xbpeng.github.io/projects/DeepMimic/DeepMimic_2018.pdf) ·
  [PDF](animation/siggraph/2018-deepmimic.pdf).

  - **Relevanz: Gering — NPC-Spezialsteuerung / #2.**
  - **Einsatz:** Referenzbewegungen/Training; physikbasierte Skills, lokale Gelenkmotor-Ziele;
    spätere Forschungsoption für Nahcharakter-Vergleich.
  - **Grenzen:** Kein fertiger allgemeiner NPC; lizenzierte Referenzen, Training, Inferenz,
    Körper-/Kontaktsimulation; zuerst begrenzte ausführbare Steuerung; LLM-Ziel keine gültige
    Renderpose.

- **LDI Tree: A Hierarchical Representation for Image-Based Rendering**, Chang / Bishop / Lastra, SIGGRAPH 1999.
  [Publikation](https://doi.org/10.1145/311535.311571) ·
  [Universitätsarchiv](https://www.cs.princeton.edu/courses/archive/spr01/cs598b/papers/chang99.pdf) ·
  [PDF](geometry/siggraph/1999-ldi-tree.pdf).

  - **Relevanz: Gering — Räumliche Tiefenhierarchie / #899.**
  - **Einsatz:** Hierarchische Abtastung als Vergleichsmathematik.
  - **Grenzen:** Eigener orthographischer Gittervergleich #902 bei Coverage/Materialgrenzen/Speicher
    schlechter als Originale; dieses Profil nicht portieren/weiterpacken; andere Hierarchien nur mit
    neuem Bild-/Kostenbeleg; kein Gegenbeweis aller LDI-Varianten.
  - **Bezüge:** [#902](https://github.com/Weichwolf/outshine/issues/902).

- **Taming the Shadow Terminator**, Chiang / Li / Burley, SIGGRAPH Talks 2019.
  [Autorenquelle](https://www.yiningkarlli.com/projects/shadowterminator.html) ·
  [PDF](vegetation/siggraph/2019-taming-shadow-terminator.pdf), korrigierte Autorenfassung.

  - **Relevanz: Gering — Schattennormalen-Spezialfall / #29, #4.**
  - **Einsatz:** Gezielter Schattenfaktor für geometrische/abweichende Schattierungsnormalen;
    Diagnose bei entsprechendem Fehler.
  - **Grenzen:** Keine fehlende Geometrie/grobe Schattenkarte repariert; modellierte
    Mikroverschattung kein echter Relieftransport; EEVEE-Positionsoffsets als anderes Verfahren,
    kein Übernahmebeleg.

## Outside scope

- **Stereo Magnification: Learning view synthesis using multiplane images**,
  Zhou / Tucker / Flynn / Fyffe / Snavely, SIGGRAPH 2018.
  [Publikation](https://doi.org/10.1145/3197517.3201323) ·
  [Autoren-PDF](https://tinghuiz.github.io/papers/siggraph18_mpi_lowres.pdf) ·
  [PDF](geometry/siggraph/2018-stereo-magnification.pdf).

  - **Relevanz: Nicht relevant — Gelernte Ansichtsrekonstruktion / #899.**
  - **Einsatz:** Geometrische Verankerung/Alpha-Komposition als Vergleichsmathematik.
  - **Grenzen:** Gesamtverfahren mit Stereo-Fotos, trainierter Rekonstruktion, RGB-Schichten
    unpassend zu prozeduralen Assets/PBR/Wetter; keine Modell-/Welt-/Residenzfreigabe.

- **Color Compatibility From Large Datasets**, O'Donovan / Agarwala / Hertzmann,
  SIGGRAPH / ACM TOG 2011.
  [Autoren](https://www.dgp.toronto.edu/~donovan/color/) ·
  [Quelle](https://www.dgp.toronto.edu/~donovan/color/colorcomp.pdf) ·
  [PDF](presentation/siggraph/2011-color-compatibility.pdf).

  - **Relevanz: Nicht relevant — Gelernte Palettenpräferenz / #4, #6.**
  - **Einsatz:** Fünffarben-Palettenpräferenzen als Gegenstand; separater Ottosson-Autorenartikel zu
    Oklab/OKLCH für Diagnose/UI-Abstände.
  - **Grenzen:** Datensatz-/Benennungsbias statt physikalischer Material-/Lichtwerte; keine
    vorgegebene Stilpalette, Trainingsdaten oder Modelle übernehmen; Beleuchtung/Materialmischung in
    linearem RGB.
  - **Bezüge:** [Oklab/OKLCH, Ottosson 2020](https://bottosson.github.io/posts/oklab/).

## Pending assessment

Ein Eintrag ohne Relevanzurteil; fehlenden Volltext nicht durch Abstract oder
Implementierungswissen ersetzen.

- **Computing Vertex Normals from Polygonal Facets**, Thürmer / Wüthrich, JGT 1998.
  [Primärabstract](https://doi.org/10.1080/10867651.1998.10487487).

  - **Relevanz:** offen. Der Volltext zur Eckwinkelgewichtung fehlt.
  - **Bezüge:** [#40](https://github.com/Weichwolf/outshine/issues/40) · [Autorenpreprint](https://escholarship.org/uc/item/7657d8h3) · [#919](https://github.com/Weichwolf/outshine/issues/919).

## Further primary sources and technical notes

- **High · Distant imagery.** Method comparison using Epic Impostor Baker
  documentation and NVIDIA *True Impostors*. The 1996 paper is listed above.
  [Method comparison](geometry/image-based-distance.md)
- **High · Asset database.** Epic and SQLite documentation for DDC, Zen,
  spatial indexing, WAL and physical page reclamation.
  [Asset database](engine/asset-database.md)
- **High · Light and shadows.** PBR, clustered shading, PSSM and shadow cache
  invalidation. [Lighting methods](lighting/established-lighting.md)
- **High · Measurement.** Official API references for Vulkan and Metal
  timestamps and Python/GLSL comparisons. [Profiling](engine/profiling.md)
- **High · Generation.** Transport, building, vegetation and water methods
  linked to current code and open generation gaps.
  [Outshine generation](procedural/outshine-generation.md)
- **Medium · Water presentation.** Analytic and Gerstner waves as a baseline.
  World generation supplies level and geometry. Connected sea-level cells
  in the terrain tiles support an open-ocean continuation from mapped water.
  Preisendorfer describes the underwater viewing window and total internal
  reflection, which guide the submerged surface pass.
  [Water rendering methods](water/game-water-rendering.md) ·
  [Hydrologic Optics, excerpt](water/1976-preisendorfer-water-surface-excerpt.pdf) ·
  [Mapterhorn elevation format](https://mapterhorn.com/data-access/)
- **Future · NPCs.** Reynolds, GDC 1999. Goal selection, steering and
  locomotion complement navigation and physics.
  [Steering Behaviors for Autonomous Characters](animation/gdc/1999-steering-autonomous-characters.pdf) ·
  [Navigation and physics](animation/autonomous-actors.md) · [Author](https://www.red3d.com/cwr/steer/gdc99/)

### Assets and view demand

Separate SSD validity from system and GPU residency and bounded runtime
detail. Epic sources are documentation and the clipmaps paper is available
locally under Terrain/SIGGRAPH. Review the actual MapLibre and CesiumJS
paths and the Cesium Native fallback and loading rules.
[#10](https://github.com/Weichwolf/outshine/issues/10) ·
[#12](https://github.com/Weichwolf/outshine/issues/12) ·
[Prepared assets and residency](engine/unreal/prepared-assets.md) ·
[Hierarchical demand](engine/visibility-driven-demand.md)

### Building inputs

The sampled OSM inventory distinguishes coverage gaps from recipe and
integration gaps. [#8](https://github.com/Weichwolf/outshine/issues/8) ·
[#17](https://github.com/Weichwolf/outshine/issues/17) · [OSM inventory](data/osm/inventory.md)

### Audio

Reuse native queries, a coarse shared environment and bounded individual voices
and reverb buses. Measure the effect of cubemaps and GPU processing at different
source counts. [#2](https://github.com/Weichwolf/outshine/issues/2) ·
[Reviewed Steam Audio and Resonance Audio paths](audio/bounded-spatial-audio.md)

### Sources by subsystem

| Area | Source | Application |
|---|---|---|
| Sources, HTTP and cache [#10](https://github.com/Weichwolf/outshine/issues/10) | [HTTP semantics, RFC 9110](https://www.rfc-editor.org/rfc/rfc9110) | libcurl, bounded concurrent IO, retries and cancellation. Keep source bytes separate. Load spatial assets on hits and generate on misses. |
| Worldwide selection [#12](https://github.com/Weichwolf/outshine/issues/12) | [Cesium Native selection](engine/visibility-driven-demand.md#cesium-native-selection) | SSE before content IO. Track fallback coverage, `forbidHoles` and target quality separately. Keep view culling distinct from surrounding residency. |
| Materials, transforms and animation [#9](https://github.com/Weichwolf/outshine/issues/9) / [#6](https://github.com/Weichwolf/outshine/issues/6) / [#2](https://github.com/Weichwolf/outshine/issues/2) | [Khronos glTF 2.0](https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html) | Material and transform conventions as references. |
| Backend and submission [#9](https://github.com/Weichwolf/outshine/issues/9) / [#4](https://github.com/Weichwolf/outshine/issues/4) | [SDL3 GPU](https://wiki.libsdl.org/SDL3/CategoryGPU) | Historical background. Current Metal and Vulkan interfaces are tracked in [#48](https://github.com/Weichwolf/outshine/issues/48). |
| JS, UI and LLM [#2](https://github.com/Weichwolf/outshine/issues/2) | [ECMAScript](https://tc39.es/ecma262/) and the existing HTML/CSS subset | Bounded commands and events, local executable control and a network-independent tick. |
| Navigation [#2](https://github.com/Weichwolf/outshine/issues/2) | [Recast/Detour](https://recastnav.com/md_Docs_2__1__Introduction.html) | Walkable surfaces and local path corridors. Use road graphs for traffic and dedicated flight and water models. |
| Astronomy [#7](https://github.com/Weichwolf/outshine/issues/7) | [IAU SOFA](https://www.iausofa.org/cookbooks) | Check time and coordinate conventions and observer corrections. Derive astronomy from UTC and location. |
| Parsing, mathematics, geometry and physics | [System libraries](../dependencies.md) | Encapsulate established implementations behind world, ABI and save contracts. |
| Saves, replay, telemetry and budgets [#2](https://github.com/Weichwolf/outshine/issues/2) / [#9](https://github.com/Weichwolf/outshine/issues/9) / [#5](https://github.com/Weichwolf/outshine/issues/5) | Outshine state and lifetime contracts | Versioned atomic state transitions and recorded external events. |

Track source semantics, specialist structures, global coverage, conservative
shape error, shadows, reflections, moving contacts and local NPC navigation in
their implementation issues.
