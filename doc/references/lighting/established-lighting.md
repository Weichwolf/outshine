# Established lighting and shadow presentation

Primary online references checked 2026-11-19; implementation: [#1965](https://github.com/Weichwolf/outshine/issues/1965).

| Reference | Named method / use | Boundary |
|---|---|---|
| [Frostbite PBR, revision 3](siggraph/2014-frostbite-pbr-course-notes.pdf) | Consistent material, light, exposure and camera response | Select useful existing components; historical buffers/pass budgets do not transfer automatically. |
| [Clustered Deferred and Forward Shading](hpg/2012-clustered-shading.pdf) | Spatial/depth clusters bound per-fragment local-light lists | Include list construction, overflow and memory in measurements. Far emission does not require a full local light per window. |
| Zhang, Sun, Nyman, GPU Gems 3 chapter 10: [Parallel-Split Shadow Maps](https://developer.nvidia.com/gpugems/gpugems3/part-ii-light-and-shadows/chapter-10-parallel-split-shadow-maps-programmable-gpus) | Distance-dependent shadow sampling with split shadow maps | Splits/resolution/filtering are engineering choices; the old DirectX pass setup is not a backend requirement. |
| [Percentage-Closer Soft Shadows](siggraph/2005-percentage-closer-soft-shadows.pdf) · [Fernando, SIGGRAPH 2005](https://download.nvidia.com/developer/presentations/2005/SIGGRAPH/PCSS.pdf) | Estimate penumbra size from blocker distance and filter depth comparisons | Directional sunlight needs its angular size. Check thin casters, receiver bias and cascade boundaries in the same scene. |
| Epic: [Virtual Shadow Maps](https://dev.epicgames.com/documentation/en-us/unreal-engine/virtual-shadow-maps-in-unreal-engine) | Cache demanded regions and invalidate for changed light/casters | Use the caching principle only. Full VSM/Nanite is not mandated and Epic explicitly warns that VSM may not suit non-Nanite targets. |

Use established PBR, cascaded/clipmapped shadow sampling, PCF/contact techniques and dirty-region reuse as appropriate. There is no need for new lighting theory to remove unnecessary redraws or obtain a coherent game look.

Python and shared GLSL can prototype sampling, selection and invalidation against a full-update baseline. Useful comparisons include moving cameras and casters, newly visible areas, changing light, total render cost and memory. Use the visual and device results to choose an application approach.

The Python reference uses the disk-integrated V-band phase law and inverse-square distance scaling for lunar irradiance. The measured full-Moon illuminance of roughly 0.3 lux for a high, clear Moon provides an order-of-magnitude check. The shared atmosphere uses its Rayleigh, aerosol and multiple scattering solution at the lunar direction and scales it by that irradiance. The cloud field transports light from both directions. The shared sky archive combines the diffuse contributions and stores the lunar irradiance used to generate them. Transmission toward the disk controls the direct beam independently. Older archives retain their previous diffuse radiance. [Krisciunas and Schaefer, 1991](https://doi.org/10.1086/132921) · [Kyba et al., 2017](https://doi.org/10.1093/astrogeo/atx025)

EEVEE moves up to 16 positive exposure stops from the display transform into the scene-linear lighting inputs. This keeps faint sky and surface light above the precision floor of its intermediate buffers while preserving nominal camera exposure. Archive radiance and exposure metadata retain their physical reference values.

The atmosphere shares a stable near intersection with the ground sphere between the CPU and shader paths. A biased origin at the surface terminates inward rays immediately. Re-export pre-fix sky archives to remove inherited deep-night illumination from the surface and its reflections.

The cloud layer takes its diffuse source from the atmospheric multiple-scattering LUT at the cloud top. An isotropic approximation redistributes direct irradiance intercepted by the layer over the sphere. The direct beam checks the curved Earth at each cloud sample. The same transport applies to Sun and Moon with their respective irradiance. Re-export cloudy skies to use the updated radiance in both renderers. [Atmosphere model](../atmosphere/egsr/2020-production-ready-atmosphere.pdf)

Geodetic spotlights express on-axis intensity in candela. The reference converts intensity using 127.5 klx extraterrestrial normal solar illuminance and a scene-linear solar irradiance of 2.5. EEVEE uses an explicit distance cutoff to preserve the effective reach under changes in exposure. GLSL applies the same range and angular attenuation with perspective depth maps. [NBS Building Science Series 152, eq. 3.12](https://nvlpubs.nist.gov/nistpubs/Legacy/BSS/nbsbuildingscience152.pdf) · [EEVEE light settings](https://docs.blender.org/manual/en/5.0/render/eevee/light_settings.html)

GLSL uses the face normal for shadow queries. For supplied terrain and rock shading normals, it reflects the inward component across the face tangent plane and preserves the tangential component. The correction is continuous as the shading normal crosses the tangent plane. Compare direct incidence and shadow visibility separately when diagnosing grazing facets. [Geometric and shading normals](https://pbr-book.org/4ed/Reflection_Models/BSDF_Representation)

GLSL glazing uses the scene's current directional radiance for reflections with its own glass Fresnel response. Dark surroundings therefore produce dark reflections at nighttime exposure.

The GLSL reference binds its clamped surface maps and atmospheric airlight in one atlas to fit the OpenGL 4.1 fragment sampler budget. Each map stores its own mip levels with edge padding. The shader measures the sampling footprint in the source map and blends adjacent levels. [GLSL samplers](https://wikis.khronos.org/opengl/Sampler_%28GLSL%29) · [Texture filtering](https://wikis.khronos.org/opengl/Sampler_Object)
