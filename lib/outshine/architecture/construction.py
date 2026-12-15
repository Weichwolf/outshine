"""Classify built elements and resolve their physical finish from source context."""

from dataclasses import dataclass
from functools import cache, lru_cache
from importlib.resources import files

from .recipe_catalog import RecipeCatalog


@dataclass(frozen=True, slots=True)
class ElementRecipe:
    material: str
    surface: str
    provenance: str


@cache
def construction_catalog():
    path = files("outshine.architecture").joinpath("data", "construction-1.sqlite3")
    return RecipeCatalog(path)


def element_recipe(type_id, element_id, *, observed=None):
    catalog = construction_catalog()
    element = catalog.record("types", type_id)["elements"][element_id]
    finish = element["finish"] if observed is None else observed
    provenance = "global" if observed is None else "observed"
    return ElementRecipe(**catalog.record("finishes", finish), provenance=provenance)


@lru_cache(maxsize=256)
def default_surface(type_id, element_id):
    return element_recipe(type_id, element_id).surface
