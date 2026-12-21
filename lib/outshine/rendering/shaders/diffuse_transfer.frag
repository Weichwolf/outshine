#version 410 core

uniform sampler2D outgoing;
// Specialize the two gathers separately. Only the first integrates
// rear radiance and only the second needs to read visibility masks.
const bool accumulate = SECOND_BOUNCE;
const bool interleave = INTERLEAVE;
uniform sampler2D surroundLight, surroundNormals;
uniform float surroundScale;
uniform sampler2D rearLight, rearNormals;
uniform float rearWeight;
uniform sampler2D normals;
uniform sampler2D albedo;
uniform vec3 forward, right, up;
uniform vec4 floorProbe;
uniform vec3 floorIrradiance;
layout(location=0) out vec4 colour;
layout(location=1) out uvec4 recordedSteps;
uniform usampler2D bounceSteps;

vec3 ray(vec2 uv) {
  vec2 p = uv * 2. - 1.;
  return forward + right * p.x + up * p.y;
}

const int rearSteps = 12;

void gatherRear(int j, vec2 uv, vec2 pole, vec2 radial, float extent, float depth,
                vec3 tangent, vec3 view, vec3 n, inout float horizon, inout vec3 reflected) {
  float t = 1. - float(j) / float(rearSteps);
  vec2 at = pole + radial * (extent * (t - .5 / float(rearSteps)));
  vec2 lookup = vec2(1. - at.x, at.y);
  ivec2 q = ivec2(lookup * vec2(textureSize(rearLight, 0)));
  vec4 source = texelFetch(rearLight, q, 0);
  if (source.a <= 0.) return;
  vec3 emitter = texelFetch(rearNormals, q, 0).xyz * 2. - 1.;
  // Depth stores axial distance, also for off-axis rear samples.
  vec3 base = -ray(uv) * (depth + source.a);
  vec3 shift = (tangent - ray(uv) * dot(tangent, forward)) * extent * source.a;
  // Project both ends at the sample depth to avoid bridging empty sky.
  vec3 outer = base + shift * t;
  vec3 inner = base + shift * (t - 1. / float(rearSteps));
  float low = max(horizon, dot(normalize(outer), view));
  float high = dot(normalize(inner), view);
  if (high <= low) return;
  vec3 direction = normalize(outer + inner);
  if (dot(emitter, direction) < -2. / 255.)
    reflected += rearWeight * source.rgb * ((high - low) * max(0., dot(n, direction)));
  horizon = high;
}

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec2 size = vec2(textureSize(outgoing, 0));
  vec2 uv = gl_FragCoord.xy / size;
  vec4 incident = texelFetch(outgoing, pixel, 0);
  float depth = incident.a;
  if (depth <= 0.) discard;
  vec3 n = normalize(texelFetch(normals, pixel, 0).xyz * 2. - 1.);
  vec3 point = depth * ray(uv);
  vec3 view = -normalize(point);
  vec3 east = normalize(cross(view, up));
  vec3 north = cross(east, view);
  float blocked = 0.;
  vec3 reflected = vec3(0.);
  const int slices = 12;
  const int steps = 12;
  const float skyReach = .75;
  float pixelWidth = depth * 2. * length(up) / size.y;
  // Form factors depend on projected solid angle. Scale the search with depth.
  float span = max(1., 2. * length(up));
  int limit = surroundScale <= 1. ? steps : steps + steps / 2;
  // Repeat four angular and radial offsets within a small screen tile.
  // Corresponding rays fetch nearby texels, but each starts at its own
  // receiver. Single-image exports keep independent pixel offsets.
  const vec2 tile = vec2(4., 8.);
  vec2 seed = gl_FragCoord.xy;
  if (interleave)
    seed = floor(seed / tile) * tile + mod(seed, 2.);
  float rotation = fract(52.982 * fract(dot(seed, vec2(.06711056,.00583715))));
  // Each row of a displayed pixel covers all twelve angular strata.
  int stride = interleave ? 2 : 1;
  int lane = interleave ? pixel.x & 1 : 0;
  // Both bounces see the same depth and normals. For interleaved views
  // pack six slices of up to 18 steps into one texel. XYZ hold pairs
  // of 16-bit masks and W holds the two extra wide-view bits per slice.
  uvec4 paths = uvec4(0);
  if (interleave && accumulate) paths = texelFetch(bounceSteps, pixel, 0);
  for (int i = lane; i < slices; i += stride) {
    int slice = i / 2;
    int word = slice / 2;
    int shift = (slice % 2) * 16;
    uint hits = 0u, previous = 0u;
    uint work = (1u << limit) - 1u;
    if (interleave && accumulate)
      work = bitfieldExtract(paths[word], shift, 16) | (bitfieldExtract(paths.w, 2 * slice, 2) << 16);
    if (work == 0u) continue;
    float phi = (float(i) + rotation) * (6.2831853 / float(slices));
    vec3 tangent = east * cos(phi) + north * sin(phi);
    float a = dot(n, tangent), b = max(0., dot(n, view));
    float horizon = -a / max(length(vec2(a, b)), .00001);
    vec2 slope = vec2(dot(tangent, right) / dot(right, right), dot(tangent, up) / dot(up, up));
    vec2 stepUv = .5 * (slope - (2. * uv - 1.) * dot(tangent, forward));
    // Decorrelate radial samples as well as slice angles. Coincident rings
    // otherwise project thin bright edges into repeated bands on nearby walls.
    float jitter = fract(dot(seed, vec2(.754877666, .569840296)) +
                         float(i) * .618033989) - .5;
    while (work != 0u) {
      int j = 1 + findLSB(work);
      work &= work - 1u;
      float t = (float(j) + jitter) / float(steps);
      vec2 at = uv + stepUv * (span * t * t);
      bool outside = any(lessThan(at, vec2(0.))) || any(greaterThanEqual(at, vec2(1.)));
      if (outside && surroundScale <= 1.) break;
      float scale = outside ? surroundScale : 1.;
      vec2 extent = outside ? vec2(textureSize(surroundLight, 0)) : size;
      vec2 sampleUv = (at - .5) / scale + .5;
      if (any(lessThan(sampleUv, vec2(0.))) || any(greaterThanEqual(sampleUv, vec2(1.)))) break;
      ivec2 q = ivec2(sampleUv * extent);
      vec4 source = outside ? texelFetch(surroundLight, q, 0) : texelFetch(outgoing, q, 0);
      vec2 centre = ((vec2(q) + .5) / extent - .5) * scale + .5;
      vec3 delta = ray(centre) * source.a - point;
      float distanceM = length(delta);
      if (source.a <= 0. || distanceM < 2. * pixelWidth) continue;
      vec3 direction = delta / distanceM;
      float high = dot(direction, view);
      if (high <= horizon) continue;
      vec3 emitter = (outside ? texelFetch(surroundNormals, q, 0) :
                                texelFetch(normals, q, 0)).xyz * 2. - 1.;
      // Integrate the newly visible angular interval in d(cos theta) d(phi).
      float mid = .5 * (horizon + high);
      float cosine = max(0., a * sqrt(max(0., 1. - mid * mid)) + b * mid);
      uint bit = 1u << (j - 1);
      if (dot(n, direction) > 2. / 255.) {
        float weight = (high - horizon) * cosine;
        // Keep both endpoints of every contributing angular interval.
        // An unlit predecessor can raise the horizon, and a nearby face
        // above the receiver can block sky even if it emits no light.
        bool lit = dot(emitter, direction) < -2. / 255.;
        if (lit || (direction.z > 0. && distanceM < skyReach)) hits |= previous | bit;
        if (lit)
          reflected += source.rgb * weight;
        // Even an unlit face can hide sky within the shadow atlas footprint.
        if (accumulate && direction.z > 0.)
          blocked += weight * (1. - smoothstep(.25, skyReach, distanceM));
      }
      previous = bit;
      horizon = high;
    }
    if (interleave && !accumulate) {
      paths[word] |= (hits & 65535u) << shift;
      paths.w |= (hits >> 16) << (2 * slice);
    }
    if (rearWeight <= 0. || accumulate || horizon >= 1.) continue;
    // Continue this angular slice behind the camera, from the rear image
    // boundary towards the antipode of the receiver. Skip gaps in coverage.
    vec2 pole = (.5 - uv) / surroundScale + .5;
    vec2 radial = stepUv / surroundScale;
    vec2 reach = abs(step(vec2(0.), radial) - pole) / max(abs(radial), vec2(1e-8));
    float extent = min(reach.x, reach.y);
    // Issue two independent rear lookups per iteration, retaining
    // the horizon and accumulation order across the pair.
    for (int j = 0; j < rearSteps; j += 2) {
      gatherRear(j, uv, pole, radial, extent, depth, tangent, view, n, horizon, reflected);
      gatherRear(j + 1, uv, pole, radial, extent, depth, tangent, view, n, horizon, reflected);
    }
  }
  vec4 surface = texelFetch(albedo, pixel, 0);
  float measure = 2. * float(stride) / float(slices);
  vec3 bounce = surface.rgb * reflected * measure;
  if (!accumulate && floorProbe.w > 0.) {
    vec3 delta = (point - floorProbe.xyz) / floorProbe.w;
    // Limit the sample to the walking surface and its immediate grade.
    float weight = 1. - smoothstep(.5, 1., length(delta));
    weight *= 1. - smoothstep(.1, .2, abs(delta.z));
    bounce += floorIrradiance * surface.rgb * (weight * max(0., n.z));
  }
  if (accumulate) {
    // Normalize by projected sky area. Limit noise on downward-facing surfaces.
    float sky = max(.5 * (1. + n.z), 1. / float(slices));
    float loss = min(1., blocked * measure / sky);
    // Remove receiver reflectance before filtering the two diffuse bounces.
    colour = vec4((incident.rgb + bounce) / max(surface.rgb, vec3(1. / 255.)), loss);
    return;
  }
  recordedSteps = paths;
  colour = vec4(bounce, depth);
}
