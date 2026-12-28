#version 410 core

in vec3 local;
in float wheelWear;
in vec3 smoothNormal;
uniform vec4 material;
uniform float family;
uniform vec2 asphaltPolish;
uniform vec3 pavementMoisture, detailRegionalVariation;
uniform sampler2D detailMap;
uniform vec3 eye, detailScale, detailTint, detailAggregate;
uniform vec4 detailResponse;
uniform bool detailVaried;
uniform vec3 detailFineOffset, detailBroadOffset, waveMetres;
layout(location=0) out vec4 paint;
layout(location=1) out vec4 shade;

vec3 point;
#include "box_detail.glsl"
#include "mineral_finish.glsl"

void main() {
  vec3 n = dot(smoothNormal, smoothNormal) > .01 ? smoothNormal : cross(dFdx(local), dFdy(local));
  if (dot(n, local) > 0.) n = -n;
  n = normalize(n);
  vec4 finish = material;
  float receiver = family;
  bool pavement = family == 7.;
  bool structure = family == 8.;
  if (family == 5. || pavement || structure) {
    point = eye + local;
    vec3 finePoint = detailVaried ? variedDetailPosition(1., fineWavePhase, detailFineOffset) : point;
    vec3 broadPoint = detailVaried
      ? variedDetailPosition(broadWaveStretch, broadWavePhase, detailBroadOffset) : point;
    vec4 fine;
    float macro;
    if (pavement || structure) {
      fine = texture(detailMap, detailCoordinates(n, finePoint) / detailScale.x);
      macro = texture(detailMap, detailCoordinates(n, broadPoint) / detailScale.y).a;
      vec3 regional = mineralVariation(point.xy) * detailRegionalVariation;
      finish.rgb *= (1. + regional.x) * (1. + (macro - .5 + regional.y) * detailAggregate);
      if (pavement) {
        finish.a = clamp(fine.g + (macro - .5) * detailResponse.z + detailResponse.w + regional.z, 0., 1.);
        polishAsphalt(finish, wheelWear);
        finish.rgb *= pavementMoisture.x;
        finish.a = mix(finish.a, pavementMoisture.z, pavementMoisture.y);
      } else {
        receiver = 6.;
      }
    } else {
      fine = boxDetail(detailMap, n, finePoint, detailScale.x);
      macro = boxDetail(detailMap, n, broadPoint, detailScale.y).a;
      finish.rgb *= 1. + (macro - .5) * detailAggregate;
      receiver = 1.;
    }
    finish.rgb *= fine.r * (detailResponse.x + detailResponse.y * macro) * mix(vec3(1.), detailTint, fine.a);
    n = bumpNormal(n, dFdx(local), dFdy(local), (fine.b - .5) * detailScale.z);
  }
  // Opaque pavement reuses the transmission channel for roughness.
  paint = vec4(sqrt(max(finish.rgb, vec3(0.))), finish.a);
  shade = vec4(n * .5 + .5, receiver / 255.);
}
