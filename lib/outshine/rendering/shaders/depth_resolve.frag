#version 410 core

uniform sampler2D weighted;
uniform int lastLevel;
uniform vec3 travel;
in vec2 ndc;
out vec4 colour;

void main() {
  vec4 sampleSum = texelFetch(weighted, ivec2(gl_FragCoord.xy), 0);
  if (sampleSum.a < .035) {
    vec2 size = vec2(textureSize(weighted, 0));
    // At a disocclusion the background lies opposite the foreground's
    // projected motion. Search along that epipolar line, away from it.
    vec2 offset = (travel.xy - ndc * travel.z) * size;
    offset /= max(length(offset), 1.e-6);
    for (int i = 0; i <= lastLevel; ++i) {
      vec2 uv = (gl_FragCoord.xy + offset) / size;
      sampleSum = textureLod(weighted, uv, float(i));
      if (sampleSum.a > .05) break;
      offset *= 2.;
    }
  }
  colour = vec4(sampleSum.rgb / max(sampleSum.a, 1.e-6), 1.);
}
