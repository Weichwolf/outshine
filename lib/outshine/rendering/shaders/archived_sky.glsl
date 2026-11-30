vec2 archivedSkyUV(vec3 direction) {
  float longitude = dot(direction.xy, direction.xy) > 1.e-10
      ? atan(direction.y, direction.x) : 0.;
  return vec2(.5 - longitude / (2. * kPi),
              .5 + asin(clamp(direction.z, -1., 1.)) / kPi);
}

vec3 archivedSky(sampler2D radiance, vec3 direction) {
  return textureLod(radiance, archivedSkyUV(direction), 0.).rgb;
}
