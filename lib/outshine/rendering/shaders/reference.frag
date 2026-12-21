#version 410 core
const float kPi=3.14159265359;
const int kHorizonCover=1;
const int kLandscapeCover=2;
const int kBlendShoulderTarget=1;
const int kBlendTreadEdge=2;
const int kBlendSubstrateArea=3;
const int kWorldCanopy=2;
#include "metalRoughBrdf.glsl"
#include "medium.glsl"
#include "clear_air.glsl"
#include "cloud_veil.glsl"
#include "skyViewLookup.glsl"
#include "environmentSampling.glsl"
#include "archived_sky.glsl"
#include "shadow_atlas.glsl"
#include "surface_atlas.glsl"
uniform float lunarSkyScale;
uniform sampler2D veil;
uniform sampler2D detailMap;
uniform vec3 detailScale;
uniform vec3 detailTint;
uniform vec4 detailResponse = vec4(1.68, .64, 0., 0.);
uniform vec3 detailAggregate;
uniform vec3 detailRegionalVariation, overlayRegionalVariation;
uniform vec3 mineralWaveEast, mineralWaveNorth, mineralWavePhase;
uniform vec2 mineralWaveWeights;
uniform float detailFadeM;
uniform float barkBoxBlend;
uniform bool hasDetail;
uniform int planarDetail;
uniform float woodlandReliefSpan;
uniform vec3 woodlandReliefOffset;
uniform sampler2D woodlandReliefMap;
uniform vec3 woodlandReliefLayers;
uniform vec3 secondaryGroundTint;
uniform bool hasGroundBlend;
uniform vec2 asphaltPolish;
uniform vec4 concreteJoint;
uniform bool hasSupportNormals;
uniform int secondaryGroundMode;
uniform vec3 secondaryGroundScale;
uniform vec3 secondaryGroundColour;
uniform vec3 secondaryFineOffset;
uniform vec3 secondaryBroadOffset;
uniform bool surfaceColonization;
uniform sampler2D overlayMap;
uniform bool hasWallRunoff;
uniform bool hasWoodlandLitter;
uniform sampler2D surfaceDepositMap;
uniform vec3 litterScale, litterColour, litterTint, litterFineOffset, litterBroadOffset;
uniform vec3 wallDepositColour;
uniform vec2 wallRunoffSpan;
uniform vec2 wallRunoffOffset;
uniform vec2 wallRunoffWave;
uniform vec2 wallRunoffPhase;
uniform sampler2D shoreMap;
uniform vec3 overlayColour;
uniform float overlayRoughness;
uniform vec3 overlayScale;
uniform vec3 overlayTint;
uniform vec4 overlayResponse = vec4(1.68, .64, 0., 0.);
uniform vec3 overlayAggregate;
uniform float overlayFadeM;
uniform bool hasShoreSubstrate;
uniform bool hasShoreDampness;
uniform bool hasDistantVegetation;
uniform vec2 regionalLimits;
uniform vec4 distantVegetationTransform;
uniform bool hasCanopyLight;
uniform bool hasRootedCanopyLight;
uniform bool hasRootedFloorLight;
uniform vec4 rootedCanopyTransform;
uniform vec3 canopyLightOffset;
uniform vec2 canopyLightSpan;
uniform vec2 canopyTransferParams;
uniform bool hasSwashFilm;
uniform bool hasSwashFoam;
uniform float swashReflectionTolerance;
uniform vec4 shoreTransform;
uniform vec4 shoreDampnessTransform;
uniform vec4 dampSurfaceFactor;
uniform vec4 wetMineral;
uniform vec4 crustMineral;
uniform vec4 gravelMineral;
uniform vec4 swashFoam;
uniform vec2 crustGrain;
uniform int terrainCoverMode;
uniform vec2 landscapeBlend;
uniform bool landscapeSubstrate;
uniform vec4 terrainTransform;
uniform bool hasHorizonLandscape;
uniform vec4 horizonLandscapeTransform;
uniform bool hasLandscapeIntermediate;
uniform vec4 landscapeIntermediateTransform;
uniform vec2 landscapeIntermediateFade;
uniform bool hasLandscapeDetail;
uniform vec4 landscapeDetailTransform;
uniform vec2 landscapeDetailFade;
uniform bool hasBasalSward;
uniform vec3 swardScale, swardFineOffset, swardBroadOffset, swardTint;
uniform vec2 swardReliefFade, swardTintFade;
uniform bool hasSwardShadows;
uniform bool hasGroundTransition;
uniform vec4 groundTransitionTransform;
uniform vec4 groundTransitionDetailTransform;
uniform vec2 groundTransitionDetailFade;
uniform bool hasHabitatCover;
uniform vec4 habitatCoverTransform;
uniform vec4 habitatCoverDetailTransform;
uniform vec2 habitatCoverDetailFade;
uniform bool hasHabitatRoughness;
uniform bool hasUnderstoryCover;
uniform vec4 understoryCoverTransform;
uniform float eyeKm;
uniform vec3 directSunRadiance;
uniform sampler2D cloudSunMap;
uniform float cloudSunMapScale;
uniform vec2 cloudSunMapBounds[3];
uniform int cloudSunMapBands;
uniform vec3 cloudSunMapOrigin;
uniform vec3 visibilityLayers[3];
uniform vec3 visibilityAirlight;
uniform float snowCover;
uniform vec4 surfaceMoisture;
uniform vec4 snowSurface;
uniform vec2 snowSlope;
uniform float glassIor;
uniform int glazingPass;
uniform bool waterSurface;
uniform float waterIor;
uniform vec4 waterBedTransform;
uniform vec4 coastalSurfTransform;
uniform vec3 coastalFoamUnderside;
uniform vec3 bedAlbedo;
uniform bool hasTransmission;
uniform vec3 transmissionRight, transmissionUp;
uniform float maxTransmissionShift;
uniform bool submergedView;
uniform vec3 waterExtinction, waterDownwelling, waterScatter, waterHorizon, waterZenith;
uniform vec2 waterSurfaceSlope;
uniform float waterEyeDepth;
uniform vec4 waterWaves[WATER_WAVE_COUNT];
uniform vec4 waterWaveFilter;  // Phase footprint fade start/end, grazing floor, inverse focal length.
uniform vec3 waterWhitecaps;    // Mean coverage, crest threshold, transition width.
uniform vec3 reflectionRight, reflectionUp;
uniform float maxReflectionShift;
uniform bool blendDetailAxes, overlayBlendAxes, beddedDetail, beddedOverlay;
uniform vec2 beddingAngular, beddingAmplitude;
uniform vec3 detailBedding, overlayBedding;
uniform vec4 detailBeddingPhase, overlayBeddingPhase;
uniform bool detailVaried, overlayVaried;
uniform bvec2 smoothBedRelief;
uniform vec3 detailFrameScale, fineWavePhase, broadWavePhase, canopyWavePhase, waveMetres;
uniform mat3 detailWaves;
uniform float broadWaveStretch, canopyWaveStretch;
uniform vec3 detailFineOffset, detailBroadOffset, overlayFineOffset, overlayBroadOffset;
uniform bool reflectionCapture;
uniform vec4 reflectionClip;
uniform vec4 panePlane;
uniform float paneReflectionLod;
uniform vec4 reflectionPlane0;
uniform vec4 reflectionPlane1;
uniform sampler2D reflectionMap;
uniform int reflectionCount;
uniform mat4 viewProjection;
uniform vec2 reflectionRanges;
uniform vec2 reflectionCurvature0;
uniform vec2 reflectionCurvature1;
uniform float reflectionTolerance;
uniform mat4 shadowMatrix;
uniform mat4 midShadowMatrix;
uniform ivec3 midShadowTile;
uniform float midShadowWidth;
uniform mat4 localShadowMatrix;
uniform mat4 nearShadowMatrix;
uniform ivec3 regionalShadowTile;
uniform ivec3 localShadowTile;
uniform ivec3 nearShadowTile;
uniform vec2 regionalShadowSpan;
uniform vec2 localShadowSpan;
uniform float nearShadowWidth;
in vec3 point;
in vec3 eyeOffset;
in vec3 smoothNormal;
in float blendWeight;
in float secondaryBlendWeight;
in float surfaceDepositWeight;
in float wallDrop;
flat in vec2 rotation;
layout(location=0) out vec4 colour;
layout(location=1) out vec4 outgoing;
layout(location=2) out vec3 bounceNormal;
layout(location=3) out vec4 bounceAlbedo;
uniform vec3 eye;
uniform vec3 sun;
uniform vec3 skySun;
uniform float sunHalfAngleRad = kSunHalfAngleRad;
uniform vec3 moonDirection;
uniform float moonHalfAngleRad;
uniform vec3 directMoonRadiance;
uniform bool shadowMoon;
uniform vec2 moonReflectionEdge;
uniform vec3 moonReflectionRadiance;
uniform float solarIrradianceScale = 1.;
uniform vec4 surface;
uniform vec3 surfaceEmission;
uniform float metalness;
uniform float diffuseTransmission;
uniform float specularWeight = 1.;
uniform vec3 backfaceReflectance;
uniform vec3 skyIrradiance[9];
uniform sampler2DArray waterSky;
uniform sampler2D skySpecularMap;
uniform sampler2D skyBrdf;
#ifdef OUTSHINE_LOCAL_SKYLIGHT
uniform int skylightStride = 1;
#include "local_skylight.glsl"
#endif
#ifdef OUTSHINE_SPOTLIGHTS
#include "spotlights.glsl"
#endif
vec2 detailCoordinates(vec3 normal, vec3 position) {
  vec3 axis=abs(normal);
  // Use Blender BOX axes and mirroring for the shared texture.
  if (axis.z>=max(axis.x,axis.y))
    return vec2(normal.z>0. ? -position.y : position.y,position.x);
  if (axis.y>axis.x)
    return vec2(normal.y>0. ? -position.x : position.x,position.z);
  return vec2(normal.x<0. ? -position.y : position.y,position.z);
}

vec3 variedDetailPosition(float stretch, vec3 phase, vec3 offset) {
  vec3 metric=point*detailFrameScale;
  vec3 wave=vec3(dot(metric,detailWaves[0]),dot(metric,detailWaves[1]),dot(metric,detailWaves[2]));
  return metric+offset+stretch*waveMetres*sin(wave/stretch+phase);
}

vec4 filterFineDetail(vec4 fine, float fadeStart) {
  if (fadeStart <= 0.)
    return fine;
  float fade = smoothstep(fadeStart, 2. * fadeStart, length(point - eye));
  return mix(fine, vec4(.5, .9, .5, .5), fade);
}

vec4 cubicWeights(float f) {
  float g = 1. - f;
  return vec4(g*g*g, 4. + f*f*(3.*f - 6.), 4. + g*g*(3.*g - 6.), f*f*f) / 6.;
}

float smoothDetailHeight(sampler2D detail, vec2 uv, float mipHeight) {
  ivec2 size = textureSize(detail, 0);
  vec2 resolution = vec2(size);
  float footprint = max(length(dFdx(uv) * resolution), length(dFdy(uv) * resolution));
  if (footprint >= 1.)
    return mipHeight;

  // Evaluate the cubic B-spline in float to preserve small height differences
  // where hardware interpolation quantization would show up in the normals.
  vec2 texel = fract(uv) * resolution - .5;
  ivec2 cell = ivec2(floor(texel));
  ivec4 offsets = ivec4(-1, 0, 1, 2);
  ivec4 columns = (cell.x + offsets + size.x) % size.x;
  ivec4 rows = (cell.y + offsets + size.y) % size.y;
  vec4 columnWeights = cubicWeights(fract(texel.x));
  vec4 rowWeights = cubicWeights(fract(texel.y));
  float height = 0.;
  for (int row = 0; row < 4; ++row) {
    int y = rows[row];
    vec4 heights = vec4(texelFetch(detail, ivec2(columns.x, y), 0).b,
                        texelFetch(detail, ivec2(columns.y, y), 0).b,
                        texelFetch(detail, ivec2(columns.z, y), 0).b,
                        texelFetch(detail, ivec2(columns.w, y), 0).b);
    height += rowWeights[row] * dot(columnWeights, heights);
  }
  return mix(height, mipHeight, smoothstep(.5, 1., footprint));
}

vec4 boxDetail(sampler2D detail, vec3 normal, vec3 position, float span) {
  vec3 axis=abs(normal);
  vec3 ratios=axis/max(axis.x,max(axis.y,axis.z));
  vec3 w=smoothstep(vec3(1.-barkBoxBlend),vec3(1.),ratios);
  w/=w.x+w.y+w.z;
  vec2 x=vec2(normal.x<0. ? -position.y : position.y,position.z)/span;
  vec2 y=vec2(normal.y>0. ? -position.x : position.x,position.z)/span;
  vec2 z=vec2(normal.z>0. ? -position.y : position.y,position.x)/span;
  return w.x*texture(detail,x)+w.y*texture(detail,y)+w.z*texture(detail,z);
}

vec3 bumpNormal(vec3 normal, vec3 dx, vec3 dy, float height) {
  vec3 reciprocalX=cross(dy,normal),reciprocalY=cross(normal,dx);
  float det=dot(dx,reciprocalX);
  vec3 gradient=sign(det)*(dFdx(height)*reciprocalX+dFdy(height)*reciprocalY);
  return abs(det)>1.e-15 ? normalize(abs(det)*normal-gradient) : normal;
}

vec3 unoccludedDiffuseSky(vec3 n) {
  float x = n.x, y = n.y, z = n.z;
  return max(vec3(0.), .2820947918 * skyIrradiance[0] +
    .4886025119 * (y * skyIrradiance[1] + z * skyIrradiance[2] + x * skyIrradiance[3]) +
    1.092548431 * (x * y * skyIrradiance[4] + y * z * skyIrradiance[5] + x * z * skyIrradiance[7]) +
    .3153915653 * (3. * z * z - 1.) * skyIrradiance[6] +
    .5462742153 * (x * x - y * y) * skyIrradiance[8]);
}

vec3 diffuseSky(vec3 n) {
  vec3 unoccluded = unoccludedDiffuseSky(n);
#ifdef OUTSHINE_LOCAL_SKYLIGHT
  return occludedSkylight(unoccluded, n);
#else
  return unoccluded;
#endif
}

vec3 filteredSky(vec3 direction, float roughness) {
  float level = clamp(roughness, 0., 1.) * float(kEnvironmentSpecularLevels - 1);
  float lower = floor(level);
  float upper = min(lower + 1., float(kEnvironmentSpecularLevels - 1));
  vec3 low = textureLod(skySpecularMap, environmentUv(direction, lower), 0.).rgb;
  vec3 high = textureLod(skySpecularMap, environmentUv(direction, upper), 0.).rgb;
  return mix(low, high, level - lower);
}

float shadowWeight(vec3 uv) {
  float edge = 2. * max(abs(uv.x - .5), abs(uv.y - .5));
  return uv.z > 0. && uv.z < 1. ? 1. - smoothstep(.84, 1., edge) : 0.;
}

const float kLocalBlockerReachM = 64.;
const vec2 penumbraSamples[16] = vec2[16](
  vec2(0.1767767, 0.0000000), vec2(-0.2257722, 0.2068258),
  vec2(0.0345581, -0.3937712), vec2(0.2845712, 0.3711728),
  vec2(-0.5222232, -0.0923739), vec2(0.4946954, -0.3146847),
  vec2(-0.1654659, 0.6155250), vec2(-0.3155615, -0.6075944),
  vec2(0.6846422, 0.2500302), vec2(-0.7122561, 0.2940090),
  vec2(0.3433545, -0.7337286), vec2(0.2537302, 0.8089320),
  vec2(-0.7647459, -0.4431859), vec2(0.8971340, -0.1972324),
  vec2(-0.5475069, 0.7787722), vec2(-0.1264868, -0.9760897));

float localDepthVisibility(ivec3 tile, vec3 uv,
                           vec2 span, mat4 projection, vec3 normal, float facing, float slope) {
  float texel = span.x / float(tile.z);
  float bias = texel * (.5 + .8 * slope) / span.y;
  if (abs(facing) < 1.e-6)
    return compareShadowDepth(tile, vec3(uv.xy, uv.z - bias));

  // Compare neighboring samples against the receiver plane at each offset.
  vec3 right = normalize(vec3(projection[0][0], projection[1][0], projection[2][0]));
  vec3 up = normalize(vec3(projection[0][1], projection[1][1], projection[2][1]));
  vec2 receiverPlane = vec2(dot(normal, right), dot(normal, up)) *
                       (span.x / (facing * span.y));
  if (abs(facing) < .1)
    return compareShadowDepth(tile, vec3(uv.xy, uv.z - bias),
                              receiverPlane / float(tile.z));
  float angularRadius = tan(shadowMoon ? moonHalfAngleRad : sunHalfAngleRad);
  float searchRadius = angularRadius * kLocalBlockerReachM / span.x;
  float totalGap = 0.;
  int blockers = 0;
  for (int i = -1; i < penumbraSamples.length(); ++i) {
    vec2 offset = i < 0 ? vec2(0.) : penumbraSamples[i] * searchRadius;
    float receiver = uv.z + dot(receiverPlane, offset);
    float gap = receiver - shadowDepthAt(tile, uv.xy + offset);
    if (gap > bias) {
      totalGap += min(kLocalBlockerReachM, gap * span.y);
      ++blockers;
    }
  }
  float radius = angularRadius * totalGap / float(max(blockers, 1));
  if (radius <= texel) {
    // Pair adjacent taps of a 1:2:1 tent along each axis for four bilinear comparisons.
    vec2 pixel = uv.xy * float(tile.z) - .5;
    vec2 f = fract(pixel);
    vec2 base = floor(pixel) + .5;
    vec2 weights[2] = vec2[2](3. - 2. * f, 1. + 2. * f);
    vec2 offsets[2] = vec2[2]((f - 1.) / weights[0], f / weights[1] + 1.);
    float contact = 0.;
    for (int y = 0; y < 2; ++y) {
      for (int x = 0; x < 2; ++x) {
        vec2 at = (base + vec2(offsets[x].x, offsets[y].y)) / float(tile.z);
        float receiver = uv.z + dot(receiverPlane, at - uv.xy) - bias;
        contact += weights[x].x * weights[y].y * compareShadowDepth(tile, vec3(at, receiver));
      }
    }
    return contact / 16.;
  }
  float visibility = 0.;
  for (int i = 0; i < penumbraSamples.length(); ++i) {
    vec2 offset = penumbraSamples[i] * (radius / span.x);
    float receiver = uv.z + dot(receiverPlane, offset) - bias;
    visibility += compareShadowDepth(tile, vec3(uv.xy + offset, receiver));
  }
  return visibility / float(penumbraSamples.length());
}

float celestialVisibility(vec3 position, vec3 normal) {
  vec4 worldPoint = vec4(position, 1.);
  vec3 localUV = (localShadowMatrix * worldPoint).xyz * .5 + .5;
  float localWeight = shadowWeight(localUV);
  vec3 midUV = (midShadowMatrix * worldPoint).xyz * .5 + .5;
  float midWeight = shadowWeight(midUV);
  // Transmitting leaves can be lit on either side of the receiver plane.
  float facing = dot(normal, shadowMoon ? moonDirection : sun);
  float lightAngle = abs(facing);
  float slope = sqrt(max(0., 1. - lightAngle * lightAngle)) / max(lightAngle, .10);
  vec3 regionalUV = (shadowMatrix * worldPoint).xyz * .5 + .5;
  float regionalVisibility = 1.;
  float outsideVisibility = 1.;
  if (all(greaterThan(regionalUV, vec3(0.))) && all(lessThan(regionalUV, vec3(1.)))) {
    if (midWeight < 1.) {
      float texel = regionalShadowSpan.x / float(regionalShadowTile.z);
      float bias = (.30 + 1.45 * texel * slope) / regionalShadowSpan.y;
      regionalVisibility = compareShadowDepth(regionalShadowTile,
                                             vec3(regionalUV.xy, regionalUV.z - bias));
    }
    if (midWeight > 0.) {
      // Keep regional occluders on the sunward side of the local map's near plane.
      float localNear = regionalUV.z - localUV.z * localShadowSpan.y / regionalShadowSpan.y;
      outsideVisibility = compareShadowDepth(regionalShadowTile, vec3(regionalUV.xy, localNear));
    }
  }
  if (midWeight == 0.)
    return regionalVisibility;
  float midVisibility = localWeight < 1.
    ? localDepthVisibility(midShadowTile, midUV, vec2(midShadowWidth, localShadowSpan.y),
                           midShadowMatrix, normal, facing, slope) : 1.;
  if (localWeight == 0.)
    return mix(regionalVisibility, midVisibility * outsideVisibility, midWeight);
  vec3 nearUV = (nearShadowMatrix * worldPoint).xyz * .5 + .5;
  float nearWeight = shadowWeight(nearUV);
  float localVisibility = nearWeight < 1.
    ? localDepthVisibility(localShadowTile, localUV, localShadowSpan,
                           localShadowMatrix, normal, facing, slope) : 1.;
  if (nearWeight > 0.) {
    vec2 nearSpan = vec2(nearShadowWidth, localShadowSpan.y);
    float nearVisibility = localDepthVisibility(nearShadowTile, nearUV,
                                                nearSpan, nearShadowMatrix, normal, facing, slope);
    localVisibility = mix(localVisibility, nearVisibility, nearWeight);
  }
  return mix(midVisibility, localVisibility, localWeight) * outsideVisibility;
}

float reflectionLayers() {
  return float(reflectionCount) + float(dot(panePlane.xyz, panePlane.xyz) > .5);
}

vec3 paneEnvironment(vec3 normal, vec3 fallback) {
  if (reflectionCapture || dot(normal, panePlane.xyz) < .99999 ||
      abs(dot(panePlane, vec4(point, 1.))) > .025) return fallback;
  vec4 clip = viewProjection * vec4(point, 1.);
  vec2 uv = .5 + .5 * clip.xy / clip.w;
  uv.y = (uv.y + float(reflectionCount)) / reflectionLayers();
  float edge = .5 * exp2(ceil(paneReflectionLod)) / float(textureSize(reflectionMap, 0).y);
  uv.y = max(uv.y, float(reflectionCount) / reflectionLayers() + edge);
  vec4 scene = textureLod(reflectionMap, uv, paneReflectionLod);
  return scene.rgb + fallback * (1. - scene.a);
}

vec3 reflectedSurface(vec3 ray, vec3 flatRay, vec3 fallback) {
  float distance = length(point.xy - eye.xy);
  if (reflectionCount == 0)
    return fallback;
  vec4 worldPoint = vec4(point,1.);
  vec2 signedError = vec2(dot(reflectionPlane0,worldPoint),dot(reflectionPlane1,worldPoint));
  vec2 squared = point.xy * point.xy;
  vec2 sag = vec2(dot(reflectionCurvature0,squared),dot(reflectionCurvature1,squared));
  vec2 error = abs(signedError + sag);
  int layer = reflectionCount > 1 && error.y < error.x ? 1 : 0;
  float tolerance = waterSurface ? reflectionTolerance : swashReflectionTolerance;
  float reach = reflectionRanges[layer];
  if (error[layer] > tolerance || distance >= reach)
    return fallback;
  vec3 normal = layer == 0 ? reflectionPlane0.xyz : reflectionPlane1.xyz;
  // The shallow sheet uses the nearby sea-plane capture as a local image-space approximation.
  vec3 receiver = waterSurface ? point - 2.*signedError[layer]*normal : point;
  vec4 projection = viewProjection * vec4(receiver,1.);
  if (projection.w<=0.)
    return fallback;
  vec2 uv = .5 + .5*projection.xy/projection.w;
  vec3 offset = reflect(ray - flatRay, normal);
  uv += clamp(vec2(dot(offset, reflectionRight), dot(offset, reflectionUp)),
              -maxReflectionShift, maxReflectionShift);
  if (any(lessThan(uv,vec2(0.))) || any(greaterThan(uv,vec2(1.))))
    return fallback;
  vec2 extent = vec2(textureSize(reflectionMap,0));
  float height = extent.y / reflectionLayers();
  float first = float(layer) * height;
  vec2 centre = vec2(uv.x*extent.x, uv.y*height+first);
  vec2 lo = vec2(.5, first+.5);
  vec2 hi = vec2(extent.x-.5, first+height-.5);
  float blur = waterSurface ? max(1., 14.*surface.a) : 1.;
  vec4 scene = .4 * textureLod(reflectionMap,clamp(centre,lo,hi)/extent,0.);
  scene += .15 * textureLod(reflectionMap,clamp(centre+vec2(blur,0.),lo,hi)/extent,0.);
  scene += .15 * textureLod(reflectionMap,clamp(centre-vec2(blur,0.),lo,hi)/extent,0.);
  scene += .15 * textureLod(reflectionMap,clamp(centre+vec2(0.,blur),lo,hi)/extent,0.);
  scene += .15 * textureLod(reflectionMap,clamp(centre-vec2(0.,blur),lo,hi)/extent,0.);
  float weight = (1.-smoothstep(.8*reach,reach,distance)) *
                 (1.-smoothstep(.75*tolerance,tolerance,error[layer]));
  return weight*scene.rgb + fallback * (1.-weight*scene.a);
}

vec3 reflectedEnvironment(vec3 ray, vec3 flatRay, float lunarVisibility, float unresolved) {
  vec2 skyUV = archivedSkyUV(ray);
  vec3 sky = mix(textureLod(waterSky, vec3(skyUV, 0.), 0.).rgb,
                 textureLod(waterSky, vec3(skyUV, 1.), 0.).rgb, unresolved);
  sky += moonReflectionRadiance * lunarVisibility *
         smoothstep(moonReflectionEdge.x, moonReflectionEdge.y, dot(ray, moonDirection));
  return reflectedSurface(ray, flatRay, sky);
}

vec3 underwaterSegment(vec3 light, float distance, float startDepth, float hitDepth) {
  vec3 tau = waterExtinction * distance;
  vec3 incident = exp(-waterDownwelling * hitDepth);
  vec3 start = exp(-waterDownwelling * startDepth);
  vec3 end = exp(-tau) * incident;
  vec3 delta = abs(tau + waterDownwelling * (hitDepth - startDepth));
  vec3 mean = mix(abs(start - end) / max(delta, vec3(1e-4)),
                  sqrt(start * end), lessThan(delta, vec3(1e-4)));
  return light * end + waterScatter * tau * mean;
}

float dielectricFresnel(float cosine, float iorRatio) {
  float nv = clamp(cosine, 0., 1.);
  float ct2 = 1. - (1. - nv * nv) / (iorRatio * iorRatio);
  if (ct2 <= 0.) return 1.;
  float nt = sqrt(ct2);
  float s = (nv - iorRatio * nt) / (nv + iorRatio * nt);
  float p = (iorRatio * nv - nt) / (iorRatio * nv + nt);
  return .5 * (s * s + p * p);
}

// Incoherent internal reflections between two air/glass interfaces.
float paneReflectance(float interfaceFresnel) {
  return 2. * interfaceFresnel / (1. + interfaceFresnel);
}

vec3 waveNormal(vec3 base, vec3 view, float amplitude, vec2 swell, out float unresolved, out float foam) {
  float incidence = max(abs(dot(base, view)), waterWaveFilter.z);
  vec3 normalOverIncidence = base / incidence;
  float pixelWidth = length(point-eye) * waterWaveFilter.w;
  vec2 gradient = vec2(0.);
  float variance = 0.;
  float lostVariance = 0.;
  float crest = 0., crestVariance = 0., crestResolved = 0.;
  bool whitecaps = !submergedView && waterWhitecaps.x > 0.;
  for (int i=0; i<waterWaves.length(); ++i) {
    vec4 wave = waterWaves[i];
    // Project the phase gradient onto the viewing plane along the water contact.
    vec3 projected = vec3(wave.xy, 0.) - normalOverIncidence * dot(wave.xy, view.xy);
    float pixelPhase = length(projected) * pixelWidth;
    float weight = 1. - smoothstep(waterWaveFilter.x, waterWaveFilter.y, pixelPhase);
    float phase = dot(wave.xy, point.xy) + wave.z;
    gradient += wave.xy * (wave.w * weight * cos(phase));
    float slopeVariance = dot(wave.xy, wave.xy) * wave.w * wave.w;
    variance += slopeVariance;
    lostVariance += (1. - weight * weight) * slopeVariance;
    if (whitecaps && i >= GRAVITY_WAVE_START) {
      crest += sqrt(slopeVariance) * weight * sin(phase);
      crestVariance += slopeVariance;
      crestResolved += slopeVariance * weight * weight;
    }
  }
  unresolved = variance > 0. ? amplitude * amplitude * lostVariance / variance : 0.;
  foam = 0.;
  if (crestVariance > 0.) {
    float resolved = crestResolved / crestVariance;
    float threshold = waterWhitecaps.y, width = waterWhitecaps.z;
    float bright = smoothstep(threshold-width, threshold+width, crest * amplitude);
    foam = mix(waterWhitecaps.x, bright, resolved) * amplitude * amplitude;
  }
  return normalize(base - sign(base.z) * vec3(amplitude * gradient + swell, 0.));
}

vec3 transmittedScene(vec3 fallback, vec3 view, vec3 normal, vec3 base) {
  vec4 clip = viewProjection * vec4(point, 1.);
  vec2 uv = .5 + .5 * clip.xy / clip.w;
  vec4 flatSample = texture(transmissionMap, uv);
  if (flatSample.a <= 0.)
    return fallback;
  float eta = 1. / waterIor;
  vec3 bend = refract(-view, normal, eta) - refract(-view, base, eta);
  vec2 shift = clamp(vec2(dot(bend, transmissionRight), dot(bend, transmissionUp)),
                     -maxTransmissionShift, maxTransmissionShift);
  vec4 ripple = texture(transmissionMap, uv + shift);
  vec3 transmitted = mix(flatSample.rgb / max(flatSample.a, 1.e-6),
                         ripple.rgb / max(ripple.a, 1.e-6), ripple.a);
  return mix(fallback, transmitted, flatSample.a);
}

float visibilityDepth(vec3 ray, float start, float end) {
  float depth = 0.;
  for (int i = 0; i < visibilityLayers.length(); ++i)
    if (visibilityLayers[i].z > 0.)
      depth += cloudVeilDepth(visibilityLayers[i], eyeKm, ray.z, start, end);
  return depth;
}

vec4 sampleSurfaceMap(int map, vec2 uv, vec4 transform, vec2 dx, vec2 dy) {
  return surfaceMapSample(map, uv, dx * transform.zw, dy * transform.zw);
}

vec4 blendLandscapeCover(vec4 coarse, int map, vec4 transform, vec2 fade,
                         float distanceM, vec2 dx, vec2 dy) {
  vec2 uv=(point.xy-transform.xy)*transform.zw;
  vec4 fine=sampleSurfaceMap(map,uv,transform,dx,dy);
  return mix(fine,coarse,smoothstep(fade.x,fade.y,distanceM));
}

vec4 sampleLandscape(int coarse, int intermediate, int detail, vec2 dx, vec2 dy) {
  vec2 uv=(point.xy-terrainTransform.xy)*terrainTransform.zw;
  vec4 value=vec4(0.);
  if (all(greaterThanEqual(uv,vec2(0.))) && all(lessThanEqual(uv,vec2(1.))))
    value=sampleSurfaceMap(coarse,uv,terrainTransform,dx,dy);
  float distanceM=length(point.xy);
  if (hasLandscapeIntermediate && distanceM < landscapeIntermediateFade.y)
    value=blendLandscapeCover(value,intermediate,landscapeIntermediateTransform,
                              landscapeIntermediateFade,distanceM,dx,dy);
  if (hasLandscapeDetail && distanceM < landscapeDetailFade.y)
    value=blendLandscapeCover(value,detail,landscapeDetailTransform,
                              landscapeDetailFade,distanceM,dx,dy);
  return value;
}

vec3 viewAerial(vec3 light, vec3 ray, float distanceKm, out vec3 throughput) {
  Medium air = referenceAir(0.);
  vec3 transmission = segmentTransmission(veil, air, eyeKm, ray.z, distanceKm);
  ivec2 skySize = surfaceMapSize(SURFACE_MAP_SOLAR_SKY);
  MediumUv hazeUv = skyViewAtmosphereSample(air.BottomRadiusKm, eyeKm,
      SkyViewLook(ray.z, skyLightViewCos(ray, vec3(0., 0., 1.), skySun)),
      MediumLutSize(float(skySize.x), float(skySize.y)));
  vec3 airlight = surfaceMapLevel(SURFACE_MAP_SOLAR_SKY, vec2(hazeUv.U, hazeUv.V), 0).rgb *
                  (2.5 / 1.2) * solarIrradianceScale;
  if (lunarSkyScale > 0.) {
    MediumUv lunarUv = skyViewAtmosphereSample(air.BottomRadiusKm, eyeKm,
        SkyViewLook(ray.z, skyLightViewCos(ray, vec3(0., 0., 1.), moonDirection)),
        MediumLutSize(float(skySize.x), float(skySize.y)));
    airlight += surfaceMapLevel(SURFACE_MAP_LUNAR_SKY, vec2(lunarUv.U, lunarUv.V), 0).rgb *
                (2.5 / 1.2) * lunarSkyScale;
  }
  light = mix(airlight, light, transmission);
  throughput = transmission;
  if (visibilityLayers[0].z > 0.) {
    float veilTransmission = exp(-visibilityDepth(ray, 0., distanceKm));
    throughput *= veilTransmission;
    light = mix(visibilityAirlight, light, veilTransmission);
  }
  return light;
}

vec3 viewAerial(vec3 light, vec3 ray, float distanceKm) {
  vec3 throughput;
  return viewAerial(light, ray, distanceKm, throughput);
}

void main(){
  bool clipped = reflectionCapture && dot(reflectionClip,vec4(point,1.)) < 0.;
  if (glazingPass == 1 || glazingPass == 3) {
    if (regionalLimits.x > 0.) {
      vec2 dx=dFdx(eyeOffset.xy), dy=dFdy(eyeOffset.xy);
      if (all(lessThanEqual(abs(point.xy),vec2(regionalLimits.x))) &&
          max(length(dx),length(dy)) <= regionalLimits.y) discard;
    }
    if (clipped) discard;
    if (glazingPass == 3) colour = vec4(surface.rgb, 1.);
    gl_FragDepth=log2(1.+1./gl_FragCoord.w)/log2(240001.);
    return;
  }
  vec3 view=normalize(-eyeOffset);
  vec3 dx=dFdx(eyeOffset),dy=dFdy(eyeOffset);
  vec3 n=normalize(cross(dx,dy));
  if(dot(n,view)<0.) n=-n;
  vec3 geometricNormal=n;
  if (glazingPass == 2) {
    if (clipped) discard;
    float faceReflectance = dielectricFresnel(dot(n, view), glassIor);
    float reflectance = paneReflectance(faceReflectance);
    vec3 ray = reflect(-view, n);
    vec3 light = filteredSky(ray, surface.a);
#ifdef OUTSHINE_LOCAL_SKYLIGHT
    light *= skylightVisibility(n, ray, surface.a).specular;
#endif
    light = paneEnvironment(n, light);
    if (!reflectionCapture)
      light = viewAerial(light, -view, length(point - eye) * .001);
    gl_FragDepth=log2(1.+1./gl_FragCoord.w)/log2(240001.);
    colour = vec4(reflectance * light, reflectance);
    return;
  }
  if(dot(smoothNormal,smoothNormal)>.01) {
    n=normalize(smoothNormal);
    if (hasSupportNormals) {
      // Keep the tangential component continuous as a smooth support normal
      // crosses the face plane. Negating it would reverse the lit direction.
      n -= 2. * min(dot(n, geometricNormal), 0.) * geometricNormal;
    } else {
      vec3 hemisphere = hasGroundBlend || submergedView ? geometricNormal : view;
      if (dot(n, hemisphere) < 0.) n = -n;
    }
    if(beddedOverlay) n=normalize(mix(geometricNormal,n,smoothstep(0.,1.,blendWeight)));
  }
  float unresolvedWater = 0.;
  float whitecap = 0.;
  float coastalFoam = 0.;
  vec4 bedSample = vec4(0.);
  if (waterSurface) {
    vec2 uv = (point.xy - waterBedTransform.xy) * waterBedTransform.zw;
    bedSample = texture(detailMap, uv);
    vec2 surfUv = (point.xy - coastalSurfTransform.xy) * coastalSurfTransform.zw;
    vec3 surf = sampleSurfaceMap(SURFACE_MAP_COASTAL_SURF, surfUv, coastalSurfTransform, dx.xy, dy.xy).rgb;
    coastalFoam = surf.r;
    n = waveNormal(n, view, 1. - bedSample.a, surf.gb, unresolvedWater, whitecap);
  }
  vec4 material=surface;
  if (!gl_FrontFacing)
    material.rgb=backfaceReflectance;
  vec4 coverage=vec4(0.);
  vec4 woodland=vec4(0.);
  float swardShadow=0.;
  float mineralGrain=1.;
  if (terrainCoverMode==kLandscapeCover) {
    coverage=sampleLandscape(SURFACE_MAP_LANDSCAPE,SURFACE_MAP_LANDSCAPE_INTERMEDIATE,
                             SURFACE_MAP_LANDSCAPE_DETAIL,dx.xy,dy.xy);
  } else if (terrainCoverMode==kHorizonCover) {
    vec2 uv=(point.xy-terrainTransform.xy)*terrainTransform.zw;
    if (all(greaterThanEqual(uv,vec2(0.))) && all(lessThanEqual(uv,vec2(1.)))) {
      coverage=sampleSurfaceMap(SURFACE_MAP_HORIZON,uv,terrainTransform,dx.xy,dy.xy);
      if (coverage.a>0.) material=coverage;
      if (hasCanopyLight)
        woodland=sampleSurfaceMap(SURFACE_MAP_HORIZON_WOODLAND,uv,terrainTransform,dx.xy,dy.xy);
    }
  }
  vec4 transition=vec4(0.);
  if (hasGroundTransition) {
    vec2 uv=(point.xy-groundTransitionTransform.xy)*groundTransitionTransform.zw;
    vec2 fineUV=(point.xy-groundTransitionDetailTransform.xy)*groundTransitionDetailTransform.zw;
    float regional=smoothstep(groundTransitionDetailFade.x,groundTransitionDetailFade.y,length(point.xy));
    vec4 coarse=sampleSurfaceMap(SURFACE_MAP_GROUND_TRANSITION,uv,groundTransitionTransform,dx.xy,dy.xy);
    vec4 fine=sampleSurfaceMap(SURFACE_MAP_GROUND_TRANSITION_DETAIL,fineUV,groundTransitionDetailTransform,dx.xy,dy.xy);
    transition=mix(fine,coarse,regional);
  }
  float canopyReflectance = 1.;
  if (hasDetail || hasGroundBlend) {
    vec3 regionalField = vec3(0.);
    if (any(greaterThan(detailRegionalVariation + overlayRegionalVariation, vec3(0.)))) {
      vec3 waves = sin(mineralWaveEast * point.x + mineralWaveNorth * point.y + mineralWavePhase);
      regionalField = waves * mineralWaveWeights.x + waves.yzx * mineralWaveWeights.y;
    }
    vec3 objectNormal=vec3(
        dot(vec2(rotation.x,rotation.y),n.xy),
        dot(vec2(-rotation.y,rotation.x),n.xy),n.z);
    float height = 0.;
    vec3 woodlandHeight = vec3(0.);
    if (any(greaterThan(woodlandReliefLayers, vec3(0.)))) {
      vec3 domain = variedDetailPosition(broadWaveStretch,broadWavePhase,woodlandReliefOffset);
      woodlandHeight = woodlandReliefLayers *
        texture(woodlandReliefMap,vec2(-domain.y,domain.x)/woodlandReliefSpan).r;
    }
    if (hasDetail) {
      bool canopy=planarDetail==kWorldCanopy;
      float stretch=canopy ? canopyWaveStretch : broadWaveStretch;
      vec3 phase=canopy ? canopyWavePhase : broadWavePhase;
      vec3 broadPoint=detailVaried ? variedDetailPosition(stretch,phase,detailBroadOffset) : point;
      vec3 finePoint=canopy ? broadPoint+(detailFineOffset-detailBroadOffset) :
        (detailVaried ? variedDetailPosition(1.,fineWavePhase,detailFineOffset) : point);
      vec2 uv=detailCoordinates(objectNormal,finePoint);
      vec2 broadUv=detailCoordinates(objectNormal,broadPoint);
      if (canopy) {
        uv=vec2(-finePoint.y,finePoint.x);
        broadUv=vec2(-broadPoint.y,broadPoint.x);
      } else if (planarDetail != 0) {
        uv=broadUv=vec2(-point.y,point.x);
      }
      if (beddedDetail) {
        float depth = dot(point,detailBedding);
        float bedding = depth + dot(beddingAmplitude,sin(depth*beddingAngular+detailBeddingPhase.zw));
        uv = vec2(finePoint.x+finePoint.y,bedding+detailBeddingPhase.x);
        broadUv = vec2(broadPoint.x+broadPoint.y,bedding+detailBeddingPhase.y);
      }
      vec4 fine=blendDetailAxes ? boxDetail(detailMap,objectNormal,finePoint,detailScale.x) : texture(detailMap,uv/detailScale.x);
      if (smoothBedRelief.x)
        fine.b = smoothDetailHeight(detailMap, uv / detailScale.x, fine.b);
      fine = filterFineDetail(fine, detailFadeM);
      if (hasShoreSubstrate)
        mineralGrain=clamp(fine.r*crustGrain.x+crustGrain.y,0.,1.);
      float macro=blendDetailAxes ? boxDetail(detailMap,objectNormal,broadPoint,detailScale.y).a : texture(detailMap,broadUv/detailScale.y).a;
      vec3 regional = regionalField * detailRegionalVariation;
      float detailReflectance = fine.r * (detailResponse.x + detailResponse.y * macro) * (1. + regional.x);
      if (canopy)
        canopyReflectance = detailReflectance;
      material.rgb*=detailReflectance*mix(vec3(1.),detailTint,fine.a)*
        (1. + (macro - .5 + regional.y) * detailAggregate);
      material.a=clamp(fine.g + (macro - .5) * detailResponse.z + detailResponse.w + regional.z, 0., 1.);
      height = (fine.b-.5) * detailScale.z + (hasWoodlandLitter ? 0. : woodlandHeight.x);
    }
    if (hasWoodlandLitter) {
      vec3 finePoint = variedDetailPosition(1.,fineWavePhase,litterFineOffset);
      vec3 broadPoint = variedDetailPosition(broadWaveStretch,broadWavePhase,litterBroadOffset);
      vec4 litter = texture(surfaceDepositMap,detailCoordinates(objectNormal,finePoint)/litterScale.x);
      float broad = texture(surfaceDepositMap,detailCoordinates(objectNormal,broadPoint)/litterScale.y).a;
      vec3 reflectance = litterColour * litter.r * (1.68 + .64 * broad) * mix(vec3(1.),litterTint,litter.a);
      material = mix(material,vec4(reflectance,litter.g),surfaceDepositWeight);
      height = mix(height,(litter.b-.5) * litterScale.z + woodlandHeight.x,surfaceDepositWeight);
    }
    if (hasWallRunoff && abs(geometricNormal.z) < .25 && wallDrop < wallRunoffSpan.y) {
      vec2 metric = point.xy * detailFrameScale.xy;
      vec2 warp = wallRunoffWave.y * sin(metric / wallRunoffWave.x + wallRunoffPhase);
      vec2 anchor = (metric + wallRunoffOffset + warp) / wallRunoffSpan.x;
      vec3 section = vec3(anchor, clamp(wallDrop / wallRunoffSpan.y, .001, .999));
      float stain = texture(surfaceDepositMap, detailCoordinates(geometricNormal, section)).r;
      material.rgb *= 1. - .70 * stain;
    }
    if (hasWallRunoff)
      material.rgb = mix(material.rgb, wallDepositColour, smoothstep(0.,1.,surfaceDepositWeight));
    if (asphaltPolish.x > 0.) {
      material.rgb *= 1. - asphaltPolish.x * secondaryBlendWeight;
      material.a = max(.05, material.a - asphaltPolish.y * secondaryBlendWeight);
    }
    if (concreteJoint.x > 0.) {
      float gap = abs(fract(secondaryBlendWeight) - .5);
      float footprint = max(fwidth(secondaryBlendWeight), .00001);
      float joint = clamp((.5 * (concreteJoint.x + footprint) - gap) / footprint,
                          0., min(1., concreteJoint.x / footprint));
      material.rgb *= 1. - concreteJoint.y * joint;
      material.a = mix(material.a, concreteJoint.z, joint);
      height -= concreteJoint.w * joint;
    }
    if (hasGroundBlend) {
      vec3 overlayPoint=overlayVaried ? variedDetailPosition(1.,fineWavePhase,overlayFineOffset) : point;
      vec3 overlayBroad=overlayVaried ? variedDetailPosition(broadWaveStretch,broadWavePhase,overlayBroadOffset) : point;
      vec2 overlayUv, overlayBroadUv;
      if (beddedOverlay) {
        float depth = dot(point,overlayBedding);
        float bedding = depth + dot(beddingAmplitude,sin(depth*beddingAngular+overlayBeddingPhase.zw));
        overlayUv = vec2(overlayPoint.x+overlayPoint.y,bedding+overlayBeddingPhase.x);
        overlayBroadUv = vec2(overlayBroad.x+overlayBroad.y,bedding+overlayBeddingPhase.y);
      } else {
        overlayUv = detailCoordinates(objectNormal,overlayPoint);
        overlayBroadUv = detailCoordinates(objectNormal,overlayBroad);
      }
      vec4 overlay = overlayBlendAxes
        ? boxDetail(overlayMap,objectNormal,overlayPoint,overlayScale.x)
        : texture(overlayMap,overlayUv/overlayScale.x);
      if (smoothBedRelief.y)
        overlay.b = smoothDetailHeight(overlayMap, overlayUv / overlayScale.x, overlay.b);
      overlay = filterFineDetail(overlay, overlayFadeM);
      vec4 secondarySurface = vec4(0.);
      float secondaryHeight = 0., secondaryWeight = 0.;
      if (secondaryGroundMode != 0) {
        vec3 secondaryFine = variedDetailPosition(1.,fineWavePhase,secondaryFineOffset);
        vec3 secondaryBroad = variedDetailPosition(broadWaveStretch,broadWavePhase,secondaryBroadOffset);
        vec4 sediment = texture(shoreMap,detailCoordinates(objectNormal,secondaryFine)/secondaryGroundScale.x);
        float deposit = texture(shoreMap,detailCoordinates(objectNormal,secondaryBroad)/secondaryGroundScale.y).a;
        vec3 albedo = secondaryGroundColour * sediment.r * (1.68 + .64 * deposit) *
                      mix(vec3(1.),secondaryGroundTint,sediment.a);
        secondarySurface = vec4(albedo, sediment.g);
        secondaryHeight = (sediment.b-.5) * secondaryGroundScale.z + woodlandHeight.z;
        secondaryWeight = pow(smoothstep(0.,1.,secondaryBlendWeight),1.35 - .70 * sediment.a);
      }
      if (surfaceColonization) {
        float weight = smoothstep(0.,1.,blendWeight) * overlay.a;
        vec3 albedo = mix(overlayColour, overlayTint, overlay.g) * (2. * overlay.r);
        material = mix(material, vec4(albedo, overlayRoughness), weight);
        height += (overlay.b - .5) * overlayScale.z * weight;
      } else {
        float broad = overlayBlendAxes
          ? boxDetail(overlayMap,objectNormal,overlayBroad,overlayScale.y).a
          : texture(overlayMap,overlayBroadUv/overlayScale.y).a;
        float weight = pow(smoothstep(0.,1.,blendWeight),1.35 - .70 * overlay.a);
        vec3 regional = regionalField * overlayRegionalVariation;
        vec3 albedo = overlayColour * overlay.r * (overlayResponse.x + overlayResponse.y * broad) *
                      mix(vec3(1.),overlayTint,overlay.a) * (1. + regional.x) *
                      (1. + (broad - .5 + regional.y) * overlayAggregate);
        if (terrainCoverMode == kLandscapeCover && landscapeSubstrate)
          albedo = albedo*(1.-coverage.a)+coverage.rgb;
        vec4 exterior = vec4(albedo,clamp(overlay.g + (broad - .5) * overlayResponse.z +
          overlayResponse.w + regional.z, 0., 1.));
        float exteriorHeight = (overlay.b-.5) * overlayScale.z + woodlandHeight.y;
        if (secondaryGroundMode == kBlendSubstrateArea) {
          weight = blendWeight + secondaryBlendWeight;
          secondaryWeight = secondaryBlendWeight / max(weight, .00001);
        }
        if (secondaryGroundMode == kBlendShoulderTarget || secondaryGroundMode == kBlendSubstrateArea) {
          exterior = mix(exterior,secondarySurface,secondaryWeight);
          exteriorHeight = mix(exteriorHeight,secondaryHeight,secondaryWeight);
        }
        material = mix(material,exterior,weight);
        height = mix(height,exteriorHeight,weight);
      }
      if (secondaryGroundMode == kBlendTreadEdge) {
        material = mix(material,secondarySurface,secondaryWeight);
        height = mix(height,secondaryHeight,secondaryWeight);
      }
    }
    vec3 bumped=bumpNormal(n,dx,dy,height);
    n=planarDetail==kWorldCanopy ? normalize(mix(bumped,n,transition.a)) : bumped;
  }
  material.rgb=material.rgb*(1.-transition.a)+transition.rgb;
  float shoulder = secondaryGroundMode == kBlendTreadEdge ? secondaryBlendWeight : blendWeight;
  float regrowth = clamp(landscapeBlend.x*shoulder+landscapeBlend.y,0.,1.);
  if (hasBasalSward && terrainCoverMode == kLandscapeCover) {
    vec3 fine=variedDetailPosition(1.,fineWavePhase,swardFineOffset);
    vec3 broad=variedDetailPosition(broadWaveStretch,broadWavePhase,swardBroadOffset);
    vec2 fineUV=vec2(-fine.y,fine.x)/swardScale.x;
    vec2 broadUV=vec2(-broad.y,broad.x)/swardScale.y;
    vec2 fineDx=dFdx(fineUV), fineDy=dFdy(fineUV);
    vec4 turf=surfaceMapSample(SURFACE_MAP_SWARD_DETAIL,fract(fineUV),fineDx,fineDy);
    float broadTint=surfaceMapSample(
      SURFACE_MAP_SWARD_DETAIL,fract(broadUV),dFdx(broadUV),dFdy(broadUV)).a;
    float rangeM=length(eye-point);
    if (hasSwardShadows) {
      vec4 field=sampleLandscape(SURFACE_MAP_SWARD_SHADOW_FIELD,SURFACE_MAP_SWARD_SHADOW_INTERMEDIATE,
                                 SURFACE_MAP_SWARD_SHADOW_DETAIL,dx.xy,dy.xy);
      vec2 silhouette=surfaceMapSample(SURFACE_MAP_SWARD_SHADOW_TILE,fract(fineUV),
                                        fineDx,fineDy).rg;
      vec2 clear=1.-clamp(field.rg*silhouette,0.,1.);
      swardShadow=(1.-clear.x*clear.y)*field.a*regrowth;
    }
    float tintFade=1.-smoothstep(swardTintFade.x,swardTintFade.y,rangeM);
    float variation=swardTint.x*turf.r+swardTint.y+swardTint.z*broadTint;
    coverage.rgb *= 1.+tintFade*variation;
    float reliefFade=1.-smoothstep(swardReliefFade.x,swardReliefFade.y,rangeM);
    float weight=coverage.a*regrowth*reliefFade;
    material.a=mix(material.a,turf.g,weight);
    n=bumpNormal(n,dx,dy,(turf.b-.5)*swardScale.z*weight);
  }
  if (terrainCoverMode==kLandscapeCover && !landscapeSubstrate) {
    material.rgb=material.rgb*(1.-regrowth*coverage.a)+regrowth*coverage.rgb;
  }
  if (terrainCoverMode==kHorizonCover && hasHorizonLandscape) {
    vec2 uv=(point.xy-horizonLandscapeTransform.xy)*horizonLandscapeTransform.zw;
    if (all(greaterThanEqual(uv,vec2(0.))) && all(lessThanEqual(uv,vec2(1.)))) {
      vec4 landscape=sampleSurfaceMap(SURFACE_MAP_LANDSCAPE,uv,horizonLandscapeTransform,dx.xy,dy.xy);
      material.rgb=material.rgb*(1.-landscape.a)+landscape.rgb;
      woodland *= 1.-landscape.a;
    }
  }
  if (hasDistantVegetation) {
    vec2 uv=(point.xy-distantVegetationTransform.xy)*distantVegetationTransform.zw;
    vec4 vegetation=sampleSurfaceMap(
      SURFACE_MAP_DISTANT_VEGETATION,uv,distantVegetationTransform,dx.xy,dy.xy);
    float roughness=sampleSurfaceMap(
      SURFACE_MAP_DISTANT_VEGETATION_ROUGHNESS,uv,distantVegetationTransform,dx.xy,dy.xy).r;
    float visibleArea = regrowth * vegetation.a;
    material=material*(1.-visibleArea)+regrowth*vec4(vegetation.rgb*canopyReflectance,roughness);
    if (hasCanopyLight) {
      vec4 profile=sampleSurfaceMap(SURFACE_MAP_REGIONAL_WOODLAND,uv,distantVegetationTransform,dx.xy,dy.xy);
      profile.gb *= canopyReflectance;
      woodland=woodland*(1.-visibleArea)+regrowth*profile;
    }
    swardShadow *= 1.-visibleArea;
  }
  if (hasHabitatCover) {
    vec2 uv=(point.xy-habitatCoverTransform.xy)*habitatCoverTransform.zw;
    vec2 fineUV=(point.xy-habitatCoverDetailTransform.xy)*habitatCoverDetailTransform.zw;
    float regional=smoothstep(habitatCoverDetailFade.x,habitatCoverDetailFade.y,length(point.xy));
    vec4 coarse=sampleSurfaceMap(SURFACE_MAP_HABITAT,uv,habitatCoverTransform,dx.xy,dy.xy);
    vec4 fine=sampleSurfaceMap(SURFACE_MAP_HABITAT_DETAIL,fineUV,habitatCoverDetailTransform,dx.xy,dy.xy);
    vec4 habitat=mix(fine,coarse,regional)*regrowth;
    material.rgb=material.rgb*(1.-habitat.a)+habitat.rgb;
    woodland *= 1.-habitat.a;
    if (hasHabitatRoughness)
      material.a=material.a*(1.-habitat.a)+
        regrowth*sampleSurfaceMap(SURFACE_MAP_HABITAT_ROUGHNESS,uv,habitatCoverTransform,dx.xy,dy.xy).r;
  }
  if (hasUnderstoryCover) {
    vec2 uv=(point.xy-understoryCoverTransform.xy)*understoryCoverTransform.zw;
    vec4 understory=sampleSurfaceMap(SURFACE_MAP_UNDERSTORY,uv,understoryCoverTransform,dx.xy,dy.xy);
    float roughness=sampleSurfaceMap(
      SURFACE_MAP_UNDERSTORY_ROUGHNESS,uv,understoryCoverTransform,dx.xy,dy.xy).r;
    material=material*(1.-regrowth*understory.a)+regrowth*vec4(understory.rgb,roughness);
    woodland *= 1.-regrowth*understory.a;
  }
  float swash = 0.;
  if (hasShoreDampness) {
    vec2 uv=(point.xy-shoreDampnessTransform.xy)*shoreDampnessTransform.zw;
    float damp=sampleSurfaceMap(SURFACE_MAP_SHORE_DAMPNESS,uv,shoreDampnessTransform,dx.xy,dy.xy).r;
    material *= mix(vec4(1.),dampSurfaceFactor,damp);
  }
  if (hasShoreSubstrate) {
    vec2 uv=(point.xy-shoreTransform.xy)*shoreTransform.zw;
    vec4 weights=texture(shoreMap,uv);
    material=mix(material,gravelMineral,weights.b);
    material=mix(material,wetMineral,weights.r);
    material=hasSwashFoam ? mix(material,swashFoam,weights.g)
                         : mix(material,crustMineral,weights.g*mineralGrain);
    if (hasSwashFilm)
      swash = weights.a * (1. - (hasSwashFoam ? weights.g : 0.));
  }
  float moisture = surfaceMoisture.w > 0. ? smoothstep(0.,1.,blendWeight) : 1.;
  material.rgb *= mix(1.,surfaceMoisture.x,moisture);
  material.a = mix(material.a,surfaceMoisture.z,surfaceMoisture.y*moisture);
  if (snowCover > 0.) {
    float snow = snowCover * smoothstep(snowSlope.x, snowSlope.y, geometricNormal.z);
    material = mix(material, snowSurface, snow);
    woodland *= 1.-snow;
  }
  vec2 canopyLight=vec2(1.);
  if (hasCanopyLight && (terrainCoverMode==kHorizonCover || hasDistantVegetation)) {
    vec3 domain=variedDetailPosition(canopyWaveStretch,canopyWavePhase,canopyLightOffset);
    vec2 uv=vec2(-domain.y,domain.x)/canopyLightSpan.x;
    vec3 optics=surfaceMapSample(SURFACE_MAP_CANOPY_LIGHT,fract(uv),dFdx(uv),dFdy(uv)).rgb;
    vec2 floorLight=vec2(0.);
    if (hasRootedCanopyLight) {
      vec2 rootedUV=(point.xy-rootedCanopyTransform.xy)*rootedCanopyTransform.zw;
      if (all(greaterThanEqual(rootedUV,vec2(0.))) && all(lessThanEqual(rootedUV,vec2(1.)))) {
        vec4 rooted=sampleSurfaceMap(SURFACE_MAP_ROOTED_CANOPY_LIGHT,rootedUV,rootedCanopyTransform,dx.xy,dy.xy);
        optics=optics*(1.-rooted.a)+rooted.rgb;
        if (hasRootedFloorLight)
          floorLight=sampleSurfaceMap(SURFACE_MAP_ROOTED_FLOOR_LIGHT,rootedUV,rootedCanopyTransform,dx.xy,dy.xy).ra;
      }
    }
    float closure=woodland.r/max(woodland.a,1.e-5);
    vec3 transfer=surfaceMapLevel(SURFACE_MAP_CANOPY_TRANSFER,vec2(closure,view.z),0).rgb;
    vec3 beamDirection=shadowMoon ? moonDirection : sun;
    float overlap=smoothstep(canopyTransferParams.y,1.,dot(view,beamDirection));
    transfer.rg=mix(transfer.rg,vec2(1.),overlap);
    float luminance=canopyTransferParams.x*dot(material.rgb,vec3(.2126,.7152,.0722));
    float total=max(luminance,max(woodland.g+woodland.b,1.e-5));
    float floorLoss=woodland.b*(1.-transfer.y)*(1.-floorLight.y);
    floorLoss+=(total-woodland.g)*floorLight.x*(1.-overlap);
    float beamLoss=woodland.g*(1.-optics.r*transfer.x)+floorLoss;
    float skyLoss=woodland.g*(1.-optics.g)+woodland.b*(1.-transfer.b);
    canopyLight=1.-vec2(beamLoss,skyLoss)/total;
    vec3 crownNormal=bumpNormal(n,dx,dy,(optics.b-.5)*canopyLightSpan.y);
    n=normalize(mix(n,crownNormal,woodland.r));
  }
  vec3 h=normalize(view+sun);
  float nl=max(0.,dot(n,sun)),nv=max(.001,dot(n,view));
  float glassF0=(glassIor-1.)/(glassIor+1.);
  vec3 dielectricF0=vec3(glassIor>1. ? paneReflectance(glassF0*glassF0) : .04);
  vec3 f0 = specularWeight * mix(dielectricF0, material.rgb, metalness);
  Brdf b = metalRoughBrdf(material.rgb * (1. - metalness), f0, specularWeight,
      pow(material.a, 4.), nl, nv, max(0., dot(n, h)), max(0., dot(view, h)));
  float visibility = celestialVisibility(point, geometricNormal);
  vec3 reflected=(b.diffuse+b.specular)*nl;
  vec3 transmitted=material.rgb*(max(0.,dot(n,-sun))/kPi);
  vec3 diffuseColour = material.rgb * (1. - metalness);
  vec3 skyDiffuse = vec3(0.);
  vec3 backVisibility = vec3(1.);
  vec3 frontSky = waterSurface ? diffuseSky(n) : unoccludedDiffuseSky(n);
  vec3 front = diffuseColour * frontSky;
  if (!waterSurface) {
    float roughness = clamp(material.a, 0., 1.);
    vec3 reflectance;
    if (glassIor > 1.) {
      reflectance = vec3(paneReflectance(dielectricFresnel(nv, glassIor)));
    } else {
      vec2 brdf = textureLod(skyBrdf, vec2(roughness, nv), 0.).rg;
      reflectance = clamp(f0 * brdf.x + vec3(specularWeight * brdf.y), 0., 1.);
    }
    vec3 reflection = reflect(-view, n);
    vec3 specular = filteredSky(reflection, roughness);
#ifdef OUTSHINE_LOCAL_SKYLIGHT
    // Keep narrow reflections and glazing at full angular resolution.
    int stride = metalness > 0. || glassIor > 1. || roughness < .5 ? 1 : skylightStride;
    SkylightVisibility sky = skylightVisibility(n, reflection, roughness, geometricNormal,
                                                diffuseTransmission > 0., stride);
    backVisibility = sky.transmission;
    front *= sky.diffuse;
    specular *= sky.specular;
#endif
    if (glassIor > 1.) specular = paneEnvironment(n, specular);
    skyDiffuse = (1. - reflectance) * front;
    front = skyDiffuse + reflectance * specular;
  }
  vec3 environment = front;
  if (diffuseTransmission > 0.) {
    vec3 back = diffuseColour * (unoccludedDiffuseSky(-n) * backVisibility);
    environment = mix(front, back, diffuseTransmission);
    skyDiffuse = mix(skyDiffuse, back, diffuseTransmission);
  }
  vec3 directSun = directSunRadiance;
  if (cloudSunMapScale > 0. && cloudSunMapBands > 0) {
    vec3 offset = point - cloudSunMapOrigin;
    vec2 projected = offset.xy - offset.z * sun.xy / max(sun.z, .01);
    vec3 transmission = texture(cloudSunMap, projected * cloudSunMapScale + .5).rgb;
    for (int band=0; band<cloudSunMapBands; ++band) {
      vec2 bounds = cloudSunMapBounds[band];
      if (point.z >= bounds.y) continue;
      if (cloudSunMapBands == 1 || point.z <= bounds.x)
        directSun *= transmission[band];
      else {
        float remaining = (bounds.y - point.z) / (bounds.y - bounds.x);
        directSun *= pow(max(1.e-30, transmission[band]), remaining);
      }
    }
  }
  vec3 beam = directSun * (shadowMoon ? 1. : visibility * canopyLight.x) * (1. - swardShadow);
  vec3 solar = mix(reflected, transmitted, diffuseTransmission) * beam;
  vec3 diffuseExit = mix(b.diffuse * nl, transmitted, diffuseTransmission) * beam +
                     skyDiffuse * canopyLight.y;
  vec3 light = solar + environment * canopyLight.y;
  vec3 moonIrradiance = vec3(0.);
  float lunarVisibility = shadowMoon ? visibility : 1.;
  if (any(greaterThan(directMoonRadiance, vec3(0.)))) {
    vec3 halfVector = view + moonDirection;
    halfVector /= max(length(halfVector), 1e-6);
    float moonNl = max(0., dot(n, moonDirection));
    Brdf moonBrdf = metalRoughBrdf(diffuseColour, f0, specularWeight,
        pow(material.a, 4.), moonNl, nv, max(0., dot(n, halfVector)), max(0., dot(view, halfVector)));
    vec3 lunarBeam = directMoonRadiance * lunarVisibility * (shadowMoon ? canopyLight.x : 1.);
    vec3 lunarTransmission = material.rgb * (max(0., dot(n,-moonDirection)) / kPi);
    moonIrradiance = lunarBeam * moonNl;
    diffuseExit += mix(moonBrdf.diffuse * moonNl, lunarTransmission, diffuseTransmission) * lunarBeam;
    light += mix((moonBrdf.diffuse + moonBrdf.specular) * moonNl,
                 lunarTransmission, diffuseTransmission) * lunarBeam;
  }
#ifdef OUTSHINE_SPOTLIGHTS
  float waterF0 = (waterIor - 1.) / (waterIor + 1.);
  vec3 spotlightDiffuse;
  vec3 spotlightRadiance = localSpotlightRadiance(point, n, view, geometricNormal,
      waterSurface ? vec3(0.) : diffuseColour, waterSurface ? vec3(waterF0 * waterF0) : f0,
      material.a, nv, diffuseTransmission, specularWeight, spotlightDiffuse);
  diffuseExit += spotlightDiffuse;
  light += spotlightRadiance;
#endif
  gl_FragDepth=log2(1.+1./gl_FragCoord.w)/log2(240001.);
  if (reflectionCapture) {
    // Clipped neighbours still supply derivatives for face normals and relief.
    if (clipped) discard;
    float opacity = 1.;
    if (!submergedView && swash > 0.) {
      // Let rays continue past the wet receiver in its own planar capture.
      float planeHeight = dot(reflectionClip, vec4(point, 1.)) - .5 * reflectionTolerance;
      float match = 1. - smoothstep(.75 * swashReflectionTolerance,
                                    swashReflectionTolerance, abs(planeHeight));
      opacity -= swash * match;
      if (opacity <= 0.)
        discard;
    }
    if (submergedView) {
      float offset = reflectionClip.w - .5 * reflectionTolerance;
      float depth = max(dot(point, reflectionClip.xyz) + offset, 0.);
      float mirrorHeight = max(-dot(eye, reflectionClip.xyz) - offset, 0.);
      float reflectedLength = length(point - eye) * depth / max(depth + mirrorHeight, 1e-5);
      light = underwaterSegment(light, reflectedLength, 0., depth / abs(reflectionClip.z));
    } else if (visibilityLayers[0].z > 0.) {
      vec3 ray = -view;
      float end = length(point - eye) * .001;
      float offset = reflectionClip.w - .5 * reflectionTolerance;
      float start = clamp(-.001 * (dot(eye, reflectionClip.xyz) + offset) /
                          max(dot(ray, reflectionClip.xyz), 1e-6), 0., end);
      light = mix(visibilityAirlight, light, exp(-visibilityDepth(ray, start, end)));
    }
    colour=vec4(opacity*light,opacity);
    return;
  }
  if (submergedView) {
    vec3 offset = point - eye;
    float hitDepth = max(waterEyeDepth + dot(waterSurfaceSlope, offset.xy) - offset.z, 0.);
    if (waterSurface) {
      vec3 exitRay = refract(-view, n, waterIor);
      float reflection = dielectricFresnel(dot(n, view), 1. / waterIor);
      vec3 sky = mix(waterHorizon, waterZenith, clamp(exitRay.z / .7, 0., 1.));
      vec3 reflected = reflectedSurface(
          reflect(-view, n), reflect(-view, geometricNormal), waterScatter);
      light = mix(sky, reflected, reflection);
      light = mix(light, coastalFoamUnderside, coastalFoam);
      hitDepth = 0.;
    } else
      light += solar * causticChange(vec3(point.xy, hitDepth));
    light = underwaterSegment(light, length(offset), waterEyeDepth, hitDepth);
    colour = vec4(light, 1.0);
    return;
  }
  if (waterSurface) {
    vec3 ray=reflect(-view,n);
    vec3 bodyColour=mix(surface.rgb,bedAlbedo,bedSample.rgb);
    vec3 bodyLight = bodyColour * (frontSky +
        (directSun * nl * (shadowMoon ? 1. : visibility) + moonIrradiance) / kPi);
    if (hasTransmission)
      bodyLight = transmittedScene(bodyLight, view, n, geometricNormal);
    vec3 flatRay = reflect(-view, geometricNormal);
    light = mix(bodyLight, reflectedEnvironment(ray, flatRay, lunarVisibility, unresolvedWater),
                dielectricFresnel(dot(n, view), waterIor));
    float foam = max(whitecap, coastalFoam);
    if (foam > 0.) {
      vec3 foamLight = swashFoam.rgb * (diffuseSky(geometricNormal) +
          (directSun * max(dot(geometricNormal, sun), 0.) *
           (shadowMoon ? 1. : visibility) + moonIrradiance) / kPi);
      light = mix(light, foamLight, foam);
    }
#ifdef OUTSHINE_SPOTLIGHTS
    light += spotlightRadiance;
#endif
  }
  if (swash > 0.) {
    vec3 level = vec3(0., 0., 1.);
    vec3 ray = reflect(-view, level);
    vec3 bodyLight = hasTransmission ? transmittedScene(light, view, level, level) : light;
    vec3 reflected = reflectedEnvironment(ray, ray, lunarVisibility, 0.);
    light = mix(light, mix(bodyLight, reflected, dielectricFresnel(view.z, waterIor)), swash);
  }
  vec3 throughput;
  colour = vec4(viewAerial(light + surfaceEmission, -view, length(point - eye) * .001, throughput), 1.);
  outgoing = vec4(0.);
  if (!waterSurface) {
    bounceNormal = geometricNormal * .5 + .5;
    const vec3 weights = vec3(.2126, .7152, .0722);
    float skyShare = dot(throughput * skyDiffuse * canopyLight.y, weights) /
                     max(dot(diffuseExit, weights), 1e-8);
    bounceAlbedo = vec4(throughput * diffuseColour * (1. - diffuseTransmission), skyShare);
    outgoing = vec4(max(diffuseExit, vec3(0.)), 1. / gl_FragCoord.w);
  }
}
