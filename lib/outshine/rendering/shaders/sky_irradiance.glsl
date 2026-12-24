vec3 unoccludedDiffuseSky(vec3 n) {
  float x = n.x, y = n.y, z = n.z;
  return max(vec3(0.), .2820947918 * skyIrradiance[0] +
    .4886025119 * (y * skyIrradiance[1] + z * skyIrradiance[2] + x * skyIrradiance[3]) +
    1.092548431 * (x * y * skyIrradiance[4] + y * z * skyIrradiance[5] + x * z * skyIrradiance[7]) +
    .3153915653 * (3. * z * z - 1.) * skyIrradiance[6] +
    .5462742153 * (x * x - y * y) * skyIrradiance[8]);
}
