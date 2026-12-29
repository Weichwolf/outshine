#version 410 core

in vec2 ndc;
out vec4 colour;
uniform sampler2D field, backdrop, paint, shade, surfaceDepth, ground;
uniform mat3 lookup[PANEL_COUNT], camera;
uniform ivec2 grid;
uniform vec3 travel, eye, skyIrradiance[9];
uniform mat4 nearShadowMatrix, localShadowMatrix;
uniform ivec3 nearShadowTile, localShadowTile;
uniform vec3 shadowSpan;
uniform float sunHalfAngleRad, moonHalfAngleRad;
uniform bool shadowMoon;
uniform vec2 clipRange;
uniform vec3 emission[EMITTER_COUNT];
uniform float reach, shellReach, groundSpan, bladeMagnification;
uniform sampler2D fineGround;
uniform vec4 groundClip, pageGrid;
uniform mat4 skyFrame[SKY_SAMPLES];
uniform ivec3 skyTile[SKY_SAMPLES];
uniform vec3 skyCentre;
uniform vec2 skyFade;
uniform float skyTexelDepth;

const float kPi = 3.14159265359;
#include "metalRoughBrdf.glsl"
#ifdef OUTSHINE_SPOTLIGHTS
#include "spotlights.glsl"
#endif
#include "sky_irradiance.glsl"
#include "cloud_sun.glsl"
#include "shadow_atlas.glsl"
#include "local_shadow.glsl"

float shellVisibility(vec3 point, vec3 normal) {
  vec3 nearUV = (nearShadowMatrix * vec4(point, 1.)).xyz * .5 + .5;
  float weight = shadowWeight(nearUV);
  float facing = dot(normal, sun);
  float slope = sqrt(max(0., 1. - facing * facing)) / max(.1, abs(facing));
  float lit = 1.;
  if (weight < 1.) {
    vec3 uv = (localShadowMatrix * vec4(point, 1.)).xyz * .5 + .5;
    float coverage = shadowWeight(uv);
    if (coverage > 0.)
      lit = mix(1., localDepthVisibility(localShadowTile, uv, shadowSpan.yz,
                                       localShadowMatrix, normal, facing, slope), coverage);
  }
  if (weight == 0.) return lit;
  return mix(lit, localDepthVisibility(nearShadowTile, nearUV, shadowSpan.xz,
                                       nearShadowMatrix, normal, facing, slope), weight);
}

float visibleFraction(ivec3 tile, vec3 uv, float bias, float softness) {
  vec2 px = vec2(tile.xy) + uv.xy * float(tile.z) - .5;
  vec4 q = textureGather(shadowDepth, (floor(px) + 1.) / vec2(textureSize(shadowDepth, 0)), 0);
  if (softness > 0.) q = smoothstep(-softness, softness, q - (uv.z - bias));
  else q = step(uv.z - bias, q);
  vec2 f = fract(px);
  return mix(mix(q.w, q.z, f.x), mix(q.x, q.y, f.x), f.y);
}

float visibility(vec3 point, float nl, bool wideFilter) {
  vec3 uv = (nearShadowMatrix * vec4(point, 1.)).xyz * .5 + .5;
  ivec3 tile = nearShadowTile;
  float width = shadowSpan.x;
  if (any(greaterThan(abs(uv.xy - .5), vec2(.495)))) {
    uv = (localShadowMatrix * vec4(point, 1.)).xyz * .5 + .5;
    tile = localShadowTile;
    width = shadowSpan.y;
    if (any(greaterThan(abs(uv.xy - .5), vec2(.495)))) return 1.;
  }
  // A bilinear tap reaches one texel diagonally. Without slope bias a
  // painted stripe can shadow itself at every step of the shadow grid.
  float texel = width / (float(tile.z) * shadowSpan.z);
  float slope = sqrt(max(0., 1. - nl * nl)) / max(.1, abs(nl));
  if (!wideFilter) return visibleFraction(tile, uv, texel * max(.8, sqrt(2.) * slope), 0.);
  float bias = texel * (.8 + 1.6 * slope);
  vec2 shift = vec2(1.25, -1.25) / float(tile.z);
  return .25 * (visibleFraction(tile, uv + vec3(shift.xx, 0.), bias, 0.)
              + visibleFraction(tile, uv + vec3(shift.xy, 0.), bias, 0.)
              + visibleFraction(tile, uv + vec3(shift.yx, 0.), bias, 0.)
              + visibleFraction(tile, uv + vec3(shift.yy, 0.), bias, 0.));
}

float skyVisibility(vec3 point, vec3 n, float transmission, bool shell) {
  if (skyFade.y <= 0.) return 1.;
  float weight = 1. - smoothstep(skyFade.x, skyFade.y, length(point - skyCentre));
  if (weight <= 0.) return 1.;
  float blocked = 0., available = 0., total = 0.;
  for (int i = 0; i < (shell ? SKY_SAMPLES : SKY_TAPS); ++i) {
    mat4 frame = skyFrame[i];
    float side = dot(n.xy, vec2(frame[0].w, frame[1].w));
    float top = abs(n.z) * frame[2].w;
    float w = mix(max(top + side, 0.), max(top - side, 0.), transmission);
    total += w;
    vec3 uv = (frame * vec4(point, 1.)).xyz * .5 + .5;
    float edge = max(abs(uv.x - .5), abs(uv.y - .5));
    if (edge >= .5 || uv.z <= 0. || uv.z >= 1. || w == 0.) continue;
    // A broad sky sample covers many incident directions. Fade the
    // contact over one texel instead of switching an entire sector off.
    float lit = visibleFraction(skyTile[i], uv, .4 * skyTexelDepth, skyTexelDepth);
    float sampleWeight = w * (1. - smoothstep(.4, .5, edge));
    available += sampleWeight;
    blocked += sampleWeight * (1. - lit);
  }
  // At a map edge the remaining views still measure shelter. Limit
  // compensation to 2x so a single direction can't black out the facade.
  return 1. - weight * min(.97, blocked / max(1.e-6, max(available, .5 * total)));
}

// Keep material detail from the capture only where its depth agrees with
// the visible world surface. Newly exposed points use the live lighting.
vec4 capturedLight(vec3 point) {
  vec3 rgb = vec3(0.);
  float sum = 0., confidence = 0.;
  vec2 size = vec2(textureSize(field, 0)) / vec2(grid);
  for (int i = 0; i < PANEL_COUNT; ++i) {
    vec3 q = lookup[i] * point;
    if (q.z <= max(abs(q.x), abs(q.y))) continue;
    vec2 uv = clamp((.5 + .5 * q.xy / q.z) * size - .5, vec2(0.), size - 1.);
    ivec2 tile = ivec2(i % grid.x, i / grid.x) * ivec2(size);
    // Compare before filtering. The average depth across a silhouette
    // can agree with a receiver that neither surface actually covers.
    float amount = 0.;
    for (int j = 0; j < 4; ++j) {
      ivec2 offset = ivec2(j & 1, j >> 1);
      vec2 f = mix(1. - fract(uv), fract(uv), vec2(offset));
      ivec2 cell = min(ivec2(uv) + offset, ivec2(size) - 1);
      vec4 lamp = texelFetch(field, tile + cell, 0);
      float w = f.x * f.y * (1. - smoothstep(.003, .015, abs(q.z * lamp.w - 1.)));
      rgb += w * lamp.rgb;
      amount += w;
    }
    sum += amount;
    confidence = max(confidence, amount);
  }
  return vec4(rgb / max(1e-6, sum), confidence);
}

// Approximate the lower hemisphere at a newly exposed opaque receiver
// with the coarse outgoing light of the fitted ground on its facing side.
vec3 groundBounce(vec3 point, vec3 n) {
  vec2 uv = .5 + (point.xy + n.xy) / groundSpan;
  if (any(greaterThan(abs(uv - .5), vec2(.5)))) return vec3(0.);
  float lod = log2(3. * float(textureSize(ground, 0).x) / groundSpan);
  vec4 light = textureLod(ground, uv, lod);
  float valid = smoothstep(-.5 * groundSpan, -.25 * groundSpan, light.a);
  return light.rgb * (.5 * (1. - n.z) * valid);
}

vec4 groundLight(vec3 point, vec3 ray, float range, vec3 n) {
  vec2 uv = .5 + point.xy / groundSpan;
  if (any(greaterThan(abs(uv - .5), vec2(.5)))) return vec4(0.);
  // Intersect neighbouring camera rays with the local tangent plane. A
  // difference across a blade silhouette would choose the wrong mip.
  vec2 span = 2. * range / (groundSpan * vec2(textureSize(surfaceDepth, 0)));
  vec3 plane = n / min(-.001, dot(ray, n));
  vec2 dx = (camera[0] - ray * dot(camera[0], plane)).xy * span.x;
  vec2 dy = (camera[1] - ray * dot(camera[1], plane)).xy * span.y;
  vec4 light = textureGrad(ground, uv, dx, dy);
  vec2 page = point.xy / pageGrid.x;
  vec2 border = min(page - groundClip.xy, groundClip.zw - page);
  float inset = min(border.x, border.y);
  if (inset > 0.) {
    // Match the footprint on sloped receivers. The fine pages have only
    // level zero. Hand grazing views back to the filtered outer chart.
    float inner = pageGrid.z - 2.;
    float gradient = sqrt(max(dot(dx, dx), dot(dy, dy))) * groundSpan * inner / pageGrid.x;
    vec2 offset = abs(page - travel.xy / pageGrid.x);
    float detail = smoothstep(0., .5, inset) * (1. - smoothstep(.9, 2.3, gradient));
    detail *= 1. - smoothstep(pageGrid.w - 1.5, pageGrid.w - .5, max(offset.x, offset.y));
    if (detail > 0.) {
      vec2 local = (fract(page) * inner + 1.) / pageGrid.z;
      vec2 fineUV = (mod(floor(page), pageGrid.y) + local) / pageGrid.y;
      vec4 fine = textureLod(fineGround, fineUV, 0.);
      light = mix(light, fine, detail);
    }
  }
  float dz = abs(light.a - point.z);
  return vec4(light.rgb, 1. - smoothstep(.015, .04, dz));
}

#include "travel_reflection.glsl"
#include "travel_water.glsl"

float pavementSpecular(vec3 n, vec3 view, float nl, float a2) {
  vec3 h = normalize(view + sun);
  vec3 fresnel = brdfFresnel(vec3(.04), 1., max(0., dot(view, h)));
  return brdfSpecular(fresnel, a2, nl, max(.001, dot(n, view)), max(0., dot(n, h))).r;
}

float backgroundWeight(int family, float distance, float occlusion) {
  if (family == 6) return shellBackground(distance, occlusion);
  float extent = family == 3 ? 1.5 * reach : reach;
  float fade = smoothstep(.9 * extent, extent, distance);
  if (family == 2 || family == 3) {
    // Keep an exposed bank through the overlap. Beyond the shaded chart
    // a hole in the depth samples must never reveal untextured soil.
    fade *= max(smoothstep(.75, 1., occlusion), fade);
  }
  return fade;
}

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec4 farSample = textureLod(backdrop, ndc * .5 + .5, 0.);
  colour = vec4(farSample.rgb, 1.);
  float z = texelFetch(surfaceDepth, pixel, 0).x;
  if (z >= 1.) return;
  float range = clipRange.x * clipRange.y / (clipRange.y - z * (clipRange.y - clipRange.x));
  vec3 ray = camera * vec3(ndc, 1.);
  vec3 rel = ray * range;
  vec3 point = rel + travel;
  vec4 face = texelFetch(shade, pixel, 0);
  int family = int(round(255. * face.a));
  vec3 emitted = vec3(0.);
  if (family >= 10) {
    emitted = emission[family - 10];
    family = 1;
  }
  bool pavement = family == 7;
  if (pavement) family = 3;
  bool glass = family == 9;
  if (glass) family = 6;
  float distance = length(point);
  float occlusion = range * farSample.a;
  if (family == 0) {
    colour.rgb = waterLight(colour.rgb, pixel, rel, distance, occlusion);
    // At small baselines keep the original reflection on matching
    // water. Hand over to the live mirror as its viewing angle changes.
    float baseline = length(travel) / max(.001, -rel.z);
    if (baseline < 2.) {
      vec4 source = capturedLight(point);
      colour.rgb = mix(colour.rgb, source.rgb, source.a * (1. - smoothstep(.5, 2., baseline)));
    }
    return;
  }
  bool shell = family == 6;
  float fade = backgroundWeight(family, distance, occlusion);
  if (shell) family = 1;
  if (family == 4) {
    // Match the magnification sphere used to select grass cells. Leave
    // nearer captured occluders in front of this extra band of geometry.
    float magnified = smoothstep(bladeMagnification, bladeMagnification + .25, distance / length(rel));
    fade = min(fade, 1. - magnified * (1. - smoothstep(1.2, 1.4, occlusion)));
    family = 1;
  }
  if (fade >= 1.) return;
  vec3 n = normalize(face.xyz * 2. - 1.);
  vec4 surface = texelFetch(paint, pixel, 0);
  float roughness = surface.a;
  if (pavement) surface.a = 0.;
  vec4 detail = vec4(0.);
  float grain = 1.;
  if (shell) {
    grain = 1. - smoothstep(.05, .25, length(travel) / max(.1, length(rel)));
  } else if (family >= 2) {
    detail = groundLight(point, ray, range, n);
    float baseline = length(travel) / max(length(rel), .1);
    grain = 1. - smoothstep(.15, .55, baseline);
  }
  // A reliable plan view supersedes the capture as parallax grows.
  bool useCapture = grain > 0. || (!shell && !pavement && detail.a < 1.);
  vec4 captured = useCapture ? capturedLight(point) : vec4(0.);
  if (shell) captured.a *= grain;
  vec3 sky = mix(unoccludedDiffuseSky(n), unoccludedDiffuseSky(-n), surface.a);
  if (family == 1) {
    captured.a *= smoothstep(.16, .35, dot(n, -normalize(point)));
    if (captured.a < 1.) {
      sky *= skyVisibility(eye + rel, n, surface.a, shell);
      if (surface.a == 0.) sky += groundBounce(point, n);
    }
  }
  float nl = dot(n, sun);
  float beam = mix(max(nl, 0.), max(-nl, 0.), surface.a);
  // Relief changes the shading normal, not the plane that receives the shadow.
  vec3 plane = normalize(cross(dFdx(rel), dFdy(rel)));
  if (dot(plane, n) < 0.) plane = -plane;
  vec3 direct = vec3(0.);
  if (beam > 0. && any(greaterThan(directSunRadiance, vec3(0.)))) {
    float lit = shell ? shellVisibility(eye + rel, dot(plane, n) > .9 ? plane : n)
                      : visibility(eye + rel, nl, pavement);
    direct = transmittedSun(eye + rel) * (lit * beam / kPi);
  }
  vec3 albedo = surface.rgb * surface.rgb;
  vec3 radiance = emitted + albedo * (sky + direct);
  float keep = captured.a * grain;
  float captureWeight = pavement ? keep : captured.a;
  float chartWeight = detail.a * (1. - keep);
#ifdef OUTSHINE_SPOTLIGHTS
  // Captured light and ground charts already include the local lamps.
  if (!glass && captureWeight < 1. && chartWeight < 1.) {
    vec3 view = normalize(-rel);
    vec3 diffuse;
    radiance += localSpotlightRadiance(eye + rel, n, view, dot(plane, n) > .9 ? plane : n,
      albedo, vec3(.04), pavement ? roughness : .8, max(.001, dot(n, view)), surface.a, 1., diffuse);
  }
#endif
  if (glass) {
    vec4 reflected = paneReflection(point, normalize(-rel), n);
    radiance = reflected.rgb + (1. - reflected.a) * radiance;
  }
  if (pavement && nl > 0.) {
    // Geometry fills gaps along road markings and kerbs. Only the chart
    // already contains the specular lobe seen from straight above.
    float alpha = roughness * roughness;
    float current = pavementSpecular(n, normalize(-rel), nl, alpha * alpha);
    float chart = pavementSpecular(n, vec3(0., 0., 1.), nl, alpha * alpha);
    radiance += direct * (kPi * current);
    detail.rgb = max(vec3(0.), detail.rgb + direct * (kPi * (current - chart)));
  }
  radiance = mix(radiance, captured.rgb, captureWeight);
  radiance = mix(radiance, detail.rgb, chartWeight);
  colour.rgb = mix(radiance, colour.rgb, fade);
}
