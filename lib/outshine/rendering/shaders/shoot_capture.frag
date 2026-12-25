#version 410 core

in vec3 local;
out vec4 sampleData;

void main() {
  vec3 n = normalize(cross(dFdx(local), dFdy(local)));
  sampleData = vec4(.5 + .5 * n.xy, .5 + .5 * local.z, 1.);
}
