#version 410 core
in vec4 pointCosine;
uniform vec2 eyeXY;
#include "water_aperture.glsl"

void main() {
    vec3 p = pointCosine.xyz - vec3(eyeXY, air);
    projectReceiver(p, pointCosine.xy, vec3(1.), pointCosine.w, true);
}
