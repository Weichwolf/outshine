#version 410 core

flat in vec4 sampleData;
flat in vec2 centre;
uniform sampler2D field;
uniform ivec2 grid;
flat in vec4 patchOrigin;
flat in mat2 toPanel;
flat in vec2 gradient;
layout(location=1) out float inverseDepthSum;
layout(location=0) out vec4 weighted;

void main() {
  vec3 colour = sampleData.rgb;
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
  weighted = vec4(colour, 1.) * weight;
}
