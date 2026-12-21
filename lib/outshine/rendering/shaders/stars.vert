#version 410 core
in vec2 origin;
in vec3 flux, leftX, rightX, lowY, highY;
uniform vec2 extent;
flat out vec2 first;
flat out vec3 irradiance, x0, x1, y0, y1;
void main() {
    vec2 corner = vec2(gl_VertexID & 1, gl_VertexID >> 1);
    gl_Position = vec4(2. * (origin + 6. * corner) / extent - 1., 0., 1.);
    first = origin;
    irradiance = flux;
    x0 = leftX;
    x1 = rightX;
    y0 = lowY;
    y1 = highY;
}
