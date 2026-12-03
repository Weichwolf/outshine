#include "AgxDisplay.glsl"

layout(set = 2, binding = DISPLAY_LUT_BINDING) uniform sampler2D displayLut;

layout(std140, set = 3, binding = DISPLAY_BINDING) uniform Display {
  float exposure;
  uint filmic;
  vec2 pad;
} display;

vec4 displayed(vec4 scene, float sceneDepth) {
  float a = max(sceneDepth > 0.0 ? 1.0 : 0.0, clamp(scene.a, 0.0, 1.0));
  vec3 lit = scene.rgb * display.exposure;
  return vec4(display.filmic != 0u ? agxDisplayLinear(displayLut, lit) : lit, a);
}
