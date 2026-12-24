#version 410 core

in ivec3 tile;
uniform sampler2D field;
uniform mat3 panel[PANEL_COUNT];
uniform mat3 camera;
uniform vec3 delta;
uniform float angleScale, nearClip;
uniform ivec2 grid;
uniform int side;

flat out vec4 sampleData;
flat out vec2 centre;
flat out float diameter;

void main() {
  ivec2 size = textureSize(field, 0) / grid;
  ivec2 pixel = tile.xy + ivec2(gl_VertexID % side, gl_VertexID / side);
  ivec2 origin = ivec2(tile.z % grid.x, tile.z / grid.x) * size;
  vec4 samplePoint = texelFetch(field, pixel + origin, 0);
  vec2 ndc = (vec2(pixel) + .5) / vec2(size) * 2. - 1.;
  vec3 ray = panel[tile.z] * vec3(ndc, 1.);
  // Keep the whole point scaled by inverse depth through projection.
  vec3 p = camera * (ray - delta * samplePoint.w);
  gl_Position = vec4(p.xy, p.z - 2. * nearClip * samplePoint.w, p.z);
  sampleData = vec4(samplePoint.rgb, samplePoint.w / max(1.e-6, p.z));
#ifdef GATHER
  centre = vec2(size) * (.5 + .5 * p.xy / max(1.e-6, p.z));
  diameter = clamp(angleScale / max(1.e-6, p.z), .7, 3.);
#ifdef BACKDROP
  gl_PointSize = 2.;
#else
  gl_PointSize = ceil(2.2 * diameter);
#endif
#else
  gl_PointSize = 1.;
#endif
}
