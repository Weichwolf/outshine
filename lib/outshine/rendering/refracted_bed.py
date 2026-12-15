"""World-anchored substrate appearance for the shared water aperture pass."""

from dataclasses import dataclass
from functools import cache

import numpy as np

from outshine.materials.aeolian_sand import SAND_BED_BLENDS
from outshine.materials.detail_coordinates import WARP_METRES, WAVE_STRETCH, WAVES
from outshine.materials.evaporite_mat import EVAPORITE_MAT_BED
from outshine.materials.ground_detail import (
    SURFACE_DETAIL,
    surface_detail_scale,
    surface_detail_tint,
)
from outshine.materials.palette import GROUND_BLENDS, WATER_IOR, surface_properties
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.terrain.granodiorite import ROCK_MATERIAL
from outshine.water.bed_outcrops import OUTCROP_BED_MATERIAL
from outshine.water.optics import BED_MATERIAL
from outshine.water.rock_bed import LAKESHORE_FILM_ROCK, ROCK_BED_MATERIAL
from outshine.water.shingle_bed import SHINGLE_BED
from outshine.water.shore_substrate import MINERAL_BED_BLENDS
from outshine.water.surveyed_reef import REEF_BED_MATERIALS

BED_SURFACES = frozenset(
    (
        BED_MATERIAL,
        EVAPORITE_MAT_BED,
        MATTE_BED,
        OUTCROP_BED_MATERIAL,
        ROCK_BED_MATERIAL,
        LAKESHORE_FILM_ROCK,
        ROCK_MATERIAL,
        SHINGLE_BED,
        *REEF_BED_MATERIALS,
        *SAND_BED_BLENDS,
        *MINERAL_BED_BLENDS,
    )
)


@dataclass(frozen=True)
class BedLayer:
    recipe: str
    scale: tuple[float, float, float]
    colour: tuple[float, float, float]
    tint: tuple[float, float, float]


@dataclass(frozen=True)
class BedAppearance:
    level: float
    base: BedLayer
    cover: BedLayer | None


@cache
def bed_layer(name):
    material, colour, _ = surface_properties(name)
    recipe = SURFACE_DETAIL[material]
    return BedLayer(
        recipe,
        surface_detail_scale(recipe, material),
        colour,
        surface_detail_tint(recipe, material) or (1.0, 1.0, 1.0),
    )


def bed_appearance(name, level, has_cover):
    if name not in BED_SURFACES:
        return None
    cover = bed_layer(GROUND_BLENDS[name]) if has_cover else None
    return BedAppearance(level, bed_layer(name), cover)


def refracted_sun(sun):
    horizontal = sun[:2] / WATER_IOR
    return np.r_[horizontal, np.sqrt(1 - horizontal @ horizontal)]


BED_TYPE = """
struct RefractedBed {
  vec4 frame;
  vec4 finePhase;
  vec4 broadPhase;
  vec4 sun;
  vec4 baseFineOffset, baseBroadOffset, baseScale, baseColour, baseTint;
  vec4 coverFineOffset, coverBroadOffset, coverScale, coverColour, coverTint;
};
"""
BED_DECLARATIONS = (
    BED_TYPE
    + """
layout(std140) uniform BedParameters { RefractedBed bed; };
uniform sampler2D bedBaseMap, bedCoverMap;
uniform int bedMode;
"""
)
BED_BUFFER_BYTES = 14 * 16


def bed_parameters(frame, appearance, sun, anchor):
    origin = frame.origin + anchor * frame.scale + [0, 0, appearance.level]
    data = np.zeros((BED_BUFFER_BYTES // 16, 4), dtype="f4")
    data[0, :3] = frame.scale
    data[1, :3] = np.remainder(WAVES @ (origin / WAVE_STRETCH[0]), 2 * np.pi)
    data[2, :3] = np.remainder(WAVES @ (origin / WAVE_STRETCH[1]), 2 * np.pi)
    data[3, :3] = refracted_sun(sun)
    for row, layer in ((4, appearance.base), (9, appearance.cover)):
        if layer is not None:
            fine_span, broad_span, _ = layer.scale
            data[row : row + 5, :3] = (
                np.remainder(origin, fine_span),
                np.remainder(origin, broad_span),
                layer.scale,
                layer.colour,
                layer.tint,
            )
    return data


def _glsl_vector(values):
    return "vec3(" + ", ".join(str(float(value)) for value in values) + ")"


BED_SAMPLE = (
    """
vec2 bedUV(vec3 normal, vec3 position, float span) {
  vec3 axis = abs(normal);
  if (axis.z >= max(axis.x, axis.y))
    return vec2(normal.z > 0. ? -position.y : position.y, position.x) / span;
  if (axis.y > axis.x)
    return vec2(normal.y > 0. ? -position.x : position.x, position.z) / span;
  return vec2(normal.x < 0. ? -position.y : position.y, position.z) / span;
}

vec4 bedLayer(sampler2D map, vec3 normal, vec3 finePoint, vec3 broadPoint,
              vec3 fineOffset, vec3 broadOffset, vec3 scale, vec3 colour, vec3 tint,
              out float variation) {
  vec4 fine = texture(map, bedUV(normal, finePoint + fineOffset, scale.x));
  float broad = texture(map, bedUV(normal, broadPoint + broadOffset, scale.y)).a;
  variation = fine.a;
  vec3 albedo = colour * fine.r * (1.68 + .64 * broad) * mix(vec3(1.), tint, fine.a);
  return vec4(albedo, (fine.b - .5) * scale.z);
}

vec4 bedResponse(float cosine, float coverWeight) {
  vec3 point = vec3(receiver.xy, -receiver.z) * bed.frame.xyz;
  vec3 dx = dFdx(point), dy = dFdy(point);
  vec3 up = cross(dx, dy);
  vec3 normal = (up.z < 0. ? -up : up) / max(length(up), 1.e-20);
  vec3 wave = vec3(dot(point, WAVE_E), dot(point, WAVE_N), dot(point, WAVE_Z));
  vec3 finePoint = point + FINE_STRETCH * WARP_METRES * sin(wave / FINE_STRETCH + bed.finePhase.xyz);
  vec3 broadPoint = point + BROAD_STRETCH * WARP_METRES * sin(wave / BROAD_STRETCH + bed.broadPhase.xyz);
  float variation;
  vec4 material = bedLayer(bedBaseMap, normal, finePoint, broadPoint,
                           bed.baseFineOffset.xyz, bed.baseBroadOffset.xyz, bed.baseScale.xyz,
                           bed.baseColour.xyz, bed.baseTint.xyz, variation);
  if (bedMode == 2) {
    vec4 cover = bedLayer(bedCoverMap, normal, finePoint, broadPoint,
                          bed.coverFineOffset.xyz, bed.coverBroadOffset.xyz, bed.coverScale.xyz,
                          bed.coverColour.xyz, bed.coverTint.xyz, variation);
    float weight = pow(smoothstep(0., 1., coverWeight), 1.35 - .70 * variation);
    material = mix(material, cover, weight);
  }
  vec2 heightDerivatives = vec2(dFdx(material.a), dFdy(material.a));
  vec3 reciprocalX = cross(dy, normal), reciprocalY = cross(normal, dx);
  float det = dot(dx, reciprocalX);
  if (abs(det) > 1.e-15) {
    vec3 gradient = sign(det) * (heightDerivatives.x * reciprocalX + heightDerivatives.y * reciprocalY);
    vec3 bump = normalize(abs(det) * normal - gradient);
    cosine = clamp(cosine + dot(bump - normal, bed.sun.xyz), 0., 1.);
  }
  return vec4(material.rgb, cosine);
}
""".replace("WAVE_E", _glsl_vector(WAVES[0]))
    .replace("WAVE_N", _glsl_vector(WAVES[1]))
    .replace("WAVE_Z", _glsl_vector(WAVES[2]))
    .replace("WARP_METRES", _glsl_vector(WARP_METRES))
    .replace("FINE_STRETCH", str(WAVE_STRETCH[0]))
    .replace("BROAD_STRETCH", str(WAVE_STRETCH[1]))
)
