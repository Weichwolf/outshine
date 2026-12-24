#version 410 core

in vec2 ndc;
uniform sampler2D hdr, depth;
out vec4 sampleData;

void main() {
  ivec2 pixel = ivec2((.5 + .5 * ndc) * vec2(textureSize(hdr, 0)));
  vec4 colour = texelFetch(hdr, pixel, 0);
  float z = exp2(texelFetch(depth, pixel, 0).r * log2(240001.)) - 1.;
  // The sign marks reflective water in the distant layer.
  sampleData = vec4(clamp(colour.rgb, vec3(0.), vec3(65504.)), (colour.a < 0. ? -1. : 1.) / max(z, .001));
}
