#version 410 core

flat in vec4 sampleData;
#ifdef GATHER
flat in vec2 centre;
flat in float diameter;
uniform sampler2D visibility;
out vec4 weighted;

void main() {
  vec2 d = (gl_FragCoord.xy - centre) / diameter;
#ifdef BACKDROP
  // Nearby silhouettes have their own geometry. Prefer finite samples
  // over the sky in this layer without a second visibility pass.
  float weight = exp(-2. * dot(d, d)) * (.15 + min(200., 120. * sampleData.a));
#else
  float front = texelFetch(visibility, ivec2(gl_FragCoord.xy), 0).r;
  // Suppress the back layer under a foreground sample. Keep partial
  // coverage at fine silhouettes, including blades narrower than a pixel.
  float coverage = smoothstep(.85, 1., sampleData.a / max(front, 1.e-6));
  float weight = exp(-2. * dot(d, d)) * mix(.12, 1., coverage);
#endif
  weighted = vec4(sampleData.rgb, 1.) * weight;
}
#else
out float nearest;

void main() {
  nearest = sampleData.a;
}
#endif
