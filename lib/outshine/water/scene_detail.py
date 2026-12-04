"""Prepare aquatic draws from finished water and shore support."""

from functools import cached_property

import numpy as np
import shapely

from outshine.materials.aeolian_sand import SAND_BED_MATERIALS
from outshine.materials.palette import WATER_IOR
from outshine.materials.posidonia_matte import MATTE_BED
from outshine.terrain.ground_surface import SOIL_MATERIALS
from outshine.vegetation.aquatic_plants import (
    REACH_M,
    aquatic_batches,
    underwater_reach,
)
from outshine.vegetation.emergent_cover import emergent_bank_cover
from outshine.vegetation.floating_plants import floating_batches
from outshine.vegetation.kelp import kelp_meshes
from outshine.vegetation.open_cover import planting_surface
from outshine.vegetation.plants.macrocystis._detail import KelpDetail
from outshine.vegetation.waterline_plants import waterline_meshes

from .bed_outcrops import OUTCROP_BED_MATERIAL, outcrop_regions, outcrop_weights
from .mapped_lagoon import LAGOON_CAPTURE_M
from .optics import BED_MATERIAL, body_optics
from .rock_bed import ROCK_REACH_M, rock_beds
from .shingle_bed import SHINGLE_BED
from .surveyed_reef import LAGOON_BED, SurveyedReef
from .water_bed import inferred_beds, shallow_still_water_weight


class AquaticView:
    def __init__(
        self,
        *,
        source,
        domain,
        water_plan,
        mapped_lagoons,
        surface,
        shore_exclusion,
        plant_exclusion,
        mineral_shore,
        coastal_survey,
        aquatic_profiles,
        rocky_habitats,
        water_optics,
        eye,
        focal,
        submerged,
        canopy_seed,
        sediment=None,
        bed_deposits=None,
        shingle_beds=None,
        benthic_covers=None,
        swashes=(),
        land=None,
    ):
        self.source = source
        self.domain = domain
        self.water_plan = water_plan
        self.mapped_lagoons = mapped_lagoons
        self.surface = surface
        self.shore_exclusion = shore_exclusion
        self.plant_exclusion = plant_exclusion
        self.mineral_shore = mineral_shore
        self.coastal_survey = coastal_survey
        self.aquatic_profiles = aquatic_profiles
        self.rocky_habitats = rocky_habitats
        self.water_optics = water_optics
        self.eye = eye
        self.focal = focal
        self.submerged = submerged
        self.canopy_seed = canopy_seed
        self.sediment = sediment
        self.bed_deposits = {} if bed_deposits is None else bed_deposits
        self.shingle_beds = {} if shingle_beds is None else shingle_beds
        self.benthic_covers = {} if benthic_covers is None else benthic_covers
        self.swashes = swashes
        self.land = land

    @cached_property
    def bank_stands(self):
        return {
            key: stands
            for key, profile in self.aquatic_profiles.items()
            if (stands := tuple(stand for stand in profile.waterline_stands if stand.banks))
        }

    @cached_property
    def waterline_banks(self):
        if self.land is None or not self.bank_stands:
            return None
        reach = max(s.reach_m for stands in self.bank_stands.values() for s in stands)
        return planting_surface(
            self.land, self.eye[:2], (*SOIL_MATERIALS, "wetland", "scrub"), reach=reach,
        )

    @cached_property
    def emergent_bank_cover(self):
        if not self.bank_stands:
            return None
        mapped = {(body.water_class, body.source_id) for body in self.water_plan}
        stands = tuple(
            stand for key, group in self.bank_stands.items() if key in mapped
            for stand in group
        )
        exclusion = self.aquatic_exclusion
        receivers = ()
        support = self.land.support if self.land is not None else None
        if support is not None and support.trail_footprint is not None:
            # Continue the reflectance field beneath the supported trail shoulder.
            # Its draw weights decide where it is visible. Root reservations stay intact.
            exclusion = self.shore_exclusion.difference(support.trail_footprint)
            if self.plant_exclusion is not None:
                exclusion = exclusion.union(self.plant_exclusion)
            receivers = tuple(support.trail_shoulders)
        return emergent_bank_cover(
            self.source, stands, shapely.union_all([body.footprint for body in self.water_plan]),
            exclusion, self.eye[:2], self.canopy_seed, trail_materials=receivers,
        )

    @cached_property
    def water_beds(self):
        domain = self.domain
        surveyed = (
            {self.coastal_survey.key: self.coastal_survey.bottom}
            if self.coastal_survey is not None
            else {}
        )
        options = {
            "surveyed": surveyed,
            "outcrops": self.bed_outcrops,
            "reefs": self.surveyed_reefs,
            "lagoons": self.mapped_lagoons,
            "seed": self.canopy_seed,
            "water_surface": self.surface,
            "sediment": self.sediment,
            "optics": self.water_optics,
            "shingle": {key: bed for key, bed in self.shingle_beds.items()
                        if key not in self.bed_deposits},
        }
        if self.submerged is not None:
            return tuple(inferred_beds(self.source, self.water_plan, domain, **options))
        rooted = {
            key
            for key, profile in self.aquatic_profiles.items()
            if profile.waterline_stands or profile.habitat is not None
        } | self.bed_deposits.keys() | self.benthic_covers.keys()
        nearby = shapely.Point(self.eye[:2])
        rooted |= {
            key for key, bed in self.shingle_beds.items()
            if nearby.dwithin(bed.contact, REACH_M)
        }
        # Refraction samples the local aperture and its neighbours, not the far floor.
        reach = max(REACH_M + 13, ROCK_REACH_M + 5)
        bank_reaches = {}
        for key, stands in self.bank_stands.items():
            active = [
                stand.reach_m for stand in stands
                if stand.banks.flooded and nearby.dwithin(stand.local_polygon(self.source), stand.reach_m)
            ]
            if active:
                bank_reaches[key] = max(active)
        if bank_reaches:
            reach = max(reach, max(bank_reaches.values()) + 2)
        mapped = tuple(
            body
            for body in self.water_plan
            if (body.water_class, body.source_id) in self.mapped_lagoons
            and nearby.dwithin(body.footprint, LAGOON_CAPTURE_M)
        )
        lagoon_reach = LAGOON_CAPTURE_M + 9
        lagoon_domain = shapely.box(
            *np.r_[self.eye[:2] - lagoon_reach, self.eye[:2] + lagoon_reach]
        )
        broad = (
            tuple(
                inferred_beds(
                    self.source,
                    self.water_plan,
                    lagoon_domain,
                    selected=mapped,
                    **options,
                )
            )
            if mapped
            else ()
        )
        lower, upper = self.eye[:2] - reach, self.eye[:2] + reach
        domain = domain.intersection(shapely.box(*lower, *upper))
        bodies = tuple(
            body
            for body in self.water_plan
            if (body.water_class, body.source_id) not in self.mapped_lagoons
            if (
                (body.water_class, body.source_id) in self.rocky_habitats
                and nearby.dwithin(body.footprint, ROCK_REACH_M)
            )
            or (
                nearby.dwithin(
                    body.footprint, bank_reaches.get((body.water_class, body.source_id), REACH_M),
                )
                and (
                    (body.water_class, body.source_id) in rooted
                    or (body.water_class, body.source_id) in surveyed
                    or (
                        body.profile is None
                        and (body.water_class, body.source_id) in self.water_optics
                    )
                )
            )
            or (
                body.bed_soundings is not None
                and nearby.dwithin(
                    body.bed_soundings.support, reach + body.bed_soundings.edge_fade_m,
                )
            )
            or shallow_still_water_weight(body, nearby) > 0
        )
        if not bodies:
            return broad
        return (
            tuple(
                inferred_beds(
                    self.source, self.water_plan, domain, selected=bodies, **options
                )
            )
            + broad
        )

    @cached_property
    def aquatic_exclusion(self):
        exclusion = self.shore_exclusion
        if self.plant_exclusion is not None:
            exclusion = exclusion.union(self.plant_exclusion)
        return exclusion

    @cached_property
    def bed_outcrops(self):
        return {
            key: outcrop_regions(self.source, habitats, self.aquatic_exclusion)
            for key, habitats in self.rocky_habitats.items()
            if any(habitat.outcrop is not None for habitat in habitats)
        }

    @cached_property
    def surveyed_reefs(self):
        survey = self.coastal_survey
        if survey is None or "reef" not in survey.recipe:
            return {}
        return {
            survey.key: SurveyedReef.from_recipe(
                self.source,
                survey.substrate,
                survey.recipe["reef"],
                self.aquatic_exclusion,
            )
        }

    @cached_property
    def bed_material_blends(self):
        survey = self.coastal_survey
        shore = self.mineral_shore
        sand = SAND_BED_MATERIALS.get(shore.sand_material) if shore else None
        matte = survey.dead_matte if survey is not None else None
        if (
            sand is None
            and matte is None
            and not self.bed_outcrops
            and not self.mapped_lagoons
            and not self.bed_deposits
            and not self.shingle_beds
            and not self.benthic_covers
            and (survey is None or survey.substrate is None)
        ):
            return {}
        result = {}
        swash_contacts = {id(swash.body): swash.contact for swash in self.swashes}
        for body, (vertices, _) in self.water_beds:
            key = body.water_class, body.source_id
            blend = None
            if regions := self.bed_outcrops.get(key):
                blend = outcrop_weights(
                    self.source, body, vertices, regions, self.canopy_seed
                )
            if (
                survey is not None
                and survey.key == key
                and survey.substrate is not None
            ):
                mapped = survey.substrate.sample(self.source, vertices[:, :2])
                blend = mapped if blend is None else np.maximum(mapped, blend)
            if blend is not None:
                reef = self.surveyed_reefs.get(key)
                material = reef.bed_material if reef else OUTCROP_BED_MATERIAL
                result[id(vertices)] = material, blend
                continue
            if lagoon := self.mapped_lagoons.get(key):
                result[id(vertices)] = (
                    LAGOON_BED,
                    lagoon.substrate(self.source, vertices[:, :2], self.canopy_seed),
                )
                continue
            if matte is not None and survey.key == key:
                blend = matte.sample(self.source, vertices[:, :2])
                if blend.any():
                    result[id(vertices)] = MATTE_BED, blend
                    continue
            if observed := self.benthic_covers.get(key):
                blend = np.maximum.reduce([
                    cover.weights(self.source, body, vertices) for cover in observed
                ])
                if blend.any():
                    result[id(vertices)] = observed[0].material, blend
                    continue
            shore_blend = (
                shore.submerged_sand(
                    body, vertices, source=self.source, swash_contact=swash_contacts.get(id(body)),
                )
                if sand is not None else None
            )
            if deposit := self.bed_deposits.get(key):
                blend = deposit.weights(self.source, body, vertices)
                if deposit.material == sand and shore_blend is not None:
                    # A mapped deposit edge can coincide with the waterline.
                    # Retain the saturated bank's material across that join.
                    np.maximum(blend, shore_blend, out=blend)
                if blend.any():
                    result[id(vertices)] = deposit.material, blend
                    continue
            if shingle := self.shingle_beds.get(key):
                blend = shingle.sample(self.source, body, vertices, self.canopy_seed)
                if blend.any():
                    result[id(vertices)] = SHINGLE_BED, blend
                    continue
            if shore_blend is not None and shore_blend.any():
                result[id(vertices)] = sand, shore_blend
        return result

    def bed_material(self, vertices):
        return self.bed_material_blends.get(id(vertices), (BED_MATERIAL, None))

    def bed_plants(self, body, mesh):
        key = body.water_class, body.source_id
        profile = self.aquatic_profiles.get(key)
        if profile is None or not profile.forms:
            return
        survey = self.coastal_survey
        if survey is not None and survey.key != key:
            survey = None
        cover = survey.plant_cover if survey is not None and "seagrass" in survey.recipe else None
        rock_cover = (
            survey.rock_plant_cover
            if survey is not None and "substrate" in survey.recipe else None
        )
        # Approximate the magnification of detail viewed through the surface.
        focal = self.focal if self.submerged is not None else WATER_IOR * self.focal
        yield from aquatic_batches(
            self.source,
            body,
            mesh,
            self.rooted_water_exclusion(body),
            self.eye[:2],
            self.canopy_seed,
            profile.forms,
            body_optics(body, self.water_optics),
            cover_zones=profile.cover_zones,
            cover=cover,
            rock_cover=rock_cover,
            rooted_habitat=profile.habitat,
            view_projection=(self.eye[2], focal),
            reach_m=underwater_reach(self.submerged.optics)
            if self.submerged
            else REACH_M,
        )

    @cached_property
    def floating_geometry(self):
        result = {}
        if not any(profile.floating_mats for profile in self.aquatic_profiles.values()):
            return result
        for body in self.water_plan:
            profile = self.aquatic_profiles.get((body.water_class, body.source_id))
            if profile and profile.floating_mats and body.water_class in ("lake", "pond"):
                result[id(body)] = tuple(floating_batches(
                    self.source, body, self.aquatic_exclusion, self.eye,
                    self.canopy_seed, profile.floating_mats,
                ))
        return result

    def floating_roots(self, body):
        for taxon, _, roots, poses in self.floating_geometry.get(id(body), ()):
            if roots:
                yield taxon, roots, poses

    def aquatic_plants(self):
        yield from self._waterline[1]
        for groups in self.floating_geometry.values():
            for taxon, leaves, roots, poses in groups:
                yield taxon, leaves, poses
                if self.submerged is not None and roots:
                    yield taxon, roots, poses
        if self.submerged is not None:
            for body, mesh in self.water_beds:
                yield from self.bed_plants(body, mesh)

    @cached_property
    def bed_rock_geometry(self):
        if not self.rocky_habitats:
            return {}
        result = {}
        for body, mesh in self.water_beds:
            key = body.water_class, body.source_id
            if habitats := self.rocky_habitats.get(key):
                result[id(body)] = tuple(
                    rock_beds(
                        self.source,
                        body,
                        mesh,
                        self.aquatic_exclusion,
                        self.eye[:2],
                        self.canopy_seed,
                        habitats,
                        body_optics(body, self.water_optics),
                    )
                )
        return result

    def rooted_water_exclusion(self, body):
        rocks = self.bed_rock_geometry.get(id(body), ())
        if not rocks:
            return self.aquatic_exclusion
        return shapely.union_all(
            [self.aquatic_exclusion, *(rock.footprint for rock in rocks)]
        )

    @property
    def waterline_geometry(self):
        return self._waterline[0]

    @cached_property
    def _waterline(self):
        result = {}
        dry = []
        survey = self.coastal_survey
        kelp_key = (
            survey.key if survey is not None and "kelp" in survey.recipe else None
        )
        if kelp_key is None and not any(
            profile.waterline_stands for profile in self.aquatic_profiles.values()
        ):
            return result, dry
        beds = {id(body): mesh for body, mesh in self.water_beds}
        used_banks = set()
        for body in self.water_plan:
            key = body.water_class, body.source_id
            profile = self.aquatic_profiles.get(key)
            mesh = beds.get(id(body))
            bank = None
            if key in self.bank_stands and key not in used_banks:
                bank = self.waterline_banks
                used_banks.add(key)
            if key == kelp_key and mesh is not None:
                parts = kelp_meshes(
                    self.source,
                    body,
                    mesh,
                    self.rooted_water_exclusion(body),
                    self.eye[:2],
                    self.canopy_seed,
                    survey,
                    # Both sides share a distance measured from the waterline.
                    canopy_detail=KelpDetail(
                        np.r_[self.eye[:2], body.level], self.focal, 0.0
                    ),
                    detail=KelpDetail(
                        self.eye,
                        self.focal,
                        min(self.submerged.optics.extinction),
                    )
                    if self.submerged is not None
                    else None,
                )
            elif profile and profile.waterline_stands and (mesh is not None or bank is not None):
                parts = waterline_meshes(
                    self.source,
                    body,
                    mesh,
                    self.rooted_water_exclusion(body),
                    self.eye[:2],
                    self.canopy_seed,
                    profile.waterline_stands,
                    focal_px=self.focal,
                    bank=bank,
                    instance_dry=True,
                )
                dry.extend(parts[0].batches())
            else:
                continue
            result[id(body)] = tuple(
                tuple(
                    (name, np.asarray(v), np.asarray(f))
                    for name, (v, f) in part.items()
                )
                for part in parts
            )
        return result, dry
