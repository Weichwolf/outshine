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

The reference uses Finch's analytic derivatives for short wind ripples. The two render paths share geographic phase, scenario time, amplitude and the projected-size filter. The changed normal drives the Fresnel term, the refracted sky window and a bounded offset into the planar reflection capture. `water_wind` can supply `speed_m_s` and `towards_deg`. The weather state supplies authored values for the missing wind fields. The fitted water surface continues to define the shoreline and the water level.

## Water clarity and the interface

- Castillo-Ramírez et al. compare empirical estimates of diffuse vertical light attenuation from Secchi depth. Section 1 gives the historical inverse-depth relation used to choose a preliminary clarity scale. The renderer uses that scale as a proxy and supplies RGB extinction and in-scattering as authored parameters. [Paper, CC BY 4.0](2020-secchi-diffuse-attenuation.pdf) · [DOI](https://doi.org/10.3390/jmse8080558)
- The City of Vienna's 2023 monitoring supplies a local Secchi observation for the named Asperner See reference. Figure 2-12 supports the clarity input. The floor mesh starts from the mapped wet extent and the solved surface, with a bounded depth derived from distance to the shore where a sounding is unavailable. [Asperner See monitoring, §2.4](https://www.wien.gv.at/spezial/studien/ma45/aspernerseegewaesseroekologmonitoring2023.pdf)
- The aquatic plant survey accompanies the water-quality report. Its 22 May orthophoto gives colour and shore-cover context. Figures 1 and 5 locate the sparse transect ASP04, and section 3.4 identifies locally dense stonewort in the deeper western basin. The underwater photographs guide the whorled, branched stonewort colonies and the shapes of Eurasian watermilfoil and curly-leaf pondweed in the shallows. [Asperner See macrophyte survey, §§3.3–4 and appendix](https://www.wien.gv.at/spezial/studien/ma45/aspernerseemakrophytenmonitoring2023.pdf)
- Guardado and Sánchez-Crespo give the two-medium refraction construction. In the underwater reference the escape cone selects the sky contribution and total internal reflection uses the water radiance. [Rendering Water Caustics](https://developer.nvidia.com/gpugems/gpugems/part-i-natural-effects/chapter-2-rendering-water-caustics)
- Sousa's refraction pass motivates a separate geometry capture with a coverage mask and a normal-driven distortion. The shallow still-water reference projects the bed and plants through the fitted interface using Snell's law, attenuates each underwater path, then uses the ripple normal for a bounded screen-space displacement before Fresnel compositing. [Generic Refraction Simulation](https://developer.nvidia.com/gpugems/gpugems2/part-ii-shading-lighting-and-shadows/chapter-19-generic-refraction-simulation)
- At Weedon Island, interpolate the NOAA 1 m topobathymetric grid and derive depth relative to a dated St. Petersburg gauge observation in NAVD88. The shared OSM wet boundary still constrains the local mesh. The 2024 SWFWMD survey supplies continuous and patchy cover through Florida FWRI. Historical Weedon transects support shoal grass and turtle grass as growth-form priors. [NOAA bathymetry](https://www.fisheries.noaa.gov/inport/item/64532) · [NOAA tide gauge](https://tidesandcurrents.noaa.gov/stationhome.html?id=8726520) · [Florida FWRI cover](https://gis.myfwc.com/hosting/rest/services/Open_Data/Seagrass_Statewide/MapServer/15) · [Tampa Bay transect guide, S1T14](https://data.florida-seacar.org/Files/565/TBISMP_Training_and_Field_Manual_2010.pdf)
