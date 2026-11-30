uniform sampler2D shadowDepth;

float shadowDepthAt(ivec3 tile, vec2 uv) {
  ivec2 pixel = ivec2(clamp(floor(uv * float(tile.z)), 0., float(tile.z - 1)));
  return texelFetch(shadowDepth, tile.xy + pixel, 0).r;
}

float compareShadowDepth(ivec3 tile, vec3 uv) {
  vec2 pixel = clamp(uv.xy * float(tile.z) - .5, 0., float(tile.z - 1));
  vec2 corner = vec2(tile.xy) + floor(pixel) + 1.;
  vec4 depth = textureGather(shadowDepth, corner / vec2(textureSize(shadowDepth, 0)));
  vec4 visible = step(vec4(clamp(uv.z, 0., 1.)), depth);
  vec2 weight = fract(pixel);
  // Gather orders upper-left, upper-right, lower-right, lower-left.
  return mix(mix(visible.w, visible.z, weight.x),
             mix(visible.x, visible.y, weight.x), weight.y);
}
