#version 410 core
#include "content/shade/AgxDisplay.glsl"

uniform sampler2D sceneColour;
uniform sampler2D displayLut;
uniform float exposure;
out vec4 colour;

void main() {
  ivec2 px = 2 * ivec2(gl_FragCoord.xy);
  vec3 hdr = (texelFetch(sceneColour, px, 0).rgb +
              texelFetch(sceneColour, px + ivec2(1, 0), 0).rgb +
              texelFetch(sceneColour, px + ivec2(0, 1), 0).rgb +
              texelFetch(sceneColour, px + ivec2(1, 1), 0).rgb) * 0.25;
  colour = vec4(agxSrgb(displayLut, exposure * hdr), 1.0);
}
