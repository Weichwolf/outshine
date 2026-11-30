"""Open crowns and rooted stems for the Top End's lowland eucalypts."""

import numpy as np
import shapely

from outshine.terrain.ground_surface import (
    SOIL_MATERIALS,
    at_grade_width,
    indexed_surface_elevations,
    route_area,
)
from outshine.vegetation.open_cover import (
    ARNHEM_LAND_TROPICAL_SAVANNA,
    planting_surface,
)
from outshine.vegetation.plant_sites import patch_density, scatter_mesh, tile_sites
from outshine.vegetation.plants.eucalyptus import miniata, tetrodonta
from outshine.vegetation.plants.eucalyptus._crown import (
    PALE_BARK,
    ROUGH_BARK,
)
from outshine.vegetation.plants.eucalyptus._crown import (
    eucalypt_geometry as crown_geometry,
)
from outshine.vegetation.woodland_sites import spaced_sites
from outshine.world.mesh import Meshes

EUCALYPT_PROFILE = "top end eucalypt"
EUCALYPT_TAXA = (miniata.TAXON_ID, tetrodonta.TAXON_ID)
EUCALYPT_FORMS = miniata.FORMS + tetrodonta.FORMS
EUCALYPT_HEIGHT_M = tuple(form.height for form in EUCALYPT_FORMS)
LEAVES = (miniata.FORMS[0].foliage, tetrodonta.FORMS[0].foliage)
ROOT_SINK_M = 0.08
STEM_SPACING_M = 6.7
STAND_REACH_M = 1250.0


def eucalypt_habitat(atlas, source, xy):
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    cover, region = atlas.land_cells(lat, lon)
    return cover, (region == ARNHEM_LAND_TROPICAL_SAVANNA) & np.isin(
        cover, (10, 20, 30)
    )


def stem_reservations(features, bounds):
    footprints = []
    for layer, shape, tags in features:
        if not bounds.intersects(shape):
            continue
        if layer in ("building", "water"):
            footprints.append(shapely.make_valid(shape))
        elif layer == "transportation" and (width := at_grade_width(tags)) is not None:
            footprints.append(route_area(shape, width))
    return shapely.union_all(footprints).buffer(0.95)


def eucalypt_sites(atlas, source, features, receipts, reach, seed):
    reach = min(reach, STAND_REACH_M)
    halo = reach + STEM_SPACING_M
    empty = np.empty((0, 2)), np.empty((0, 3))
    candidates = list(
        tile_sites(
            source,
            np.zeros(2),
            np.sqrt(2) * halo,
            seed ^ 0x0EAC,
            density=0.0084,
            cell_size=16,
            receipts=receipts,
        )
    )
    if not candidates:
        return empty
    xy, marks = (np.concatenate(items) for items in zip(*candidates, strict=True))
    cover, allowed = eucalypt_habitat(atlas, source, xy)
    patch = patch_density(source, xy, seed ^ 0x1EB3, scale=12.0)
    density = np.select(
        (cover == 10, cover == 20), (0.44 + 0.54 * patch, 0.25 * patch), 0.09 * patch
    )
    allowed &= (marks[:, 2] < density) & np.all(np.abs(xy) < halo, axis=1)
    xy, marks = xy[allowed], marks[allowed]
    if not len(xy):
        return empty
    lon, lat = (np.array((source.lon, source.lat)) + xy / source.metres).T
    species = (
        patch_density(source, xy, seed ^ 0x53BC, scale=25.0) + 0.35 * marks[:, 0]
    ) > 0.65
    native = [atlas.native_mask(lat, lon, taxon) for taxon in EUCALYPT_TAXA]
    species = np.where(np.where(species, native[1], native[0]), species, ~species)
    allowed = np.where(species, native[1], native[0])
    # Rock faces retain their sparse exposed surface. Trees occupy the gentler apron.
    probes = xy[:, None] + np.array(((-3, 0), (3, 0), (0, -3), (0, 3)))
    height = source.covered_height(probes.reshape(-1, 2)).reshape(-1, 4)
    grade = np.hypot(height[:, 1] - height[:, 0], height[:, 3] - height[:, 2]) / 6
    allowed &= np.isfinite(grade) & (grade < 0.52)
    reservations = stem_reservations(features, shapely.box(-halo, -halo, halo, halo))
    if not reservations.is_empty:
        allowed &= ~shapely.intersects_xy(reservations, *xy.T)
    xy, marks, species = xy[allowed], marks[allowed], species[allowed]
    spacing = spaced_sites(xy, marks[:, 0], STEM_SPACING_M)
    spacing &= np.all(np.abs(xy) < reach, axis=1)
    form = 2 * species + (marks[:, 1] > 0.53)
    scale = 0.72 + 0.49 * np.mod(marks[:, 0] * 13, 1)
    poses = np.column_stack((form, np.mod(marks[:, 1] * 11, 1), scale))
    return xy[spacing], poses[spacing]


def eucalypt_geometry(form, detail, *, regional=False):
    return crown_geometry(EUCALYPT_FORMS[form], detail, regional=regional)


def grounded_eucalypt_stems(mesh, poses, sample):
    vertices, faces = scatter_mesh(mesh, poses[:, :3], poses[:, 3], poses[:, 4])
    active = mesh[0][:, 2] < 1.04
    local = vertices.reshape(len(poses), -1, 3)
    collar = local[:, active].copy()
    height = sample(collar[..., :2].reshape(-1, 2)).reshape(len(poses), -1)
    blend = np.clip(1 - mesh[0][active, 2] / 1.04, 0, 1)
    delta = height - (poses[:, None, 2] + ROOT_SINK_M)
    collar[..., 2] += (
        np.where(np.isfinite(delta), delta, 0) * blend**2 * (3 - 2 * blend)
    )
    local[:, active] = collar
    return vertices, faces


def eucalypt_batches(surfaces, stand, eye, radius, *, eye_route=None, exclusion=None):
    xy, marks = stand
    owned = np.all(np.abs(xy) < radius, axis=1)
    if exclusion is not None:
        owned &= ~shapely.intersects_xy(exclusion.buffer(0.55), *xy.T)
    xy, marks = xy[owned], marks[owned]
    if not len(xy):
        return
    ground = planting_surface(surfaces, np.zeros(2), SOIL_MATERIALS, reach=radius)
    if ground is None:
        return
    sample = indexed_surface_elevations(ground)
    height = sample(xy)
    poses = np.column_stack(
        (xy, height - ROOT_SINK_M, 2 * np.pi * marks[:, 1], marks[:, 2])
    )
    distance = (
        shapely.distance(shapely.points(xy), eye_route)
        if eye_route is not None
        else np.linalg.norm(xy - eye, axis=1)
    )
    anchored = Meshes()
    for form in range(len(EUCALYPT_HEIGHT_M)):
        valid = (marks[:, 0] == form) & np.isfinite(height)
        close = distance < 18 * poses[:, 4]
        middle = distance < 85 * poses[:, 4]
        near = poses[valid & close]
        middle_poses = poses[valid & middle & ~close]
        far = poses[valid & ~middle]
        if len(near):
            geometry = eucalypt_geometry(form, True)
            for bark in (ROUGH_BARK, PALE_BARK):
                if bark in geometry:
                    anchored.add(
                        bark, *grounded_eucalypt_stems(geometry[bark], near, sample)
                    )
            foliage = EUCALYPT_FORMS[form].foliage
            yield EUCALYPT_TAXA[form // 2], form, {foliage: geometry[foliage]}, near
        for regional, placements in ((False, middle_poses), (True, far)):
            if len(placements):
                yield (
                    EUCALYPT_TAXA[form // 2],
                    form,
                    eucalypt_geometry(form, False, regional=regional),
                    placements,
                )
    if anchored:
        yield EUCALYPT_PROFILE, None, anchored, np.array([[0, 0, 0, 0, 1]])
