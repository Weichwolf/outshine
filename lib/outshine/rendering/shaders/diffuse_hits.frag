#version 410 core

uniform sampler2D directLight, normals;
layout(location=0) out uvec2 hit;

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  hit = uvec2(floatBitsToUint(texelFetch(directLight, pixel, 0).a),
              packUnorm4x8(texelFetch(normals, pixel, 0)));
}
