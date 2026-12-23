#version 410 core
#include "AgxDisplay.glsl"

uniform sampler2D sceneColour;
uniform sampler2D displayLut;
uniform float exposure;
uniform bool resident;
uniform vec3 luma;
uniform vec4 daylightBands;
out vec4 colour;

void main() {
  // A 3:2 resolve covers one whole texel and half its neighbour per axis.
  ivec2 dst = ivec2(gl_FragCoord.xy);
  ivec2 px = resident ? (3 * dst) / 2 : 2 * dst;
  vec2 weight = resident ? (vec2(dst & 1) + 1.) / 3. : vec2(.5);
  vec3 a = texelFetch(sceneColour, px, 0).rgb;
  vec3 b = texelFetch(sceneColour, px + ivec2(1, 0), 0).rgb;
  vec3 c = texelFetch(sceneColour, px + ivec2(0, 1), 0).rgb;
  vec3 d = texelFetch(sceneColour, px + ivec2(1, 1), 0).rgb;
  vec3 hdr = resident ? mix(mix(a, b, weight.x), mix(c, d, weight.x), weight.y)
                      : (a + b + c + d) * .25;
  vec3 camera = exposure * hdr;
  float y = max(0., dot(camera, luma));
  vec2 lift = daylightBands.xz / (1. + y / daylightBands.yw);
  colour = vec4(agxSrgb(displayLut, camera * (1. + lift.x + lift.y)), 1.0);
}
