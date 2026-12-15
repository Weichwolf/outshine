#version 410 core
#include "shadow_atlas.glsl"
uniform sampler2D sceneDepth, normals, albedo;
uniform mat4 lightProjection, camera;
uniform ivec3 tile;
uniform vec3 eye, forward, right, up;
uniform vec3 corner, axisU, axisV, floorRadiance;
uniform float height, bias;
out vec4 colour;

void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec2 uv = 2. * gl_FragCoord.xy / vec2(textureSize(sceneDepth, 0)) - 1.;
  float depth = texelFetch(sceneDepth, pixel, 0).a;
  vec3 p = depth * (forward + uv.x * right + uv.y * up) - corner;
  if (depth <= 0. || p.z <= 0. || p.z > height + .001) discard;
  vec2 size = vec2(length(axisU), length(axisV));
  vec2 pos = vec2(dot(p, axisU), dot(p, axisV)) / size;
  if (any(lessThan(pos, vec2(-.001))) || any(greaterThan(pos, size + .001))) discard;
  vec3 normal = normalize(texelFetch(normals, pixel, 0).rgb * 2. - 1.);
  if (normal.z > .999) discard;
  const ivec2 grid = ivec2(16, 8);
  float area = size.x * size.y / float(grid.x * grid.y);
  float factor = 0.;
  for (int y = 0; y < grid.y; ++y) {
    for (int x = 0; x < grid.x; ++x) {
      vec2 st = (vec2(x, y) + .5) / vec2(grid);
      vec3 patchPoint = st.x * axisU + st.y * axisV;
      vec3 world = eye + corner + patchPoint;
      vec3 light = (lightProjection * vec4(world, 1.)).xyz * .5 + .5;
      if (any(lessThan(light, vec3(0.))) || any(greaterThanEqual(light, vec3(1.)))) continue;
      if (shadowDepthAt(tile, light.xy) < light.z - bias) continue;
      // Already visible floor patches participate in the screen gather.
      vec4 clip = camera * vec4(world, 1.);
      vec2 at = .5 + .5 * clip.xy / clip.w;
      if (clip.w > 0. && all(greaterThanEqual(at, vec2(0.))) && all(lessThan(at, vec2(1.)))) {
        ivec2 q = ivec2(at * vec2(textureSize(sceneDepth, 0)));
        if (texelFetch(sceneDepth, q, 0).a >= clip.w - .02) continue;
      }
      vec3 delta = patchPoint - p;
      float d2 = dot(delta, delta);
      // Lambertian form factor, bounded by the projected area of a disk.
      float solid = area / (3.14159265 * d2 + area);
      factor += solid * p.z * max(0., dot(delta, normal)) / d2;
    }
  }
  colour = vec4(floorRadiance * min(1., factor) * texelFetch(albedo, pixel, 0).rgb, 0.);
}
