uniform vec4 waterWaves[WATER_WAVE_COUNT];
uniform vec4 waterWaveFilter;  // Phase footprint fade start/end, grazing floor, inverse focal length.
uniform vec3 waterWhitecaps;    // Mean coverage, crest threshold, transition width.

float dielectricFresnel(float cosine, float iorRatio) {
  float nv = clamp(cosine, 0., 1.);
  float ct2 = 1. - (1. - nv * nv) / (iorRatio * iorRatio);
  if (ct2 <= 0.) return 1.;
  float nt = sqrt(ct2);
  float s = (nv - iorRatio * nt) / (nv + iorRatio * nt);
  float p = (iorRatio * nv - nt) / (iorRatio * nv + nt);
  return .5 * (s * s + p * p);
}

vec3 waveNormal(vec3 point, vec3 base, vec3 view, float amplitude, vec2 swell,
                out float unresolved, out float foam) {
  float incidence = max(abs(dot(base, view)), waterWaveFilter.z);
  vec3 normalOverIncidence = base / incidence;
  float pixelWidth = length(point-eye) * waterWaveFilter.w;
  vec2 gradient = vec2(0.);
  float variance = 0.;
  float lostVariance = 0.;
  float crest = 0., crestVariance = 0., crestResolved = 0.;
  bool whitecaps = !submergedView && waterWhitecaps.x > 0.;
  for (int i=0; i<waterWaves.length(); ++i) {
    vec4 wave = waterWaves[i];
    // Project the phase gradient onto the viewing plane along the water contact.
    vec3 projected = vec3(wave.xy, 0.) - normalOverIncidence * dot(wave.xy, view.xy);
    float pixelPhase = length(projected) * pixelWidth;
    float weight = 1. - smoothstep(waterWaveFilter.x, waterWaveFilter.y, pixelPhase);
    float phase = dot(wave.xy, point.xy) + wave.z;
    gradient += wave.xy * (wave.w * weight * cos(phase));
    float slopeVariance = dot(wave.xy, wave.xy) * wave.w * wave.w;
    variance += slopeVariance;
    lostVariance += (1. - weight * weight) * slopeVariance;
    if (whitecaps && i >= GRAVITY_WAVE_START) {
      crest += sqrt(slopeVariance) * weight * sin(phase);
      crestVariance += slopeVariance;
      crestResolved += slopeVariance * weight * weight;
    }
  }
  unresolved = variance > 0. ? amplitude * amplitude * lostVariance / variance : 0.;
  foam = 0.;
  if (crestVariance > 0.) {
    float resolved = crestResolved / crestVariance;
    float threshold = waterWhitecaps.y, width = waterWhitecaps.z;
    float bright = smoothstep(threshold-width, threshold+width, crest * amplitude);
    foam = mix(waterWhitecaps.x, bright, resolved) * amplitude * amplitude;
  }
  return normalize(base - sign(base.z) * vec3(amplitude * gradient + swell, 0.));
}
