// One invocation owns the four quarters of one woodland texel. Combine
// species only after reducing the gaps and reflected floor of each group.
layout(local_size_x = 16, local_size_y = 8) in;
layout(std430, binding = 0) readonly buffer Labels { uint pairs[]; };
#ifdef HORIZON
layout(std430, binding = 1) buffer Colour { uint pixels[]; };
layout(std430, binding = 2) writeonly buffer Profile { uint profiles[]; };
uniform dvec4 oldConifer, oldBroadleaf;
uniform double lumaScale;
#else
layout(std430, binding = 1) readonly buffer Depth { double depth[]; };
layout(std430, binding = 2) readonly buffer Support { float support[]; };
layout(std430, binding = 5) readonly buffer Transfer { double transfer[]; };
layout(std430, binding = 6) writeonly buffer Projection { float sums[]; };
#endif
layout(std430, binding = 3) readonly buffer Ground { vec4 nodes[]; };
layout(std430, binding = 4) readonly buffer Paths { float paths[]; };
uniform ivec2 dims, terrainSize, pathSize, codes;
uniform dvec2 ratios, crownLight;
uniform dvec4 conifer, broadleaf, shrub, moss;
uniform dvec3 luma;
uniform double mossScale, stockedDepth;
uniform float shrubPrior, mossPrior, grassRoughness;
uniform vec4 soil;

// GLSL exp only accepts single precision. Reduce to half a binary
// exponent and sum the Taylor series in double precision.
double transmission(double x) {
    if (x >= 40.0lf) return 0.0lf;
    int n = int(round(x * 1.4426950408889634lf));
    double r = double(n) * 0.6931471805599453lf - x;
    double value = 1.0lf;
    for (int j = 13; j > 0; --j) value = 1.0lf + value * r / double(j);
    return ldexp(value, -n);
}

int address(ivec2 q, ivec2 size, out vec2 w) {
    precise dvec2 pos = (dvec2(q) + 0.5lf) * (dvec2(size - 1) / dvec2(2 * dims));
    ivec2 base = ivec2(pos);
    w = vec2(pos - dvec2(base));
    return base.y * size.x + base.x;
}

float pathAt(ivec2 q) {
    vec2 w;
    int i = address(q, pathSize, w);
    precise float a = (1.-w.x) * paths[i] + w.x * paths[i+1];
    i += pathSize.x;
    precise float b = (1.-w.x) * paths[i] + w.x * paths[i+1];
    precise float ray = (1.-w.y) * a + w.y * b;
    return ray;
}

vec4 interpolate(int i, vec2 w) {
    precise vec4 a = (1.-w.x) * nodes[i] + w.x * nodes[i+2];
    i += 2 * terrainSize.x;
    precise vec4 b = (1.-w.x) * nodes[i] + w.x * nodes[i+2];
    precise vec4 field = (1.-w.y) * a + w.y * b;
    return field;
}

dvec4 floorAt(ivec2 q, float density) {
    vec2 w;
    int i = 2 * address(q, terrainSize, w);
    vec4 sward = interpolate(i, w);
    float gap = 1. - sward.a;
    precise vec4 base = gap > 1.e-6 ? vec4(dvec4(interpolate(i+1, w)) / double(gap)) : soil;
    double squared = double(base.a) * double(base.a);
    base.a = float(squared * squared);
    double cover = double(density * mossPrior) * mossScale;
    base = vec4(dvec4(base) + cover * (moss - dvec4(base)));
    sward.a *= grassRoughness;
    precise vec4 layer = base * gap + sward;
    return dvec4(layer) + double(density * shrubPrior) * (shrub - dvec4(layer));
}

#ifdef HORIZON
uint encode(dvec4 values) {
    uvec4 v = uvec4(roundEven(clamp(values, 0.0lf, 255.0lf)));
    return v.r | (v.g << 8) | (v.b << 16) | (v.a << 24);
}
#endif

void main() {
    ivec2 p = ivec2(gl_GlobalInvocationID.xy);
    if (any(greaterThanEqual(p, dims))) return;
    int pixel = p.y * dims.x + p.x;
#ifdef HORIZON
    const double share = 1.0lf;
    precise dvec4 delta = dvec4(0), profile = dvec4(0);
#else
    double share = transfer[pixel];
    precise vec4 optical = vec4(0.), profile = vec4(0.);
    precise float alpha = 0.;
#endif
    for (int species = 0; species < 2; ++species) {
        precise double visible = 0.0lf, vertical = 0.0lf, count = 0.0lf;
        precise dvec4 reflected = dvec4(0);
        for (int j = 0; j < 4; ++j) {
            ivec2 q = 2 * p + ivec2(j % 2, j / 2);
            int i = q.y * 2 * dims.x + q.x;
            uint pair = pairs[i / 2] >> (16 * (i % 2));
            if (int(pair & 255u) != codes[species]) continue;
            precise float density = float(double((pair >> 8) & 255u) / 255.0lf);
            precise double residual = double(density) * stockedDepth * share;
#ifdef HORIZON
            residual *= ratios[species];
#else
            residual = (double(1. - support[i]) * residual + double(support[i]) * depth[i]) * ratios[species];
#endif
            double gap = 1.0lf - (1.0lf - transmission(residual * double(pathAt(q))));
            reflected += floorAt(q, density) * gap;
            visible += gap;
            vertical += residual < 1.e-7lf ? residual * (1.0lf - 0.5lf * residual) : 1.0lf - transmission(residual);
            count += 1.0lf;
        }
        if (count == 0.0lf) continue;
        double canopy = 1.0lf - visible / count;
        double weight = (1.0lf - canopy) * share;
        double amount = canopy + weight;
        dvec4 ground = visible > 0.0lf ? reflected / visible : dvec4(0);
        dvec4 crown = species == 0 ? conifer : broadleaf;
        precise dvec4 mixture = canopy * crown + weight * ground;
        mixture.a = amount > 0.0lf ? amount * sqrt(sqrt(mixture.a / amount)) : 0.0lf;
        double area = count * 0.25lf;
#ifdef HORIZON
        delta += area * (mixture - (species == 0 ? oldConifer : oldBroadleaf));
        profile += area * dvec4(vertical / count, canopy * crownLight[species],
                                weight * dot(ground.rgb, luma), 1.0lf);
#else
        alpha = float(double(alpha) + area * amount);
        optical = vec4(dvec4(optical) + (255.0lf * area) * mixture);
        profile = vec4(dvec4(profile) + area * dvec4(vertical / count, canopy * crownLight[species],
                                                       weight * dot(ground.rgb, luma), 1.0lf));
#endif
    }
#ifdef HORIZON
    uint rgba = pixels[pixel];
    dvec4 base = dvec4((uvec4(rgba) >> uvec4(0, 8, 16, 24)) & 255u);
    pixels[pixel] = encode(base + 255.0lf * delta);
    profiles[pixel] = encode(255.0lf * profile * dvec4(1, lumaScale, lumaScale, 1));
#else
    sums[9*pixel] = alpha;
    for (int j = 0; j < 4; ++j) {
        sums[9*pixel+1+j] = optical[j];
        sums[9*pixel+5+j] = profile[j];
    }
#endif
}
