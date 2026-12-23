#version 410 core
#extension GL_ARB_shader_storage_buffer_object : require
#extension GL_ARB_shading_language_420pack : require
layout(std430, binding=1) readonly buffer Coverage { uint rows[18]; };
uniform vec2 cellSize;
uniform ivec2 pad;
layout(location=0) out vec4 colour;

void main(){
    ivec2 cell = ivec2(gl_FragCoord.xy/cellSize);
    uint bits = 0u;
    for (int y=max(0,cell.y-pad.y); y<=min(17,cell.y+pad.y); ++y)
        bits |= rows[y];
    uint centre = 1u<<cell.x;
    uint columns = centre;
    for (int x=1; x<=pad.x; ++x)
        columns |= (centre<<x) | (centre>>x);
    if ((bits & columns)!=0u) discard;
    colour = vec4(0.);
    gl_FragDepth = 0.;
}
