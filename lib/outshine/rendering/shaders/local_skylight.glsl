uniform ivec3 skylightShadowTile;
uniform mat4 skylightProjection[8];
uniform vec3 skylightDirection[8];
uniform vec3 skylightRadiance[8];
uniform vec3 skylightCentre;
uniform vec2 skylightFade;
uniform float skylightInverseDepth;

vec3 occludedSkylight(vec3 unoccluded, vec3 normal) {
  float localWeight = 1. - smoothstep(skylightFade.x, skylightFade.y, length(point - skylightCentre));
  if (localWeight == 0.)
    return unoccluded;
  vec3 removed = vec3(0.);
  vec3 available = vec3(0.);
  for (int i = 0; i < skylightDirection.length(); ++i) {
    float cosine = dot(normal, skylightDirection[i]);
    if (cosine <= 0.)
      continue;
    vec3 irradiance = cosine * skylightRadiance[i];
    available += irradiance;
    vec3 uv = (skylightProjection[i] * vec4(point, 1.)).xyz * .5 + .5;
    float edge = max(abs(uv.x - .5), abs(uv.y - .5));
    if (edge >= .5 || uv.z <= 0. || uv.z >= 1.)
      continue;
    ivec3 tile = skylightShadowTile;
    tile.xy += ivec2(i % 4, i / 4) * tile.z;
    float slope = sqrt(max(0., 1. - cosine * cosine)) / max(.22, cosine);
    float bias = (.10 + .12 * slope) * skylightInverseDepth;
    float visibility = compareShadowDepth(tile, vec3(uv.xy, uv.z - bias));
    removed += (1. - visibility) * (1. - smoothstep(.4, .5, edge)) * irradiance;
  }
  vec3 blocked = clamp(removed / max(available, vec3(1e-8)), 0., .97);
  return unoccluded * (1. - localWeight * blocked);
}
