#version 410 core

flat in vec4 sampleData;
#ifdef GATHER
flat in vec2 centre;
flat in float diameter;
uniform sampler2D visibility;
out vec4 weighted;

void main() {
  vec2 d = (gl_FragCoord.xy - centre) / diameter;
  float front = texelFetch(visibility, ivec2(gl_FragCoord.xy), 0).r;
  // Suppress the back layer under a foreground sample. Keep partial
  // coverage at fine silhouettes, including blades narrower than a pixel.
  float coverage = smoothstep(.85, 1., sampleData.a / max(front, 1.e-6));
  float weight = exp(-2. * dot(d, d)) * mix(.12, 1., coverage);
  weighted = vec4(sampleData.rgb, 1.) * weight;
}
#else
out float nearest;

void main() {
  nearest = sampleData.a;
}
#endif
