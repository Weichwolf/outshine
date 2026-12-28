#version 410 core

in vec3 local;
out vec4 colour;
uniform int glazingPass;
uniform vec4 surface;
uniform vec2 inverseSize;
uniform vec3 travel;
uniform mat3 lookup[PANEL_COUNT];
uniform ivec2 grid;
uniform sampler2D ground, backdrop;
uniform float groundSpan, reach, shellReach;
#include "travel_reflection.glsl"

void main() {
  vec3 point = local + travel;
  float distance = length(point);
  float weight = 1.;
  if (distance > .9 * reach) {
    float depth = textureLod(backdrop, gl_FragCoord.xy * inverseSize, 0.).a;
    weight -= shellBackground(distance, depth / gl_FragCoord.w);
    if (weight <= 0.) discard;
  }
  if (glazingPass == 1) return;
  if (glazingPass == 3) {
    colour = vec4(mix(vec3(1.), surface.rgb, weight), 1.);
    return;
  }
  vec3 n = normalize(cross(dFdx(local), dFdy(local)));
  colour = weight * paneReflection(point, normalize(-local), n);
}
