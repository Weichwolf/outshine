"""Project shallow underwater geometry through its fitted water interface."""

from collections import defaultdict
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain, groupby

import numpy as np
import shapely

from outshine.architecture.transport.fords import submerged_ford_surfaces
from outshine.geometry.mesh_buffers import index_triangles, ordered_rows
from outshine.geometry.normals import vertex_normals
from outshine.geometry.triangle_clip import clip_triangles
from outshine.geometry.triangle_projection import project_triangles
from outshine.materials.aeolian_sand import SAND_BED_MATERIALS
from outshine.materials.evaporite_mat import EVAPORITE_MAT_BED
from outshine.materials.palette import WATER_IOR, surface_properties
from outshine.rendering.refracted_bed import (
    BedAppearance,
    bed_appearance,
    refracted_sun,
)
from outshine.rendering.water_reflection import camera_axes
from outshine.vegetation.periphyton import ALGAL_FILAMENTS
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
from outshine.water.mapped_lagoon import LAGOON_CAPTURE_M
from outshine.water.optics import body_optics, caustic_decay, daylight, water_path_terms
from outshine.water.rock_bed import ROCK_BED_MATERIAL, lakeshore_rock_material
from outshine.water.shingle_bed import SHINGLE_BED
from outshine.water.shore_grade import smoothstep
from outshine.water.shore_substrate import MINERAL_BED_BLENDS
from outshine.water.surveyed_reef import REEF_BED_MATERIALS
from outshine.water.water_bed import (
    SHALLOW_STILL_WATER_DEPTH_M,
    shallow_still_water_weight,
)

CAPTURE_SIZE = (1280, 720)
RAY_BLOCK = 16384
CAPTURE_RANGE_M = 26.0
WARP_SCALE = 0.38
MAX_WARP_UV = 0.012


@dataclass(frozen=True)
class ApertureBatch:
    clip: np.ndarray
    light: np.ndarray
    beam: np.ndarray
    scatter_and_cover: np.ndarray
    receiver: np.ndarray
    faces: np.ndarray
    bed: BedAppearance | None
    caustic_decay: tuple[float, float, float]
    resident: bool = False

    def local_receivers(self, field):
        """Interpolate near zero while keeping bed detail and caustics world anchored."""
        anchor = self.receiver[0].copy()
        anchor[2] = 0  # The third component already measures depth below water.
        transform = None
        if field is not None:
            x, y, sx, sy = field.transform
            transform = (x - float(anchor[0]), y - float(anchor[1]), sx, sy)
        return self.receiver - anchor, anchor, transform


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
uniform vec3 causticDecay;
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

vec3 causticChange(vec3 pointDepth) {
  return (waterCaustic(pointDepth) - 1.) * exp(-causticDecay * max(pointDepth.z, 0.));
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

CAPTURE_FRAGMENT = """
void main() {
  vec4 response = bedMode != 0 ? bedResponse(sunlight.a, scattered.a) : vec4(1.);
  vec3 direct = sunlight.rgb * response.a * (1. + causticChange(receiver));
  vec3 outgoing = response.rgb * (radiance.rgb + direct) + scattered.rgb;
#ifdef OUTSHINE_BED_PATCH
  // Reject fully faded children after computing texture derivatives.
  if (radiance.a <= 0.) discard;
#endif
  fragColor = vec4(outgoing * radiance.a, radiance.a);
}
"""

# Supply one texel beyond the captured receivers for bilinear lookups at an
# already rasterized interface. Keep the original premultiplied fades.
APERTURE_BORDER_FRAGMENT = """
void main() {
  ivec2 pixel = ivec2(gl_FragCoord.xy);
  vec4 centre = texelFetch(apertureImage, pixel, 0);
  if (centre.a > 0.) {
    fragColor = centre;
    return;
  }
  ivec2 size = textureSize(apertureImage, 0);
  vec4 colour = vec4(0.);
  float count = 0.;
  for (int y = -1; y <= 1; ++y) {
    for (int x = -1; x <= 1; ++x) {
      ivec2 neighbour = pixel + ivec2(x, y);
      if (any(lessThan(neighbour, ivec2(0))) || any(greaterThanEqual(neighbour, size)))
        continue;
      vec4 sampleValue = texelFetch(apertureImage, neighbour, 0);
      colour += sampleValue;
      count += float(sampleValue.a > 0.);
    }
  }
  fragColor = colour / max(count, 1.);
}
"""


def transmission_axes(look, focal):
    return (
        WARP_SCALE
        * np.asarray(camera_axes(look))
        * (focal / np.asarray(CAPTURE_SIZE))[:, None]
    )


def flat_aperture(eye, level, vertices):
    """Return the Snell entry point and in-water distance for each submerged vertex."""
    # Keep all eight iterations on a small working set for dense rock fields.
    if len(vertices) <= RAY_BLOCK:
        return _flat_aperture(eye, level, vertices)
    batches = (
        _flat_aperture(eye, level, vertices[i:i + RAY_BLOCK])
        for i in range(0, len(vertices), RAY_BLOCK)
    )
    entries, distances = zip(*batches, strict=True)
    return np.concatenate(entries), np.concatenate(distances)


def _flat_aperture(eye, level, vertices):
    x = vertices[:, 0] - eye[0]
    y = vertices[:, 1] - eye[1]
    radius = np.sqrt(x * x + y * y)
    air = eye[2] - level
    depth = np.maximum(0, level - vertices[:, 2])
    index_sq = WATER_IOR**2
    # For t = tan(theta_air), r = air*t + depth*t/sqrt(n² + (n²-1)*t²).
    # The underwater lateral displacement is at most depth/sqrt(n²-1).
    tangent = np.maximum(0, (radius - depth / np.sqrt(index_sq - 1)) / air)
    # The equation is increasing and concave, so Newton steps from below converge
    # toward the solution without overshooting it.
    def step(t, depth, radius, weighted_depth):
        divisor = np.sqrt(index_sq + (index_sq - 1) * t**2)
        residual = (air + depth / divisor) * t - radius
        return t - residual / (air + weighted_depth / divisor**3)

    weighted_depth = depth * index_sq
    for _ in range(3):
        tangent = step(tangent, depth, radius, weighted_depth)
    fourth = step(tangent, depth, radius, weighted_depth)
    fifth = step(fourth, depth, radius, weighted_depth)
    # Exact repeats include two-cycles caused by rounding. If t5 == t3,
    # then t8 == t4. Only the other rays need the final three iterations.
    pending = np.flatnonzero(fifth != tangent)
    if len(pending):
        t, d, r = fifth[pending], depth[pending], radius[pending]
        sixth = step(t, d, r, weighted_depth[pending])
        # A two-cycle first detected at step six already gives step eight.
        remaining = np.flatnonzero(sixth != fourth[pending])
        if len(remaining):
            rows = pending[remaining]
            d, r, w = depth[rows], radius[rows], weighted_depth[rows]
            fourth[rows] = step(step(sixth[remaining], d, r, w), d, r, w)
    tangent = fourth
    entry_radius = air * tangent
    fraction = entry_radius / np.maximum(radius, 1e-12)
    aperture = np.column_stack((eye[0] + fraction * x, eye[1] + fraction * y, np.full(len(x), level)))
    return aperture, np.hypot(radius - entry_radius, depth)


def _project_aperture(eye, level, vertices, basis):
    """Project each block while its water entries are still in memory."""
    count = len(vertices)
    screen = np.empty((count, 3))
    radius = np.empty(count)
    distance = np.empty(count)
    for first in range(0, count, RAY_BLOCK):
        block = slice(first, first + RAY_BLOCK)
        aperture, lengths = _flat_aperture(eye, level, vertices[block])
        distance[block] = lengths
        delta = aperture - eye
        # Keep matrix multiplication rounding for a single trailing row.
        if first and len(delta) == 1:
            screen[block] = (delta.repeat(2, axis=0) @ basis.T)[:1]
        else:
            screen[block] = delta @ basis.T
        x, y = delta[:, :2].T
        radius[block] = np.sqrt(x * x + y * y)
    return screen, radius, distance


def _bed_candidates(vertices, faces, eye, level, basis):
    return faces[_bed_selection(vertices, faces, eye, level, basis)]


def _bed_support(corners, eye, level, basis):
    """Bound refracted projections of triangles or enclosing boxes."""
    air = eye[2] - level
    planes = basis[2] + np.concatenate((basis[:2], -basis[:2]))
    delta = corners[:, :, :2] - eye[:2]
    support = delta @ planes[:, :2].T
    high = support.max(axis=1)
    depth = np.maximum(0, level - corners[:, :, 2].min(axis=1))
    # The surface offset is the bed offset scaled by t. Snell's law
    # bounds 1/t between 1 and 1 + depth/(air * n). Expand the four
    # side planes by the aperture_faces tolerance before dividing by t.
    guard = 2e-4 * (1 + air + np.abs(delta).sum(axis=2).max(axis=1))
    limit = air * planes[:, 2] - guard[:, None]
    limit += np.minimum(limit, 0) * (depth / (air * WATER_IOR))[:, None]
    possible = (high >= limit).all(axis=1)
    return possible, support, high, guard


def _bed_selection(vertices, faces, eye, level, basis):
    """Reject complete source triangles before subdivision and ray tracing."""
    if len(faces) < 256 or eye[2] - level <= .01 or vertices.dtype != np.float64:
        return slice(None)
    corners = vertices[faces]
    possible, support, high, guard = _bed_support(corners, eye, level, basis)
    if not possible.any():
        return slice(0)
    if possible.all():
        return slice(None)
    # Preserve neighbouring normals and the first blend at every shared
    # vertex, including T-junctions. Keep the original sorted XYZ anchor.
    low = support[possible].min(axis=(0, 1))
    keep = (high >= low - guard[:, None]).all(axis=1)
    west = corners[:, :, 0].min(axis=1)
    keep |= west <= west.min() + 1e-6
    return keep


def _refined_bed(triangles, levels):
    """Evaluate each distinct midpoint once per source face, including its cover."""
    points = list(triangles.transpose(1, 0, 2))
    faces = [(0, 1, 2)]
    edges = {}

    def midpoint(i, j):
        key = min(i, j), max(i, j)
        if key not in edges:
            edges[key] = len(points)
            points.append((points[i] + points[j]) * 0.5)
        return edges[key]

    for _ in range(levels):
        children = ([], [], [], [])
        for a, b, c in faces:
            ab, bc, ca = midpoint(a, b), midpoint(b, c), midpoint(c, a)
            children[0].append((a, ab, ca))
            children[1].append((ab, b, bc))
            children[2].append((ca, bc, c))
            children[3].append((ab, bc, ca))
        faces = list(chain.from_iterable(children))

    # Preserve child, source face, corner order when coincident bed positions
    # carry different material weights. The first occurrence owns the blend.
    flat = np.concatenate(points)
    first, inverse = ordered_rows(flat[:, :3])
    count = len(triangles)
    corners = np.asarray(faces)[:, None, :] * count + np.arange(count)[None, :, None]
    panels = inverse[corners.reshape(-1, 3)]
    if flat.shape[1] > 3:
        source = np.full(len(first), panels.size, dtype=np.intp)
        np.minimum.at(source, panels.ravel(), np.arange(panels.size))
        first = corners.ravel()[source]
    return flat[first], panels


def aperture_faces(faces, screen_x, screen_y, forward, visible):
    # Reject only faces whose three corners share an exclusion. A triangle
    # crossing the frame can have all its vertices outside on different sides.
    margin = forward + 1e-4 * np.maximum(1, np.abs(forward))
    outside = (~visible).astype(np.uint8)
    for coordinate in (screen_x, screen_y):
        outside <<= 2
        outside |= (coordinate > margin).astype(np.uint8)
        outside |= ((-coordinate > margin).astype(np.uint8) << 1)
    a, b, c = faces.T
    return faces[(outside[a] & outside[b] & outside[c]) == 0]


def _clip_vertical_receivers(triangles, footprint):
    for triangle in triangles:
        xy = triangle[:, :2]
        axis = np.ptp(xy, axis=0).argmax()
        along = xy[:, axis]
        if np.ptp(along) == 0:
            continue
        span = shapely.LineString(xy[[along.argmin(), along.argmax()]])
        for segment in shapely.get_parts(span.intersection(footprint)):
            if segment.length == 0:
                continue
            start, stop = np.asarray(segment.bounds).reshape(2, 2)[:, axis]
            points, faces = clip_triangles(triangle, np.array([[0, 1, 2]]), along - start)
            points, faces = clip_triangles(points, faces, stop - points[:, axis])
            yield points[faces]


def _clip_rock_footprint(points, faces, footprint):
    """Keep the part of each submerged face under the actual water footprint."""
    if not len(faces):
        return points, faces
    triangles = points[faces]
    xy = triangles[..., :2]
    east, north = (xy[:, 1:] - xy[:, :1]).transpose(2, 0, 1)
    orientation = east[:, 0] * north[:, 1] - east[:, 1] * north[:, 0]
    shapely.prepare(footprint)
    intact = []
    cut = []
    for side in (1, -1):
        rows = np.flatnonzero(orientation * side > 0)
        outlines = shapely.polygons(xy[rows])
        covered = shapely.covers(footprint, outlines)
        intact.append(faces[rows[covered]])
        crossing = ~covered & shapely.intersects(footprint, outlines)
        pieces = shapely.intersection(footprint, outlines[crossing])
        corners, panels = project_triangles(
            pieces, triangles[rows[crossing]], corner_tolerance=1e-10,
        )
        cut.append(corners[panels[:, ::side]])
    cut.extend(_clip_vertical_receivers(triangles[orientation == 0], footprint))
    corners = np.concatenate(cut).reshape(-1, points.shape[1])
    panels = np.arange(len(corners)).reshape(-1, 3) + len(points)
    return index_triangles(np.vstack((points, corners)), np.vstack((*intact, panels)))


def _plant_mesh(mesh, anchors, yaw, scales, turns, light, selected):
    vertices, faces = mesh
    if selected is None:
        points, triangles = scatter_mesh(mesh, anchors, yaw, scales)
        cosine = (light @ vertex_normals(*mesh).T).ravel()
    else:
        # Keep instance/face order for depth ties and vertex zero as the
        # original material and caustic anchor even if no face references it.
        instance, face = np.divmod(selected, len(faces))
        corners = faces[face].astype(np.intp, copy=False) + (instance * len(vertices))[:, None]
        used = np.zeros(len(anchors) * len(vertices), dtype=bool)
        used[0] = True
        used[corners] = True
        rows = np.flatnonzero(used)
        indices = np.empty(len(used), dtype=np.int32)
        indices[rows] = np.arange(len(rows), dtype=np.int32)
        triangles = indices[corners]
        plant, local = np.divmod(rows, len(vertices))
        x, y, z = vertices[local].T
        c, s = turns[plant].T
        points = np.column_stack((c * x - s * y, s * x + c * y, z))
        points *= scales[plant, None]
        points += anchors[plant]
        normals = vertex_normals(*mesh)
        cosine = np.einsum("ij,ij->i", light[plant], normals[local])
    return points, triangles, 0.7 * np.abs(cosine) + 0.12


@dataclass(frozen=True, slots=True)
class PlantGroup:
    meshes: dict
    instances: np.ndarray
    entries: np.ndarray
    turns: np.ndarray
    light: np.ndarray


def _plant_groups(world, body, bed, level, sun_inside):
    """Fit shoots and trace their interface crossings once per fixed eye."""
    for _, meshes, instances in chain(
        world.aquatic.bed_plants(body, bed), world.aquatic.floating_roots(body),
    ):
        aperture, _ = flat_aperture(world.eye, level, instances[:, :3])
        c, s = np.cos(instances[:, 3]), np.sin(instances[:, 3])
        east, north, up = sun_inside
        light = np.column_stack(
            (c * east + s * north, -s * east + c * north, np.full(len(c), up))
        )
        yield PlantGroup(meshes, instances, aperture - world.eye, np.column_stack((c, s)), light)


def _refract_groups(groups, eye, level):
    """Trace adjacent templates together without promoting their coordinate precision."""
    for _, run in groupby(groups, key=lambda group: group.instances.dtype):
        batch = tuple(run)
        if len(batch) == 1:
            anchors = batch[0].instances[:, :3]
            yield replace(batch[0], entries=flat_aperture(eye, level, anchors)[0] - eye)
            continue
        anchors = np.concatenate([group.instances[:, :3] for group in batch])
        entries = flat_aperture(eye, level, anchors)[0] - eye
        stops = np.cumsum([len(group.instances) for group in batch])
        for group, part in zip(batch, np.split(entries, stops[:-1]), strict=True):
            yield replace(group, entries=part)


_PLANT_MARGIN = 0.55


def _plant_mask(entries, basis):
    x, y, forward = (entries @ basis.T).T
    return np.maximum(abs(x), abs(y)) < forward + _PLANT_MARGIN


def _moving_plant_mask(anchors, eye, level, basis):
    """Solve only rays whose refraction can change the aperture test."""
    air = eye[2] - level
    delta = anchors[:, :2] - eye[:2]
    x, y, forward = basis[:, :2] @ delta.T
    u, v, w = -air * basis[:, 2]
    w += _PLANT_MARGIN
    gap = forward + w - np.maximum(abs(x + u), abs(y + v))

    # The horizontal entry is f * delta. From the Snell equation,
    # 1 <= 1/f <= 1 + depth / (air * n). Dividing each clip inequality
    # by f changes only its constant term (w +/- u or w +/- v).
    depth = np.maximum(0., level - anchors[:, 2])
    guard = depth * ((abs(w) + max(abs(u), abs(v))) / (air * WATER_IOR))
    guard += 1e-6  # Keep rounding ties on the original projection.
    keep = gap > guard
    uncertain = np.flatnonzero(abs(gap) <= guard)
    if len(uncertain):
        entries = flat_aperture(eye, level, anchors[uncertain])[0] - eye
        keep[uncertain] = _plant_mask(entries, basis)
    return keep


class TransmissionPlants:
    """Session-local plant templates and placements, independent of heading."""

    def __init__(self):
        self.groups = {}
        self.stations = {}
        self.moving = {}
        self.previous = {}

    def visible(self, world, body, bed, level, sun_inside, basis):
        key = id(body)
        if key in self.moving:
            # On a turn at the new station, trace once for all further headings.
            previous = self.previous.get(key)
            self.previous[key] = world.eye.copy()
            if not np.array_equal(previous, world.eye) and not np.array_equal(self.stations[key], world.eye):
                anchors, stops = self.moving[key]
                keep = _moving_plant_mask(anchors, world.eye, level, basis)
                return zip(self.groups[key], np.split(keep, stops), strict=True)
        groups = self.for_body(world, body, bed, level, sun_inside)
        return ((group, _plant_mask(group.entries, basis)) for group in groups)

    def for_body(self, world, body, bed, level, sun_inside):
        key = id(body)
        if key not in self.groups:
            self.groups[key] = tuple(_plant_groups(world, body, bed, level, sun_inside))
            groups = self.groups[key]
            sizes = [len(group.instances) for group in groups]
            if sum(sizes) >= 512 and all(group.instances.dtype == np.float64 for group in groups):
                anchors = np.concatenate([group.instances[:, :3] for group in groups])
                self.moving[key] = anchors, np.cumsum(sizes)[:-1]
        elif not np.array_equal(self.stations[key], world.eye):
            # The fitted plants stay in place. Refract their anchors at
            # the new eye without repeating habitat or template assembly.
            self.groups[key] = tuple(_refract_groups(self.groups[key], world.eye, level))
        self.stations[key] = world.eye.copy()
        return self.groups[key]


def _bed_ranges(eye, bed):
    vertices, faces = bed
    # A triangle that straddles the optical falloff needs its original neighbours.
    return np.linalg.norm(vertices[faces, :2].mean(axis=1) - eye[:2], axis=1) - 9


def _near_rows(eye, bed, reach):
    return np.flatnonzero(_bed_ranges(eye, bed) < reach)


def _shallow_parents(bed, level, budget):
    """Keep every potentially visible parent and its normal contributors."""
    vertices, faces = bed
    z = vertices[:, 2][faces]
    high = z.max(axis=1)
    # Subdivision stays inside each parent's height interval. Reserve a
    # centimetre for level drift and rounding at the shader's depth fade.
    visible = high >= level - SHALLOW_STILL_WATER_DEPTH_M[1] - .01
    if not visible.any() or np.count_nonzero(visible) > budget:
        return None
    # Every neighbour sharing a refined vertex must reach at least the
    # lowest visible corner. This also covers coincident edges and T joins.
    keep = high >= z[visible].min() - .001
    if np.count_nonzero(keep) <= budget and not keep.all():
        return faces[keep]
    return None


def _travel_patch(ranges, reach, budget):
    """Keep source order and bound travel by the nearest omitted parent."""
    if len(ranges) <= budget:
        return slice(None), np.inf
    limit = np.partition(ranges, budget)[budget]
    return ranges < limit, limit - reach


@dataclass(frozen=True, slots=True)
class BedBoundary:
    """Only omitted parents close enough to enter the moving selection."""

    margins: np.ndarray
    rows: np.ndarray

    @classmethod
    def prepare(cls, ranges, selected, reach):
        outside = np.flatnonzero(~selected)
        # Bound the index by the resident source count. Keep one extra
        # distance to detect travel beyond the indexed neighbourhood.
        budget = len(ranges) - len(outside)
        if len(outside) > budget:
            outside = outside[np.argpartition(ranges[outside], budget)[:budget + 1]]
        rows = outside[np.argsort(ranges[outside])]
        return cls(ranges[rows] - reach, rows[:budget])

    def covered(self, bed, eye, travel, level, reach):
        count = self.margins.searchsorted(travel + 1e-6, side="right")
        if count > len(self.rows):
            return False
        vertices, faces = bed
        corners = vertices[faces[self.rows[:count]]]
        delta = corners[:, :, :2] - eye[:2]
        centre = delta.mean(axis=1)
        length = np.linalg.norm(centre, axis=1)
        # Project each triangle onto its radial axis. At entry radius R,
        # Snell's law bounds the underwater offset by depth * slope. If
        # all corners clear this plane, so does every subdivision point.
        slope = reach / np.hypot(WATER_IOR * (eye[2] - level), np.sqrt(WATER_IOR**2 - 1) * reach)
        depth = np.maximum(0, level - corners[:, :, 2])
        support = np.einsum("ijk,ik->ij", delta, centre)
        return np.all(support > (reach + .001 + depth * slope) * length[:, None])


def _near_bed(eye, bed, reach):
    return bed[1][_near_rows(eye, bed, reach)]


def _bed_levels(material):
    if material in REEF_BED_MATERIALS:
        return 1
    if material in (OUTCROP_BED_MATERIAL, SHINGLE_BED):
        return 2
    return 3


@dataclass(frozen=True, slots=True)
class BedPatch:
    """Sorted bed vertices and child faces grouped by subdivision and parent."""

    material: str
    source: tuple
    vertices: np.ndarray
    children: np.ndarray
    incidence: np.ndarray
    cosine: np.ndarray
    boxes: np.ndarray | None

    @classmethod
    def prepare(cls, material, vertices, parents, sun_inside):
        points, faces = _refined_bed(vertices[parents], _bed_levels(material))
        incidence = np.bincount(faces.ravel()).astype("i4")
        cosine = np.maximum(0, vertex_normals(points, faces) @ sun_inside)
        children = faces.astype("i4").reshape(-1, len(parents), 3)
        boxes = cls._boxes(vertices, parents) if len(parents) >= 256 and vertices.dtype == np.float64 else None
        return cls(material, (vertices, parents), points, children, incidence, cosine, boxes)

    def has_receiver(self, eye, level, basis, reach, weight):
        # A map with no receivers changes water shading. A sampled source
        # corner inside the aperture proves that at least one child survives.
        # On an inconclusive sample let the normal CPU face test decide.
        vertices, parents = self.source
        sample = parents[::max(1, len(parents) // 512)]
        close = _near_rows(eye, (vertices, sample), reach)
        points = vertices[sample[close, 0]]
        if weight is not None:
            if weight <= 0:
                return False
            points = points[level - points[:, 2] < SHALLOW_STILL_WATER_DEPTH_M[1]]
        if not len(points):
            return False
        screen, radius, _ = _project_aperture(eye, level, points, basis)
        x, y, forward = screen.T
        return np.any((radius < reach) & (forward > .05) & (abs(x) < forward) & (abs(y) < forward))

    @staticmethod
    def _boxes(vertices, parents):
        # Bin by centre but bound entire triangles, including long edges
        # crossing cell boundaries. The deepest corner bounds refraction.
        corners = vertices[parents]
        cells = np.floor(corners[:, :, :2].mean(axis=1) / 2.)
        _, groups = np.unique(cells, axis=0, return_inverse=True)
        lo = np.full((groups.max() + 1, 3), np.inf)
        hi = np.full_like(lo, -np.inf)
        np.minimum.at(lo, groups, corners.min(axis=1))
        np.maximum.at(hi, groups, corners.max(axis=1))
        boxes = np.repeat(lo[:, None], 4, axis=1)
        boxes[:, 1:3, 0] = hi[:, None, 0]
        boxes[:, 2:, 1] = hi[:, None, 1]
        return boxes

    def mesh(self, eye, reach, sun_inside, level=None, basis=None):
        if (
            basis is not None and self.boxes is not None and eye[2] - level > .01
            and not _bed_support(self.boxes, eye, level, basis)[0].any()
        ):
            return None
        rows = _near_rows(eye, self.source, reach)
        if basis is not None:
            vertices, parents = self.source
            rows = rows[_bed_selection(vertices, parents[rows], eye, level, basis)]
        if not len(rows):
            return None
        # Preserve subdivision order and the lexicographic material anchor.
        # Normals depend on which neighbours survived source selection.
        faces = np.take(self.children, rows, axis=1).reshape(-1, 3)
        incidence = np.bincount(faces.ravel(), minlength=len(self.vertices))
        used = incidence > 0
        index = np.cumsum(used, dtype=np.int32) - 1
        cosine = self.cosine[used]
        # The selected faces form a subset. Equal corner counts guarantee
        # identical neighbours in the original summation order.
        boundary = used & (incidence != self.incidence)
        if boundary.any():
            normals = vertex_normals(self.vertices, faces, used=boundary)
            cosine[index[boundary]] = np.maximum(0, normals @ sun_inside)
        return self.material, self.vertices[used], index[faces], cosine, None


@dataclass(frozen=True, slots=True)
class BedDraw:
    patch: BedPatch
    bed: BedAppearance
    origin: np.ndarray
    uniforms: dict


def _bed_mesh(vertices, close, sun_inside, material, blend):
    payload = vertices if blend is None else np.column_stack((vertices, blend))
    points, faces = _refined_bed(payload[close], _bed_levels(material))
    vertices = points[:, :3]
    normals = vertex_normals(vertices, faces)
    blend = None if blend is None else points[:, 3]
    return material, vertices, faces, np.maximum(0, normals @ sun_inside), blend


@dataclass(frozen=True, slots=True)
class PlantDraw:
    mesh: tuple
    placements: np.ndarray
    uniforms: dict
    albedo: tuple


def capture_meshes(
    world, body, bed, level, clip_matrix, sun_inside, *, reach=CAPTURE_RANGE_M, plant_faces=None, plants=None,
    include_bed=True, patch=None, instance=None,
):
    if include_bed and patch is not None:
        mesh = patch.mesh(world.eye, reach, sun_inside, level, clip_matrix)
        if mesh is not None:
            yield mesh
    elif include_bed:
        vertices = bed[0]
        close = _bed_candidates(vertices, _near_bed(world.eye, bed, reach), world.eye, level, clip_matrix)
        if len(close):
            yield _bed_mesh(vertices, close, sun_inside, *world.aquatic.bed_material(vertices))

    for field in world.aquatic.bed_rock_geometry.get(id(body), ()):
        normals = vertex_normals(field.vertices, field.faces)
        cosine = np.maximum(0, normals @ sun_inside)
        yield ROCK_BED_MATERIAL, field.vertices, field.faces, cosine, field.periphyton

    if body.water_class == "ocean":
        shore_rocks = getattr(world, "coastal_rock_fields", {}).items()
    else:
        lake_rocks = getattr(world, "lakeshore_rocks", {}).get(id(body))
        shore_rocks = (
            ((lakeshore_rock_material(lake_rocks), lake_rocks),) if lake_rocks is not None else ()
        )
    for material, rocks in shore_rocks:
        vertices, faces = rocks.mesh
        levels = np.minimum(body.heights(world.frame, vertices[:, :2]), level)
        payload = vertices if rocks.blend is None else np.column_stack((vertices, rocks.blend))
        points, clipped = _clip_submerged(payload, faces, levels)
        points, clipped = _clip_rock_footprint(points, clipped, body.footprint)
        if len(clipped):
            blend = None if rocks.blend is None else points[:, 3]
            yield material, points[:, :3], clipped, None, blend

    filaments = getattr(world, "lakeshore_filaments", {}).get(id(body))
    if filaments is not None:
        yield ALGAL_FILAMENTS, *filaments, None, None

    _, submerged = world.aquatic.waterline_geometry.get(id(body), ((), ()))
    for name, vertices, faces in submerged:
        # The floating leaf already supplies this silhouette at the interface.
        if name in (LILY_UNDERSIDE, CANOPY_UNDERSIDE):
            continue
        yield name, vertices, faces, None, None

    if plants is None:
        groups = _plant_groups(world, body, bed, level, sun_inside)
        visible_groups = ((group, _plant_mask(group.entries, clip_matrix)) for group in groups)
    else:
        visible_groups = plants.visible(world, body, bed, level, sun_inside, clip_matrix)
    for group, keep in visible_groups:
        if keep.any():
            visible = group.instances[keep]
            anchors, yaw, scale = visible[:, :3], visible[:, 3], visible[:, 4]
            turns, light = group.turns[keep], group.light[keep]
            for name, mesh in group.meshes.items():
                if instance is not None:
                    draw = instance(name, mesh, anchors, scale, turns, light)
                    if draw is not None:
                        yield draw
                        continue
                selected = None
                if plant_faces is not None:
                    selected = plant_faces(mesh, anchors, turns, scale, world.eye, level, clip_matrix)
                    if selected is not None and not len(selected):
                        continue
                yield name, *_plant_mesh(mesh, anchors, yaw, scale, turns, light, selected), None


def _clip_submerged(vertices, faces, levels):
    return clip_triangles(vertices, faces, levels - vertices[:, 2])


def _transmission_meshes(world, level, ford):
    for name, vertices, faces in submerged_ford_surfaces(ford):
        water = ford.body.heights(world.frame, vertices[:, :2])
        vertices, faces = _clip_submerged(vertices, faces, np.minimum(water, level))
        if len(faces):
            yield name, vertices, faces, None, None, None


def _transmission_bodies(world):
    beds = {id(body): (body, bed) for body, bed in world.aquatic.water_beds}
    fords = defaultdict(list)
    for ford in getattr(world, "fords", ()):
        identity = id(ford.body)
        beds.setdefault(identity, (ford.body, None))
        fords[identity].append(ford)
    for identity, (body, bed) in beds.items():
        yield body, bed, fords.get(identity, ())


def _sandy_film_mesh(ground, swash, eye, reach):
    approach = swash.contact.intersection(shapely.Point(eye[:2]).buffer(reach))
    if approach.is_empty:
        return None
    film = (
        swash.sand.intersection(approach.buffer(swash.profile.reach_m))
        .difference(swash.body.footprint)
    )
    if film.is_empty:
        return None
    vertices, faces = ground
    triangles = np.asarray(vertices)[np.asarray(faces)]
    low, high = np.asarray(film.bounds).reshape(2, 2)
    close = (triangles[..., :2].min(axis=1) <= high).all(axis=1)
    close &= (triangles[..., :2].max(axis=1) >= low).all(axis=1)
    triangles = triangles[close]
    cells = shapely.intersection(shapely.polygons(triangles[..., :2]), film)
    points, indices = project_triangles(cells, triangles)
    if not len(indices):
        return None
    return index_triangles(points, indices)


def _sandy_film_aperture(world, swash, bed, basis, sun_inside, capture_range, pack):
    sand = SAND_BED_MATERIALS.get(world.mineral_shore.sand_material)
    if sand is None or world.aquatic.bed_material(bed[0])[0] != sand:
        return None
    full_reach, reach = capture_range
    mesh = _sandy_film_mesh(world.local["ground"], swash, world.eye, reach)
    if mesh is None:
        return None
    vertices, faces = mesh
    screen = (vertices - world.eye) @ basis.T
    screen_x, screen_y, forward = screen.T
    radius = np.linalg.norm(vertices[:, :2] - world.eye[:2], axis=1)
    opacity = 1 - smoothstep(np.clip((radius - full_reach) / (reach - full_reach), 0, 1))
    visible = (forward > 0.05) & (opacity > 0)
    selected = aperture_faces(faces, screen_x, screen_y, forward, visible)
    if not len(selected):
        return None
    # Continue the same sand with a negligible water path on the landward side.
    # Submerged receivers retain priority where the projections overlap.
    order = 0.995 + 0.004 * np.minimum(radius / reach, 1)
    cosine = np.maximum(0, vertex_normals(vertices, faces) @ sun_inside)
    zero = np.zeros(len(vertices))
    return pack(
        sand, screen, vertices, selected, cosine, np.ones(len(vertices)), opacity, zero,
        film_order=order,
    )


def _clip_coordinates(clip, projected, lengths, film_order=None):
    z = 1 - 2 / (1 + lengths / 2) if film_order is None else film_order
    clip[:, 0] = projected[:, 0]
    clip[:, 1] = projected[:, 1]
    clip[:, 2] = z * projected[:, 2]
    clip[:, 3] = projected[:, 2]


def _pack_aperture(
    name, screen, vertices, faces, cosine, blend, opacity, distance,
    *, level, sun_up, direct_sun, optics, decay, rows=None, film_order=None,
):
    """Gather only referenced receivers, directly into the upload streams."""
    appearance = bed_appearance(name, level, blend is not None)
    reflectance = 1.0 if appearance is not None else surface_properties(name)[1]
    count = len(vertices) if rows is None else len(rows)
    # A resident bed gets its clip coordinates when the camera is known.
    clip = np.empty((count if screen is not None else 0, 4), dtype="f4")
    light = np.empty((count, 4), dtype="f4")
    sunlight = np.empty_like(light)
    veil = np.empty_like(light)
    receiver = np.empty((count, 3), dtype="f4")
    # Keep the double-precision optical intermediates local to one block.
    for first in range(0, count, RAY_BLOCK):
        batch = slice(first, first + RAY_BLOCK)
        if rows is None:
            source = batch
            points = vertices[batch]
        else:
            source = rows[batch]
            points = np.take(vertices, source, axis=0)
        lengths = distance[source]
        if film_order is None:
            depth = np.maximum(0, level - points[:, 2])
        else:
            depth = np.zeros_like(lengths)
        if screen is not None:
            projected = screen[batch] if rows is None else np.take(screen, source, axis=0)
            _clip_coordinates(clip[batch], projected, lengths, None if film_order is None else film_order[source])
        receiver[batch, 0] = points[:, 0]
        receiver[batch, 1] = points[:, 1]
        receiver[batch, 2] = depth
        diffuse, beam, scatter = transmitted_light(
            depth, lengths, sun_up, direct_sun, optics, reflectance,
        )
        if appearance is None:
            beam *= cosine[batch, None]
        light[batch, :3] = diffuse
        sunlight[batch, :3] = beam
        veil[batch, :3] = scatter
        light[batch, 3] = opacity[source]
        sunlight[batch, 3] = cosine[batch]
        veil[batch, 3] = 0 if blend is None else blend[source]
    return ApertureBatch(clip, light, sunlight, veil, receiver, faces, appearance, decay)


def _coverage(name, vertices, blend, radius, shallow_weight, *, world, lagoon, level, reach, full_reach):
    opacity = 1 - smoothstep(np.clip((radius - full_reach) / (reach - full_reach), 0, 1))
    if lagoon is not None:
        observed = lagoon.coverage(world.frame, vertices[:, :2])
        near = 1 - smoothstep(np.clip((radius - 17.0) / (CAPTURE_RANGE_M - 17.0), 0, 1))
        opacity *= np.maximum(observed, near)
    if shallow_weight is not None:
        start, stop = SHALLOW_STILL_WATER_DEPTH_M
        depth = level - vertices[:, 2]
        bed_opacity = shallow_weight * (
            1 - smoothstep(np.clip((depth - start) / (stop - start), 0, 1))
        )
        if blend is not None and (
            name in (SHINGLE_BED, EVAPORITE_MAT_BED) or name in MINERAL_BED_BLENDS
        ):
            bed_opacity = np.maximum(bed_opacity, blend)
        opacity *= bed_opacity
    return opacity


@dataclass(frozen=True, slots=True)
class PreparedBed:
    """Fixed-eye optical data in world space, before the camera projection."""

    offsets: np.ndarray
    lengths: np.ndarray
    covered: np.ndarray
    batch: ApertureBatch

    def project(self, basis):
        screen = self.offsets @ basis.T
        x, y, forward = screen.T
        visible = (forward > .05) & self.covered
        if not visible.any():
            return None
        faces = aperture_faces(self.batch.faces, x, y, forward, visible)
        if not len(faces):
            return None
        clip = np.empty((len(screen), 4), dtype="f4")
        _clip_coordinates(clip, screen, self.lengths)
        return replace(self.batch, clip=clip, faces=faces)


class TransmissionGeometry:
    """Retain one refined bed per water body and reproject plants on travel."""

    def __init__(self):
        self.plants = TransmissionPlants()
        self.eye = None
        self.beds = {}
        self.patches = {}
        self.boundaries = {}
        # Limit all-direction refinement across bodies to two triangles per
        # capture sample. Larger patches retain directional source culling.
        self.remaining = 2 * CAPTURE_SIZE[0] * CAPTURE_SIZE[1]

    def patch(self, body, eye, level=None):
        if id(body) in self.patches:
            patch, margin, minimum = self.patches[id(body)]
            if minimum is not None and (level is None or level < minimum):
                return None
            if np.linalg.norm(eye[:2] - self.eye[:2]) < margin - 1e-6:
                return patch
        return None

    def _gpu_parents(self, key, bed, ranges, reach, level, weight, count):
        """Prefer complete coverage when it fits the shared refinement budget."""
        capacity = self.remaining // 64
        halo = np.count_nonzero(ranges < reach + 2.)
        budget = min(capacity, max(halo, 5 * count // 4))
        if weight is not None:
            shallow = _shallow_parents(bed, level, budget)
            if shallow is not None:
                # Leave half the centimetre guard for numerical error.
                return shallow, np.inf, level - .005
        # Allow up to 50% extra instead of 25% only if this eliminates
        # the travel boundary altogether.
        if len(ranges) <= min(capacity, 3 * count // 2):
            return bed[1], np.inf, None
        if halo > capacity:
            return None, 0., None
        rows, margin = _travel_patch(ranges, reach, budget)
        if np.isfinite(margin):
            self.boundaries[key] = BedBoundary.prepare(ranges, rows, reach)
        return bed[1][rows], margin, None

    def bed(self, world, body, bed, level, sun_inside, reach, weight, coverage, pack, *, project_on_gpu=False):
        if self.eye is None:
            self.eye = world.eye.copy()
        elif not np.array_equal(world.eye, self.eye):
            # Only GPU patches trace new optical paths as the camera moves.
            if project_on_gpu and isinstance(self.beds.get(id(body)), BedPatch):
                patch = self.patch(body, world.eye, level)
                if patch is None and (boundary := self.boundaries.get(id(body))) is not None:
                    travel = np.linalg.norm(world.eye[:2] - self.eye[:2])
                    if boundary.covered(bed, world.eye, travel, level, reach):
                        return self.beds[id(body)]
                return patch
            return None
        key = id(body)
        if key not in self.beds:
            self.beds[key] = self._prepare_bed(
                key, world, bed, level, sun_inside, reach, weight, coverage, pack, project_on_gpu,
            )
        result = self.beds[key]
        return None if isinstance(result, BedPatch) and not project_on_gpu else result

    def _prepare_bed(self, key, world, bed, level, sun_inside, reach, weight, coverage, pack, project_on_gpu):
        ranges = _bed_ranges(world.eye, bed)
        close = bed[1][ranges < reach]
        fits = 64 * len(close) <= self.remaining
        can_trim = project_on_gpu and weight is not None and self.remaining >= 64
        if not len(close) or not (fits or can_trim):
            return None
        name, blend = world.aquatic.bed_material(bed[0])
        # A blend seam can change ownership when the first source
        # face disappears. Preserve per-view refinement in that case.
        gpu = project_on_gpu and blend is None and bed_appearance(name, level, False) is not None
        if gpu:
            parents, margin, minimum = self._gpu_parents(
                key, bed, ranges, reach, level, weight, len(close),
            )
        else:
            margin, minimum = 2., None
            parents = bed[1][ranges < reach + margin] if blend is None else None
        if parents is not None and 64 * len(parents) <= self.remaining:
            patch = BedPatch.prepare(name, bed[0], parents, sun_inside)
            self.patches[key] = patch, margin, minimum
            self.remaining -= patch.children.size // 3
            if gpu:
                return patch
            name, vertices, faces, cosine, blend = patch.mesh(world.eye, reach, sun_inside)
        elif not fits:
            return None
        else:
            name, vertices, faces, cosine, blend = _bed_mesh(bed[0], close, sun_inside, name, blend)
            self.remaining -= len(faces)
        entries, lengths = flat_aperture(world.eye, level, vertices)
        offsets = entries - world.eye
        x, y = offsets[:, :2].T
        opacity = coverage(name, vertices, blend, np.sqrt(x * x + y * y), weight)
        batch = pack(name, None, vertices, faces.astype("i4", copy=False), cosine, blend, opacity, lengths)
        return PreparedBed(offsets, lengths, opacity > 0, replace(batch, resident=True))


def aperture_geometry(world, direct_sun, *, visible_faces=None, plant_faces=None, prepared=None, instanced=False):
    if world.submerged is not None:
        return
    right, up = camera_axes(world.look)
    width, height = CAPTURE_SIZE
    basis = np.array(
        (right * world.focal / (width / 2), up * world.focal / (height / 2), world.look)
    )
    sun_inside = refracted_sun(world.sun)
    eye = shapely.Point(world.eye[:2])
    survey = getattr(world.aquatic, "coastal_survey", None)
    film = getattr(world, "shore_appearance", None)
    swashes = (
        {id(swash.body): swash for swash in world.swashes}
        if film is not None and film.has_film else {}
    )
    started = False

    def instance(name, mesh, anchors, scale, turns, light, *, level, uniforms):
        # An empty map has different optical semantics. Until a batch
        # survives CPU clipping, retain the exact visibility test.
        if not started or bed_appearance(name, level, False) is not None:
            return None
        placements = np.column_stack((anchors - world.eye, scale, turns, light)).astype("f4", order="C")
        return PlantDraw(mesh, placements, uniforms, surface_properties(name)[1])

    for body, bed, fords in _transmission_bodies(world):
        if body.profile is not None:
            continue
        key = body.water_class, body.source_id
        lagoon = world.aquatic.mapped_lagoons.get(key)
        configured = (
            lagoon is not None
            or (survey is not None and survey.key == key)
            or key in world.water_optics
            or key in world.rocky_habitats
        )
        reach = LAGOON_CAPTURE_M if lagoon is not None else CAPTURE_RANGE_M
        full_reach = 0.86 * reach if lagoon is not None else 17.0
        weight = 1.0 if configured else shallow_still_water_weight(body, eye)
        local_shingle = key in getattr(world.aquatic, "shingle_beds", {})
        deposit = getattr(world.aquatic, "bed_deposits", {}).get(key)
        local_cover = key in getattr(world.aquatic, "benthic_covers", {}) or (
            deposit is not None and deposit.material in MINERAL_BED_BLENDS
        )
        if weight <= 0 and not local_shingle and not local_cover and not fords:
            continue
        level = float(body.heights(world.frame, world.eye[None, :2])[0])
        if world.eye[2] <= level + 0.01:
            continue
        optics = body_optics(body, world.water_optics)
        decay = caustic_decay(optics, sun_inside[2])
        pack = partial(
            _pack_aperture, level=level, sun_up=world.sun[2],
            direct_sun=direct_sun, optics=optics, decay=decay,
        )
        swash = swashes.get(id(body))
        if bed is not None and swash is not None:
            film_batch = _sandy_film_aperture(
                world, swash, bed, basis, sun_inside, (full_reach, reach), pack,
            )
            if film_batch is not None:
                yield film_batch
                started = True
        coverage = partial(
            _coverage, world=world, lagoon=lagoon, level=level, reach=reach, full_reach=full_reach,
        )
        surroundings = ()
        bed_weight = None if configured else weight
        if bed is not None and (weight > 0 or local_shingle or local_cover):
            instance_draw = None
            gpu = instanced and lagoon is None
            if gpu:
                ambient, beam, scatter = _water_lighting(world.sun[2], direct_sun, optics)
                uniforms = {
                    "air": world.eye[2] - level, "indexSquared": WATER_IOR**2,
                    "right": basis[0], "up": basis[1], "forward": basis[2],
                    "rangeFade": (full_reach, reach), "depthFade": SHALLOW_STILL_WATER_DEPTH_M,
                    "weight": -1. if bed_weight is None else bed_weight,
                    "extinction": optics.extinction, "diffuse": optics.diffuse_extinction,
                    "ambient": ambient, "beam": beam, "scatter": scatter, "causticDecay": decay,
                }
                instance_draw = partial(instance, level=level, uniforms=uniforms)
            fixed = None
            if prepared is not None:
                fixed = prepared.bed(
                    world, body, bed, level, sun_inside, reach, bed_weight, coverage, pack, project_on_gpu=gpu,
                )
                if isinstance(fixed, BedPatch):
                    if started or fixed.has_receiver(world.eye, level, basis, reach, bed_weight):
                        appearance = bed_appearance(fixed.material, level, False)
                        origin = np.array([*prepared.eye[:2], level])
                        yield BedDraw(fixed, appearance, origin, uniforms)
                        started = True
                    else:
                        fixed = None
                elif fixed is not None:
                    projected = fixed.project(basis)
                    if projected is not None:
                        yield projected
                        started = True

            surroundings = capture_meshes(
                world, body, bed, level, basis, sun_inside, reach=reach, plant_faces=plant_faces,
                plants=prepared.plants if prepared is not None else None, include_bed=fixed is None,
                patch=prepared.patch(body, world.eye, level) if prepared is not None and fixed is None else None,
                instance=instance_draw,
            )
        for batch in chain(
            (mesh if isinstance(mesh, PlantDraw) else (*mesh, bed_weight) for mesh in surroundings),
            chain.from_iterable(
                _transmission_meshes(world, level, ford) for ford in fords
            ),
        ):
            if isinstance(batch, PlantDraw):
                yield batch
                continue
            name, vertices, faces, cosine, blend, shallow_weight = batch
            screen, radius, distance = _project_aperture(world.eye, level, vertices, basis)
            screen_x, screen_y, forward = screen.T
            opacity = coverage(name, vertices, blend, radius, shallow_weight)
            visible = (forward > 0.05) & (opacity > 0)
            if not visible.any():
                continue
            selected = aperture_faces(faces, screen_x, screen_y, forward, visible)
            if not len(selected):
                continue
            # Amortize the extra raster pass on dense meshes. Only filter
            # batches with a fixed receiver anchor and precomputed normals.
            if (
                visible_faces is not None and cosine is not None
                and len(selected) >= 131072 and len(vertices) <= 4 * len(selected)
            ):
                clip = np.empty((len(vertices), 4), dtype="f4")
                _clip_coordinates(clip, screen, distance)
                selected = visible_faces(clip, selected)
                del clip
            used = np.zeros(len(vertices), dtype=bool)
            used[selected] = True
            if cosine is None:
                normals = vertex_normals(vertices, faces, used=used)
                cosine = 0.7 * np.abs(normals @ sun_inside) + 0.12
                rows = np.flatnonzero(used)
            else:
                # Keep the original anchor for material detail and caustics.
                used[0] = True
                rows = np.flatnonzero(used)
                cosine = cosine[rows]
            index = np.empty(len(vertices), dtype=np.int32)
            index[rows] = np.arange(len(rows), dtype=np.int32)
            faces = index[selected]
            yield pack(name, screen, vertices, faces, cosine, blend, opacity, distance, rows=rows)
            started = True


def _water_lighting(sun_up, direct_sun, optics):
    ambient = 0.25 * daylight(sun_up)
    cosine_air = max(0.0, sun_up)
    cosine_water = np.sqrt(1 - (1 - cosine_air**2) / WATER_IOR**2)
    s = (cosine_air - WATER_IOR * cosine_water) / (cosine_air + WATER_IOR * cosine_water)
    p = (WATER_IOR * cosine_air - cosine_water) / (WATER_IOR * cosine_air + cosine_water)
    # Express the transmitted beam per area perpendicular to the refracted
    # ray. Its flux across a horizontal surface is the air-side projected flux.
    throughput = (1 - 0.5 * (s**2 + p**2)) * cosine_air / cosine_water
    beam = np.asarray(direct_sun) * (throughput / np.pi)
    scatter = np.asarray(optics.scatter) * daylight(sun_up)
    return ambient, beam, scatter


def transmitted_light(depth, distance, sun_up, direct_sun, optics, reflectance):
    """Return substrate diffuse and direct terms and the independent water veil."""
    through, incident, veil = water_path_terms(distance, 0, depth, optics)
    ambient, beam, scatter = _water_lighting(sun_up, direct_sun, optics)
    substrate = reflectance * incident * through
    return substrate * ambient, substrate * beam, scatter * veil
