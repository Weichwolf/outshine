// AgX Medium High Contrast. The atlas contains 64 blue slices in an 8-by-8 grid.
vec3 agxSlice(sampler2D lut, vec2 rg, float slice) {
  vec2 tile = vec2(mod(slice, 8.0), floor(slice / 8.0));
  return textureLod(lut, (tile * 64.0 + rg + 0.5) / 512.0, 0.0).rgb;
}

vec3 agxSrgb(sampler2D lut, vec3 cameraRgb) {
  // The shared display calibration adds one stop after camera compensation.
  vec3 enc = clamp(log2(1.0 + 512.0 * max(cameraRgb, vec3(0.0))) / 20.0, 0.0, 1.0);
  vec3 at = 63.0 * enc;
  float lower = floor(at.b);
  return mix(agxSlice(lut, at.rg, lower), agxSlice(lut, at.rg, min(63.0, lower + 1.0)),
             fract(at.b));
}

vec3 agxDisplayLinear(sampler2D lut, vec3 cameraRgb) {
  vec3 srgb = agxSrgb(lut, cameraRgb);
  return mix(srgb / 12.92, pow((srgb + 0.055) / 1.055, vec3(2.4)),
             greaterThan(srgb, vec3(0.04045)));
}
