uniform int cloudKind;
uniform vec4 cloudLayers[3];
uniform vec2 cloudOriginKm;
uniform vec3 cloudOvercastMix;
uniform sampler3D cloudNoise;

const float kReferenceSkyScale = 2.5 / 1.2;

int cloudBandCount() { return cloudKind == 3 ? 3 : 1; }

vec2 cloudSphere(float radius, float vertical, float boundary) {
  float b = radius * vertical;
  float discriminant = b*b + (boundary-radius)*(boundary+radius);
  if (discriminant < 0.) return vec2(1., -1.);
  float root = sqrt(discriminant);
  return vec2(-b-root, -b+root);
}

vec4 cloudSpans(Medium air, float radius, float vertical, vec4 layer) {
  vec2 span = cloudSphere(radius, vertical, air.BottomRadiusKm + layer.y);
  vec2 inner = cloudSphere(radius, vertical, air.BottomRadiusKm + layer.x);
  span.x = max(span.x, 0.);
  vec2 ground = cloudSphere(radius, vertical, air.BottomRadiusKm);
  if (ground.y >= ground.x && ground.x >= 0.) span.y = min(span.y, ground.x);
  if (inner.y <= max(span.x, inner.x)) return vec4(span, 1., -1.);
  vec2 nearSpan = vec2(span.x, min(span.y, inner.x));
  vec2 farSpan = vec2(max(span.x, inner.y), span.y);
  if (nearSpan.y <= nearSpan.x) return vec4(farSpan, 1., -1.);
  return vec4(nearSpan, cloudKind == 3 ? farSpan : vec2(1., -1.));
}

float cloudAltitude(float base, float radius, float vertical, float distance) {
  float delta = distance * (2. * radius * vertical + distance);
  return radius - base + delta / (sqrt(radius*radius+delta) + radius);
}

float cloudDensity(vec2 position, float altitude, int band) {
  vec4 layer = cloudLayers[band];
  float z = (altitude - layer.x) / (layer.y - layer.x);
  float profile = smoothstep(0., .18, z) * (1. - smoothstep(.58, 1., z));
  vec2 p = cloudOriginKm + position;
  float weather = textureLod(cloudNoise, vec3(p / 48., .29 + .27 * float(band)), 0.).r;
  float shape = textureLod(cloudNoise, vec3(p / 12., altitude / 3.7), 0.).g - .5;
  float erosion = textureLod(cloudNoise, vec3(p / 4.7, altitude / 2.2), 0.).b - .5;
  float brokenEdge = weather + .54*shape + .18*erosion - layer.z - .20*z*z;
  float deckEdge = weather + .24*shape + .065*erosion - layer.z;
  float broken = smoothstep(-.01, .125, brokenEdge);
  float deck = mix(.32, .96, smoothstep(-.04, .18, deckEdge));
  return profile * mix(broken, deck, cloudOvercastMix[band]);
}

float cloudLightVertical(float radius, vec3 source, vec2 position) {
  return clamp(source.z + dot(position, source.xy) / radius, -1., 1.);
}

float cloudSpanDepth(Medium air, float radius, vec3 sun, vec2 start,
                     float vertical, vec2 span, int band, int steps) {
  float lengthKm = max(0., span.y-span.x);
  if (lengthKm == 0.) return 0.;
  float stride = lengthKm / float(steps);
  float depth = 0.;
  for (int i=0; i<steps; ++i) {
    float distance = span.x + (float(i)+.5)*stride;
    float altitude = cloudAltitude(air.BottomRadiusKm, radius, vertical, distance);
    depth += cloudDensity(start+distance*sun.xy, altitude, band);
  }
  return depth*stride*cloudLayers[band].w;
}

float cloudBandTransmission(Medium air, float radius, vec3 sun, vec2 start,
                            float vertical, int band, int steps) {
  vec4 layer = cloudLayers[band];
  if (layer.w <= 0.) return 1.;
  vec4 spans = cloudSpans(air, radius, vertical, layer);
  float depth = cloudSpanDepth(air, radius, sun, start, vertical, spans.xy, band, steps);
  depth += cloudSpanDepth(air, radius, sun, start, vertical, spans.zw, band, steps);
  return exp(-depth);
}

vec3 cloudSunBands(Medium air, float radius, vec3 sun, vec2 start, int steps) {
  float vertical = cloudLightVertical(radius, sun, start);
  if (mediumGroundReach(air, radius, vertical) >= 0.) return vec3(0.);
  vec3 transmission = vec3(1.);
  for (int band=0; band<cloudBandCount(); ++band)
    transmission[band] = cloudBandTransmission(air, radius, sun, start, vertical, band, steps);
  return transmission;
}

// Henyey–Greenstein relative to isotropic scattering.
float cloudPhase(float scatterCos, float asymmetry) {
  float term = 1. + asymmetry*asymmetry - 2.*asymmetry*scatterCos;
  return (1. - asymmetry*asymmetry) / (term*sqrt(term));
}

vec3 cloudBandRadiance(Medium air, float radius, vec3 dir, vec3 sun, vec3 sky,
                       sampler2D transmittance, sampler2D multiScatter,
                       vec2 span, int band, out float opacity) {
  opacity = 0.;
  if (span.y <= span.x) return sky;
  int steps = int(clamp(ceil((span.y-span.x)/.14), 8., 48.));
  float stride = (span.y-span.x)/float(steps);
  float transmission = 1.;
  vec3 light = vec3(0.);
  float scatterCos = clamp(dot(dir, sun), -1., 1.);
  float singleScatter = .48*mix(cloudPhase(scatterCos, -.24),
                                cloudPhase(scatterCos, .70), .35);
  float roofRadius = air.BottomRadiusKm + cloudLayers[band].y;
  vec2 cloudPosition = .5 * (span.x + span.y) * dir.xy;
  float vertical = cloudLightVertical(roofRadius, sun, cloudPosition);
  MediumLook roofLight = MediumLook(roofRadius, vertical);
  vec3 topLight = vec3(0.);
  if (mediumGroundReach(air, roofRadius, vertical) < 0.)
    topLight = textureLod(transmittance,
        mediumTransmittanceUv(air, roofLight, textureSize(transmittance, 0)), 0.).rgb;
  // Other bands shade this interval at its midpoint. The current band varies
  // its self-shadow along the interval.
  float otherTransmission = 1.;
  if (cloudKind == 3) {
    float middle = .5 * (span.x + span.y);
    float middleRadius = air.BottomRadiusKm + cloudAltitude(air.BottomRadiusKm, radius, dir.z, middle);
    float middleVertical = cloudLightVertical(middleRadius, sun, cloudPosition);
    for (int other=0; other<cloudBandCount(); ++other) {
      if (other != band)
        otherTransmission *= cloudBandTransmission(air, middleRadius, sun, cloudPosition, middleVertical, other, 8);
    }
  }
  vec3 incident = topLight * otherTransmission;
  ivec2 size = textureSize(multiScatter, 0);
  MediumUv ambientUv = multiScatterSample(air, roofLight,
      MediumLutSize(float(size.x), float(size.y)), kMediumGroundLiftKm);
  vec3 skyMean = textureLod(multiScatter, vec2(ambientUv.U, ambientUv.V), 0.).rgb;
  // Convert slant optical depth to vertical transport depth. The forward
  // scattering factor represents a conservative cloud with asymmetry 0.85.
  float cosine = max(0., vertical);
  float transportDepth = -.15 * cosine * log(max(1.e-10, otherTransmission));
  float redistributed = (1. - otherTransmission) / (1. + .75 * transportDepth);
  // Use hemispheric redistribution for the diffuse flux from the other bands.
  vec3 ambient = kReferenceSkyScale *
      (skyMean + topLight * (cosine * (otherTransmission + 2.*redistributed) / (4. * OUTSHINE_PI)));
  for (int i=0; i<steps && transmission>.003; ++i) {
    float distance = span.x+(float(i)+.5)*stride;
    float altitude = cloudAltitude(air.BottomRadiusKm, radius, dir.z, distance);
    vec2 p = distance * dir.xy;
    float density = cloudDensity(p, altitude, band);
    if (density <= .001) continue;
    float sampleRadius = air.BottomRadiusKm + altitude;
    float sampleVertical = cloudLightVertical(sampleRadius, sun, p);
    float sunlight = mediumGroundReach(air, sampleRadius, sampleVertical) >= 0. ? 0. :
        cloudBandTransmission(air, sampleRadius, sun, p, sampleVertical, band, 5);
    vec3 colour = ambient + incident*(singleScatter*sunlight+.23*sqrt(sunlight));
    float stepT = exp(-density*cloudLayers[band].w*stride);
    light += transmission*(1.-stepT)*colour;
    transmission *= stepT;
  }
  opacity = 1.-transmission;
  vec3 foreground = segmentTransmission(transmittance, air, radius, dir.z, span.x);
  float distant = 1.-smoothstep(48., 95., span.x);
  return sky + distant*foreground*(light - opacity*sky);
}

vec3 cloudRadiance(Medium air, float radius, vec3 dir, vec3 sun, vec3 sky,
                   sampler2D transmittance, sampler2D multiScatter, out float opacity) {
  opacity = 0.;
  if (cloudKind != 3) {
    vec2 span = cloudSpans(air, radius, dir.z, cloudLayers[0]).xy;
    span.y = min(span.y, 95.);
    return cloudBandRadiance(air, radius, dir, sun, sky, transmittance, multiScatter, span, 0, opacity);
  }
  vec2 spans[6];
  for (int band=0; band<3; ++band) {
    vec4 pair = cloudLayers[band].w > 0. ? cloudSpans(air, radius, dir.z, cloudLayers[band])
                                       : vec4(1., -1., 1., -1.);
    spans[2*band] = vec2(pair.x, min(pair.y, 95.));
    spans[2*band+1] = vec2(pair.z, min(pair.w, 95.));
  }
  for (int layer=0; layer<6; ++layer) {
    int farthest = -1;
    float distance = -1.;
    for (int i=0; i<6; ++i) {
      if (spans[i].y > spans[i].x && spans[i].x > distance) {
        farthest = i;
        distance = spans[i].x;
      }
    }
    if (farthest < 0) break;
    float bandOpacity;
    sky = cloudBandRadiance(air, radius, dir, sun, sky, transmittance, multiScatter,
                            spans[farthest], farthest/2, bandOpacity);
    spans[farthest].y = -1.;
    opacity += (1. - opacity) * bandOpacity;
  }
  return sky;
}
