float dielectricFresnel(float cosine, float iorRatio) {
  float nv = clamp(cosine, 0., 1.);
  float ct2 = 1. - (1. - nv * nv) / (iorRatio * iorRatio);
  if (ct2 <= 0.) return 1.;
  float nt = sqrt(ct2);
  float s = (nv - iorRatio * nt) / (nv + iorRatio * nt);
  float p = (iorRatio * nv - nt) / (iorRatio * nv + nt);
  return .5 * (s * s + p * p);
}

// Incoherent internal reflections between two air/glass interfaces.
float paneReflectance(float interfaceFresnel) {
  return 2. * interfaceFresnel / (1. + interfaceFresnel);
}
