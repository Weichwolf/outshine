#version 410 core

flat in vec4 sampleData;
#ifdef GATHER
flat in vec2 centre;
flat in float diameter;
uniform sampler2D visibility;
#ifdef BACKDROP
uniform sampler2D field;
uniform ivec2 grid;
flat in vec4 patchOrigin;
flat in mat2 toPanel;
flat in vec2 gradient;
layout(location=1) out float inverseDepthSum;
#endif
layout(location=0) out vec4 weighted;

void main() {
  vec3 colour = sampleData.rgb;
#ifdef BACKDROP
  // Nearby silhouettes have their own geometry. Prefer finite samples
  // over the sky in this layer without a second visibility pass.
  vec2 offset = toPanel * (gl_FragCoord.xy - centre);
  vec2 d = offset / float(PATCH_SIDE);
  float weight = exp(-2. * dot(d, d)) * (.15 + min(200., 120. * sampleData.a));
  inverseDepthSum = weight * sampleData.a;
  if (patchOrigin.z > 0.) {
    vec2 samplePixel = patchOrigin.xy + offset;
    vec2 size = vec2(textureSize(field, 0) / grid);
    vec2 origin = floor(patchOrigin.xy / size) * size;
    samplePixel = clamp(samplePixel, origin + .5, origin + size - .5);
    vec4 detail = textureLod(field, samplePixel / vec2(textureSize(field, 0)), 0.);
    float errorPixels = abs(detail.w - patchOrigin.z - dot(offset, gradient)) * patchOrigin.w;
    colour = mix(detail.rgb, colour, smoothstep(.5, 2., errorPixels));
  }
#else
  vec2 d = (gl_FragCoord.xy - centre) / diameter;
  float front = texelFetch(visibility, ivec2(gl_FragCoord.xy), 0).r;
  // Suppress the back layer under a foreground sample. Keep partial
  // coverage at fine silhouettes, including blades narrower than a pixel.
  float coverage = smoothstep(.85, 1., sampleData.a / max(front, 1.e-6));
  float weight = exp(-2. * dot(d, d)) * mix(.12, 1., coverage);
#endif
  weighted = vec4(colour, 1.) * weight;
}
#else
out float nearest;

void main() {
  nearest = sampleData.a;
}
#endif
