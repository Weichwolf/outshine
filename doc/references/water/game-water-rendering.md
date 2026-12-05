# Established game-water presentation

Water contacts and reference rendering are tracked in [#1966](https://github.com/Weichwolf/outshine/issues/1966) and [#2358](https://github.com/Weichwolf/outshine/issues/2358).

- Mark Finch, GPU Gems, chapter 1 (2004): [Effective Water Simulation from Physical Models](https://developer.nvidia.com/gpugems/gpugems/part-i-natural-effects/chapter-1-effective-water-simulation-physical-models).
  - Method: summed analytic waves / Gerstner waves; analytic surface derivatives; geometric low frequencies plus texture-normal high frequencies.
  - Use: inexpensive scale-dependent water motion and normal maps on an independently generated water surface.
  - Limit: not a river-level/shoreline solver or full hydrodynamics; historical wave counts and GPU timings are not Outshine budgets.
- Yuksel et al., SIGGRAPH 2007: [Wave Particles](siggraph/2007-wave-particles.pdf).
  - Method: particle-based wave transport and interaction.
  - Use: later local interaction where analytic waves are insufficient; not required for the first useful water shader.

Surface topology, monotone river courses and water/terrain/transport contacts are the generation problem. See [Outshine's own height/profile methods](../procedural/outshine-generation.md).

Python references establish the chosen wave equations/derivatives and adequate cost; Python may dispatch the shared GLSL kernel. Native integration adds resource/lifetime engineering and target-device measurement. Do not develop a new presentation theory to make a plausible river visible.

The reference uses Finch's analytic derivatives for short wind ripples. It samples logarithmic wavelength bands at several fixed bearings. The two render paths share geographic phase, scenario time, amplitude and the projected-size filter. The changed normal drives the Fresnel term, the refracted sky window and a bounded offset into the planar reflection capture. Wind speed controls ripple amplitude. Wind bearing redistributes slope variance within each wavelength band, keeping the geographic phases coherent as the wind shifts. An authored `water_wind` can override `speed_m_s` or `towards_deg`. Prescribed weather without an observed wind supplies the fallback speed and direction.

The camera filter projects each wave's phase gradient across the pixel footprint on the water plane. At grazing angles this preserves ripples that remain resolvable across the sightline. The unresolved slope variance controls the blend between the sharp and prefiltered sky. The sky filter uses isotropic slope variance and the angular spread of its reflection, with stronger broadening in elevation near grazing angles. The sky contribution uses the same scene-linear radiance in GLSL and in EEVEE views with a shared sky archive. Local planar reflections have their own coverage and sampling. The coastal wind is a proxy for the short wave field, with fetch, swell and shoreline shelter still to be modeled. [Bruneton, Neyret and Holzschuch, *Real-time Realistic Ocean Lighting*](https://doi.org/10.1111/j.1467-8659.2009.01618.x) · [Author manuscript](https://anato-data.inrialpes.fr/Publications/2010/BNH10/article.pdf)

Still-water captures use a tangent plane at the geographic origin. Match
their receivers against the local curved water surface by adding the WGS84
sag `east²/(2 R_east) + north²/(2 R_north)` to the signed plane distance.
The horizontal blend range is `clamp(eye_clearance / 0.005, 650, 6000)` metres
and fades over its outer fifth. The angular floor keeps distant mountain and
shore silhouettes connected from elevated viewpoints. The capture is a planar
approximation of the curved mirror. Profiled water uses the fitted local plane,
and underwater coverage follows extinction.

The shared horizon mesh continues mapped ocean outside the regional vector coverage. Start at mapped marine faces and follow edge-connected faces whose terrain samples lie at the sea-level encoding. Regional vector coverage blocks inference over mapped dry land. Beyond the terrain horizon, extend only the water sectors that reach its outer ring. Sample the ellipsoid at the fitted sea level and keep the existing surface vertices at the join. Render the continuation with the same regional water material and geographic wave phase. This method uses the existing elevation samples as evidence for open water and infers marine coverage beyond them. Near-shore supports and inland water retain their fitted extents. [Mapterhorn elevation format](https://mapterhorn.com/data-access/)

## Water clarity and the interface

Sample short-wave wavelengths logarithmically and distribute their directions
across independently stratified angular sectors. Preserve the slope variance
per band and use the same world-space phases for the surface and the solar
ray field. Resolve shallow caustic folds on the ray lattice before accounting
for the finite solar disk. Check repeat patterns in the irradiance on the bed
and in its projection at eye level.

Treat the variation around the mean solar contribution as unscattered light.
For depth `z`, viewing paths through the surface and from below attenuate
that variation by `exp(-z * max(c / cos(theta_w) - K_d, 0))` in each colour
channel. Here `c` is beam extinction, `theta_w` is the refracted solar
zenith angle and `K_d` is the diffuse coefficient already applied to the
receiver. This approximation uses a flat mean interface and the existing
optical inputs. Use above- and below-water pairs to check how contrast
changes with depth and clarity. [Gege, 2012, §2](https://elib.dlr.de/75266/1/Gege_2012_Ed.pdf#page=2)

- Castillo-Ramírez et al. compare empirical estimates of diffuse vertical light attenuation from Secchi depth. Section 1 gives the historical inverse-depth relation used to choose a preliminary clarity scale. The renderer uses that scale as a proxy and supplies RGB extinction and in-scattering as authored parameters. [Paper, CC BY 4.0](2020-secchi-diffuse-attenuation.pdf) · [DOI](https://doi.org/10.3390/jmse8080558)
- Hadwen et al. report an 8.6 m Secchi depth at Boorangoora in February–March 1999. This historical observation supplies the clarity prior for its holdout views. The lakebed and the clarity at the date of the reference photograph remain inferred. [Hadwen et al., 2004, Table 5](https://research-repository.griffith.edu.au/bitstreams/937d00c4-a9a9-4e83-9365-84daddd9318d/download#page=27)
- For quartz sand, use the Ottawa GDS74 spectrum integrated with CIE 1931 and D65 for dry linear RGB. Estimate the wet RGB by applying Kühl and Jørgensen’s wet-to-dry reflectance ratio at 650 nm to all channels. The same wet colour applies to the inferred quartz band below the fitted shore. Mapped beach sand cuts openings in general woodland coverage, with independently observed woods retained. Grain variation is procedural, and the observations bound local sand identity and extent. [USGS GDS74 spectrum](https://pubs.usgs.gov/of/2003/ofr-03-395/ASCII/M/quartz_gds74.5830.asc) · [CIE colour matching functions](https://doi.org/10.25039/CIE.DS.xvudnb9b) · [CIE D65](https://doi.org/10.25039/CIE.DS.hjfjmt59) · [Kühl and Jørgensen, 1994](https://doi.org/10.4319/lo.1994.39.6.1368)
- The City of Vienna's 2023 monitoring supplies a local Secchi observation for the named Asperner See reference. Figure 2-12 supports the clarity input. The floor mesh starts from the mapped wet extent and the solved surface, with a bounded depth derived from distance to the shore where a sounding is unavailable. [Asperner See monitoring, §2.4](https://www.wien.gv.at/spezial/studien/ma45/aspernerseegewaesseroekologmonitoring2023.pdf)
- The aquatic plant survey accompanies the water-quality report. Its 22 May orthophoto gives colour and shore-cover context. Figures 1 and 5 locate the sparse transect ASP04, and section 3.4 identifies locally dense stonewort in the deeper western basin. The underwater photographs guide the whorled, branched stonewort colonies and the shapes of Eurasian watermilfoil and curly-leaf pondweed in the shallows. Figures 8 and 9 locate white water lilies in the southern indentation east of the U-Bahn bridge and lake bulrush around mapped islands to its west. Their silhouettes and locations guide the floating-leaf and emergent recipes. Exact stand boundaries, depths and densities are inferred. [Asperner See macrophyte survey, §§3.3–4 and appendix](https://www.wien.gv.at/spezial/studien/ma45/aspernerseemakrophytenmonitoring2023.pdf)
- Guardado and Sánchez-Crespo give the two-medium refraction construction. In the underwater reference the escape cone selects the transmitted sky contribution. At grazing angles, Fresnel selects the submerged scene from a camera mirrored across the fitted interface. The capture retains the wet half-space, applies attenuation and scattering from the reflected hit to the interface, and shares the ripple-normal reprojection with the surface pass. The ordinary underwater compositor or shader integrates the separate leg from the interface to the eye. Screen coverage and water clarity bound the capture. [Rendering Water Caustics](https://developer.nvidia.com/gpugems/gpugems/part-i-natural-effects/chapter-2-rendering-water-caustics) · [Preisendorfer, Hydrologic Optics, pp. 34–35](1976-preisendorfer-water-surface-excerpt.pdf) · [NOAA archive](https://repository.library.noaa.gov/view/noaa/56606)
- Yuksel and Keyser derive caustic irradiance on a receiving plane from the interface height field. The Python reference splats forward-refracted solar rays onto depth slices and samples the result at the actual surface point for cameras both above and below shallow water. The short gravity–capillary waves share phase and wind with the surface normals. The depth-slice estimate acts on solar lighting and assumes a locally flat mean water level with clear access to the sun. Use Boorangoora for the scale of the light lines on quartz sand and Kona for how the lines continue across surfaces at different heights. [Height-field caustics, author preprint](2009-yuksel-heightfield-caustics.pdf) · [DOI](https://doi.org/10.1007/s00371-009-0350-4) · [Short-wave field observations](https://doi.org/10.1175/1520-0485%281998%29028%3C1425%3Aooswwi%3E2.0.co%3B2) · [Boorangoora, October 2020](https://commons.wikimedia.org/wiki/File:Lake_Mackenzie_water.jpg) · [Kona, May 2009](https://commons.wikimedia.org/wiki/File:Great_Barracuda,_corals,_sea_urchin_and_Caustic_(optics)_in_Kona,_Hawaii_2009.jpg)
- Sousa's refraction pass motivates a separate geometry capture with a coverage mask and a normal-driven distortion. The shallow still-water reference projects the bed and plants through the fitted interface using Snell's law, attenuates each underwater path, then uses the ripple normal for a bounded screen-space displacement before Fresnel compositing. [Generic Refraction Simulation](https://developer.nvidia.com/gpugems/gpugems2/part-ii-shading-lighting-and-shadows/chapter-19-generic-refraction-simulation)
- At Weedon Island, interpolate the NOAA 1 m topobathymetric grid and derive depth relative to a dated St. Petersburg gauge observation in NAVD88. The shared OSM wet boundary still constrains the local mesh. The 2024 SWFWMD survey supplies continuous and patchy cover through Florida FWRI. Historical Weedon transects support shoal grass and turtle grass as growth-form priors. [NOAA bathymetry](https://www.fisheries.noaa.gov/inport/item/64532) · [NOAA tide gauge](https://tidesandcurrents.noaa.gov/stationhome.html?id=8726520) · [Florida FWRI cover](https://gis.myfwc.com/hosting/rest/services/Open_Data/Seagrass_Statewide/MapServer/15) · [Tampa Bay transect guide, S1T14](https://data.florida-seacar.org/Files/565/TBISMP_Training_and_Field_Manual_2010.pdf)
- In Calvi Bay, the Shom 1 m Litto3D bed locates the attachment surface in IGN78. The OFB inventory supplies separate mapped classes for living meadows and dead matte. Calvi field studies bound the depth, leaf proportions and shoot density. The rendered form uses alternating, rounded strap leaves, with longer outer leaves and a darker green interior. The dead matte material follows the documented mix of exposed rhizomes and deposited sediment. The same metric relief follows the surveyed bed in both water views. The field photographs support the contrast between continuous meadow, dead matte and exposed sediment. [Shom–Collectivité de Corse–DREAL Corse, 2020](https://doi.org/10.17183/L3D_MAR_CORSE_2017_2018) · [OFB inventory](https://www.data.gouv.fr/datasets/inventaire-des-donnees-disponibles-spatialisant-les-herbiers-de-posidonie-en-france-metropolitaine-polygone-1) · [Calvi leaf biometry](https://orbi.uliege.be/handle/2268/11517) · [Alga Bay habitat study, CC BY 4.0](../vegetation/wetlands/2024-boulenger-calvi-posidonia.pdf) · [Abadie et al., Calvi patch photographs, Fig. 1](../vegetation/wetlands/2019-abadie-calvi-seagrass-patches.pdf#page=2) · [Calvi 2016 field photographs, p. 56](https://www.uibk.ac.at/media/filer_public/73/8a/738afc0a-f798-4d48-925a-026c622aa2f3/calvi-2016-endbericht.pdf#page=57)
- Lake Malawi's rocky littoral supports attached periphyton, including diatoms and cyanobacteria. The fisheries bulletin describes steep rocky shoreline that continues underwater in the northern part of the Nkhata fishery. It motivates continuous jointed rock as well as detached stones. The joint geometry, depth profile, clast density and film coverage are inferred. [Government of Malawi fisheries bulletin](https://www.malawicichlids.com/fishbull_48_2001.pdf) · [Higgins et al., periphyton survey](https://doi.org/10.1016/S0380-1330(03)70547-4) · [Lake Malawi coastal map, Fig. 4.3](https://mspace.lib.umanitoba.ca/server/api/core/bitstreams/783a06f9-9483-4f3e-8ae2-7459bead5d8c/content) · [Avi Alpert, Nkhata Bay, 29 June 2014](https://commons.wikimedia.org/wiki/File:Nkhata_Bay_Lake_Malawi.jpg)
- On lakeshore rocks, use the same attached cover weights for the ordinary surface and the refracted view. Anchor patches in three dimensions and taper them through the fitted water level. A local observation can extend the patch field into wave splash. Keep the underlying stone response where the weight reaches zero. Sand Harbor is the first comparison for this rule. [Hackley et al., Sand Harbor survey](https://tahoe.ucdavis.edu/sites/g/files/dgvnsk4286/files/inline-files/2010_LakeTahoeWaterQualityInvestigations.pdf#page=65)
- The Sand Point transects report millimetre to centimetre filament lengths. Use this scale for short bundles on exposed, densely covered submerged rock faces. Root them in the rock triangles and pass the same geometry to the underwater and refracted views. The local length distribution and density at Sand Harbor are inferred. [Hackley et al., Table 7](https://tahoe.ucdavis.edu/sites/g/files/dgvnsk4286/files/inline-files/2010_LakeTahoeWaterQualityInvestigations.pdf#page=48)
- At Otter Point, Sabbah et al. locate an exposed rocky transect and report its transition to sand at 15 m. This constrains the transition depth on the inferred bed. Figure 10B gives beam attenuation along the view path and Figure 5 gives diffuse downwelling attenuation at the same indicative RGB wavelengths. The renderers use diffuse attenuation for incident daylight and integrate a depth-dependent scattering source along each water path. The source amplitude is authored at the surface. Earlier Secchi recipes estimate diffuse attenuation as a fraction of their beam coefficient. The shoreline and park photographs support checks of coarse substrate and underwater contrast. [Sabbah et al., 2008 field survey](https://doi.org/10.1242/jeb.051284) · [Hans Hillewaert, Otter Point, 1989](https://commons.wikimedia.org/wiki/File:Otter_Point,_Cape_Maclear_(Malawi).jpg) · [Lake Malawi National Park assessment](https://papaco.org/wp-content/uploads/2015/09/EOH-Lake-Malawi.pdf)

- Makocho and Stauffer map the arrangement of hard substrate near Mitande on Thumbi West. They report a 25 × 5 m strip at 0.5–2 m depth, with boulders of several sizes, sand and isolated macrophytes. The survey constrains the bed and plant pattern at the independent Malawi comparison. Tyers's dated underwater photograph shows stone relief and contrast through the water. Dalton et al. give relative spectra for the same island at different depths, which support comparisons of color attenuation. [Mitande field survey](https://ecosystems.psu.edu/research/labs/stauffer/publications/2010-present/territoriality.pdf/%40%40download/file/territoriality.pdf) · [Tyers, Mitande Rocks, 2010](https://commons.wikimedia.org/wiki/File:Mitande_Rocks_mbuna.jpg) · [Dalton et al., spectral measurements](https://doi.org/10.1242/jeb.037671)

An inferred still-water bed can use a bounded shore-normal depth
`D tanh(s d / D)`, where `D` is the supported maximum depth, `s` is the
initial grade and `d` is distance from the fitted waterline. The same
profile supplies bed meshes, contact heights and the shallow transmission
texture. Soundings take precedence within their supported area. Optical
priors attach to the mapped water-body key and can carry separate beam
extinction, diffuse attenuation and scattering. [Lagoa das Garças depth, chapter 6](https://www.gov.br/cnpq/pt-br/centrais-de-conteudo/publicacoes/Dimensoes_ecologicas_ebook_lowres.pdf#page=148) · [Caliman et al., table 1](2010-caliman-coastal-lagoons.pdf#page=3)

Where the bank and a mapped bed deposit identify the same sand, carry
the saturated sand across the fitted contact. Combine the shallow
contact weight with the deposit weight using their maximum. When depth
is available, the contact contribution fades between 0.15 m and 0.65 m.
The submerged view and the transmission capture use the same bed weights.

Reconstruct one border texel around the transmission capture from adjacent
covered samples before bilinear filtering. Extend premultiplied radiance
and coverage together. The fitted water geometry still determines where
the surface draws.

## Fetch-limited wind waves

A shallow basin can supply a fixed geographic station, mapped water ID
and a mean depth prior. Trace from the station upwind to the first dry
boundary in that body. An island interrupts the fetch. Derive elevation
variance and peak frequency from Young and Verhagen's finite-depth growth
curves. Bin a broad wind-sea spectrum around that peak, distribute
directions around the wind bearing and solve the finite-depth dispersion
relation for each component. Share the phase and slope field between
GLSL, Blender and underwater optics. Use a stable station and quantize
the traced distance to 0.1 m before computing the epoch-based phase.

For sparse foam, approximate horizontal convergence at the gravity-wave
crests by summing the phase-matched crest terms `k A sin(phase)`. Use the
oceanic wind-to-coverage curve as a nominal prior for the upper tail of
convergence. Blend resolved crest coverage toward its expected fraction
as the wave footprint becomes subpixel. Reuse the shore foam albedo and
the depth-dependent taper into the sheet flow. The lagoon has no measured
whitecap fraction. [Dupuy and Bruneton 2012](https://liris.cnrs.fr/Documents/Liris-5812.pdf) ·
[Monahan and Ó Muircheartaigh 1980](https://doi.org/10.13025/24106)

The spectrum represents one exposed reach per reference view. It assumes
steady wind and a representative depth along the upwind path. Use the same
solved water surface and bed, with the existing depth-dependent slope
fade on the sandy shelf. The model provides wave slopes for shading and
caustics. Water geometry, the wet boundary and surface interaction levels
use their fitted elevations. Lagoa das Garças supplies the open-water
path and an appearance reference. Its wind speed, bearing and mean depth
are inferred. [Young and Verhagen 1996](https://doi.org/10.1016/S0378-3839(96)00006-3)

## Thin film on sandy shores

An intertidal survey can leave a gap between the fitted waterline and the
first submerged soundings. Interpolate soundings on triangles whose edges
fit the sampling scale and stay in the wet footprint. On a surveyed sand
shoreface, continue the nearest supported depth `h_s` toward the waterline
as `h_s * min(d / d_s, 1)`, where `d` and `d_s` are distances to the fitted
shore at the query and support points. Fade out with the distance beyond
the shoreward displacement and keep a bounded reach. This lets a shallow
bar meet the shore over the scale of the observed contours. The shared
depth informs the bed, attenuation and ripple damping. Missing surf-zone
samples and a nominal datum alignment limit centimetre-scale accuracy.
[Wilsons Prom Bathymetry 5 m](https://biod-gis.mapshare.vic.gov.au/arcgis/rest/services/CoastKit/Bathymetry/MapServer/15) ·
[Australian Height Datum](https://www.ga.gov.au/scientific-topics/positioning-navigation/positioning-australia/geodesy/ahdgm/ahd)

The reference accepts an optional swash profile keyed to a fitted ocean
or still-water body. It samples the solved sand elevation above still water
level. Prefer sand observations on the local solved domain over distant
deposits in the view sector.
Let (H) be the runup amplitude, (R) the reach limit, (P(s,t)) the
varying pulse at the shoreline, (d) the distance from that shoreline,
and (z) the sand elevation relative to still water. The coverage rises
smoothly as (H(P-d/R)-max(z,0)) increases through the film transition.
Retain only the sand connected to the shore through the resulting wet
cells. Exclude protected surfaces before testing connectivity. The damp
sand transition extends beyond the reflective edge. Phases vary with
world-space samples of the bank at scales tied to the runup reach. This
keeps the profile stable during camera movement and allows adjacent portions
of the bank to advance at different times.

Use a level water normal to blend sand and reflected radiance by the film
coverage times the Fresnel reflectance of water. Both reference backends
reuse the sea-plane capture near its level and the sky elsewhere. The
prescription models the visual footprint of runup on the dry terrain.
The pulse represents an authored case and the reflection uses a level
sheet approximation. The study provides laboratory evidence for a thin
front followed by recession and the dependence of reach on the slope.
[Deng et al. (2022), CC BY excerpt](2022-deng-bore-driven-swash-excerpt.pdf) ·
[Publication](https://doi.org/10.3389/fmars.2022.956379)

Optional foam uses thin connected film near the moving front, with patch
coverage from nonperiodic world-space noise and stronger weighting during
advance. GLSL and Blender use the same coverage texture. The foam increases
diffuse reflectance and reduces the reflected sheet contribution. Optical
field observations support foam as a tracer of the advancing water. The
Lagoa das Garças photograph supports some pale foam along the bank. Wave
height, period, phase and foam amount are inferred for that capture.
[Muscalus et al. 2025](https://doi.org/10.1175/JTECH-D-24-0156.1) ·
[Bank photograph](https://commons.wikimedia.org/wiki/File:Vegeta%C3%A7%C3%A3o_de_restinga_e_lagoa_-_Jurubatiba.jpg)

On the wet side of a sandy contact with an authored swash profile,
use the fitted bed depth to taper the short-wave slope toward sheet flow.
The rendering envelope retains full slope by 0.342 m and flattens below
0.022 m. Fade the effect to zero between 1.4 and 2 times the runup reach
and keep the protected-bank and patch fades. Extend the shoreline value one
texel onto dry sand for texture filtering against the wet boundary. Both
renderers scale the resolved slope by the retained amplitude on either
side of the water surface. Unresolved variance scales by its square. The
thresholds are appearance parameters. The annual shoreline and intertidal
survey constrain the depth input. Wave breaking, bottom friction and
offshore swell depend on local conditions. [SWAN shallow-water physics](https://swanmodel.sourceforge.io/settings/settings.htm)

For acceptance, pair grazing views at one horizontal station on both sides
of the waterline. Include the rim of Snell's window in the submerged view.
At a water-to-air boundary the critical angle from the local normal is
`asin(1 / 1.333)`, about 48.6°. The reflected bed and the window rim reveal
small slope changes. A translated camera at fixed time checks that the
wave field stays tied to the shore. [Preisendorfer, Hydrologic Optics, pp. 34–35](1976-preisendorfer-water-surface-excerpt.pdf)

## Coastal breakers

Use an offshore significant wave height, peak period and incoming bearing
when the scenario has a wave state. Apply it to the fitted ocean contact and
sample the same depth evaluator as the nearshore bed. Three geographically
anchored directions approximate the incident sea. Up-wave paths within the
water footprint damp the contribution behind headlands and detached rock.

Limit optical slopes and increase the probability of breaking as local
wave height approaches 0.78 times the depth. Advect broken foam across the
wet side and combine it with the active crests. Both renderers sample the same
foam and slope field above and below the interface. The bathymetry, individual
crests and rock splash remain inferred where no survey or measurements exist.
[Battjes and Janssen (1978)](https://doi.org/10.1061/9780872621909.034) ·
[Copernicus ERA5](https://doi.org/10.24381/cds.adbb2d47) ·
[Open-Meteo wave archive](https://open-meteo.com/en/docs/marine-weather-api#data-sources)

## Mapped reef flats

Use benthic classes to place bright sediment and darker cover on the bed.
World-anchored variation adds gaps and surface relief within those classes.
When only geomorphic classes are available for the bed height, derive an
explicit shallow-platform or crest prior and taper it into the fitted
shoreline. Use the same depth evaluator for bed geometry and supported
coastal blocks.

Project the mapped bed into the water aperture for aerial and shore-level
views. Fade to ordinary water shading where coverage ends. Compute
attenuation from the refracted distance under water. Use a wider bounded
aperture for mapped reefs so elevated views retain visible bed detail.
The world-space bed, its class weights and its relief are shared with
the underwater view.

## Giant kelp on mapped reefs

- The California Department of Fish and Game aerial inventory locates floating canopy. Overlap with the USGS substrate classification constrains likely attachment on rugose rock and the rocky fraction of mixed bottom. The 2 m USGS elevation grid defines the bed in NAVD88. NOAA's Monterey tidal datum supplies a representative mean level for the year-only canopy archive. [CDFG canopy archive](https://purl.stanford.edu/hj447nz0296) · [USGS bathymetry](https://doi.org/10.3133/ds781) · [USGS substrate classes](https://cmgds.marine.usgs.gov/data/csmp/OffshoreMonterey/metadata/SeafloorCharacter_2m_OffshoreMonterey_metadata.faq.html) · [NOAA tidal benchmarks](https://tidesandcurrents.noaa.gov/benchmarks/9413450.html)
- The Hopkins diver survey identifies giant kelp at the site. Each plant forms a common holdfast with several long, flexible stipes, corrugated blades and a float at each blade base. Some fronds end below the surface and mature fronds spread into the canopy. Canopy area constrains the near-surface footprint, with underwater holdfast placement and density inferred. [Hopkins morphometry](https://doi.org/10.3389/fenvs.2022.690963) · [Frond and blade structure](https://pmc.ncbi.nlm.nih.gov/articles/PMC3873067/) · [NOAA holdfast photograph](https://sanctuarysimon.org/dbtools/photo-library/id/4488)
- The conical giant kelp morph forms a layered holdfast and an exposed primary stipe above the haptera. Shape the attachment as tapered, forked arms ending on the fitted rock bed. Regional measurements in southern New Zealand give adult holdfast widths of 13–27 cm for the Kau Point model. A NOAA photograph of a detached adult shows the warm colour and overlap of mature haptera. Local size, branch count and reflectance are inferred. [Gonzalez et al., Figs. 4 and 6](https://doi.org/10.1002/ecs2.4959) · [Leal et al., Fig. 9 and supplementary Fig. S1](https://doi.org/10.1111/jpy.13190) · [Claire Fackler, NOAA](https://commons.wikimedia.org/wiki/File:Giant_kelp_(Macrocystis_pyrifera)_holdfast.jpg)
- Hodder's Recreation Point transects constrain plausible adult surface frond counts per holdfast for the California development recipe. Rassweiler et al. distinguish young submerged fronds, water-column portions of mature fronds and the floating segments. They estimate the mean floating length from the longest frond. Use that relationship to vary the length of continuous surface stipes with alternating blade and float pairs. The exact range of longest fronds and orientation at Hopkins are authored. [Hodder, Fig. 14](https://www.govinfo.gov/content/pkg/GOVPUB-I-fc52d508979385af7cee04259976e35c/pdf/GOVPUB-I-fc52d508979385af7cee04259976e35c.pdf) · [Rassweiler et al., Ecology](https://doi.org/10.1002/ecy.2440)
- Hurd and Pilditch report millimetre corrugations on exposed blades and 2–5 cm marginal undulations in sheltered conditions. The NIWA surface photograph shows how the wet, brown blades curl, mottle and overlap at the waterline. Use these as shape and shading bounds for procedural blade relief. The reference provides no local exposure or reflectance measurements for Actaeon. [Hurd and Pilditch](https://hdl.handle.net/10289/5172) · [NIWA seaweed guide, p. 140](https://niwa.co.nz/sites/default/files/Fabulous%20Fiordland_Version%201_2021-web.pdf#page=140)
- Hoppe's projected-error and geomorph approach guides the shared kelp detail path. Use the least attenuated channel to estimate which stem and blade deviations remain visible through the water. Blend such details towards the simplified shape before removing intermediate rings or ribbon stations. For floating blades, measure distance at the waterline and simplify both sides together so cameras across the interface share the silhouette. Keep holdfasts and attachment nodes fixed. This heuristic applies to the Python reference at its configured focal length. [Hoppe, smooth view-dependent refinement](https://hhoppe.com/proj/svdlod/)
- Leary et al. describe a continuous rugose granite reef with sand pockets at Hopkins. The local 3D habitat survey identifies crustose coralline algae on bedrock. Use the measured bottom as the coarse surface, add inferred fractures only where the mapped substrate supports rock, and grade the reef material into sediment. The bed triangulation supplies contacts for rendering and holdfasts. [Hopkins bathymetric context](https://doi.org/10.1002/lno.10716) · [Hopkins benthic survey](https://nmsmontereybay.blob.core.windows.net/montereybay-prod/media/research/currsymp2014/posterpdfs/pelsmore2014.pdf)
- At Rocky Bay, the IMAS shallow mosaic supplies 10 m bed elevations relative to local mean sea level. The reference pins a native window of the cloud-optimized GeoTIFF, including its affine grid and elevation samples. TAFI substrate polygons distinguish low-profile reef from sandy bed. These inputs drive a habitat-based placement check. The 2019 aerial canopy inventory and flight photographs support independent evaluation of surface patch location and appearance. Canopy positions do not establish individual holdfast locations. [IMAS bathymetry](https://metadata.imas.utas.edu.au/geonetwork/geonetwork/api/records/69e9ac91-babe-47ed-8c37-0ef08f29338a) · [TAFI marine habitat](https://www.thelist.tas.gov.au/app/content/data/geo-meta-data-record?detailRecordUID=392697df-2ccc-4fc7-ba38-eb24a97c803c) · [2019 canopy and flight archive](https://researchdata.edu.au/aerial-surveys-giant-tasmania-2019/1730418)
- Actaeon Island provides a Tasmanian development case on both low- and medium-profile reef. Use the shallow bathymetry and substrate for placement and the 2019 aerial survey for the surface extent and gaps. The 2024 diver surveys identify giant kelp and report stipe densities on deeper reefs. Those counts are regional context and cannot recover the holdfast density of the earlier shallow stand. [TAFI reef classes](https://services.thelist.tas.gov.au/arcgis/rest/services/Public/MarineAndCoastal/MapServer/2) · [Actaeon Island aerial inventory and photographs](https://researchdata.edu.au/aerial-surveys-giant-tasmania-2019/1730418) · [Gannon et al. field sampling](https://doi.org/10.1111/jpy.70210)
- Gilligan's close underwater photograph from the Actaeon Islands shows the blades turning around their long axes, uneven margins and elongated surface folds beside the floats. Use it to compare morphology and the float-to-blade junction. The publication provides no registered camera pose or photometric calibration. [Gilligan, Actaeon Islands](https://biographic.com/the-unsung-reef/)
- Jordan, Lucieer and Lawler distinguish floating stands from submerged kelp on deeper reef margins using surface observations and acoustic transects. Apply depth-dependent floating frond fractions separately from holdfast suitability on the fitted bed. Use the Actaeon development outline to calibrate its shallow bank, with an authored residual surface fraction on deeper reef. The 2004 transects and the 2019 aerial outline describe separate survey periods. [FRDC report, pp. 35–36 and Fig. 17](https://www.imas.utas.edu.au/__data/assets/pdf_file/0008/743084/Linking-Habitat-Mapping-with-Fisheries-Assessment-in-Key-Commercial-Fishing-Grounds-.pdf#page=39)
- At Kau Point, Project Baseline Wellington photographed shallow rocky reef and seaweed patches along a 50 m transect at roughly 1.6–3 m dive depth. Nearby Scorching Bay sampling confirms reproductive giant kelp at comparable depths. Use LINZ coastal LiDAR and Wellington mean sea level in NZVD2016 for a shallow establishment comparison on supported bed cells. The dated imagery also illustrates gaps from grazing. Dive tide, mapped substrate edges and optical calibration are unresolved. [April transect](https://adventure360.co.nz/wp-content/uploads/2022/04/2022-04-03-Kau-Point-Transects-v6Apr.pdf) · [Photomosaic](https://adventure360.co.nz/wp-content/uploads/2022/09/2022-06-19-Photomosaic-Baseline-April-June-v19Jun.pdf) · [Scorching Bay sampling](https://doi.org/10.1111/jpy.70054) · [LINZ coastal elevation](https://registry.opendata.aws/nz-coastal/) · [Wellington gauge, Table 2-5](https://www.envirolink.govt.nz/assets/Envirolink/2231-TSDC183-Mean-High-Water-Spring-MHWS-Levels-for-the-Tasman-and-Golden-Bay-Coastline.pdf#page=11)
- Use the 30 cm frames in the Kau Point quadrat photographs to compare bed detail at short viewing distance. They show light crusts, broken rock and small openings among low seaweed. Preserve the survey soundings and vary residual relief and coralline rock appearance between them. The June snorkel report gives a separate 3 m visibility estimate. April beam attenuation and the size of individual fractures remain unresolved. [April quadrat photos, pp. 2–4](https://adventure360.co.nz/wp-content/uploads/2022/04/2022-04-03-Kau-Point-Transects-v6Apr.pdf#page=2) · [June observation, p. 2](https://adventure360.co.nz/wp-content/uploads/2022/09/2022-06-Kelp-Observations.pdf#page=2)
- Smith and Shima describe patchy *Carpophyllum maschalocarpum* and *Cystophora torulosa* on shallow Kau Bay reefs. The dated KinaKam series records young *Carpophyllum* on exposed rock near the Kau Point shallow marker. Use the NIWA shape reference for flattened stipes, two-ranked blades and egg-shaped vesicles, and reserve rocky gaps when placing the low layer under giant kelp. The photographed recruits are identified to genus. Local abundance and grazing boundaries are unresolved. [Kau Bay field study](https://doi.org/10.1111/j.1442-9993.2010.02223.x) · [Shallow marker photos, p. 17](https://www.adventure360.co.nz/wp-content/uploads/2022/05/Monitoring-Kina-Grazing-Imapct-KinaKam1-Mar-May22-v11May22.pdf#page=17) · [NIWA identification guide](https://webstatic.niwa.co.nz/static/web/MarineIdentificationGuidesandFactSheets/Beautiful_Browns_Ver1-2016-NIWA.pdf#page=16) · [WoRMS 373377](https://www.marinespecies.org/aphia.php?p=taxdetails&id=373377)
- Use screen-space error and direct contrast transmission to select rock-algal geometry. Estimate the closest distance to the thallus and use the least attenuated channel. For a view from above, the vertical depth of its highest blade bounds the water path. Keep the same instances and switch to simpler stipes, blades and vesicles when the estimated contrast-weighted error falls below the detail threshold. The threshold is a renderer heuristic. [Hoppe, view-dependent refinement](https://doi.org/10.1145/258734.258843) · [Duntley, visibility of submerged objects](https://escholarship.org/uc/item/2mz4d121)
