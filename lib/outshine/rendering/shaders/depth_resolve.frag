#version 410 core

uniform sampler2D weighted, inverseDepthSum;
uniform sampler2D field, sky, coverage;
uniform bool hasSky;
uniform ivec2 grid;
uniform mat3 lookup[PANEL_COUNT], camera;
uniform int lastLevel;
uniform vec3 travel;
in vec2 ndc;
out vec4 colour;

const float kPi = 3.14159265359;
#include "archived_sky.glsl"
#include "panel_uv.glsl"

// Look past a trunk along the skyline, without borrowing open sky above
// a roof. Stay inside the selected panel at the edges of the atlas.
float skySupport(vec2 entry) {
  vec2 texel = 1. / vec2(textureSize(coverage, 0));
  vec2 start = floor(entry * vec2(grid)) / vec2(grid);
  vec2 lo = start + .5 * texel;
  vec2 hi = start + 1. / vec2(grid) - .5 * texel;
  float clear = 0.;
  for (int i = -3; i <= 3; ++i) {
    vec2 uv = clamp(entry + vec2(float(i) * texel.x, 0.), lo, hi);
    clear += textureLod(coverage, uv, 0.).r;
  }
  return smoothstep(.005, .1, clear / 7.);
}

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec4 total = texelFetch(weighted, pixel, 0);
  if (total.a >= .035) {
    colour = vec4(total.rgb, texelFetch(inverseDepthSum, pixel, 0).r) / total.a;
    return;
  }
  // Extrapolated colour can hide a hole, but cannot occlude live surfaces.
  vec3 ray = normalize(camera * vec3(ndc, 1.));
  vec2 edge = .5 * vec2(grid) / vec2(textureSize(field, 0));
  vec2 entry = panelUV(ray, edge);
  vec4 original = textureLod(field, entry, 0.);
  colour = vec4(original.rgb, 0.);
  vec2 size = vec2(textureSize(weighted, 0));
  // Near the horizon a gap can expose another building or a slope.
  // Fade from an epipolar continuation to open sky over the skyline.
  float openSky = hasSky ? smoothstep(0., .1, ray.z) : 0.;
  if (openSky > 0. && original.a != 0.) openSky *= skySupport(entry);
  if (original.a != 0. && openSky < 1.) {
    vec2 offset = (travel.xy - ndc * travel.z) * size;
    offset /= max(length(offset), 1.e-6);
    for (int i = 0; i <= lastLevel; ++i) {
      vec2 uv = (gl_FragCoord.xy + offset) / size;
      total = textureLod(weighted, uv, float(i));
      if (total.a > .05) {
        colour.rgb = total.rgb / total.a;
        break;
      }
      offset *= 2.;
    }
  }
  if (openSky > 0.) {
    // Preserve the full resolution sun and stars wherever the ray was clear.
    vec3 clear = original.a == 0. ? original.rgb : archivedSky(sky, ray);
    // Continue a crown over small gaps without stretching a facade across the sky.
    vec2 uv = gl_FragCoord.xy / size;
    vec4 nearby = textureLod(weighted, uv, 1.) + .6 * textureLod(weighted, uv, 2.)
                  + .4 * textureLod(weighted, uv, 3.);
    vec3 fill = mix(clear, nearby.rgb / max(nearby.a, 1.e-6), smoothstep(.03, 1.4, nearby.a));
    colour.rgb = mix(colour.rgb, fill, openSky);
  }
}
