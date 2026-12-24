#version 410 core

uniform sampler2D canopy;
uniform int pad;
uniform ivec2 offset[8 * STEPS];
uniform vec4 weights[8 * STEPS];
uniform float scale[STEPS];
out float sky;

void main() {
    ivec2 p = ivec2(gl_FragCoord.xy) + pad;
    float height = texelFetch(canopy, p, 0).r;
    precise float total = 0.;
    for (int i = 0; i < 8; ++i) {
        precise float horizon = 0.;
        for (int j = 0; j < STEPS; ++j) {
            int k = i * STEPS + j;
            ivec2 q = p + offset[k];
            vec4 w = weights[k];
            precise float a = w.x * texelFetch(canopy, q, 0).r + w.y * texelFetchOffset(canopy, q, 0, ivec2(1, 0)).r;
            precise float b = w.x * texelFetchOffset(canopy, q, 0, ivec2(0, 1)).r
                            + w.y * texelFetchOffset(canopy, q, 0, ivec2(1, 1)).r;
            precise float rise = (w.z * a + w.w * b) - height;
            horizon = max(horizon, rise * scale[j]);
        }
        total += 1. / (1. + horizon * horizon);
    }
    sky = total * 0.125;
}
