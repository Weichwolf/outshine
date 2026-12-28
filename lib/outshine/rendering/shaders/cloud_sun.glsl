uniform vec3 sun;
uniform vec3 directSunRadiance;
uniform sampler2D cloudSunMap;
uniform float cloudSunMapScale;
uniform vec2 cloudSunMapBounds[3];
uniform int cloudSunMapBands;
uniform vec3 cloudSunMapOrigin;

vec3 transmittedSun(vec3 point) {
  vec3 directSun = directSunRadiance;
  if (cloudSunMapScale > 0. && cloudSunMapBands > 0) {
    vec3 offset = point - cloudSunMapOrigin;
    vec2 projected = offset.xy - offset.z * sun.xy / max(sun.z, .01);
    vec3 transmission = textureLod(cloudSunMap, projected * cloudSunMapScale + .5, 0.).rgb;
    for (int band=0; band<cloudSunMapBands; ++band) {
      vec2 bounds = cloudSunMapBounds[band];
      if (point.z >= bounds.y) continue;
      if (cloudSunMapBands == 1 || point.z <= bounds.x)
        directSun *= transmission[band];
      else {
        float remaining = (bounds.y - point.z) / (bounds.y - bounds.x);
        directSun *= pow(max(1.e-30, transmission[band]), remaining);
      }
    }
  }
  return directSun;
}
