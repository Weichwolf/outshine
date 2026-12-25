uniform ivec2 grid;
uniform vec4 sphere;

float angularStep() {
  return 6.28318530718 / float(grid.x);
}

mat3 shootFrame(ivec2 cell) {
  float azimuth = angularStep() * float(cell.x);
  float elevation = angularStep() * float(cell.y - grid.y / 2);
  vec3 horizon = vec3(cos(azimuth), sin(azimuth), 0.);
  vec3 right = vec3(-horizon.y, horizon.x, 0.);
  vec3 front = cos(elevation) * horizon + vec3(0., 0., sin(elevation));
  return mat3(right, cross(front, right), front);
}
