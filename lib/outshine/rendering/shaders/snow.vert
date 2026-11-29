#version 410 core

uniform mat4 viewProjection;
in vec3 snowPosition;

void main() {
  gl_Position = viewProjection * vec4(snowPosition, 1.);
}
