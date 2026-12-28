uniform sampler2D surroundings;
uniform float waterReach, glassIor, paneSpread;
#include "dielectric.glsl"
#include "panel_uv.glsl"

// A close corner can expose a whole facade that the capture missed.
float shellBackground(float distance, float occlusion) {
  float covered = smoothstep(.9, 1., occlusion);
  return smoothstep(.9 * reach, reach, distance)
       * max(covered, smoothstep(.9 * shellReach, shellReach, distance));
}

// Mirror the eye about the receiver. The reflection belongs to the
// surrounding scene, much farther away than the ripples on the surface.
vec3 reflectedField(vec3 direction, vec3 mirrorOffset) {
  vec3 ray = direction + mirrorOffset / (2. * waterReach);
  vec2 size = vec2(textureSize(surroundings, 0));
  // Match the angular footprint of the filtered planar reflection.
  vec2 radius = vec2(6.) / size;
  vec2 edge = (radius + .5 / size) * vec2(grid);
  vec2 uv = panelUV(ray, edge);
  vec3 light = .4 * textureLod(surroundings, uv, 0.).rgb;
  light += .15 * textureLod(surroundings, uv + vec2(radius.x, 0.), 0.).rgb;
  light += .15 * textureLod(surroundings, uv - vec2(radius.x, 0.), 0.).rgb;
  light += .15 * textureLod(surroundings, uv + vec2(0., radius.y), 0.).rgb;
  light += .15 * textureLod(surroundings, uv - vec2(0., radius.y), 0.).rgb;
  return light;
}

// Intersect the reflected ray with the resident ground light field.
// Reject inconsistent horizons and fall back to the distant environment.
vec3 paneLight(vec3 direction, vec3 point) {
  vec3 light = reflectedField(direction, point);
  if (direction.z >= -.01) return light;
  vec3 hit = point;
  float distance = 0.;
  for (int i = 0; i < 3; ++i) {
    float height = textureLod(ground, .5 + hit.xy / groundSpan, 1.5).a;
    distance = max(0., (point.z - height) / -direction.z);
    hit = point + distance * direction;
  }
  vec2 uv = .5 + hit.xy / groundSpan;
  float edge = max(abs(uv.x - .5), abs(uv.y - .5));
  float weight = (1. - smoothstep(.42, .5, edge)) * (1. - smoothstep(.55 * reach, reach, distance));
  weight *= smoothstep(.012, .075, -direction.z) * smoothstep(0., .3, distance);
  if (weight == 0.) return light;
  float footprint = paneSpread * (distance + length(point - travel)) / max(.18, -direction.z);
  float level = log2(footprint * float(textureSize(ground, 0).x) / groundSpan);
  vec4 base = textureLod(ground, uv, clamp(level, 0., 5.));
  return mix(light, base.rgb, weight * (1. - smoothstep(.15, .6, abs(base.a - hit.z))));
}

vec4 paneReflection(vec3 point, vec3 view, vec3 n) {
  float amount = paneReflectance(dielectricFresnel(abs(dot(n, view)), glassIor));
  return vec4(paneLight(reflect(-view, n), point) * amount, amount);
}
