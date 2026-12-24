#version 410 core

uniform sampler2D directLight, normals;
layout(location=0) out uvec2 hit;

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  uvec3 code = uvec3(round(texelFetch(normals, pixel, 0).rgb * 255.));
  hit = uvec2(floatBitsToUint(texelFetch(directLight, pixel, 0).a),
              code.r | (code.g << 8) | (code.b << 16));
}
