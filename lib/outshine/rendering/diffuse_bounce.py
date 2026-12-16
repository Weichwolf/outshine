"""Bake one diffuse sunlight bounce for the street lighting reference."""

from dataclasses import dataclass
from time import perf_counter

import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from outshine.materials.glazing import WINDOW_GLAZING
from outshine.materials.needle_litter import NEEDLE_FLOOR, NEEDLE_TRAIL
from outshine.materials.palette import (
    DIFFUSE_TRANSMISSION,
    METALLIC,
    SURFACES,
    surface_properties,
)
from outshine.materials.pavement_rain import PAVEMENT_ALBEDO, PAVEMENT_BASE
from outshine.rendering.irradiance_mesh import (
    GROUND_RECEIVERS,
    mesh_points,
    mesh_triangles,
    refine_receivers,
)
from outshine.rendering.ray_instances import InstancedRays, RayInstance
from outshine.terrain.open_trails import TRAIL_BLEND_TARGETS

RECEIVER_REACH_M = 38.0
BARK_RECEIVER_REACH_M = 9.0
REFLECTION_REACH_M = 100.0
SUN_OCCLUSION_REACH_M = 200.0
RECEIVER_SPACING_M = 1.0
SURFACE_BIAS_M = 0.03
ATTRIBUTE = "Reflected sunlight"
FACADES = {"wall", "street base", "foundation", "street trim", "portal stone"}
RECEIVERS = (
    FACADES
    | GROUND_RECEIVERS
    | {
        "window sill",
        "frame",
    }
)
WOODLAND_RECEIVERS = {
    "forest floor", "unpaved path", NEEDLE_FLOOR, NEEDLE_TRAIL, *TRAIL_BLEND_TARGETS, "meadow",
}
DECK_RECEIVERS = WOODLAND_RECEIVERS | {
    "bridge deck",
    "bridge structural concrete",
    "retaining wall",
}
WOODLAND_BARK = {
    "oak bark", "beech bark", "chestnut bark", "spruce bark", "Scots pine bark", "borneo broadleaf bark",
}


@dataclass(frozen=True)
class ReceiverBatch:
    mesh: object
    loops: np.ndarray
    positions: np.ndarray
    normals: np.ndarray
    reach: float


def smooth_corner_normals(mesh, selected_loops, transform):
    normals = np.empty(3 * len(mesh.loops), dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", normals)
    normals = normals.reshape(-1, 3)[selected_loops] @ np.linalg.inv(transform[:3, :3])
    length = np.linalg.norm(normals, axis=1, keepdims=True)
    return normals / np.maximum(length, 1e-10)


def collect_receivers(scene, extra):
    bpy.context.view_layer.update()
    camera = scene.camera.matrix_world
    eye = np.asarray(camera.translation)
    right, up, backward = np.asarray(camera.to_3x3()).T
    film = np.max(np.abs(scene.camera.data.view_frame(scene=scene)), axis=0)
    tan_x, tan_y = film[:2] / film[2]
    batches = []
    has_facade = False
    materials = RECEIVERS | extra
    for obj in scene.objects:
        if obj.type != "MESH" or len(obj.data.materials) != 1:
            continue
        mesh = obj.data
        surface = mesh.materials[0]
        material = surface.get(PAVEMENT_BASE, surface.name).partition(" #")[0]
        if material not in materials:
            continue
        mesh.calc_loop_triangles()
        index = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", index)
        transform = np.asarray(obj.matrix_world)
        corners = mesh_points(mesh, transform)[index.reshape(-1, 3)]
        centres = corners.mean(axis=1)
        vectors = corners - centres[:, None, :]
        normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        length = np.linalg.norm(normal, axis=1)
        relative = centres - eye
        depth = relative @ -backward
        margin = 1.0 + np.linalg.norm(vectors, axis=2).max(axis=1)
        bark = material in WOODLAND_BARK
        reach = BARK_RECEIVER_REACH_M if bark else RECEIVER_REACH_M
        keep = (
            (length > 1e-7)
            & (np.linalg.norm(relative, axis=1) < reach + margin)
            & (depth + margin > 0)
            & (abs(relative @ right) < 1.18 * tan_x * depth + margin)
            & (abs(relative @ up) < 1.18 * tan_y * depth + margin)
            & (np.sum(normal * relative, axis=1) < 0)
        )
        if not keep.any():
            continue
        has_facade |= material in FACADES
        loops = np.empty(3 * len(mesh.loop_triangles), dtype=np.int32)
        mesh.loop_triangles.foreach_get("loops", loops)
        loops = loops.reshape(-1, 3)[keep].ravel()
        # Face-local offsets can give opposite sides of a shared edge different irradiance.
        positions = corners[keep].reshape(-1, 3)
        normals = (
            smooth_corner_normals(mesh, loops, transform)
            if bark
            else np.repeat(normal[keep] / length[keep, None], 3, axis=0)
        )
        batches.append(ReceiverBatch(mesh, loops, positions, normals, reach))
    return batches if has_facade or extra else []


def street_receivers(scene, *, below_deck=False, woodland=False):
    extra = set()
    if below_deck:
        extra = DECK_RECEIVERS
    elif woodland:
        extra = WOODLAND_RECEIVERS | WOODLAND_BARK
    batches = collect_receivers(scene, extra)
    if refine_receivers(
        scene,
        batches,
        RECEIVER_REACH_M,
        2 * RECEIVER_SPACING_M,
        GROUND_RECEIVERS | (extra - WOODLAND_BARK),
    ):
        return collect_receivers(scene, extra)
    return batches


def surface_scattering(name, albedo=1.0):
    if name is None:
        return np.zeros((2, 3))
    base = name.partition(" #")[0]
    if base not in SURFACES or base in {
        "glass", WINDOW_GLAZING, "water", "regional water"
    }:
        return np.zeros((2, 3))
    _, colour, _ = surface_properties(name)
    colour = np.asarray(colour) * albedo
    transmission = DIFFUSE_TRANSMISSION.get(base, 0)
    reflection = (1 - METALLIC.get(base, 0)) * (1 - transmission)
    return np.array([colour * reflection, colour * transmission])


def face_materials(mesh, slots):
    ids = np.empty(len(mesh.loop_triangles), dtype=np.int32)
    mesh.loop_triangles.foreach_get("material_index", ids)
    indices = np.array(
        [slots[m.name if m is not None else None] for m in mesh.materials] or [0],
        dtype=np.int32,
    )
    return indices[ids]


def static_ray_mesh(objects, lower, upper, slots):
    vertices, faces, materials = [], [], []
    offset = 0
    for mesh, transform in objects:
        points = mesh_points(mesh, transform)
        triangles = mesh_triangles(mesh)
        if not len(triangles):
            continue
        xyz = points[triangles]
        keep = np.all((xyz.min(axis=1) <= upper) & (xyz.max(axis=1) >= lower), axis=1)
        if not keep.any():
            continue
        used, packed = np.unique(triangles[keep], return_inverse=True)
        vertices.append(points[used])
        faces.append(packed.reshape(-1, 3) + offset)
        materials.append(face_materials(mesh, slots)[keep])
        offset += len(used)
    tree = BVHTree.FromPolygons(
        np.concatenate(vertices).tolist() if vertices else [],
        np.concatenate(faces).tolist() if faces else [],
        all_triangles=True,
    )
    return tree, np.concatenate(materials) if materials else np.empty(0, np.int32)


@dataclass(frozen=True)
class LightingRays:
    tree: object
    face_materials: np.ndarray
    reflectance: np.ndarray
    transmittance: np.ndarray


def reflection_index(graph, eye, sunlight, *, reflected_sky=False):
    reach = RECEIVER_REACH_M + REFLECTION_REACH_M + 2 * SURFACE_BIAS_M
    sunward = np.asarray(sunlight) * SUN_OCCLUSION_REACH_M
    lower = eye - reach + np.minimum(sunward, 0)
    upper = eye + reach + np.maximum(sunward, 0)
    if reflected_sky:
        sky_reach = reach + REFLECTION_REACH_M
        lower = np.minimum(lower, eye - sky_reach)
        upper = np.maximum(upper, eye + sky_reach)
    objects, placements = [], []
    for instance in graph.object_instances:
        obj = instance.object
        if obj.type != "MESH" or not len(obj.data.polygons):
            continue
        transform = np.asarray(instance.matrix_world)
        box = np.asarray(obj.bound_box) @ transform[:3, :3].T + transform[:3, 3]
        low, high = box.min(axis=0) - 1e-5, box.max(axis=0) + 1e-5
        if np.any(high < lower) or np.any(low > upper):
            continue
        if instance.is_instance:
            bounds = (*low.tolist(), *high.tolist())
            placements.append((obj.data, instance.matrix_world.copy(), bounds))
        else:
            objects.append((obj.data, transform))
    names = (None, *bpy.data.materials.keys())
    slots = {name: i for i, name in enumerate(names)}
    scattering = [surface_scattering(None)]
    for name in names[1:]:
        material = bpy.data.materials[name]
        scattering.append(
            surface_scattering(
                material.get(PAVEMENT_BASE, name), material.get(PAVEMENT_ALBEDO, 1.0)
            )
        )
    reflection, transmission = np.asarray(scattering).transpose(1, 0, 2)
    static, materials = static_ray_mesh(objects, lower, upper, slots)
    if not placements:
        return LightingRays(static, materials, reflection, transmission)

    face_indices = [materials]
    face_offset = len(materials)
    prototypes, instances = {}, []
    for mesh, transform, bounds in placements:
        key = mesh.as_pointer()
        if key not in prototypes:
            triangles = mesh_triangles(mesh)
            native = BVHTree.FromPolygons(
                mesh_points(mesh).tolist(), triangles.tolist(), all_triangles=True
            )
            prototypes[key] = native, face_offset
            face_indices.append(face_materials(mesh, slots))
            face_offset += len(triangles)
        native, offset = prototypes[key]
        instances.append(RayInstance.make(native, offset, transform, bounds))
    return LightingRays(
        InstancedRays(static, instances),
        np.concatenate(face_indices),
        reflection,
        transmission,
    )


def hemisphere_directions(count):
    step = np.arange(count)
    radial_square = (step + 0.5) / count
    phase = np.remainder(step * ((np.sqrt(5) - 1) / 2), 1) * (2 * np.pi)
    radius = np.sqrt(radial_square)
    return np.column_stack(
        (radius * np.cos(phase), radius * np.sin(phase), np.sqrt(1 - radial_square))
    )


def hemisphere_basis(normal):
    axis = Vector((0, 0, 1)) if abs(normal.z) < 0.95 else Vector((1, 0, 0))
    tangent = normal.cross(axis).normalized()
    return tangent, normal.cross(tangent), normal


def hemisphere_rays(point, normal, directions):
    normal = Vector(normal).normalized()
    origin = Vector(point) + normal * SURFACE_BIAS_M
    return origin, directions @ np.asarray(hemisphere_basis(normal))


def reflected_rgb(index, point, normal, sunlight, directions):
    tree = index.tree
    origin, world_directions = hemisphere_rays(point, normal, directions)
    radiance = np.zeros(3)
    for direction in world_directions:
        hit, surface, face, _ = tree.ray_cast(origin, direction, REFLECTION_REACH_M)
        if face is None:
            continue
        cosine = surface.dot(sunlight)
        colour = index.reflectance[index.face_materials[face]]
        if cosine <= 0 or not colour.any():
            continue
        obstruction = tree.ray_cast(
            hit + surface * SURFACE_BIAS_M, sunlight, SUN_OCCLUSION_REACH_M
        )[2]
        if obstruction is None:
            radiance += cosine * colour
    return radiance


def apply_bounce_material(material):
    tree = material.node_tree
    bsdf = tree.nodes["Principled BSDF"]
    base = bsdf.inputs["Base Color"]
    field = tree.nodes.new("ShaderNodeVertexColor")
    field.layer_name = ATTRIBUTE
    modulate = tree.nodes.new("ShaderNodeVectorMath")
    modulate.operation = "MULTIPLY"
    tree.links.new(field.outputs["Color"], modulate.inputs[0])
    if base.is_linked:
        tree.links.new(base.links[0].from_socket, modulate.inputs[1])
    else:
        modulate.inputs[1].default_value = base.default_value[:3]
    tree.links.new(modulate.outputs[0], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1


@dataclass(frozen=True)
class ReceiverSamples:
    positions: np.ndarray
    normals: np.ndarray
    fade: np.ndarray
    active: np.ndarray
    first: np.ndarray
    lookup: np.ndarray

    def expand(self, values):
        irradiance = np.zeros_like(self.positions)
        irradiance[self.active] = values[self.lookup] * self.fade[self.active, None]
        return irradiance


def receiver_samples(batches, eye):
    positions = np.concatenate([batch.positions for batch in batches])
    normals = np.concatenate([batch.normals for batch in batches])
    reaches = np.concatenate(
        [np.full(len(batch.loops), batch.reach) for batch in batches]
    )
    bark = reaches == BARK_RECEIVER_REACH_M
    fade_distance = np.where(bark, 2.0, 8.0)
    fade = np.clip(
        (reaches - np.linalg.norm(positions - eye, axis=1)) / fade_distance, 0, 1
    )
    active = np.flatnonzero(fade)
    normal_bins = np.where(bark[active], 3, 12)
    keys = np.c_[
        np.floor(positions[active] / RECEIVER_SPACING_M),
        normal_bins,
        np.round(normals[active] * normal_bins[:, None]),
    ]
    _, first, lookup = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    return ReceiverSamples(positions, normals, fade, active, active[first], lookup)


def write_irradiance(batches, irradiance, name, *, fade=None):
    start_loop = 0
    materials = set()
    for batch in batches:
        stop = start_loop + len(batch.loops)
        pixels = np.zeros((len(batch.mesh.loops), 4), dtype=np.float32)
        np.maximum.at(pixels[:, :3], batch.loops, irradiance[start_loop:stop])
        if fade is None:
            pixels[:, 3] = 1
        else:
            np.maximum.at(pixels[:, 3], batch.loops, fade[start_loop:stop])
        attr = batch.mesh.color_attributes.new(
            name=name, type="FLOAT_COLOR", domain="CORNER"
        )
        attr.data.foreach_set("color", pixels.ravel())
        materials.add(batch.mesh.materials[0])
        start_loop = stop
    return materials


def bake_sun_bounce(scene, sun, batches, *, index=None):
    start = perf_counter()
    eye = np.asarray(scene.camera.matrix_world.translation)
    samples = receiver_samples(batches, eye)
    if not len(samples.first):
        return 0, perf_counter() - start
    sunlight = -(sun.matrix_world.to_3x3() @ Vector((0, 0, -1))).normalized()
    directions = hemisphere_directions(128)
    if index is None:
        index = reflection_index(bpy.context.evaluated_depsgraph_get(), eye, sunlight)
    strength = sun.data.energy * np.asarray(sun.data.color) / (np.pi * len(directions))
    values = strength * np.array(
        [
            reflected_rgb(
                index, samples.positions[i], samples.normals[i], sunlight, directions
            )
            for i in samples.first
        ]
    )
    for material in write_irradiance(batches, samples.expand(values), ATTRIBUTE):
        apply_bounce_material(material)
    bpy.context.view_layer.update()
    return len(values), perf_counter() - start
