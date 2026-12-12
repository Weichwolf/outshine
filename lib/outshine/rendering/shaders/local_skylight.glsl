uniform ivec3 skylightShadowTile;
uniform mat4 skylightProjection[skySamples];
uniform vec3 skylightDirection[skySamples];
uniform vec3 skylightRadiance[skySamples];
uniform vec3 skylightCentre;
uniform vec2 skylightFade;
uniform float skylightInverseDepth;
uniform float skylightShadowTransmission;
uniform ivec2 skylightSampleOffset;
uniform vec3 skylightSampleDirection;

bool castsSkylightShadow(vec3 position) {
  if (skylightShadowTransmission <= 0.)
    return true;
  ivec2 cell = ivec2(gl_FragCoord.xy) - skylightSampleOffset;
  int layer = int(floor(dot(position, skylightSampleDirection) * 64.));
  // Keep samples on the snapped light grid and decorrelate different layers.
  uint bits = uint(cell.x) * 0x9e3779b9u ^ uint(cell.y) * 0x85ebca6bu ^
              uint(layer) * 0xc2b2ae35u;
  bits = (bits ^ (bits >> 16)) * 0x7feb352du;
  bits = (bits ^ (bits >> 15)) * 0x846ca68bu;
  float sampleValue = float((bits ^ (bits >> 16)) >> 8) / 16777216.;
  return sampleValue >= skylightShadowTransmission;
}

struct SkylightVisibility {
  vec3 diffuse;
  vec3 specular;
};

SkylightVisibility skylightVisibility(vec3 normal, vec3 reflection, float roughness) {
  float localWeight = 1. - smoothstep(skylightFade.x, skylightFade.y, length(point - skylightCentre));
  if (localWeight == 0.)
    return SkylightVisibility(vec3(1.), vec3(1.));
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
  vec3 visibilityReflection = vec3(reflection.xy, abs(reflection.z));
  for (int i = 0; i < skylightDirection.length(); ++i) {
    float cosine = dot(visibilityNormal, skylightDirection[i]);
    if (cosine <= 0.)
      continue;
    vec3 irradiance = cosine * skylightRadiance[i];
    available += irradiance;
    float alignment = dot(visibilityReflection, skylightDirection[i]);
    vec3 specularWeight = irradiance * exp2(concentration * (alignment - 1.));
    specularAvailable += specularWeight;
    vec3 uv = (skylightProjection[i] * vec4(point, 1.)).xyz * .5 + .5;
    float edge = max(abs(uv.x - .5), abs(uv.y - .5));
    if (edge >= .5 || uv.z <= 0. || uv.z >= 1.)
      continue;
    ivec3 tile = skylightShadowTile;
    tile.xy += ivec2(i % skyColumns, i / skyColumns) * tile.z;
    float slope = sqrt(max(0., 1. - cosine * cosine)) / max(.22, cosine);
    float bias = (.10 + .12 * slope) * skylightInverseDepth;
    vec2 tap = vec2(.75, -.75) / float(tile.z);
    float receiver = uv.z - bias;
    float visibility = .25 * (
      compareShadowDepth(tile, vec3(uv.xy + tap.xx, receiver)) +
      compareShadowDepth(tile, vec3(uv.xy + tap.xy, receiver)) +
      compareShadowDepth(tile, vec3(uv.xy + tap.yx, receiver)) +
      compareShadowDepth(tile, vec3(uv.xy + tap.yy, receiver))
    );
    float blocked = (1. - visibility) * (1. - smoothstep(.4, .5, edge));
    removed += blocked * irradiance;
    specularRemoved += blocked * specularWeight;
  }
  vec3 blocked = clamp(removed / max(available, vec3(1e-8)), 0., .97);
  vec3 specularBlocked = clamp(specularRemoved / max(specularAvailable, vec3(1e-8)), 0., .97);
  return SkylightVisibility(1. - localWeight * blocked, 1. - localWeight * specularBlocked);
}

vec3 occludedSkylight(vec3 unoccluded, vec3 normal) {
  return unoccluded * skylightVisibility(normal, normal, 1.).diffuse;
}
