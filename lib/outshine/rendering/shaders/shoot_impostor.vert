#version 410 core
#include "shoot_frame.glsl"

in vec4 offsetAngle;
in float scale;
uniform mat4 viewProjection;
uniform vec3 eye;
out vec2 uv;
flat out mat3 frame;
flat out float radius;

const vec2 corners[6] = vec2[](
  vec2(-1., -1.), vec2(1., -1.), vec2(1., 1.),
  vec2(1., 1.), vec2(-1., 1.), vec2(-1., -1.)
);

void main() {
  float c = cos(offsetAngle.w), s = sin(offsetAngle.w);
  mat3 basis = mat3(c,s,0., -s,c,0., 0.,0.,1.);
  vec3 centre = offsetAngle.xyz + basis * sphere.xyz * scale;
  vec3 view = normalize(transpose(basis) * (eye - centre));
  float azimuth = dot(view.xy, view.xy) > 1e-8 ? atan(view.y, view.x) : 0.;
  float elevation = asin(clamp(view.z, -1., 1.));
  ivec2 cell = ivec2(round(vec2(azimuth, elevation) / angularStep()));
  cell.x = (cell.x + grid.x) % grid.x;
  cell.y += grid.y / 2;
  if (cell.y == 0 || cell.y == grid.y - 1) cell.x = 0;
  frame = basis * shootFrame(cell);
  vec2 p = corners[gl_VertexID];
  radius = sphere.w * scale;
  uv = (vec2(cell) + .5 + .5 * p) / vec2(grid);
  gl_Position = viewProjection * vec4(centre + frame * vec3(p * radius, 0.), 1.);
}
