#version 410 core

uniform sampler2D outgoing;
uniform bool accumulate, interleave;
uniform sampler2D surroundLight, surroundNormals;
uniform float surroundScale;
uniform sampler2D rearLight, rearNormals;
uniform float rearWeight;
uniform sampler2D normals;
uniform sampler2D albedo;
uniform vec3 forward, right, up;
uniform vec4 floorProbe;
uniform vec3 floorIrradiance;
out vec4 colour;

vec3 ray(vec2 uv) {
  vec2 p = uv * 2. - 1.;
  return forward + right * p.x + up * p.y;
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
  for (int i = lane; i < slices; i += stride) {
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
    for (int j = 1; j <= limit; ++j) {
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
      if (source.a <= 0.) continue;
      vec2 centre = ((vec2(q) + .5) / extent - .5) * scale + .5;
      vec3 delta = ray(centre) * source.a - point;
      float distanceM = length(delta);
      if (distanceM < 2. * pixelWidth) continue;
      vec3 direction = delta / distanceM;
      float high = dot(direction, view);
      if (high <= horizon) continue;
      vec3 emitter = (outside ? texelFetch(surroundNormals, q, 0) :
                                texelFetch(normals, q, 0)).xyz * 2. - 1.;
      // Integrate the newly visible angular interval in d(cos theta) d(phi).
      float mid = .5 * (horizon + high);
      float cosine = max(0., a * sqrt(max(0., 1. - mid * mid)) + b * mid);
      if (dot(n, direction) > 2. / 255.) {
        float weight = (high - horizon) * cosine;
        if (dot(emitter, direction) < -2. / 255.)
          reflected += source.rgb * weight;
        // Even an unlit face can hide sky within the shadow atlas footprint.
        if (accumulate && direction.z > 0.)
          blocked += weight * (1. - smoothstep(.25, .75, distanceM));
      }
      horizon = high;
    }
    if (rearWeight <= 0. || accumulate || horizon >= 1.) continue;
    // Continue this angular slice behind the camera, from the rear image
    // boundary towards the antipode of the receiver. Skip gaps in coverage.
    vec2 pole = (.5 - uv) / surroundScale + .5;
    vec2 radial = stepUv / surroundScale;
    vec2 reach = abs(step(vec2(0.), radial) - pole) / max(abs(radial), vec2(1e-8));
    float extent = min(reach.x, reach.y);
    const int rearSteps = 12;
    for (int j = 0; j < rearSteps; ++j) {
      float t = 1. - float(j) / float(rearSteps);
      vec2 at = pole + radial * (extent * (t - .5 / float(rearSteps)));
      vec2 lookup = vec2(1. - at.x, at.y);
      ivec2 q = ivec2(lookup * vec2(textureSize(rearLight, 0)));
      vec4 source = texelFetch(rearLight, q, 0);
      if (source.a <= 0.) continue;
      vec3 emitter = texelFetch(rearNormals, q, 0).xyz * 2. - 1.;
      // Depth stores axial distance, also for off-axis rear samples.
      vec3 base = -ray(uv) * (depth + source.a);
      vec3 shift = (tangent - ray(uv) * dot(tangent, forward)) * extent * source.a;
      // Project both ends at the sample depth to avoid bridging empty sky.
      vec3 outer = base + shift * t;
      vec3 inner = base + shift * (t - 1. / float(rearSteps));
      float low = max(horizon, dot(normalize(outer), view));
      float high = dot(normalize(inner), view);
      if (high <= low) continue;
      vec3 direction = normalize(outer + inner);
      if (dot(emitter, direction) < -2. / 255.)
        reflected += rearWeight * source.rgb * ((high - low) * max(0., dot(n, direction)));
      horizon = high;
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
  colour = vec4(bounce, depth);
}
