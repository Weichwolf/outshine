// Use the most front-facing overlapping panel containing the direction.
vec2 panelUV(vec3 ray, vec2 edge) {
  int index = 0;
  vec3 facing = vec3(0.);
  for (int i = 0; i < PANEL_COUNT; ++i) {
    vec3 q = lookup[i] * ray;
    if (q.z > max(facing.z, max(abs(q.x), abs(q.y)))) {
      facing = q;
      index = i;
    }
  }
  vec2 tile = vec2(index % grid.x, index / grid.x);
  vec2 uv = .5 + .5 * facing.xy / max(.0001, facing.z);
  return (tile + clamp(uv, edge, 1. - edge)) / vec2(grid);
}
