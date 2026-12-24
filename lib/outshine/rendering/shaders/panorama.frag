#version 410 core

in vec2 ndc;
uniform sampler2D field;
uniform ivec2 grid;
uniform mat3 lookup[PANEL_COUNT];
uniform mat3 camera;
out vec4 colour;

void main() {
  vec3 ray = normalize(camera * vec3(ndc, 1.));
  vec3 radiance = vec3(0.);
  float sum = 0.;
  vec2 texel = vec2(grid) / vec2(textureSize(field, 0));
  for (int i = 0; i < PANEL_COUNT; ++i) {
    vec3 q = lookup[i] * ray;
    if (q.z <= max(abs(q.x), abs(q.y))) continue;
    vec2 st = q.xy / q.z;
    float edge = 1. - max(abs(st.x), abs(st.y));
    float weight = smoothstep(0., .16, edge) * pow(q.z, 6.);
    vec2 uv = clamp(.5 + .5 * st, .5 * texel, 1. - .5 * texel);
    vec2 tile = vec2(i % grid.x, i / grid.x);
    radiance += weight * textureLod(field, (tile + uv) / vec2(grid), 0.).rgb;
    sum += weight;
  }
  colour = vec4(radiance / max(sum, 1e-8), 1.);
}
