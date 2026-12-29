#version 410 core

uniform isampler2D receivers, offsets, crowns;
uniform sampler2D overhead;
uniform ivec2 dims, axes;
uniform vec2 origin;
uniform float reach, pitch, metres, radius;
out float depth;

ivec2 address(int i) {
  return ivec2(i % GRID_STRIDE, i / GRID_STRIDE);
}

void main() {
  ivec3 point = texelFetch(receivers, ivec2(gl_FragCoord.xy), 0).xyz;
  vec2 cell = vec2(point[axes.x], point[axes.y]) * metres - origin;
  ivec2 lo = ivec2(clamp(floor((cell - reach) / pitch), vec2(0.), vec2(dims)));
  ivec2 end = ivec2(clamp(floor((cell + reach) / pitch) + 1., vec2(0.), vec2(dims)));
  float total = 0.;
  for (int y = lo.y; y < end.y; ++y) {
    int first = texelFetch(offsets, address(dims.x * y + lo.x), 0).r;
    int stop = texelFetch(offsets, address(dims.x * y + end.x), 0).r;
    for (int j = first; j < stop; ++j) {
      ivec4 tree = texelFetch(crowns, address(j), 0);
      vec3 delta = vec3(point - tree.xyz) * metres;
      float height = intBitsToFloat(tree.w);
      float d2 = dot(delta, delta);
      float r = radius * height;
      if (d2 > r * r) continue;
      float offset = sqrt(d2) / height;
      float edge = smoothstep(0., .5, radius - offset);
      float divisor = 1. + offset * offset;
      total += texelFetch(overhead, address(j), 0).r * edge / (divisor * divisor);
    }
  }
  depth = total;
}
