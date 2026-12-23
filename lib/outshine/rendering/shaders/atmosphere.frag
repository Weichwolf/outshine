#version 410 core
#include "medium.glsl"
#include "clear_air.glsl"
#include "cloud_veil.glsl"
#include "reference_cloud.glsl"
#include "skyViewLookup.glsl"
const float kPi = OUTSHINE_PI;
#include "archived_sky.glsl"
in vec2 ndc;
out vec4 colour;
uniform int stage;
uniform bool submergedBackground;
uniform vec3 waterBackground;
uniform vec2 extent;
uniform float eyeKm;
uniform float aerosolExtinction;
uniform vec3 sun;
uniform float sunHalfAngleRad;
uniform float solarIrradianceScale;
uniform float lunarSkyScale;
uniform float lutLightVertical;
uniform float solarDiskTransmission;
uniform float solarHorizon;
uniform vec3 solarProfileCoordinate;
uniform sampler2D solarProfile;
uniform float skyBrightnessFloor;
uniform vec3 rightRay;
uniform vec3 upRay;
uniform vec3 forward;
uniform sampler2D transmittance;
uniform sampler2D multiScatter;
uniform sampler2D skyView;
uniform sampler2D lunarSkyView;
uniform sampler2D skyArchive;
uniform bool useSkyArchive;
uniform bool drawMoon;
uniform vec3 moon;
uniform vec3 moonRight;
uniform vec3 moonUp;
uniform sampler2D moonSurface;
uniform bool drawStars;
uniform sampler2D starSurface;
uniform bool drawAurora;
uniform sampler2D auroraSurface;
uniform vec3 cloudLightDirection;
uniform vec3 fogLayer;
uniform vec3 fogAirlight;
uniform float cloudSunMapRadiusKm;
uniform float cloudSunMapOriginKm;
uniform vec3 cloudObserverSun;

vec3 applySkyBrightness(vec3 radiance, float vertical) {
  float luma = dot(radiance, vec3(.2126, .7152, .0722));
  return radiance + vec3(step(0., vertical) * max(0., skyBrightnessFloor - luma));
}

void main() {
  Medium air = referenceAir(aerosolExtinction);
  vec2 uv=gl_FragCoord.xy/extent;
  MediumUv coord=MediumUv(uv.x,uv.y);
  MediumLutSize size=MediumLutSize(extent.x,extent.y);
  if(stage==0){
    MediumLook ray=mediumTransmittanceTexel(air,coord,size);
    colour=vec4(mediumTransmittanceToTop(air,ray,kTransmittanceSteps),1.);
  } else if(stage==1){
    vec3 lum,transfer;
    mediumMultiScatterTexel(air,multiScatterParams(air,coord,size,kMediumGroundLiftKm),transmittance,
      kMultiScatterSteps,kMultiScatterGrid,kMediumLuminanceSegment,kMediumGroundLiftKm,lum,transfer);
    colour=vec4(lum/(1.-transfer),1.);
  } else if(stage==2){
    SkyViewLook ray=skyViewParams(air,eyeKm,coord,size);
    colour=vec4(mediumSkyRay(air,eyeKm,ray,lutLightVertical,transmittance,multiScatter,kSkyViewSteps,
      kMediumLuminanceSegment,kMediumGroundLiftKm),1.);
#ifdef OUTSHINE_CLOUD_VOLUME
  } else if (stage == 5) {
    colour = vec4(cloudSunBands(air, eyeKm, cloudLightDirection, vec2(0.), 32), 1.);
  } else if (stage == 6) {
    vec2 offset = 2. * uv - 1.;
    vec2 start = offset * cloudSunMapRadiusKm;
    float radius = length(vec3(start, cloudSunMapOriginKm));
    vec3 transmission = cloudSunBands(air, radius, sun, start, 32);
    float edge = max(abs(offset.x), abs(offset.y));
    colour = vec4(mix(transmission, cloudObserverSun, smoothstep(.85, 1., edge)), 1.);
#endif
  } else {
    if (stage == 3 && submergedBackground) {
      colour = vec4(waterBackground, 1.0);
      return;
    }
    vec3 dir;
    if (stage == 4 || stage == 7) {
      // Blender's environment map has +X at the centre and +Z at the top.
      float lon = OUTSHINE_PI * (1. - 2. * uv.x);
      float lat = OUTSHINE_PI * (uv.y - .5);
      dir = vec3(cos(lat) * vec2(cos(lon), sin(lon)), sin(lat));
    } else {
      dir = normalize(forward + ndc.x * rightRay + ndc.y * upRay);
    }
    ivec2 res=textureSize(skyView,0);
    MediumLutSize skySize = MediumLutSize(float(res.x), float(res.y));
    SkyViewLook solarLook = SkyViewLook(dir.z, skyLightViewCos(dir, vec3(0.,0.,1.), sun));
    SkyViewSample sampleAt = skyViewSample(air.BottomRadiusKm, eyeKm, solarLook, skySize);
    MediumUv solarUv = stage == 7
      ? skyViewAtmosphereSample(air.BottomRadiusKm, eyeKm, solarLook, skySize) : sampleAt.Uv;
    vec3 rgb = texture(skyView, vec2(solarUv.U, solarUv.V)).rgb;
    vec3 lunarRgb = vec3(0.);
    if (lunarSkyScale > 0. && (stage == 4 || stage == 7 || !useSkyArchive)) {
      SkyViewLook lunarLook = SkyViewLook(dir.z, skyLightViewCos(dir, vec3(0.,0.,1.), moon));
      MediumUv lunarUv = stage == 7
        ? skyViewAtmosphereSample(air.BottomRadiusKm, eyeKm, lunarLook, skySize)
        : skyViewSample(air.BottomRadiusKm, eyeKm, lunarLook, skySize).Uv;
      lunarRgb = texture(lunarSkyView, vec2(lunarUv.U, lunarUv.V)).rgb * kReferenceSkyScale;
    }
    if (stage == 7) {
      colour = vec4(rgb * kReferenceSkyScale * solarIrradianceScale + lunarRgb * lunarSkyScale, 1.);
      return;
    }
    if (stage == 4) {
      vec3 sky = rgb * kReferenceSkyScale;
      float cloudOpacity = 0.;
#ifdef OUTSHINE_CLOUD_VOLUME
      if (cloudKind != 0 && (!sampleAt.HitsGround || cloudKind == 3)) {
        sky = cloudRadiance(air, eyeKm, dir, sun, sky, transmittance, multiScatter, cloudOpacity);
        if (lunarSkyScale > 0.) {
          float lunarOpacity;
          lunarRgb = cloudRadiance(air, eyeKm, dir, moon, lunarRgb, transmittance, multiScatter, lunarOpacity);
        }
      }
#endif
      vec3 light = applySkyBrightness(sky * solarIrradianceScale + lunarRgb * lunarSkyScale, dir.z);
      colour = vec4(light, cloudOpacity);
      return;
    }
    vec3 light = useSkyArchive ? archivedSky(skyArchive, dir) :
        applySkyBrightness(rgb * kReferenceSkyScale * solarIrradianceScale + lunarRgb * lunarSkyScale, dir.z);
    vec3 separation = dir - sun;
    float halfChord = sin(.5 * sunHalfAngleRad);
    float chordSquared = 4. * halfChord * halfChord;
    if (solarDiskTransmission > 0. && dir.z > solarHorizon &&
        dot(separation, separation) < chordSquared) {
      float solidAngle = OUTSHINE_PI * chordSquared;
      float coordinate = (dir.z - solarProfileCoordinate.x) * solarProfileCoordinate.y +
                         solarProfileCoordinate.z;
      vec3 diskAir = texture(solarProfile, vec2(coordinate, .5)).rgb;
      light += diskAir * (kReferenceSkyScale * solarIrradianceScale * solarDiskTransmission / solidAngle);
    }
    float moonForward = dot(dir, moon);
    if (drawMoon && !sampleAt.HitsGround && moonForward > 0.) {
      vec2 lunarUV = .5 + vec2(dot(dir, moonRight), dot(dir, moonUp)) / moonForward;
      if (all(greaterThanEqual(lunarUV, vec2(0.))) && all(lessThanEqual(lunarUV, vec2(1.))))
        light += texture(moonSurface, lunarUV).rgb;
    }
    if (drawStars && !sampleAt.HitsGround)
      light += texture(starSurface, uv).rgb;
    if (drawAurora && !sampleAt.HitsGround)
      light += texture(auroraSurface, uv).rgb;
    if (fogLayer.z > 0.) {
      float rise = (1. - fogLayer.x) / fogLayer.y;
      float radial = rise * (2. * eyeKm + rise);
      float vertical = eyeKm * dir.z;
      float discriminant = vertical * vertical + radial;
      if (discriminant > 0.) {
        float root = sqrt(discriminant);
        float exit = vertical > 0. ? radial / (root + vertical) : root - vertical;
        float depth = cloudVeilDepth(fogLayer, eyeKm, dir.z, 0., clamp(exit, 0., 240.));
        light = mix(fogAirlight, light, exp(-depth));
      }
    }
    colour = vec4(light, 1.0);
  }
}
