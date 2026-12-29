uniform int spotlightCount;
uniform int spotlightShadowColumns;
uniform sampler2D spotlightData;
uniform sampler2DShadow spotlightDepth;
uniform vec4 spotlightGrid;
uniform ivec3 spotlightCells;

vec4 spotlightIndices(int texel) {
  return texelFetch(spotlightData, ivec2(texel & 7, spotlightCount + (texel >> 3)), 0);
}

float spotlightVisibility(int index, vec3 position, vec3 normal) {
  mat4 matrix = mat4(texelFetch(spotlightData, ivec2(4, index), 0),
                     texelFetch(spotlightData, ivec2(5, index), 0),
                     texelFetch(spotlightData, ivec2(6, index), 0),
                     texelFetch(spotlightData, ivec2(7, index), 0));
  vec4 clip = matrix * vec4(position + .025 * normal, 1.);
  if (clip.w <= 0.) return 1.;
  vec3 depth = .5 + .5 * clip.xyz / clip.w;
  if (depth.z <= 0. || depth.z >= 1.) return 1.;
  ivec2 size = textureSize(spotlightDepth, 0);
  int side = size.x / spotlightShadowColumns;
  vec2 tile = vec2(index % spotlightShadowColumns, index / spotlightShadowColumns);
  vec2 texel = tile * float(side) + clamp(depth.xy * float(side), .5, float(side) - .5);
  return texture(spotlightDepth, vec3(texel / vec2(size), depth.z));
}

vec3 localSpotlightRadiance(vec3 position, vec3 normal, vec3 view, vec3 shadowNormal,
                            vec3 diffuse, vec3 f0, float roughness, float nv,
                            float transmission, float f90, out vec3 diffuseExit) {
  diffuseExit = vec3(0.);
  vec3 radiance = vec3(0.);
  if (spotlightCount == 0) return radiance;
  ivec2 range = ivec2(0, spotlightCount);
  bool indexed = spotlightGrid.w > 0.;
  if (indexed) {
    vec3 cell = floor(position * spotlightGrid.w) - spotlightGrid.xyz;
    if (any(lessThan(cell, vec3(0))) || any(greaterThanEqual(cell, vec3(spotlightCells))))
      return radiance;
    ivec3 c = ivec3(cell);
    int id = (c.z * spotlightCells.y + c.y) * spotlightCells.x + c.x;
    vec4 ends = spotlightIndices(id >> 1);
    range = ivec2((id & 1) == 0 ? ends.xy : ends.zw);
  }
  for (int p = range.x; p < range.y; ++p) {
    int index = indexed ? int(spotlightIndices(p >> 2)[p & 3]) : p;
    vec4 centre = texelFetch(spotlightData, ivec2(0, index), 0);
    vec3 unnormalised = centre.xyz - position;
    float distance2 = dot(unnormalised, unnormalised);
    float reach = texelFetch(spotlightData, ivec2(3, index), 0).x;
    if (distance2 >= reach * reach || distance2 <= 1e-10) continue;
    float distance = sqrt(distance2);
    vec3 toward = unnormalised / distance;
    vec4 axis = texelFetch(spotlightData, ivec2(1, index), 0);
    float cosine = dot(-toward, axis.xyz);
    if (cosine <= axis.w) continue;
    float nl = dot(normal, toward);
    if (nl <= 0. && transmission <= 0.) continue;
    vec4 intensity = texelFetch(spotlightData, ivec2(2, index), 0);
    float beam = smoothstep(axis.w, max(axis.w + 1e-7, intensity.w), cosine);
    float support = distance2 / (reach * reach);
    float fade = 1. - support * support;
    float softened2 = distance2 + centre.w * centre.w;
    float attenuation = 2. / (softened2 + distance * sqrt(softened2));
    vec3 irradiance = intensity.rgb * (fade * fade * beam * attenuation);
    vec3 mid = view + toward;
    mid /= max(length(mid), 1e-6);
    Brdf terms = metalRoughBrdf(diffuse, f0, f90, pow(roughness, 4.), max(0., nl), nv,
                               max(0., dot(normal, mid)), max(0., dot(view, mid)));
    vec3 front = (terms.diffuse + terms.specular) * max(0., nl);
    vec3 back = diffuse * (max(0., -nl) / kPi);
    vec3 facing = dot(toward, shadowNormal) > 0. ? shadowNormal : -shadowNormal;
    vec3 received = irradiance * spotlightVisibility(index, position, facing);
    radiance += mix(front, back, transmission) * received;
    diffuseExit += mix(terms.diffuse * max(0., nl), back, transmission) * received;
  }
  return radiance;
}
