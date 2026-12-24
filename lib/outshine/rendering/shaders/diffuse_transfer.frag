#version 410 core

uniform sampler2D outgoing;
// Specialize the two gathers separately. Only the first integrates
// rear radiance and only the second needs to read visibility masks.
const bool accumulate = SECOND_BOUNCE != 0;
const bool interleave = INTERLEAVE;
uniform sampler2D surroundLight, surroundNormals;
uniform float surroundScale;
#ifdef PACKED_HITS
uniform usampler2D hitMap;
#endif
uniform sampler2D normals;
uniform sampler2D albedo;
uniform vec3 forward, right, up;
layout(location=0) out vec4 colour;
layout(location=1) out uvec2 recordedSteps;
uniform usampler2D bounceSteps;

vec3 ray(vec2 uv) {
  vec2 p = uv * 2. - 1.;
  return forward + right * p.x + up * p.y;
}

// The first bounce stores each of the four angular lanes in one quadrant.
// Keep all ray and material coordinates in the original camera raster.
ivec2 firstBounceSlot(ivec2 pixel) {
#ifdef GROUP_LANES
  ivec2 halfSize = (textureSize(outgoing, 0) + 1) / 2;
  return pixel / 2 + (pixel & 1) * halfSize;
#else
  return pixel;
#endif
}

#if !SECOND_BOUNCE
uniform sampler2D rearLight, rearNormals;
uniform float rearWeight;
uniform vec4 floorProbe;
uniform vec3 floorIrradiance;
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
#endif

const int steps = 12;
const float skyReach = .75;

struct RaySample {
  ivec2 pixel;
  vec2 centre;
  bool outside;
  bool valid;
  float axial;
#ifdef PACKED_HITS
  uint normal;
#else
  vec3 light;
#endif
};

RaySample sampleRay(int j, float jitter, float span, vec2 uv, vec2 stepUv, vec2 size) {
  float t = (float(j) + jitter) / float(steps);
  vec2 at = uv + stepUv * (span * t * t);
  bool outside = any(lessThan(at, vec2(0.))) || any(greaterThanEqual(at, vec2(1.)));
  float scale = outside ? surroundScale : 1.;
  vec2 extent = outside ? vec2(textureSize(surroundLight, 0)) : size;
  vec2 sampleUv = (at - .5) / scale + .5;
  RaySample samplePoint;
  samplePoint.valid = all(greaterThanEqual(sampleUv, vec2(0.))) &&
                      all(lessThan(sampleUv, vec2(1.))) && (!outside || surroundScale > 1.);
  // A speculative second lookup may fall beyond the last valid sample.
  ivec2 q = ivec2(clamp(sampleUv * extent, vec2(0.), extent - 1.));
  samplePoint.pixel = q;
  samplePoint.centre = ((vec2(q) + .5) / extent - .5) * scale + .5;
  samplePoint.outside = outside;
#ifdef PACKED_HITS
  uvec2 hit = outside ? uvec2(0) : texelFetch(hitMap, q, 0).rg;
  samplePoint.axial = outside ? texelFetch(surroundLight, q, 0).a : uintBitsToFloat(hit.x);
  samplePoint.normal = hit.y;
#else
  vec4 source = outside ? texelFetch(surroundLight, q, 0) : texelFetch(outgoing, q, 0);
  samplePoint.axial = source.a;
  samplePoint.light = source.rgb;
#endif
  return samplePoint;
}

struct Receiver {
  vec3 point;
  vec3 normal;
  vec3 view;
  float pixelWidth;
};

void integrateSample(RaySample s, int j, Receiver receiver, float a, float b, inout float horizon,
                     inout uint previous, inout uint hits, inout vec3 reflected, inout float blocked) {
  ivec2 q = s.pixel;
  float axial = s.axial;
  bool outside = s.outside;
  vec3 delta = ray(s.centre) * axial - receiver.point;
  float distanceM = length(delta);
  if (axial <= 0. || distanceM < 2. * receiver.pixelWidth) return;
  vec3 direction = delta / distanceM;
  float high = dot(direction, receiver.view);
  if (high <= horizon) return;
#ifdef PACKED_HITS
  vec4 localNormal = unpackUnorm4x8(s.normal);
#else
  vec4 localNormal = outside ? vec4(0.) : texelFetch(normals, q, 0);
#endif
  vec3 emitter = (outside ? texelFetch(surroundNormals, q, 0) : localNormal).xyz * 2. - 1.;
  // Integrate the newly visible angular interval in d(cos theta) d(phi).
  float mid = .5 * (horizon + high);
  float cosine = max(0., a * sqrt(max(0., 1. - mid * mid)) + b * mid);
  uint bit = 1u << (j - 1);
  if (dot(receiver.normal, direction) > 2. / 255.) {
    float weight = (high - horizon) * cosine;
    // Keep both endpoints of every contributing angular interval.
    // An unlit predecessor can raise the horizon, and a nearby face
    // above the receiver can block sky even if it emits no light.
    bool lit = dot(emitter, direction) < -2. / 255.;
    if (lit || (direction.z > 0. && distanceM < skyReach)) hits |= previous | bit;
    if (lit) {
#ifdef PACKED_HITS
      ivec2 sourceSlot = accumulate ? firstBounceSlot(q) : q;
      vec3 light = (outside ? texelFetch(surroundLight, q, 0) : texelFetch(outgoing, sourceSlot, 0)).rgb;
#else
      vec3 light = s.light;
#endif
      reflected += light * weight;
    }
    // Even an unlit face can hide sky within the shadow atlas footprint.
    if (accumulate && direction.z > 0.)
      blocked += weight * (1. - smoothstep(.25, skyReach, distanceM));
  }
  previous = bit;
  horizon = high;
}

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec2 size = vec2(textureSize(outgoing, 0));
#ifdef GROUP_LANES
  if (!accumulate) {
    // Even coordinates get the extra row or column on odd-sized targets.
    ivec2 halfSize = (textureSize(outgoing, 0) + 1) / 2;
    ivec2 laneOffset = ivec2(greaterThanEqual(pixel, halfSize));
    pixel = 2 * (pixel - laneOffset * halfSize) + laneOffset;
  }
#endif
  vec2 centrePixel = vec2(pixel) + .5;
  vec2 uv = centrePixel / size;
  ivec2 sourcePixel = accumulate ? firstBounceSlot(pixel) : pixel;
  vec4 incident = texelFetch(outgoing, sourcePixel, 0);
  float depth = incident.a;
  // Every gather replaces its full target, including newly uncovered sky.
  if (depth <= 0.) {
    colour = vec4(0.);
    recordedSteps = uvec2(0);
    return;
  }
  vec3 n = normalize(texelFetch(normals, pixel, 0).xyz * 2. - 1.);
  vec3 point = depth * ray(uv);
  vec3 view = -normalize(point);
  vec3 east = normalize(cross(view, up));
  vec3 north = cross(east, view);
  float blocked = 0.;
  vec3 reflected = vec3(0.);
  const int slices = 12;
  float pixelWidth = depth * 2. * length(up) / size.y;
  Receiver receiver = Receiver(point, n, view, pixelWidth);
  // Form factors depend on projected solid angle. Scale the search with depth.
  float span = max(1., 2. * length(up));
  int limit = surroundScale <= 1. ? steps : steps + steps / 2;
  // Share a rotation so neighbouring strata cannot bunch up. Repeat
  // four radial offsets per tile for nearby texture reads. Each ray
  // starts at its own receiver. Exports keep independent offsets.
  const vec2 tile = vec2(4., 8.);
  vec2 seed = centrePixel;
  vec2 angular = seed;
  if (interleave) {
    vec2 origin = floor(seed / tile) * tile;
    angular = origin + .5;
    seed = origin + mod(seed, 2.);
  }
  float rotation = fract(52.982 * fract(dot(angular, vec2(.06711056,.00583715))));
  // Cover all twelve angular strata once across the four supersamples
  // of a displayed pixel, retaining three evenly spaced rays per sample.
  int stride = interleave ? 4 : 1;
  int lane = interleave ? (pixel.x & 1) + 2 * (pixel.y & 1) : 0;
  // Split each 18-step mask across two channels. Three slices occupy
  // 27 bits in each, including steps beyond the camera image.
  uvec2 paths = uvec2(0);
  if (interleave && accumulate) paths = texelFetch(bounceSteps, sourcePixel, 0).xy;
  for (int i = lane; i < slices; i += stride) {
    int shift = (i / 4) * 9;
    uint hits = 0u, previous = 0u;
    uint work = (1u << limit) - 1u;
    if (interleave && accumulate)
      work = bitfieldExtract(paths.x, shift, 9) | (bitfieldExtract(paths.y, shift, 9) << 9);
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
    // Launch pairs of independent texture reads for the dense first
    // bounce. Its 12 or 18 steps form complete pairs. Integrate in
    // order because each interval starts at the preceding horizon.
    // The second bounce follows only the recorded steps.
    if (interleave && !accumulate) {
      for (int j = 1; j <= limit; j += 2) {
        RaySample first = sampleRay(j, jitter, span, uv, stepUv, size);
        RaySample second = sampleRay(j + 1, jitter, span, uv, stepUv, size);
        if (!first.valid) break;
        integrateSample(first, j, receiver, a, b, horizon, previous, hits, reflected, blocked);
        if (!second.valid) break;
        integrateSample(second, j + 1, receiver, a, b, horizon, previous, hits, reflected, blocked);
      }
    } else {
      while (work != 0u) {
        int j = 1 + findLSB(work);
        work &= work - 1u;
        RaySample hit = sampleRay(j, jitter, span, uv, stepUv, size);
        if (!hit.valid) break;
        integrateSample(hit, j, receiver, a, b, horizon, previous, hits, reflected, blocked);
      }
    }
    if (interleave && !accumulate)
      paths |= uvec2(hits & 511u, hits >> 9) << shift;
#if !SECOND_BOUNCE
    if (rearWeight <= 0. || horizon >= 1.) continue;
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
#endif
  }
  vec4 surface = texelFetch(albedo, pixel, 0);
  float measure = 2. * float(stride) / float(slices);
  vec3 bounce = surface.rgb * reflected * measure;
#if !SECOND_BOUNCE
  if (floorProbe.w > 0.) {
    vec3 delta = (point - floorProbe.xyz) / floorProbe.w;
    // Limit the sample to the walking surface and its immediate grade.
    float weight = 1. - smoothstep(.5, 1., length(delta));
    weight *= 1. - smoothstep(.1, .2, abs(delta.z));
    bounce += floorIrradiance * surface.rgb * (weight * max(0., n.z));
  }
  recordedSteps = paths;
  colour = vec4(bounce, depth);
#else
  // Normalize by projected sky area. Limit noise on downward-facing surfaces.
  float sky = max(.5 * (1. + n.z), 1. / float(slices));
  float loss = min(1., blocked * measure / sky);
  // Remove receiver reflectance before filtering the two diffuse bounces.
  colour = vec4((incident.rgb + bounce) / max(surface.rgb, vec3(1. / 255.)), loss);
#endif
}
