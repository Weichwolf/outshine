#version 410 core

uniform sampler2D transfer, directLight, normals, albedo;
uniform vec3 forward, right, up;
uniform int stride;
#ifdef PACKED_HITS
uniform usampler2D hitMap;
#endif
out vec4 colour;

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  ivec2 size = textureSize(transfer, 0);
  vec4 direct = texelFetch(directLight, pixel, 0);
  if (direct.a <= 0.) {
    colour = vec4(0.);
    return;
  }
  vec2 uv = 2. * gl_FragCoord.xy / vec2(size) - 1.;
  vec3 ray = forward + uv.x * right + uv.y * up;
  vec3 normal = normalize(texelFetch(normals, pixel, 0).xyz * 2. - 1.);
  float footprint = direct.a * 2. * length(up) / float(size.y);
  // Two à trous scales with a cubic B-spline kernel. Measure distance
  // perpendicular to the face so sloping walls stay continuous.
  const float kernel[3] = float[3](6., 4., 1.);
  vec4 sum = vec4(0.);
  float total = 0.;
  for (int y = -2; y <= 2; ++y) {
    for (int x = -2; x <= 2; ++x) {
      ivec2 offset = stride * ivec2(x, y);
      ivec2 q = pixel + offset;
      // Issue the taps together. Clamp only the fetch address so the
      // kernel still excludes sky and samples beyond the image.
      ivec2 samplePixel = clamp(q, ivec2(0), size - 1);
#ifdef PACKED_HITS
      uvec2 hit = texelFetch(hitMap, samplePixel, 0).rg;
      float depth = uintBitsToFloat(hit.x);
      // Recover the same byte normals as the texture sampler. Splitting
      // 1/255 into 1/256 + 1/(256*255) keeps the leading term exact.
      vec3 code = vec3((uvec3(hit.y) >> uvec3(0, 8, 16)) & 255u);
      vec3 encoded = fma(code, vec3(1./65280.), code / 256.);
#else
      float depth = texelFetch(directLight, samplePixel, 0).a;
      vec3 encoded = texelFetch(normals, samplePixel, 0).xyz;
#endif
      vec3 n = normalize(encoded * 2. - 1.);
      vec2 delta = 2. * vec2(offset) / vec2(size);
      vec3 gap = (depth - direct.a) * ray + depth * (delta.x * right + delta.y * up);
      float separation = abs(dot(normal, gap)) / footprint;
      float weight = kernel[abs(x)] * kernel[abs(y)] *
                     smoothstep(.9, 1., dot(normal, n)) * (1. - smoothstep(.25, 1., separation));
      vec4 tap = texelFetch(transfer, samplePixel, 0);
      if (q == samplePixel && depth > 0.) {
        sum += weight * tap;
        total += weight;
      }
    }
  }
  vec4 filtered = sum / total;
  if (stride == 1) {
    colour = filtered;
    return;
  }
  vec4 surface = texelFetch(albedo, pixel, 0);
  colour = vec4(surface.rgb * filtered.rgb - direct.rgb * (surface.a * filtered.a), 0.);
}
