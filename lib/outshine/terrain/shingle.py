"""Water-rounded clasts and aggregate on evidenced gravel beaches."""

from dataclasses import dataclass, replace

import numpy as np
import shapely

from outshine.terrain.granodiorite import rounded_block
from outshine.terrain.rock_support import rock_field_mesh, rock_support
from outshine.terrain.sandstone_talus import (
    SOIL_SUPPORT,
    TalusBlock,
    unobstructed_blocks,
)
from outshine.vegetation.plant_sites import patch_density, tile_sites
from outshine.water.shore_grade import smoothstep

SHINGLE = "shore shingle"
SHINGLE_CLAST = "shore cobble"
SHINGLE_SURFACES = {
    base: f"{base} with shingle" for base in ("sand", "ground", "grass", "forest floor")
}
SHINGLE_BLENDS = dict.fromkeys(SHINGLE_SURFACES.values(), SHINGLE)
SHINGLE_MARGIN_M = 0.9
COBBLE_REACH_M = 44.0


@dataclass(frozen=True, slots=True)
class ShingleDeposit:
    footprint: shapely.Geometry
    apron: shapely.Geometry
    source: object
    seed: int

    def breaks(self, domain):
        inner = self.footprint.buffer(-0.55, quad_segs=2).boundary
        edges = shapely.union_all((self.apron.boundary, self.footprint.boundary, inner))
        return shapely.segmentize(edges.intersection(domain), 1.1)

    def sample(self, xy):
        weight = np.zeros(len(xy), dtype="f4")
        selected = shapely.intersects_xy(self.apron, *xy.T)
        if not selected.any():
            return weight
        xy = xy[selected]
        inside = shapely.intersects_xy(self.footprint, *xy.T)
        distance = shapely.distance(shapely.points(xy), self.footprint.boundary)
        distance = np.where(inside, distance, -distance)
        patch = patch_density(self.source, xy, self.seed ^ 0x6578, scale=0.72)
        fade = (distance + SHINGLE_MARGIN_M) / (SHINGLE_MARGIN_M + 0.55)
        fade += (patch - 0.5) * 1.2 * np.maximum(0, fade * (1 - fade))
        weight[selected] = smoothstep(np.clip(fade, 0, 1))
        return weight


def mapped_shingle(source, evidence, seed):
    """Select a mapped beach by an independently evidenced interior position."""
    if not evidence:
        return None
    points = shapely.points(source.metric(*np.asarray(evidence).T))
    beaches = []
    for layer, area, tags in source.features:
        if layer != "landcover" or tags.get("subclass") != "beach":
            continue
        for beach in shapely.get_parts(shapely.make_valid(area)):
            if beach.area > 0 and shapely.covers(beach, points).any():
                beaches.append(beach)
    if not beaches:
        return None
    footprint = shapely.union_all(beaches)
    apron = footprint.buffer(SHINGLE_MARGIN_M, quad_segs=3)
    shapely.prepare(apron)
    shapely.prepare(footprint)
    return ShingleDeposit(footprint, apron, source, seed)


def shingle_cobbles(deposit, source, surfaces, eye, seed, exclusion):
    if deposit is None or deposit.footprint.distance(shapely.Point(eye)) >= COBBLE_REACH_M:
        return None
    reach = COBBLE_REACH_M + 1
    support = rock_support(surfaces, eye, reach, exclusion, materials=(*SOIL_SUPPORT, "sand"))
    if support is None:
        return None
    height, clearance = support
    clearance = clearance.intersection(deposit.footprint)
    if clearance.is_empty:
        return None
    shapely.prepare(clearance)
    meshes, outlines, clasts, visible = [], [], [], []
    for xy, marks in tile_sites(source, eye, reach, seed, density=1.9, cell_size=3):
        xy_inside = shapely.intersects_xy(clearance, *xy.T)
        xy, marks = xy[xy_inside], marks[xy_inside]
        if not len(xy):
            continue
        patch = patch_density(source, xy, seed ^ 0x08DB, scale=1.5)
        keep = marks[:, 2] < 0.17 + 0.77 * patch
        for site, mark in zip(xy[keep], marks[keep], strict=True):
            key = (int(mark[0] * 2**32) << 32) | int(mark[1] * 2**32)
            rng = np.random.default_rng(key ^ seed)
            longest = 0.025 + 0.086 * mark[1] ** 2.6
            radii = longest * np.r_[1.0, rng.uniform(0.59, 0.96), rng.uniform(0.34, 0.62)]
            distance = np.linalg.norm(site - eye)
            limit = 12 + 32 * (longest - 0.025) / 0.086
            if distance >= limit + 0.30:
                continue
            vertices, faces = rounded_block(
                (0.0, 0.0, 0.0), radii, rng.uniform(0, np.pi), rng,
                divisions=2, powers=(2.0, 2.8),
            )
            vertices[:, :2] += site
            outline = shapely.MultiPoint(vertices[:, :2]).convex_hull
            if not clearance.covers(outline):
                continue
            base = height(np.vstack((site, vertices[:, :2])))
            if not np.isfinite(base).all():
                continue
            # Let the base follow the local grade so the underside remains embedded.
            vertices[:, 2] += base[1:] - 0.23 * radii[2]
            meshes.append((vertices, faces))
            outlines.append(outline)
            clasts.append(TalusBlock(key << 3, (*site, base[0]), tuple(radii)))
            visible.append(distance < limit)
    if not meshes:
        return None
    chosen = [index for index in unobstructed_blocks(outlines, clasts) if visible[index]]
    if not chosen:
        return None
    field = rock_field_mesh(
        [meshes[index] for index in chosen],
        shapely.union_all([outlines[index] for index in chosen]),
    )
    return replace(field, blocks=tuple(clasts[index] for index in chosen))
