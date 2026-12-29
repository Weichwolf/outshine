#version 410 core

const float kPi = 3.14159265359;
#include "environmentSampling.glsl"
#include "metalRoughBrdf.glsl"
#include "archived_sky.glsl"

uniform sampler2D skyRadiance;
out vec4 colour;

vec2 samplePoint(int index, int count) {
  return vec2((float(index) + .5) / float(count),
              float(bitfieldReverse(uint(index))) * 2.3283064365386963e-10);
}

vec3 filteredRadiance(vec3 axis, int level) {
  if (level == 0)
    return archivedSky(skyRadiance, axis);
  float roughness = float(level) / float(kEnvironmentSpecularLevels - 1);
  vec3 total = vec3(0.);
  float weight = 0.;
  for (int i = 0; i < kEnvironmentSamples; ++i) {
    vec3 halfVector = environmentHalfVector(samplePoint(i, kEnvironmentSamples), roughness, axis);
    vec3 light = reflect(-axis, halfVector);
    float nl = max(dot(axis, light), 0.);
    total += archivedSky(skyRadiance, light) * nl;
    weight += nl;
  }
  return total / max(weight, 1.e-6);
}

vec2 integrateReflectance(float roughness, float nv) {
  const int count = 512;
  vec3 normal = vec3(0., 0., 1.);
  vec3 view = vec3(sqrt(1. - nv * nv), 0., nv);
  float a2 = pow(roughness, 4.);
  vec2 total = vec2(0.);
  for (int i = 0; i < count; ++i) {
    vec3 halfVector = environmentHalfVector(samplePoint(i, count), roughness, normal);
    float vh = dot(view, halfVector);
    float nl = reflect(-view, halfVector).z;
    if (vh <= 0. || nl <= 0.)
      continue;
    // Cancel the GGX distribution against the reflected half-vector density.
    float weight = 4. * nl * brdfVisibility(nl, nv, a2) * vh / halfVector.z;
    float fresnel = pow(1. - clamp(vh, 0., 1.), 5.);
    total += weight * vec2(1. - fresnel, fresnel);
  }
  return total / float(count);
}

void main() {
  int span = kEnvironmentSide + 2 * kEnvironmentBorder;
  int row = int(gl_FragCoord.y);
  int level = row / span;
  vec2 uv = (vec2(gl_FragCoord.x, float(row % span) + .5) - float(kEnvironmentBorder)) /
            float(kEnvironmentSide);
  if (level == kEnvironmentBrdfLevel) {
    // Match clamp-to-edge filtering of a standalone reflectance table.
    float edge = .5 / float(kEnvironmentSide);
    uv = clamp(uv, edge, 1. - edge);
    colour = vec4(integrateReflectance(uv.x, uv.y), 0., 1.);
    return;
  }
  colour = vec4(filteredRadiance(octDirection(uv), level), 1.);
}
