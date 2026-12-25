uniform sampler2D waterBed, surroundings;
uniform vec4 waterBedTransform;
uniform vec3 bedAlbedo;
uniform float waterIor, waterReach;
const bool submergedView = false;
#include "water_waves.glsl"

// Mirror the eye about the receiver. The reflection belongs to the
// surrounding scene, much farther away than the ripples on the surface.
vec3 reflectedField(vec3 direction, vec3 mirrorOffset) {
  vec3 ray = direction + mirrorOffset / (2. * waterReach);
  int index = 0;
  vec3 facing = vec3(0.);
  for (int i = 0; i < PANEL_COUNT; ++i) {
    vec3 q = lookup[i] * ray;
    if (q.z > max(facing.z, max(abs(q.x), abs(q.y)))) {
      facing = q;
      index = i;
    }
  }
  vec2 size = vec2(textureSize(surroundings, 0));
  vec2 tile = vec2(index % grid.x, index / grid.x);
  vec2 uv = .5 + .5 * facing.xy / max(.0001, facing.z);
  // Match the angular footprint of the filtered planar reflection.
  vec2 radius = vec2(6.) / size;
  vec2 edge = (radius + .5 / size) * vec2(grid);
  uv = (tile + clamp(uv, edge, 1. - edge)) / vec2(grid);
  vec3 light = .4 * textureLod(surroundings, uv, 0.).rgb;
  light += .15 * textureLod(surroundings, uv + vec2(radius.x, 0.), 0.).rgb;
  light += .15 * textureLod(surroundings, uv - vec2(radius.x, 0.), 0.).rgb;
  light += .15 * textureLod(surroundings, uv + vec2(0., radius.y), 0.).rgb;
  light += .15 * textureLod(surroundings, uv - vec2(0., radius.y), 0.).rgb;
  return light;
}

vec3 waterLight(vec3 background, ivec2 pixel, vec3 rel, float distance, float occlusion) {
  float local = 1. - smoothstep(.9 * reach, 1.3 * reach, distance);
  float exposed = 1. - smoothstep(1.015, 1.05, occlusion);
  float weight = max(local, exposed) * (1. - smoothstep(.86 * waterReach, waterReach, distance));
  if (weight <= 0.) return background;
  vec3 point = eye + rel;
  vec3 view = normalize(-rel);
  vec2 uv = (point.xy - waterBedTransform.xy) * waterBedTransform.zw;
  vec4 bed = textureLod(waterBed, uv, 0.);
  vec3 water = texelFetch(paint, pixel, 0).rgb;
  vec3 colour = mix(water * water, bedAlbedo, bed.rgb);
  vec3 up = vec3(0., 0., 1.);
  float unresolved, foam;
  vec3 n = waveNormal(point, up, view, 1. - bed.a, vec2(0.), unresolved, foam);
  vec3 body = colour * (unoccludedDiffuseSky(up) + directSunRadiance * (max(dot(n, sun), 0.) / 3.141593));
  // Approximate sub-pixel slopes by the straight reflection as the wave fades.
  vec3 ray = reflect(-view, normalize(mix(n, up, .3 + .7 * unresolved)));
  vec3 reflected = reflectedField(ray, travel + 2. * rel.z * up);
  vec3 light = mix(body, reflected, dielectricFresnel(dot(n, view), waterIor));
  return mix(background, mix(light, unoccludedDiffuseSky(up), foam), weight);
}
