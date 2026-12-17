#version 410 core
#include "AgxDisplay.glsl"

uniform sampler2D sceneColour;
uniform sampler2D displayLut;
uniform float exposure;
uniform vec3 luma;
uniform vec4 daylightBands;
out vec4 colour;

void main() {
  ivec2 px = 2 * ivec2(gl_FragCoord.xy);
  vec3 hdr = (texelFetch(sceneColour, px, 0).rgb +
              texelFetch(sceneColour, px + ivec2(1, 0), 0).rgb +
              texelFetch(sceneColour, px + ivec2(0, 1), 0).rgb +
              texelFetch(sceneColour, px + ivec2(1, 1), 0).rgb) * 0.25;
  vec3 camera = exposure * hdr;
  float y = max(0., dot(camera, luma));
  vec2 lift = daylightBands.xz / (1. + y / daylightBands.yw);
  colour = vec4(agxSrgb(displayLut, camera * (1. + lift.x + lift.y)), 1.0);
}
