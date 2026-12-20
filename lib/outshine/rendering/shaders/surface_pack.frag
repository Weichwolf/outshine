#version 410 core

uniform sampler2D sourceMap;
uniform int level;
uniform ivec2 origin;
uniform bool wrapped;
uniform bool byteInput;
uniform float normalized[256];
out vec4 colour;

void main() {
    ivec2 size = textureSize(sourceMap, level);
    ivec2 p = ivec2(gl_FragCoord.xy) - origin;
    p = wrapped ? (p + size) % size : clamp(p, ivec2(0), size - 1);
    colour = texelFetch(sourceMap, p, level);
    if (byteInput) {
        // Match correctly rounded byte / 255 even on reciprocal-multiply hardware.
        ivec4 i = ivec4(round(colour * 255.0));
        colour = vec4(normalized[i.r], normalized[i.g], normalized[i.b], normalized[i.a]);
    }
}
