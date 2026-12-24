#version 410 core

uniform sampler2D field;
uniform int side;
out float nearest;

void main() {
  ivec2 origin = ivec2(gl_FragCoord.xy) * side;
  float limit = 0.;
  for (int y = 0; y < side; ++y)
    for (int x = 0; x < side; ++x)
      limit = max(limit, abs(texelFetch(field, origin + ivec2(x, y), 0).a));
  nearest = limit;
}
