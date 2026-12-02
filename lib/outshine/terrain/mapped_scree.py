"""Loose stones and fine debris on mapped scree deposits."""

from dataclasses import dataclass

import numpy as np
import shapely

from outshine.terrain.ground_surface import grassland_material
from outshine.terrain.rock_support import rock_field_mesh, rock_support
from outshine.terrain.sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    TalusField,
    fit_block,
    unobstructed_blocks,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites

SCREE_CLAST = "loose scree"
SCREE_DETAIL = "scree gravel"
SCREE_SURFACES = {
    name: f"{name} with scree" for name in ("ground", "grass", "meadow", "scrub")
}
SCREE_BLENDS = dict.fromkeys(SCREE_SURFACES.values(), "scree")
SCREE_MARGIN_M = 2.2
SCREE_INTERIOR_M = 6.6
SCREE_EDGE_SPACING_M = 1.75
STONE_REACH_M = 175.0
FINE_REACH_M = 56.0
SITE_HALO_M = 3.5


@dataclass(frozen=True, slots=True)
class ScreeDeposit:
    footprint: shapely.Geometry
    edge: shapely.Geometry
    material_extent: shapely.Geometry
    excluded: shapely.Geometry
    turf: shapely.Geometry
    source: object
    seed: int

    def breaks(self, extent):
        edges = (
            self.material_extent.boundary,
            self.edge,
            self.footprint.buffer(-SCREE_INTERIOR_M / 2, quad_segs=2).boundary,
            self.footprint.buffer(-SCREE_INTERIOR_M, quad_segs=2).boundary,
            self.turf.boundary,
        )
        return shapely.segmentize(
            shapely.intersection(edges, extent), SCREE_EDGE_SPACING_M
        )

    def sample(self, xy):
        supported = shapely.intersects_xy(self.material_extent, *xy.T)
        weights = np.zeros(len(xy), dtype="f4")
        if not supported.any():
            return weights
        samples = xy[supported]
        points = shapely.points(samples)
        inside = shapely.intersects_xy(self.footprint, *samples.T)
        distance = shapely.distance(points, self.edge) * np.where(inside, 1, -1)
        edge = np.clip(
            (distance + SCREE_MARGIN_M) / (SCREE_INTERIOR_M + SCREE_MARGIN_M),
            0, 1,
        )
        broad = patch_density(self.source, samples, self.seed ^ 0xDA2C, scale=0.9)
        fine = patch_density(self.source, samples, self.seed ^ 0xC4E9, scale=0.35)
        variation = (broad - 0.5) * 1.18 + (fine - 0.5) * 0.34
        edge = np.clip(edge + 4 * edge * (1 - edge) * variation, 0, 1)
        cover = edge**2 * (3 - 2 * edge)
        if not self.excluded.is_empty:
            clearance = shapely.distance(points, self.excluded)
            cover *= np.clip(clearance / SCREE_MARGIN_M, 0, 1)
        weights[supported] = cover
        return weights

    def turf_faces(self, vertices, faces):
        if not len(faces):
            return np.empty(0, dtype=bool)
        centres = np.asarray(vertices)[np.asarray(faces), :2].mean(axis=1)
        return shapely.intersects_xy(self.turf, *centres.T)

    def turf_density(self, xy):
        return 1 - self.sample(xy)


def mapped_scree(features, sand=None, *, source, seed, crust=None):
    deposits, excluded, grass = [], [], []
    for layer, geometry, tags in features:
        if layer != "landcover":
            continue
        if tags.get("class") == "rock" and tags.get("subclass") == "scree":
            deposits.append(shapely.make_valid(geometry))
        elif tags.get("class") == "ice":
            excluded.append(shapely.make_valid(geometry))
        elif grassland_material(tags) == "grass":
            grass.append(geometry)
    if not deposits:
        return None
    if sand is not None:
        excluded.append(sand)
    if crust is not None:
        excluded.append(crust)
    return mineral_deposit(shapely.union_all(deposits), excluded, grass, source, seed)


def mineral_deposit(footprint, exclusions, grass, source, seed):
    excluded = shapely.union_all(exclusions)
    footprint = footprint.difference(excluded)
    polygons = shapely.get_parts(footprint)
    footprint = shapely.union_all(polygons[shapely.get_dimensions(polygons) == 2])
    if footprint.is_empty:
        return None
    material_extent = footprint.buffer(SCREE_MARGIN_M, quad_segs=3).difference(excluded)
    turf = shapely.union_all(
        [shapely.make_valid(area) for area in grass if area.intersects(material_extent)]
    )
    # Continue nearby turf underneath the blend until the scree fully covers it.
    turf = footprint.intersection(turf.buffer(SCREE_INTERIOR_M + SCREE_MARGIN_M))
    shapely.prepare(footprint)
    shapely.prepare(material_extent)
    shapely.prepare(turf)
    return ScreeDeposit(
        footprint, footprint.boundary, material_extent, excluded, turf, source, seed
    )


def scree_sites(deposit, source, eye, seed, *, fine):
    reach = FINE_REACH_M if fine else STONE_REACH_M
    spacing = 7 if fine else 12
    density = 0.68 if fine else 0.142
    sites = tile_sites(
        source, eye, reach + SITE_HALO_M, seed, density=density, cell_size=spacing
    )
    for xy, marks in sites:
        inside = shapely.intersects_xy(deposit.footprint, *xy.T)
        xy, marks = xy[inside], marks[inside]
        if not len(xy):
            continue
        patch = patch_density(source, xy, seed ^ 0xCFDA, scale=2.2 if fine else 4.4)
        exposure = 0.15 + 0.85 * deposit.sample(xy)
        keep = marks[:, 2] < exposure * (0.27 + 0.70 * patch)
        yield from zip(xy[keep], marks[keep], strict=True)


def scree_field(
    deposit, source, surfaces, eye, seed, *, exclusion=None, material=SCREE_CLAST,
    weathered=False,
):
    if deposit is None or not shapely.dwithin(
        deposit.footprint, shapely.Point(eye), STONE_REACH_M
    ):
        return None
    support = rock_support(
        surfaces,
        eye,
        STONE_REACH_M + 2 * SITE_HALO_M,
        exclusion,
        materials=SOIL_SUPPORT,
    )
    if support is None:
        return None
    height_at, clearance = support
    clearance = clearance.intersection(deposit.footprint)
    if clearance.is_empty:
        return None
    shapely.prepare(clearance)
    meshes, outlines, blocks, visible = [], [], [], []
    for fine, reach, salt in (
        (False, STONE_REACH_M, 0xB2A1),
        (True, FINE_REACH_M, 0x096F),
    ):
        for xy, mark in scree_sites(deposit, source, eye, seed ^ salt, fine=fine):
            identifier = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
            rng = np.random.default_rng(identifier ^ seed ^ salt)
            length = (
                0.047 + 0.085 * mark[1] ** 2 if fine else 0.14 + 0.62 * mark[1] ** 2.1
            )
            distance = np.linalg.norm(xy - eye)
            visible_reach = reach if fine else min(reach, 28 + 195 * length)
            if distance >= visible_reach + SITE_HALO_M:
                continue
            radii = (
                length * np.r_[1.0, rng.uniform(0.49, 0.94), rng.uniform(0.23, 0.56)]
            )
            irregular = rng.random() < 0.76
            rock = fit_block(
                xy,
                radii,
                rng.uniform(0, np.pi),
                rng,
                height_at,
                clearance,
                fragment=fine or length < 0.43,
                irregular=irregular,
                weathered=weathered,
            )
            if rock is None:
                continue
            mesh, outline, centre = rock
            meshes.append(mesh)
            outlines.append(outline)
            blocks.append(
                TalusBlock((identifier << 3) | int(fine), centre, tuple(radii))
            )
            visible.append(distance < visible_reach)
    if not meshes:
        return None
    selected = [i for i in unobstructed_blocks(outlines, blocks) if visible[i]]
    if not selected:
        return None
    field = rock_field_mesh(
        [meshes[i] for i in selected],
        shapely.union_all([outlines[i] for i in selected]),
    )
    return TalusField(field, tuple(blocks[i] for i in selected), material)
