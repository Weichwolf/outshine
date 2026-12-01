"""Project shallow underwater geometry through its fitted water interface."""

from collections import defaultdict
from dataclasses import dataclass
from itertools import chain

import numpy as np
import shapely

from outshine.geometry.normals import vertex_normals
from outshine.materials.detail_coordinates import WARP_METRES, WAVE_STRETCH, WAVES
from outshine.materials.ground_detail import detail_scale
from outshine.materials.palette import GROUND_BLENDS, WATER_IOR, surface_properties
from outshine.rendering.water_reflection import camera_axes
from outshine.transport.fords import submerged_ford_surfaces
from outshine.vegetation.plant_sites import scatter_mesh
from outshine.vegetation.plants.macrocystis.pyrifera import CANOPY_UNDERSIDE
from outshine.vegetation.waterline_plants import LILY_UNDERSIDE
from outshine.water.bed_outcrops import OUTCROP_BED_MATERIAL
from outshine.water.caustics import (
    ATLAS_SIDE,
    DEPTH_FADE_START_M,
    DEPTH_LAYERS,
    DEPTH_LIMIT_M,
    DEPTH_STEP_M,
    EDGE_FADE_START,
    SIDE_TEXELS,
)
from outshine.water.optics import BED_MATERIAL, body_optics, daylight, water_path_terms
from outshine.water.rock_bed import ROCK_BED_MATERIAL
from outshine.water.shore_grade import smoothstep
from outshine.water.surveyed_reef import REEF_BED_MATERIALS
from outshine.water.water_bed import (
    SHALLOW_STILL_WATER_DEPTH_M,
    shallow_still_water_weight,
)

CAPTURE_SIZE = (1280, 720)
CAPTURE_RANGE_M = 26.0
WARP_SCALE = 0.38
MAX_WARP_UV = 0.012


@dataclass(frozen=True)
class ApertureBatch:
    clip: np.ndarray
    light: np.ndarray
    beam: np.ndarray
    scatter: np.ndarray
    receiver: np.ndarray
    faces: np.ndarray
    sediment_level: float | None


# Blender GPU and desktop GLSL arrange their own attribute declarations.
CAPTURE_VERTEX = """
void main() {
  gl_Position = aperture;
  radiance = light;
  sunlight = beam;
  scattered = veil;
  receiver = bedPoint;
}
"""
CAUSTIC_UNIFORMS = """
uniform int hasCaustics;
uniform sampler2D transmissionMap;
uniform vec4 causticTransform;
uniform vec2 causticSlope;
"""
CAUSTIC_SAMPLE = """
float causticLayer(vec2 uv, float layer) {
  const float halfTexel = .5 / CAUSTIC_SIDE;
  vec2 within = clamp(uv, halfTexel, 1. - halfTexel);
  vec2 tile = vec2(mod(layer, CAUSTIC_ATLAS_SIDE), floor(layer / CAUSTIC_ATLAS_SIDE));
  return texture(transmissionMap, (tile + within) / CAUSTIC_ATLAS_SIDE).r;
}

float waterCaustic(vec3 pointDepth) {
  if (hasCaustics == 0)
    return 1.;
  float depth = max(pointDepth.z, 0.);
  vec2 position = pointDepth.xy - depth * causticSlope;
  vec2 uv = (position - causticTransform.xy) * causticTransform.zw;
  vec2 radial = abs(2. * uv - 1.);
  float edge = 1. - smoothstep(CAUSTIC_EDGE_START, 1., max(radial.x, radial.y));
  float weight = edge * (1. - smoothstep(CAUSTIC_DEPTH_FADE, CAUSTIC_DEPTH_LIMIT, depth));
  float plane = clamp(depth / CAUSTIC_DEPTH_STEP, 0., CAUSTIC_LAYERS - 1.);
  float lower = floor(plane);
  float upper = min(lower + 1., CAUSTIC_LAYERS - 1.);
  float irradiance = mix(causticLayer(uv, lower), causticLayer(uv, upper), fract(plane));
  return mix(1., irradiance, weight);
}
""".replace("CAUSTIC_SIDE", f"{SIDE_TEXELS}.0").replace(
    "CAUSTIC_LAYERS", f"{DEPTH_LAYERS}.0"
).replace("CAUSTIC_ATLAS_SIDE", f"{ATLAS_SIDE}.0").replace(
    "CAUSTIC_DEPTH_STEP", str(DEPTH_STEP_M)
).replace("CAUSTIC_EDGE_START", str(EDGE_FADE_START)).replace(
    "CAUSTIC_DEPTH_FADE", str(DEPTH_FADE_START_M)
).replace(
    "CAUSTIC_DEPTH_LIMIT", str(DEPTH_LIMIT_M)
)

SEDIMENT_TYPE = """
struct SedimentDetail {
  vec4 frame;
  vec4 finePhase;
  vec4 broadPhase;
  vec4 offsets;
  vec4 sun;
};
"""
SEDIMENT_DECLARATIONS = SEDIMENT_TYPE + """
layout(std140) uniform SedimentParameters { SedimentDetail sediment; };
uniform sampler2D sedimentMap;
uniform int hasSediment;
"""
SEDIMENT_BUFFER_BYTES = 5 * 16


def _glsl_vector(values):
    return "vec3(" + ", ".join(str(float(value)) for value in values) + ")"


SEDIMENT_SAMPLE = """
vec2 sedimentUV(vec3 point, float stretch, vec3 phase, vec2 offset, float span) {
  vec3 wave = vec3(dot(point, FINE_WAVE_E), dot(point, FINE_WAVE_N), dot(point, FINE_WAVE_Z));
  vec2 warped = point.xy + offset + (stretch * WARP_METRES * sin(wave / stretch + phase)).xy;
  return vec2(-warped.y, warped.x) / span;
}

vec2 sedimentResponse(float cosine) {
  vec3 point = vec3(receiver.xy, -receiver.z) * sediment.frame.xyz;
  vec2 fineUV = sedimentUV(point, FINE_STRETCH, sediment.finePhase.xyz, sediment.offsets.xy, FINE_SPAN);
  vec2 broadUV = sedimentUV(point, BROAD_STRETCH, sediment.broadPhase.xyz, sediment.offsets.zw, BROAD_SPAN);
  vec4 fine = texture(sedimentMap, fineUV);
  float broad = texture(sedimentMap, broadUV).a;
  vec3 dx = dFdx(point), dy = dFdy(point);
  vec3 up = cross(dx, dy);
  float height = (fine.b - .5) * HEIGHT_SPAN;
  vec2 heightDerivatives = vec2(dFdx(height), dFdy(height));
  vec3 normal = (up.z < 0. ? -up : up) / max(length(up), 1.e-20);
  vec3 reciprocalX = cross(dy, normal), reciprocalY = cross(normal, dx);
  float det = dot(dx, reciprocalX);
  if (abs(det) > 1.e-15) {
    vec3 gradient = sign(det) * (heightDerivatives.x * reciprocalX + heightDerivatives.y * reciprocalY);
    vec3 bump = normalize(abs(det) * normal - gradient);
    cosine = clamp(cosine + dot(bump - normal, sediment.sun.xyz), 0., 1.);
  }
  return vec2(fine.r * (1.68 + .64 * broad), cosine);
}
""".replace("FINE_WAVE_E", _glsl_vector(WAVES[0])).replace(
    "FINE_WAVE_N", _glsl_vector(WAVES[1])
).replace("FINE_WAVE_Z", _glsl_vector(WAVES[2])).replace(
    "WARP_METRES", _glsl_vector(WARP_METRES)
).replace("FINE_STRETCH", str(WAVE_STRETCH[0])).replace(
    "BROAD_STRETCH", str(WAVE_STRETCH[1])
).replace("FINE_SPAN", str(detail_scale(BED_MATERIAL)[0])).replace(
    "BROAD_SPAN", str(detail_scale(BED_MATERIAL)[1])
).replace("HEIGHT_SPAN", str(detail_scale(BED_MATERIAL)[2]))

CAPTURE_FRAGMENT = """
void main() {
  vec2 response = hasSediment != 0 ? sedimentResponse(sunlight.a) : vec2(1.);
  vec3 direct = sunlight.rgb * response.y * waterCaustic(receiver);
  vec3 outgoing = response.x * (radiance.rgb + direct) + scattered;
  fragColor = vec4(outgoing * radiance.a, radiance.a);
}
"""


def refracted_sun(sun):
    horizontal = sun[:2] / WATER_IOR
    return np.r_[horizontal, np.sqrt(1 - horizontal @ horizontal)]


def sediment_parameters(frame, level, sun):
    origin = frame.origin + [0, 0, level]
    fine_span, broad_span, _ = detail_scale(BED_MATERIAL)
    fine_stretch, broad_stretch = WAVE_STRETCH
    return np.asarray(
        [
            (*frame.scale, 0),
            (*np.remainder(WAVES @ (origin / fine_stretch), 2 * np.pi), 0),
            (*np.remainder(WAVES @ (origin / broad_stretch), 2 * np.pi), 0),
            (*np.remainder(origin[:2], fine_span), *np.remainder(origin[:2], broad_span)),
            (*refracted_sun(sun), 0),
        ],
        dtype="f4",
    )


def transmission_axes(look, focal):
    return (
        WARP_SCALE
        * np.asarray(camera_axes(look))
        * (focal / np.asarray(CAPTURE_SIZE))[:, None]
    )


def flat_aperture(eye, level, vertices):
    """Return the Snell entry point and in-water distance for each submerged vertex."""
    offset = vertices[:, :2] - eye[:2]
    radius = np.linalg.norm(offset, axis=1)
    air = eye[2] - level
    depth = np.maximum(0, level - vertices[:, 2])
    index_sq = WATER_IOR**2
    # For t = tan(theta_air), r = air*t + depth*t/sqrt(n² + (n²-1)*t²).
    # The underwater lateral displacement is at most depth/sqrt(n²-1).
    tangent = np.maximum(0, (radius - depth / np.sqrt(index_sq - 1)) / air)
    # The equation is increasing and concave, so Newton steps from below converge
    # toward the solution without overshooting it.
    for _ in range(8):
        divisor = np.sqrt(index_sq + (index_sq - 1) * tangent**2)
        residual = (air + depth / divisor) * tangent - radius
        tangent -= residual / (air + depth * index_sq / divisor**3)
    entry_radius = air * tangent
    fraction = entry_radius / np.maximum(radius, 1e-12)
    aperture = np.column_stack(
        (eye[:2] + fraction[:, None] * offset, np.full(len(offset), level))
    )
    return aperture, np.hypot(radius - entry_radius, depth)


def subdivide(triangles):
    a, b, c = triangles.transpose(1, 0, 2)
    ab, bc, ca = (a + b) * 0.5, (b + c) * 0.5, (c + a) * 0.5
    return np.concatenate(
        [
            np.stack(corners, axis=1)
            for corners in ((a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca))
        ]
    )


def aperture_faces(faces, screen_x, screen_y, forward, visible):
    faces = faces[visible[faces].any(axis=1)]
    margin = forward + 1e-4 * np.maximum(1, np.abs(forward))
    for coordinate in (screen_x, screen_y):
        inside = (coordinate[faces] <= margin[faces]).any(axis=1)
        inside &= (-coordinate[faces] <= margin[faces]).any(axis=1)
        faces = faces[inside]
    return faces


def capture_meshes(world, body, bed, level, clip_matrix, sun_inside):
    vertices, faces = bed
    near = np.linalg.norm(vertices[faces, :2].mean(axis=1) - world.eye[:2], axis=1)
    # A triangle that straddles the optical falloff needs its original neighbours.
    close = faces[near < CAPTURE_RANGE_M + 9]
    if len(close):
        material, blend = world.bed_material(vertices)
        payload = vertices if blend is None else np.column_stack((vertices, blend))
        triangles = payload[close]
        triangles = subdivide(triangles)
        if material not in REEF_BED_MATERIALS:
            triangles = subdivide(triangles)
        if material not in (OUTCROP_BED_MATERIAL, *REEF_BED_MATERIALS):
            triangles = subdivide(triangles)
        points = triangles.reshape(-1, payload.shape[1])
        vertices, rows, faces = np.unique(
            points[:, :3], axis=0, return_index=True, return_inverse=True
        )
        faces = faces.reshape(-1, 3)
        normals = vertex_normals(vertices, faces)
        blend = None if blend is None else points[rows, 3]
        yield material, vertices, faces, np.maximum(0, normals @ sun_inside), blend

    for field in world.bed_rock_geometry.get(id(body), ()):
        normals = vertex_normals(field.vertices, field.faces)
        cosine = np.maximum(0, normals @ sun_inside)
        yield ROCK_BED_MATERIAL, field.vertices, field.faces, cosine, field.periphyton

    _, submerged = world.waterline_geometry.get(id(body), ((), ()))
    for name, vertices, faces in submerged:
        # The floating leaf already supplies this silhouette at the interface.
        if name in (LILY_UNDERSIDE, CANOPY_UNDERSIDE):
            continue
        yield name, vertices, faces, None, None

    for _, geometry, instances in world.bed_plants(body, bed):
        aperture, _ = flat_aperture(world.eye, level, instances[:, :3])
        x, y, forward = ((aperture - world.eye) @ clip_matrix.T).T
        margin = 0.55
        keep = (
            (forward > -margin)
            & (np.abs(x) < forward + margin)
            & (np.abs(y) < forward + margin)
        )
        if keep.any():
            anchors, yaw, scale = np.split(instances[keep], (3, 4), axis=1)
            yaw = yaw.ravel()
            c, s = np.cos(yaw), np.sin(yaw)
            east, north, up = sun_inside
            light = np.column_stack(
                (c * east + s * north, -s * east + c * north, np.full(len(yaw), up))
            )
            for name, mesh in geometry.items():
                cosine = (light @ vertex_normals(*mesh).T).ravel()
                yield (
                    name,
                    *scatter_mesh(mesh, anchors, yaw, scale.ravel()),
                    0.7 * np.abs(cosine) + 0.12,
                    None,
                )


def _clip_submerged(vertices, faces, levels):
    depth = levels - vertices[:, 2]
    inside = depth[faces] >= 0
    count = inside.sum(axis=1)
    clipped = [faces[count == 3]]
    points = [vertices]
    offset = len(vertices)
    for submerged_count in (1, 2):
        mixed = faces[count == submerged_count]
        if not len(mixed):
            continue
        # Start at the lone vertex, preserving the triangle winding.
        lone = (depth[mixed] >= 0) == (submerged_count == 1)
        order = (np.argmax(lone, axis=1)[:, None] + np.arange(3)) % 3
        a, b, c = np.take_along_axis(mixed, order, axis=1).T
        intersections = []
        for end in (b, c):
            fraction = depth[a] / (depth[a] - depth[end])
            points.append(
                vertices[a] + fraction[:, None] * (vertices[end] - vertices[a])
            )
            intersections.append(np.arange(offset, offset + len(end)))
            offset += len(end)
        ab, ac = intersections
        if submerged_count == 1:
            clipped.append(np.column_stack((a, ab, ac)))
        else:
            clipped.extend((np.column_stack((ab, b, c)), np.column_stack((ab, c, ac))))
    return np.concatenate(points), np.concatenate(clipped)


def _transmission_meshes(world, level, ford):
    for name, vertices, faces in submerged_ford_surfaces(ford):
        water = ford.body.heights(world.source, vertices[:, :2])
        vertices, faces = _clip_submerged(vertices, faces, np.minimum(water, level))
        if len(faces):
            yield name, vertices, faces, None, None, None


def _transmission_bodies(world):
    beds = {id(body): (body, bed) for body, bed in world.water_beds}
    fords = defaultdict(list)
    for ford in getattr(getattr(world, "local", None), "fords", ()):
        identity = id(ford.body)
        beds.setdefault(identity, (ford.body, None))
        fords[identity].append(ford)
    for identity, (body, bed) in beds.items():
        yield body, bed, fords.get(identity, ())


def aperture_geometry(world, direct_sun):
    if world.submerged is not None:
        return
    right, up = camera_axes(world.look)
    width, height = CAPTURE_SIZE
    basis = np.array(
        (right * world.focal / (width / 2), up * world.focal / (height / 2), world.look)
    )
    sun_inside = refracted_sun(world.sun)
    eye = shapely.Point(world.eye[:2])
    for body, bed, fords in _transmission_bodies(world):
        if body.profile is not None:
            continue
        key = body.water_class, body.source_id
        configured = key in world.water_optics or key in world.rocky_habitats
        weight = 1.0 if configured else shallow_still_water_weight(body, eye)
        if weight <= 0 and not fords:
            continue
        level = float(body.heights(world.source, world.eye[None, :2])[0])
        if world.eye[2] <= level + 0.01:
            continue
        optics = body_optics(body, world.water_optics)
        surroundings = ()
        if bed is not None and weight > 0:
            bed_weight = None if configured else weight
            surroundings = (
                (*mesh, bed_weight)
                for mesh in capture_meshes(world, body, bed, level, basis, sun_inside)
            )
        for name, vertices, faces, cosine, blend, shallow_weight in chain(
            surroundings,
            chain.from_iterable(
                _transmission_meshes(world, level, ford) for ford in fords
            ),
        ):
            aperture, distance = flat_aperture(world.eye, level, vertices)
            screen_x, screen_y, forward = ((aperture - world.eye) @ basis.T).T
            opacity = 1 - smoothstep(
                np.clip(
                    (np.linalg.norm(aperture[:, :2] - world.eye[:2], axis=1) - 17.0)
                    / (CAPTURE_RANGE_M - 17.0),
                    0,
                    1,
                )
            )
            if shallow_weight is not None:
                start, stop = SHALLOW_STILL_WATER_DEPTH_M
                depth = level - vertices[:, 2]
                opacity *= shallow_weight * (
                    1 - smoothstep(np.clip((depth - start) / (stop - start), 0, 1))
                )
            visible = (forward > 0.05) & (opacity > 0)
            if not visible.any():
                continue
            if cosine is None:
                selected = aperture_faces(faces, screen_x, screen_y, forward, visible)
                if not len(selected):
                    continue
                used = np.zeros(len(vertices), dtype=bool)
                used[selected] = True
                normals = vertex_normals(vertices, faces, used=used)
                cosine = 0.7 * np.abs(normals @ sun_inside) + 0.12
                index = np.cumsum(used, dtype=np.int32) - 1
                faces = index[selected]
                vertices, distance, opacity = (
                    vertices[used],
                    distance[used],
                    opacity[used],
                )
                screen_x, screen_y, forward = (
                    screen_x[used],
                    screen_y[used],
                    forward[used],
                )
            else:
                faces = faces[np.any(visible[faces], axis=1)]
            z = 1 - 2 / (1 + distance / 2)
            clip = np.column_stack((screen_x, screen_y, z * forward, forward)).astype(
                "f4"
            )
            depth = level - vertices[:, 2]
            diffuse, beam, scatter = submerged_light(
                name,
                depth,
                distance,
                world.sun[2],
                direct_sun,
                optics,
                blend=blend,
            )
            sediment_level = level if name == BED_MATERIAL else None
            if sediment_level is None:
                beam *= cosine[:, None]
            yield ApertureBatch(
                clip,
                np.column_stack((diffuse, opacity)).astype("f4"),
                np.column_stack((beam, cosine)).astype("f4"),
                scatter.astype("f4"),
                np.column_stack((vertices[:, :2], depth)).astype("f4"),
                faces,
                sediment_level,
            )


def submerged_light(name, depth, distance, sun_up, direct_sun, optics, *, blend=None):
    """Return substrate diffuse and direct terms and the independent water veil."""
    _, reflectance, _ = surface_properties(name)
    if blend is not None:
        _, overlay, _ = surface_properties(GROUND_BLENDS[name])
        reflectance = reflectance + blend[:, None] * (np.asarray(overlay) - reflectance)
    through, incident, veil = water_path_terms(distance, 0, depth, optics)
    ambient = 0.25 * daylight(sun_up)
    beam = np.asarray(direct_sun) * (0.96 / np.pi)
    if sun_up <= 0:
        beam.fill(0)
    scatter = np.asarray(optics.scatter) * daylight(sun_up)
    substrate = reflectance * incident * through
    return substrate * ambient, substrate * beam, scatter * veil
