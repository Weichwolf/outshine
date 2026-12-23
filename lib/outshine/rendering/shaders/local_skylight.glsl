uniform ivec3 skylightShadowTile[skySamples];
uniform mat4 skylightFrame[skySamples];
uniform vec3 skylightRadiance[skySamples];
uniform vec3 skylightCentre;
uniform vec2 skylightFade;
uniform float skylightInverseDepth;

struct SkylightVisibility {
  vec3 diffuse;
  vec3 specular;
  vec3 transmission;
};

float skylightDepthVisibility(ivec3 tile, vec3 uv, vec2 gradient, float bias, float farDepth) {
  vec2 pixel = clamp(uv.xy * float(tile.z) - .5, 0., float(tile.z - 1));
  vec2 corner = vec2(tile.xy) + floor(pixel) + 1.;
  vec2 at = corner / vec2(textureSize(shadowDepth, 0));
  vec2 weight = fract(pixel);
  vec4 middle;
  float farVisible = 0.;
  // Whole-texel offsets preserve the bilinear weights until a tap hits
  // the tile boundary. There each tap needs its own clamped coordinates.
  if (any(lessThan(pixel, vec2(1.))) || any(greaterThanEqual(pixel, vec2(tile.z - 2)))) {
    middle = textureGather(shadowDepth, at);
    for (int j = 0; j < 4; ++j) {
      vec2 offset = vec2((j & 1) * 2 - 1, (j >> 1) * 2 - 1);
      vec2 sampleUv = uv.xy + offset / float(tile.z);
      farVisible += compareShadowDepth(tile, vec3(sampleUv, farDepth + dot(gradient, offset)), gradient);
    }
  } else {
    vec4 lowerLeft = textureGatherOffset(shadowDepth, at, ivec2(-1, -1));
    vec4 lowerRight = textureGatherOffset(shadowDepth, at, ivec2(1, -1));
    vec4 upperLeft = textureGatherOffset(shadowDepth, at, ivec2(-1, 1));
    vec4 upperRight = textureGatherOffset(shadowDepth, at, ivec2(1, 1));
    // The inner corner of each gather supplies one of the four contact
    // depths. Match the upper-left first, clockwise order of textureGather.
    middle = vec4(upperLeft.z, upperRight.w, lowerRight.x, lowerLeft.y);
    farVisible += compareShadowGather(lowerLeft, weight, farDepth + dot(gradient, vec2(-1, -1)), gradient);
    farVisible += compareShadowGather(lowerRight, weight, farDepth + dot(gradient, vec2(1, -1)), gradient);
    farVisible += compareShadowGather(upperLeft, weight, farDepth + dot(gradient, vec2(-1, 1)), gradient);
    farVisible += compareShadowGather(upperRight, weight, farDepth + dot(gradient, vec2(1, 1)), gradient);
  }
  float visible = compareShadowGather(middle, weight, uv.z - bias, gradient);
  float distant = compareShadowGather(middle, weight, farDepth, gradient);
  float nearBlocked = distant - visible;
  return (1. - nearBlocked) * (.25 * farVisible);
}

SkylightVisibility skylightVisibility(vec3 normal, vec3 reflection, float roughness, vec3 planeNormal,
                                      bool transmitting, int stride) {
  float localWeight = 1. - smoothstep(skylightFade.x, skylightFade.y, length(point - skylightCentre));
  if (localWeight == 0.)
    return SkylightVisibility(vec3(1.), vec3(1.), vec3(1.));
  vec3 backRemoved = vec3(0.);
  vec3 backAvailable = vec3(0.);
  vec3 removed = vec3(0.);
  vec3 available = vec3(0.);
  vec3 specularRemoved = vec3(0.);
  vec3 specularAvailable = vec3(0.);
  // Widen the sampled lobe with GGX roughness. Cap its concentration at
  // the angular resolution of this local visibility estimate.
  float concentration = 2. / max(pow(roughness, 4.), .0625) - 2.;
  // The atlas covers the upper hemisphere. Estimate shelter for ground
  // radiance with the mirrored lobe so soffits cannot lose all samples.
  vec3 visibilityNormal = vec3(normal.xy, abs(normal.z));
  // Both faces share the geometric receiver plane. Mirror their shading
  // normals separately so each face keeps its own directional weights.
  vec3 backNormal = vec3(-normal.xy, abs(normal.z));
  vec3 visibilityReflection = vec3(reflection.xy, abs(reflection.z));
#ifdef OUTSHINE_SHARED_SKY_FILTER
  // All orthographic sky windows cover the same physical width and
  // sample grid, including windows inside padded moving captures.
  float width = 2. / length(transpose(mat3(skylightFrame[0]))[0]);
  float texel = width / float(skyWindowSize);
  float bias = .05 * texel * skylightInverseDepth;
  float farOffset = 2. * texel * skylightInverseDepth;
  float gradientScale = .5 * width * texel * skylightInverseDepth;
#endif
  // The atlas is ordered by elevation along a golden-angle spiral.
  // Opposite corners share a half for stride two. At stride four each
  // corner gets a distinct quarter. Always project the actual receiver.
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  int lane = ((pixel.x ^ pixel.y) & 1) + 2 * (pixel.y & 1);
  for (int i = lane & (stride - 1); i < skySamples; i += stride) {
    mat4 frame = skylightFrame[i];
    vec3 direction = vec3(frame[0].w, frame[1].w, frame[2].w);
    float cosine = max(0., dot(visibilityNormal, direction));
    float opposite = transmitting ? max(0., dot(backNormal, direction)) : 0.;
    if (cosine <= 0. && opposite <= 0.)
      continue;
    vec3 uv = (frame * vec4(point, 1.)).xyz * .5 + .5;
    float edge = max(abs(uv.x - .5), abs(uv.y - .5));
    // Keep the lighting weights out of the depth lookup. A direction
    // outside the capture still contributes its full unoccluded weight.
    float blocked = 0.;
    if (edge < .5 && uv.z > 0. && uv.z < 1.) {
      // Compare the four neighbouring depths at their own points on the face.
      mat3 projection = mat3(frame);
      float facing = dot(planeNormal, direction);
      vec2 projected = (projection * planeNormal).xy;
#ifdef OUTSHINE_SHARED_SKY_FILTER
      // Only the window origin moves inside a padded capture.
      ivec3 tile = ivec3(skylightShadowTile[i].xy, skyWindowSize);
      vec2 gradient = projected * gradientScale;
#else
      // The reference export keeps per-direction float rounding.
      ivec3 tile = skylightShadowTile[i];
      float width = 2. / length(transpose(projection)[0]);
      float texel = width / float(tile.z);
      float bias = .05 * texel * skylightInverseDepth;
      float farOffset = 2. * texel * skylightInverseDepth;
      vec2 gradient = .5 * width * projected * texel * skylightInverseDepth;
#endif
      gradient /= abs(facing) > .01 ? facing : (facing < 0. ? -.01 : .01);
      float farDepth = uv.z - farOffset;
      float visibility = skylightDepthVisibility(tile, uv, gradient, bias, farDepth);
      blocked = (1. - visibility) * (1. - smoothstep(.4, .5, edge));
    }
    vec3 irradiance = cosine * skylightRadiance[i];
    available += irradiance;
    vec3 oppositeLight = opposite * skylightRadiance[i];
    backAvailable += oppositeLight;
    float alignment = dot(visibilityReflection, direction);
    vec3 specularWeight = irradiance * exp2(concentration * (alignment - 1.));
    specularAvailable += specularWeight;
    removed += blocked * irradiance;
    backRemoved += blocked * oppositeLight;
    specularRemoved += blocked * specularWeight;
  }
  vec3 backBlocked = clamp(backRemoved / max(backAvailable, vec3(1e-8)), 0., .97);
  vec3 blocked = clamp(removed / max(available, vec3(1e-8)), 0., .97);
  vec3 specularBlocked = clamp(specularRemoved / max(specularAvailable, vec3(1e-8)), 0., .97);
  return SkylightVisibility(1. - localWeight * blocked, 1. - localWeight * specularBlocked,
                            1. - localWeight * backBlocked);
}

SkylightVisibility skylightVisibility(vec3 normal, vec3 reflection, float roughness) {
  return skylightVisibility(normal, reflection, roughness, normal, false, 1);
}

vec3 occludedSkylight(vec3 unoccluded, vec3 normal) {
  return unoccluded * skylightVisibility(normal, normal, 1.).diffuse;
}
