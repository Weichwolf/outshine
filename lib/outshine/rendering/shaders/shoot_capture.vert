#version 410 core
#include "shoot_frame.glsl"

in vec3 position;
out vec3 local;

void main() {
  ivec2 cell = ivec2(gl_InstanceID % grid.x, gl_InstanceID / grid.x);
  local = transpose(shootFrame(cell)) * (position - sphere.xyz) / sphere.w;
  vec2 uv = (vec2(cell) + .5 + .5 * local.xy) / vec2(grid);
  gl_Position = vec4(2. * uv - 1., -local.z, 1.);
}
