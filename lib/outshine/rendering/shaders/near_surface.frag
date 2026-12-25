#version 410 core

in vec3 local;
in vec3 smoothNormal;
uniform vec4 material;
uniform float family;
uniform sampler2D detailMap;
uniform vec3 eye, detailScale, detailTint, detailAggregate;
uniform vec4 detailResponse;
uniform bool detailVaried;
uniform vec3 detailFineOffset, detailBroadOffset, waveMetres;
layout(location=0) out vec4 paint;
layout(location=1) out vec4 shade;

vec3 point;
#include "box_detail.glsl"

void main() {
  vec3 n = dot(smoothNormal, smoothNormal) > .01 ? smoothNormal : cross(dFdx(local), dFdy(local));
  if (dot(n, local) > 0.) n = -n;
  n = normalize(n);
  vec3 colour = material.rgb;
  float receiver = family;
  if (family == 5.) {
    point = eye + local;
    vec3 finePoint = detailVaried ? variedDetailPosition(1., fineWavePhase, detailFineOffset) : point;
    vec3 broadPoint = detailVaried
      ? variedDetailPosition(broadWaveStretch, broadWavePhase, detailBroadOffset) : point;
    vec4 fine = boxDetail(detailMap, n, finePoint, detailScale.x);
    float macro = boxDetail(detailMap, n, broadPoint, detailScale.y).a;
    colour *= fine.r * (detailResponse.x + detailResponse.y * macro) * mix(vec3(1.), detailTint, fine.a)
              * (1. + (macro - .5) * detailAggregate);
    n = bumpNormal(n, dFdx(local), dFdy(local), (fine.b - .5) * detailScale.z);
    receiver = 1.;
  }
  paint = vec4(sqrt(max(colour, vec3(0.))), material.a);
  shade = vec4(n * .5 + .5, receiver / 255.);
}
