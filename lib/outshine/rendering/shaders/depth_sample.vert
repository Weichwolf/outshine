#version 410 core

in ivec3 tile;
uniform sampler2D field;
uniform mat3 panel[PANEL_COUNT];
uniform mat3 camera;
uniform vec3 delta;
uniform float angleScale, nearClip;
uniform ivec2 grid;
uniform int side;

flat out vec4 sampleData;
flat out vec2 centre;
flat out float diameter;

#ifdef BACKDROP
flat out vec4 patchOrigin;
flat out mat2 toPanel;
flat out vec2 gradient;

// Inverse depth is affine across a projected plane. Reject differences
// across a silhouette, allowing for the quantisation of the half floats.
vec2 planeSlope(ivec2 at, float depth, out bool isolated) {
  vec2 hi = vec2(texelFetchOffset(field, at, 0, ivec2(1, 0)).w,
                 texelFetchOffset(field, at, 0, ivec2(0, 1)).w);
  vec2 lo = vec2(texelFetchOffset(field, at, 0, ivec2(-1, 0)).w,
                 texelFetchOffset(field, at, 0, ivec2(0, -1)).w);
  // A single reed texel cannot hide a whole patch of live water. Keep
  // a solid bank edge when three neighbours still follow the patch.
  vec4 around = vec4(hi, lo);
  vec4 errorPixels = abs(around - depth) * patchOrigin.w;
  isolated = depth > 0. && any(lessThan(around, vec4(0.))) &&
             dot(step(vec4(float(PATCH_SIDE)), errorPixels), vec4(1.)) >= 2.;
  vec2 error = abs(hi + lo - 2. * depth);
  bvec2 valid = lessThan(error, vec2(.003 * abs(depth)));
  return mix(vec2(0.), .5 * (hi - lo), valid);
}

vec2 panelUV(mat3 basis, vec3 ray) {
  vec3 projected = ray * basis;
  vec2 scale = vec2(dot(basis[0], basis[0]), dot(basis[1], basis[1]));
  return .5 + .5 * projected.xy / (scale * max(.001, projected.z));
}

vec3 reflectedLight(vec3 ray, vec2 size, vec4 water) {
  // The surface shifts with the point. At low incidence the virtual
  // reflected scene lies much farther behind it, close to the ray direction.
  vec3 direction = normalize(ray + delta * water.w);
  float cosine = abs(direction.z);
  if (cosine >= .34) return water.rgb;
  // Use the same panel for overlapping samples, even across a panel edge.
  float best = 0.;
  int index = tile.z;
  for (int i = 0; i < PANEL_COUNT; ++i) {
    float facing = dot(panel[i][2], direction);
    if (facing > best) { best = facing; index = i; }
  }
  vec2 uv = panelUV(panel[index], direction);
  if (any(greaterThan(abs(uv - .5), .5 - .5 / size))) return water.rgb;
  vec2 panelOrigin = vec2(index % grid.x, index / grid.x);
  vec4 light = textureLod(field, (panelOrigin + uv) / vec2(grid), 0.);
  if (light.w >= 0.) return water.rgb;
  return mix(light.rgb, water.rgb, smoothstep(.08, .34, cosine));
}
#endif

void main() {
  ivec2 size = textureSize(field, 0) / grid;
#ifdef BACKDROP
  int width = side / PATCH_SIDE;
  ivec2 pixel = tile.xy + ivec2(gl_VertexID % width, gl_VertexID / width) * PATCH_SIDE + PATCH_SIDE / 2;
#else
  ivec2 pixel = tile.xy + ivec2(gl_VertexID % side, gl_VertexID / side);
#endif
  ivec2 origin = ivec2(tile.z % grid.x, tile.z / grid.x) * size;
  vec4 samplePoint = texelFetch(field, pixel + origin, 0);
  vec2 ndc = (vec2(pixel) + .5) / vec2(size) * 2. - 1.;
  vec3 ray = panel[tile.z] * vec3(ndc, 1.);
#ifdef BACKDROP
  patchOrigin.xyz = vec3(vec2(origin + pixel) + .5, samplePoint.w);
  if (samplePoint.w < 0.) {
    samplePoint.rgb = reflectedLight(ray, vec2(size), samplePoint);
    samplePoint.w = -samplePoint.w;
  }
#endif
  // Keep the whole point scaled by inverse depth through projection.
  vec3 p = camera * (ray - delta * samplePoint.w);
  gl_Position = vec4(p.xy, p.z - 2. * nearClip * samplePoint.w, p.z);
  sampleData = vec4(samplePoint.rgb, samplePoint.w / max(1.e-6, p.z));
#ifdef GATHER
  centre = vec2(size) * (.5 + .5 * p.xy / max(1.e-6, p.z));
  diameter = clamp(angleScale / max(1.e-6, p.z), .7, 3.);
#ifdef BACKDROP
  // Invert the local screen projection to sample the original radiance
  // throughout this patch. A depth change can invalidate that plane.
  mat3 basis = camera * panel[tile.z];
  vec2 slope = p.xy / max(.001, p.z);
  mat2 j = mat2(basis[0].xy - basis[0].z * slope, basis[1].xy - basis[1].z * slope);
  j[0].y *= float(size.y) / float(size.x);
  j[1].x *= float(size.x) / float(size.y);
  vec3 motion = camera * delta;
  vec2 shift = .5 * vec2(size) * (motion.xy - slope * motion.z);
  patchOrigin.w = length(shift) / max(.001, p.z);
  gradient = vec2(0.);
  if (abs(patchOrigin.z) > .0001 && all(greaterThan(pixel, ivec2(0))) && all(lessThan(pixel + 1, size))) {
    bool isolated;
    vec2 change = planeSlope(origin + pixel, patchOrigin.z, isolated);
    if (isolated) {
      gl_Position = vec4(0., 0., -2., 1.);
      gl_PointSize = 1.;
      return;
    }
    mat2 plane = j - sign(patchOrigin.z) * outerProduct(shift, change);
    if (abs(determinant(plane)) > .0001) {
      gradient = change;
      j = plane;
    }
  }
  toPanel = max(.001, p.z) * inverse(j);
  vec2 span = abs(j[0]) + abs(j[1]);
  diameter = max(diameter, max(span.x, span.y) / max(.001, p.z)) * float(PATCH_SIDE);
  gl_PointSize = clamp(ceil(1.15 * diameter), 2., 7. * float(PATCH_SIDE));
#else
  gl_PointSize = ceil(2.2 * diameter);
#endif
#else
  gl_PointSize = 1.;
#endif
}
