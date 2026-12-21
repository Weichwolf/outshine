#version 410 core
uniform vec2 extent;
uniform float focal;
flat in vec2 first;
flat in vec3 irradiance, x0, x1, y0, y1;
out vec3 radiance;

// Split a pixel into two unit right triangles. Each determinant has
// magnitude focal. Avoid subtracting nearly equal corner angles in float.
float solidAngle(vec3 a, vec3 b, vec3 c) {
    float la = length(a), lb = length(b), lc = length(c);
    return 2. * atan(focal, la*lb*lc + dot(a,b)*lc + dot(b,c)*la + dot(c,a)*lb);
}
void main() {
    ivec2 index = ivec2(gl_FragCoord.xy - first);
    float wx = index.x < 3 ? x0[index.x] : x1[index.x - 3];
    float wy = index.y < 3 ? y0[index.y] : y1[index.y - 3];
    vec3 a = vec3(floor(gl_FragCoord.xy) - .5 * extent, focal);
    vec3 b = a + vec3(1., 0., 0.);
    vec3 c = a + vec3(0., 1., 0.);
    float area = solidAngle(a, b, c) + solidAngle(b, c, a + vec3(1., 1., 0.));
    radiance = irradiance * (wx * wy / area);
}
