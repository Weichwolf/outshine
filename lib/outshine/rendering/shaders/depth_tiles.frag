#version 410 core

uniform sampler2D field;
uniform int side;
layout(location=0) out float nearest;
layout(location=1) out float coverage;

void main() {
  ivec2 origin = ivec2(gl_FragCoord.xy) * side;
  float limit = 0.;
  float clear = 0.;
  for (int y = 0; y < side; ++y)
    for (int x = 0; x < side; ++x) {
      float depth = abs(texelFetch(field, origin + ivec2(x, y), 0).a);
      limit = max(limit, depth);
      clear += float(depth == 0.);
    }
  nearest = limit;
  coverage = clear / float(side * side);
}
