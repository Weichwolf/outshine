uniform vec3 right, up, forward, extinction, diffuse, beam, scatter;
uniform float air, indexSquared, ambient, weight;
uniform vec2 rangeFade, depthFade;
out vec4 radiance, sunlight, scattered;
out vec3 receiver;

void projectReceiver(vec3 p, vec2 localXY, vec3 albedo, float cosine, bool textured) {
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
    receiver = vec3(localXY, depth);

    float opacity = 1. - smoothstep(rangeFade.x, rangeFade.y, air*t);
    if (weight >= 0.)
        opacity *= weight * (1. - smoothstep(depthFade.x, depthFade.y, depth));
    vec3 optical = path * extinction;
    vec3 loss = optical + depth * diffuse;
    vec3 through = exp(-loss);
    vec3 mean = mix((1. - through) / max(loss, vec3(1.e-4)), sqrt(through),
                    lessThan(loss, vec3(1.e-4)));
    radiance = vec4(albedo * through * ambient, opacity);
    sunlight = vec4(albedo * through * beam * (textured ? 1. : cosine), cosine);
    scattered = vec4(scatter * optical * mean, 0.);
}
