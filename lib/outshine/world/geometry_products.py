"""Geometry and fitted products from the local world assembly."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from outshine.architecture.site_plan import ArchitecturePlan
from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.terrain.support_products import SupportProducts


@dataclass(frozen=True, slots=True, eq=False)
class LocalGeometry(Mapping):
    geometry: MeshBuffers = field(default_factory=MeshBuffers)
    architecture: ArchitecturePlan = field(default_factory=ArchitecturePlan)
    support: SupportProducts = field(default_factory=SupportProducts)

    def __getitem__(self, name):
        return self.geometry[name]

    def __iter__(self):
        return iter(self.geometry)

    def __len__(self):
        return len(self.geometry)
