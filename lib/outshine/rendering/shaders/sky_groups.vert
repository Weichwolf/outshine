#version 410 core
#extension GL_ARB_shader_storage_buffer_object : require
#extension GL_ARB_shading_language_420pack : require
layout(std430,binding=1) readonly buffer Instances { float instances[]; };
layout(std430,binding=2) readonly buffer Visible { uvec2 groups[]; };
layout(std430,binding=4) readonly buffer Positions { float xyz[]; };
layout(std430,binding=5) readonly buffer Faces { uint indices[]; };
uniform mat4 viewProjection;
out vec3 point;
void main() {
    uvec2 entry = groups[gl_InstanceID];
    uint base = entry.x;
    // Repeat the last corner to pad an incomplete group with degenerate faces.
    uint index = min(entry.y + uint(gl_VertexID), uint(indices.length()-1));
    uint i = indices[index] * 3u;
    float angle = instances[base+3u], scale = instances[base+4u];
    float c = cos(angle), s = sin(angle);
    vec2 p = vec2(xyz[i],xyz[i+1u])*scale;
    point.xy = vec2(c*p.x-s*p.y,s*p.x+c*p.y) + vec2(instances[base],instances[base+1u]);
    // Match the single rounding of the instanced height transform.
    point.z = fma(xyz[i+2u],scale,instances[base+2u]);
    gl_Position=viewProjection*vec4(point,1.);
}
