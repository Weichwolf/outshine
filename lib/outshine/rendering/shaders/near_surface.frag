#version 410 core

in vec3 local;
in vec3 smoothNormal;
uniform vec4 material;
uniform float family;
layout(location=0) out vec4 paint;
layout(location=1) out vec4 shade;

void main() {
  vec3 n = dot(smoothNormal, smoothNormal) > .01 ? smoothNormal : cross(dFdx(local), dFdy(local));
  if (dot(n, local) > 0.) n = -n;
  paint = vec4(sqrt(material.rgb), material.a);
  shade = vec4(normalize(n) * .5 + .5, family / 255.);
}
