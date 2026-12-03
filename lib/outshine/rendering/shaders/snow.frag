#version 410 core

uniform vec3 snowRadiance;
out vec4 colour;

void main() {
  gl_FragDepth = log2(1. + 1. / gl_FragCoord.w) / log2(240001.);
  colour = vec4(snowRadiance, 1.0);
}
