#version 410 core
in vec3 point, normal, anchor, sun;
in float scale;
in vec2 turn;
uniform vec3 albedo;
#include "water_aperture.glsl"

void main() {
    vec2 xy = mat2(turn, vec2(-turn.y, turn.x)) * point.xy;
    vec3 p = anchor + scale * vec3(xy, point.z);
    projectReceiver(p, p.xy, albedo, .7 * abs(dot(normal, sun)) + .12, false);
}
