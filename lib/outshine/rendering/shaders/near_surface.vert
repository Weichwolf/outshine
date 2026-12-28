#version 410 core

in vec3 position;
in vec3 groundBlend;
in vec3 vertexNormal;
in vec4 offsetAngle;
in float scale;
uniform mat4 viewProjection;
uniform vec3 eye;
out vec3 local;
out float wheelWear;
out vec3 smoothNormal;

void main() {
  float c = cos(offsetAngle.w), s = sin(offsetAngle.w);
  mat3 basis = mat3(c,s,0., -s,c,0., 0.,0.,1.);
  vec3 p = basis * (position * scale) + offsetAngle.xyz;
  local = p - eye;
  wheelWear = groundBlend.y;
  smoothNormal = basis * vertexNormal;
  gl_Position = viewProjection * vec4(p, 1.);
}
