"""Shared full-screen triangle for offscreen passes."""

SCREEN = """#version 410 core
out vec2 ndc;
void main(){ndc=vec2((gl_VertexID<<1)&2,gl_VertexID&2)*2.-1.;gl_Position=vec4(ndc,0.,1.);}
"""


def display_size(size, *, resident):
    """The foreground uses 3:2 area sampling in motion and 2:1 for a still."""
    w, h = size
    return (w * 2 // 3, h * 2 // 3) if resident else (w // 2, h // 2)
