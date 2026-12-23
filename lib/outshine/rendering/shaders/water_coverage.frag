#version 410 core
#extension GL_ARB_shader_storage_buffer_object : require
#extension GL_ARB_shading_language_420pack : require
in vec3 point;
uniform mat4 viewProjection;
uniform vec4 plane;
layout(std430, binding=0) buffer Coverage { uint rows[18*1024]; };

void main(){
    // Project the same receiver as reflectedSurface, before wave displacement.
    vec3 receiver = point - 2.*dot(plane,vec4(point,1.))*plane.xyz;
    vec4 p = viewProjection*vec4(receiver,1.);
    if (p.w<=0.) return;
    vec2 uv = clamp(.5+.5*p.xy/p.w,0.,1.);
    ivec2 cell = min(ivec2(uv*vec2(32,18)),ivec2(31,17));
    // Spread fragments across 32 x 32 words per row. A single atomic
    // destination serializes entire stretches of open water.
    ivec2 lane = ivec2(gl_FragCoord.xy) & 31;
    atomicOr(rows[cell.y*1024+lane.y*32+lane.x],1u<<cell.x);
}
