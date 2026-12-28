float shadowWeight(vec3 uv) {
  float edge = 2. * max(abs(uv.x - .5), abs(uv.y - .5));
  return uv.z > 0. && uv.z < 1. ? 1. - smoothstep(.84, 1., edge) : 0.;
}

const float kLocalBlockerReachM = 64.;
const vec2 penumbraSamples[16] = vec2[16](
  vec2(0.1767767, 0.0000000), vec2(-0.2257722, 0.2068258),
  vec2(0.0345581, -0.3937712), vec2(0.2845712, 0.3711728),
  vec2(-0.5222232, -0.0923739), vec2(0.4946954, -0.3146847),
  vec2(-0.1654659, 0.6155250), vec2(-0.3155615, -0.6075944),
  vec2(0.6846422, 0.2500302), vec2(-0.7122561, 0.2940090),
  vec2(0.3433545, -0.7337286), vec2(0.2537302, 0.8089320),
  vec2(-0.7647459, -0.4431859), vec2(0.8971340, -0.1972324),
  vec2(-0.5475069, 0.7787722), vec2(-0.1264868, -0.9760897));

float localDepthVisibility(ivec3 tile, vec3 uv,
                           vec2 span, mat4 projection, vec3 normal, float facing, float slope) {
  float texel = span.x / float(tile.z);
  float bias = texel * (.5 + .8 * slope) / span.y;
  if (abs(facing) < 1.e-6)
    return compareShadowDepth(tile, vec3(uv.xy, uv.z - bias));

  // Compare neighboring samples against the receiver plane at each offset.
  vec3 right = normalize(vec3(projection[0][0], projection[1][0], projection[2][0]));
  vec3 up = normalize(vec3(projection[0][1], projection[1][1], projection[2][1]));
  vec2 receiverPlane = vec2(dot(normal, right), dot(normal, up)) *
                       (span.x / (facing * span.y));
  if (abs(facing) < .1)
    return compareShadowDepth(tile, vec3(uv.xy, uv.z - bias),
                              receiverPlane / float(tile.z));
  float angularRadius = tan(shadowMoon ? moonHalfAngleRad : sunHalfAngleRad);
  float searchRadius = angularRadius * kLocalBlockerReachM / span.x;
  float totalGap = 0.;
  int blockers = 0;
  for (int i = -1; i < penumbraSamples.length(); ++i) {
    vec2 offset = i < 0 ? vec2(0.) : penumbraSamples[i] * searchRadius;
    float receiver = uv.z + dot(receiverPlane, offset);
    float gap = receiver - shadowDepthAt(tile, uv.xy + offset);
    if (gap > bias) {
      totalGap += min(kLocalBlockerReachM, gap * span.y);
      ++blockers;
    }
  }
  float radius = angularRadius * totalGap / float(max(blockers, 1));
  if (radius <= texel) {
    // Pair adjacent taps of a 1:2:1 tent along each axis for four bilinear comparisons.
    vec2 pixel = uv.xy * float(tile.z) - .5;
    vec2 f = fract(pixel);
    vec2 base = floor(pixel) + .5;
    vec2 weights[2] = vec2[2](3. - 2. * f, 1. + 2. * f);
    vec2 offsets[2] = vec2[2]((f - 1.) / weights[0], f / weights[1] + 1.);
    float contact = 0.;
    for (int y = 0; y < 2; ++y) {
      for (int x = 0; x < 2; ++x) {
        vec2 at = (base + vec2(offsets[x].x, offsets[y].y)) / float(tile.z);
        float receiver = uv.z + dot(receiverPlane, at - uv.xy) - bias;
        contact += weights[x].x * weights[y].y * compareShadowDepth(tile, vec3(at, receiver));
      }
    }
    return contact / 16.;
  }
  float visibility = 0.;
  for (int i = 0; i < penumbraSamples.length(); ++i) {
    vec2 offset = penumbraSamples[i] * (radius / span.x);
    float receiver = uv.z + dot(receiverPlane, offset) - bias;
    visibility += compareShadowDepth(tile, vec3(uv.xy + offset, receiver));
  }
  return visibility / float(penumbraSamples.length());
}
