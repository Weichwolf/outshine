double rank(uint bits) {
    bits = (bits ^ (bits >> 16)) * 0x7feb352du;
    bits = (bits ^ (bits >> 15)) * 0x846ca68bu;
    return double(bits ^ (bits >> 16)) / 4294967296.0lf;
}

double column(uint key, uvec2 z, double weight, double w) {
    precise double value = weight * (1.0lf - w) * rank(key ^ z.x) + weight * w * rank(key ^ z.y);
    return value;
}

double pattern(dvec3 point, double spacing, uint key) {
    const uvec3 stepHash = uvec3(0x9e3779b9u, 0x85ebca6bu, 0xc2b2ae35u);
    precise dvec3 cell = point / spacing;
    uvec3 lo = uvec3(ivec3(floor(cell))) * stepHash;
    uvec3 hi = lo + stepHash;
    precise dvec3 t = cell - floor(cell);
    precise dvec3 w = t * t * (3.0lf - 2.0lf * t);
    uvec2 z = uvec2(lo.z, hi.z) ^ key;
    precise double left = column(lo.x ^ lo.y, z, (1.0lf - w.x) * (1.0lf - w.y), w.z)
                        + column(lo.x ^ hi.y, z, (1.0lf - w.x) * w.y, w.z);
    precise double right = column(hi.x ^ lo.y, z, w.x * (1.0lf - w.y), w.z)
                         + column(hi.x ^ hi.y, z, w.x * w.y, w.z);
    return left + right;
}
