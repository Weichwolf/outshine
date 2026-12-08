from types import SimpleNamespace

import numpy as np
import shapely

from outshine.contracts import Mesh
from outshine.geometry.clearance_cut import ClearanceCut
from outshine.geometry.mesh_buffers import MeshBuffers, boundary_edges, vertical_faces
from outshine.geometry.mesh_members import rectangular_member
from outshine.geometry.surface_overlay import face_height
from outshine.terrain.ground_surface import cut_terrain, indexed_surface_elevations

from .boarding_lifts import guard_opening
from .bridge_junctions import patch_mesh
from .bridges import cap_mesh, edge_guards, slab
from .bus_platforms import PEDESTRIAN_HEADROOM_M
from .bus_station_access import SLAB_DEPTH_M
from .lift_geometry import FLOOR, STEEL, draw_lift_shaft
from .road_grade_contacts import surface_index
from .surface import close_surface

HANGER_SPACING_M = 5.0
MAXIMUM_SUPPORT_GAP_M = 8.0
COLLAR_WIDTH_M = 0.26
COLLAR_DEPTH_M = 0.24


def _cut(area, bottom, height):
    vertices, faces = cap_mesh(area, lambda xy: np.full(len(xy), bottom))
    return ClearanceCut(vertices[faces], height)


def _draw_hangers(meshes, deck, axis, gallery, soffit):
    stations = np.linspace(
        3, axis.length - 3, max(1, int(np.ceil(axis.length / HANGER_SPACING_M)))
    )
    heights = indexed_surface_elevations((gallery.vertices, gallery.triangles))
    fitted = [0.0]
    for at in stations:
        xy = shapely.get_coordinates(
            shapely.line_interpolate_point(axis, [at - 0.05, at + 0.05])
        )
        tangent = xy[1] - xy[0]
        tangent /= np.linalg.norm(tangent)
        normal = tangent[::-1] * [-1, 1]
        centre = xy.mean(axis=0)
        ends = centre + np.outer([-1.0, 1.0], normal)
        beam = heights(centre[None, :])[0] - 0.38
        if not np.isfinite(beam) or not deck.footprint.covers(shapely.LineString(ends)):
            continue
        expected = deck.soffit(ends)
        supported = soffit(ends, ceiling=expected + 0.08)
        if not np.all(abs(supported - expected) < 0.08) or supported.min() < beam:
            continue
        left, right = ends
        rectangular_member(
            meshes,
            np.r_[left, beam],
            np.r_[right, beam],
            np.r_[tangent, 0],
            0.17,
            0.24,
            STEEL,
        )
        for end, roof in zip(ends, supported, strict=True):
            rectangular_member(
                meshes,
                np.r_[end, beam],
                np.r_[end, roof + 0.025],
                np.r_[normal, 0],
                0.08,
                0.08,
                STEEL,
            )
        fitted.append(at)
    return np.max(np.diff([*fitted, axis.length])) <= MAXIMUM_SUPPORT_GAP_M


def _draw_gallery(meshes, lift, entry):
    mesh = lift.gallery
    vertices, faces = cut_terrain(mesh.vertices, mesh.triangles, entry.floor.footprint)
    if not len(faces):
        return False
    solid = close_surface(Mesh(vertices, faces), SLAB_DEPTH_M)
    meshes.add(FLOOR, vertices, faces)
    meshes.add("bridge deck", solid.vertices, solid.triangles[len(faces) :])
    index = surface_index(mesh)

    def post_height(xy):
        owners = index.nearest(shapely.points(xy))
        return face_height(mesh, owners, xy)

    area = lift.gallery_area.difference(entry.floor.footprint)
    edge_guards(
        meshes,
        area,
        SimpleNamespace(height=post_height),
        access=(lift.entry_seam, lift.lower_door),
        all_edges=True,
        section_length=1.8,
    )
    return True


def _top_at_contact(mesh, index, xy):
    points = shapely.points(xy)
    site, face = index.query(points, "dwithin", 2e-6)
    valid = shapely.area(index.geometries[face]) > 1e-10
    site, face = site[valid], face[valid]
    out = np.full(len(xy), -np.inf)
    np.maximum.at(out, site, face_height(mesh, face, xy[site]))
    return out


def _draw_landing(meshes, landing, shaft, floor):
    area = shapely.union_all([landing.area, landing.ramp_area], grid_size=1e-8)
    flat = patch_mesh(
        landing.area,
        lambda xy: np.full(len(xy), landing.elevation),
        np.asarray(landing.door.centroid.coords[0]),
        0.30,
    )
    gate = shapely.union_all(
        [landing.seam, area.boundary.intersection(shaft.buffer(2e-6))]
    )
    boundary = area.boundary.difference(gate.buffer(2e-6))
    for mesh in (flat, landing.ramp):
        vertices, faces = mesh.vertices, mesh.triangles
        meshes.add(FLOOR, vertices, faces)
        edges = vertices[faces[:, [[0, 1], [1, 2], [2, 0]]]].reshape(-1, 2, 3)
        edges = boundary_edges(edges, boundary)
        if len(edges):
            other = floor(edges[:, :, :2].reshape(-1, 2)).reshape(-1, 2)
            seated = np.isfinite(other).all(axis=1)
            vertical_faces(meshes, "tunnel concrete", edges[seated], other[seated])
    patch = Mesh(
        np.vstack((flat.vertices, landing.ramp.vertices)),
        np.vstack((flat.triangles, landing.ramp.triangles + len(flat.vertices))),
    )
    index = surface_index(patch)

    def height(points):
        return face_height(patch, index.nearest(shapely.points(points)), points)

    edge_guards(
        meshes,
        area,
        SimpleNamespace(height=height),
        access=(gate,),
        all_edges=True,
        side_mounted=True,
        section_length=1.8,
    )
    return area


def draw_boarding_lifts(station, deck, entry, lifts):
    additions = MeshBuffers()
    cuts = {}
    soffit = indexed_surface_elevations(station["bridge deck"])
    original = Mesh(*map(np.asarray, station[FLOOR]))
    reference = surface_index(original)

    def original_floor(xy):
        return _top_at_contact(original, reference, xy)

    for lift in lifts:
        if not _draw_hangers(additions, deck, lift.axis, lift.gallery, soffit):
            return False
        if not _draw_gallery(additions, lift, entry):
            return False
        upper = lift.upper
        aperture = _cut(
            lift.shaft,
            lift.lower + 0.002,
            upper.elevation - lift.lower + PEDESTRIAN_HEADROOM_M,
        )
        approved = {"bridge deck", "tunnel concrete", FLOOR}
        for material, (vertices, faces) in station.items():
            if material not in approved and aperture.intersects_surface(
                vertices, faces
            ):
                return False
        for material in approved:
            cuts.setdefault(material, []).append(aperture)
        cuts.setdefault("bridge metal", []).append(
            guard_opening(lift.entry_seam, entry.floor.elevation)
        )
        area = _draw_landing(additions, upper, lift.shaft, original_floor)
        z0 = (
            float(
                min(deck.height(shapely.get_coordinates(area)).min(), upper.elevation)
            )
            - 0.15
        )
        layer = reference.query(area, "intersects")
        layer = layer[shapely.area(reference.geometries[layer]) > 1e-10]
        xy, owner = shapely.get_coordinates(
            shapely.intersection(reference.geometries[layer], area), return_index=True
        )
        if not len(xy):
            return False
        before = face_height(original, layer[owner], xy)
        z1 = max(
            upper.elevation, float(upper.ramp.vertices[:, 2].max()), float(before.max())
        )
        z1 += 2e-6
        cuts[FLOOR].append(_cut(area, z0, z1 - z0))
        draw_lift_shaft(
            additions,
            lift.shaft,
            lift.foundation,
            lift.lower_door,
            lift.lower,
            upper.door,
            upper.elevation,
        )
        collar = lift.shaft.buffer(COLLAR_WIDTH_M, join_style="mitre").difference(
            lift.shaft
        )
        slab(
            additions, "bridge structural concrete", collar, deck.soffit, COLLAR_DEPTH_M
        )
    for material, operations in cuts.items():
        if material not in station:
            continue
        vertices, faces = map(np.asarray, station[material])
        for cut in operations:
            vertices, faces = cut.subtract(vertices, faces)
        station[material] = vertices, faces
    for material, (vertices, faces) in additions.items():
        station.add(material, vertices, faces)
    return True
