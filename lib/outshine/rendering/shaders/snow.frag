#version 410 core
#include "display.glsl"

uniform vec3 snowRadiance;
uniform float cameraExposure;
uniform bool linearOutput;
out vec4 colour;

void main() {
  gl_FragDepth = log2(1. + 1. / gl_FragCoord.w) / log2(240001.);
  vec3 rgb = linearOutput ? snowRadiance : pow(filmic(exp2(cameraExposure) * snowRadiance), vec3(1. / 2.2));
  colour = vec4(rgb, 1.);
}
