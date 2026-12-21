#version 410 core
in vec3 point;
uniform float skylightShadowTransmission;
uniform ivec2 skylightSampleOffset;
uniform vec3 skylightSampleDirection;

bool castsSkylightShadow(vec3 position) {
  if (skylightShadowTransmission <= 0.)
    return true;
  ivec2 cell = ivec2(gl_FragCoord.xy) - skylightSampleOffset;
  int layer = int(floor(dot(position, skylightSampleDirection) * 64.));
  // Keep samples on the snapped light grid and decorrelate different layers.
  uint bits = uint(cell.x) * 0x9e3779b9u ^ uint(cell.y) * 0x85ebca6bu ^
              uint(layer) * 0xc2b2ae35u;
  bits = (bits ^ (bits >> 16)) * 0x7feb352du;
  bits = (bits ^ (bits >> 15)) * 0x846ca68bu;
  float sampleValue = float((bits ^ (bits >> 16)) >> 8) / 16777216.;
  return sampleValue >= skylightShadowTransmission;
}

void main() {
  if (!castsSkylightShadow(point)) discard;
}
