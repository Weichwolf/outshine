#version 410 core
#include "camera_depth.glsl"

// A diffuse probe sees water as an occluder with no outgoing light.
// The primary prepass has no colour attachments.
layout(location=1) out vec4 outgoing;
void main() {
  outgoing = vec4(0.);
  gl_FragDepth = cameraDepth();
}
