#version 410 core
#include "camera_depth.glsl"

void main() {
  gl_FragDepth = cameraDepth();
}
