float veilRampArea(float z, float start, float end) {
  float ramp = clamp((z - start) / (end - start), 0., 1.);
  return .5 * (end - start) * ramp * ramp + max(0., z - end);
}

float veilArea(float z) {
  z = clamp(z, 0., 1.);
  return veilRampArea(z, 0., .18) - veilRampArea(z, .58, 1.);
}

float veilMeanDensity(float start, float end) {
  float span = end - start;
  if (abs(span) < .001) {
    float mid = .5 * (start + end);
    return clamp(mid / .18, 0., 1.) - clamp((mid - .58) / .42, 0., 1.);
  }
  return clamp((veilArea(end) - veilArea(start)) / span, 0., 1.);
}

// Integrate the trapezoidal vertical profile along two chords of the curved ray.
float veilAltitude(vec3 parameters, float vertical, float curvature, float reach) {
  return parameters.x + parameters.y * reach * (vertical + reach * curvature);
}

float cloudVeilDepth(vec3 parameters, float eyeRadius, float vertical, float start, float end) {
  float curvature = (1. - vertical * vertical) / (2. * eyeRadius);
  float a = veilAltitude(parameters, vertical, curvature, start);
  float b = veilAltitude(parameters, vertical, curvature, .5 * (start + end));
  float c = veilAltitude(parameters, vertical, curvature, end);
  return parameters.z * .5 * (end - start) * (veilMeanDensity(a, b) + veilMeanDensity(b, c));
}
