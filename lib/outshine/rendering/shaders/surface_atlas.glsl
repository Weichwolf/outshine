uniform sampler2D surfaceAtlas;
layout(std140) uniform SurfaceAtlasLayout {
  ivec4 surfaceAtlasRects[SURFACE_ATLAS_MAP_COUNT * SURFACE_ATLAS_LEVEL_COUNT];
  ivec4 surfaceAtlasLastLevel[SURFACE_ATLAS_MAP_COUNT];
};

ivec2 surfaceMapSize(int map) {
  return surfaceAtlasRects[map * SURFACE_ATLAS_LEVEL_COUNT].zw;
}

vec4 surfaceMapLevel(int map, vec2 uv, int level) {
  ivec4 rect = surfaceAtlasRects[map * SURFACE_ATLAS_LEVEL_COUNT + level];
  vec2 atlasTexel = vec2(rect.xy) + clamp(uv, 0., 1.) * vec2(rect.zw);
  return textureLod(surfaceAtlas, atlasTexel / vec2(textureSize(surfaceAtlas, 0)), 0.);
}

vec4 surfaceMapSample(int map, vec2 uv, vec2 dx, vec2 dy) {
  // Measure footprints in the source map. Atlas rectangles have independent mip chains.
  int last = surfaceAtlasLastLevel[map].x;
  vec2 size = vec2(surfaceMapSize(map));
  vec2 tx = dx * size, ty = dy * size;
  float footprint = max(dot(tx, tx), dot(ty, ty));
  if (last == 0 || footprint <= 1.)
    return surfaceMapLevel(map, uv, 0);
  float lod = min(0.5 * log2(footprint), float(last));
  int lower = int(lod);
  vec4 low = surfaceMapLevel(map, uv, lower);
  if (lower == last)
    return low;
  return mix(low, surfaceMapLevel(map, uv, lower + 1), fract(lod));
}
