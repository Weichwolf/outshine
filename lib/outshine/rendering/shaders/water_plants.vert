#version 410 core
in vec3 point, normal, anchor, sun;
in float scale;
in vec2 turn;
uniform vec3 right, up, forward, extinction, diffuse, beam, scatter, albedo;
uniform float air, indexSquared, ambient, weight;
uniform vec2 rangeFade, depthFade;
out vec4 radiance, sunlight, scattered;
out vec3 receiver;

void main() {
    vec2 xy = mat2(turn, vec2(-turn.y, turn.x)) * point.xy;
    vec3 p = anchor + scale * vec3(xy, point.z);
    float depth = max(0., -air - p.z);
    float radius = length(p.xy);
    // Solve the flat-interface Snell equation in eye-relative metres.
    float k = indexSquared - 1.;
    float t = max(0., radius - depth / sqrt(k)) / air;
    for (int i = 0; i < 8; ++i) {
        float d = sqrt(indexSquared + k*t*t);
        t -= ((air + depth/d)*t - radius) / (air + depth*indexSquared/(d*d*d));
    }
    vec3 delta = vec3(p.xy * (air*t/max(radius, 1.e-12)), -air);
    float w = dot(forward, delta);
    float path = length(vec2(radius - air*t, depth));
    gl_Position = vec4(dot(right, delta), dot(up, delta), w * (1. - 2./(1. + path*.5)), w);
    receiver = vec3(p.xy, depth);

    float opacity = 1. - smoothstep(rangeFade.x, rangeFade.y, air*t);
    if (weight >= 0.)
        opacity *= weight * (1. - smoothstep(depthFade.x, depthFade.y, depth));
    vec3 optical = path * extinction;
    vec3 loss = optical + depth * diffuse;
    vec3 through = exp(-loss);
    vec3 mean = mix((1. - through) / max(loss, vec3(1.e-4)), sqrt(through),
                    lessThan(loss, vec3(1.e-4)));
    float cosine = .7 * abs(dot(normal, sun)) + .12;
    radiance = vec4(albedo * through * ambient, opacity);
    sunlight = vec4(albedo * through * beam * cosine, cosine);
    scattered = vec4(scatter * optical * mean, 0.);
}
