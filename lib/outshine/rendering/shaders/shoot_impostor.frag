#version 410 core

uniform sampler2D stamp;
uniform vec4 material;
uniform float family;
uniform mat4 viewProjection;
in vec2 uv;
flat in mat3 frame;
flat in float radius;
layout(location=0) out vec4 paint;
layout(location=1) out vec4 shade;

void main() {
  vec4 texel = textureLod(stamp, uv, 0.);
  if (texel.a == 0.) discard;
  vec3 data = 2. * texel.rgb - 1.;
  vec3 n = frame * vec3(data.xy, sqrt(max(0., 1. - dot(data.xy, data.xy))));
  // Write the sampled plant depth so neighbouring blades can interleave.
  vec4 shift = viewProjection * vec4(frame[2] * (data.z * radius), 0.);
  float z = gl_FragCoord.z * 2. - 1.;
  gl_FragDepth = .5 + .5 * (z + shift.z * gl_FragCoord.w) / (1. + shift.w * gl_FragCoord.w);
  paint = vec4(sqrt(material.rgb), material.a);
  shade = vec4(normalize(n) * .5 + .5, family / 255.);
}
