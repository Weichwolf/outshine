"""Classify built elements and resolve their physical finish from source context."""

import json
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from outshine.contracts import immutable


@dataclass(frozen=True, slots=True)
class ElementRecipe:
    material: str
    surface: str
    provenance: str


@cache
def construction_catalog():
    path = files("outshine.architecture").joinpath("data", "construction-1.json")
    return immutable(json.loads(path.read_text(encoding="utf-8")))


def _fits(variant, region, year):
    scope = variant.get("region")
    if scope is not None and (
        region is None or not (region == scope or region.startswith(f"{scope}-"))
    ):
        return False
    first, last = variant.get("from_year"), variant.get("through_year")
    if first is None and last is None:
        return True
    return (
        year is not None
        and (first is None or first <= year)
        and (last is None or year <= last)
    )


def _specificity(variant):
    region = variant.get("region", "")
    dated = "from_year" in variant or "through_year" in variant
    return bool(region) + dated, len(region)


def element_recipe(type_id, element_id, *, region=None, year=None, observed=None):
    catalog = construction_catalog()
    element = catalog["types"][type_id]["elements"][element_id]
    finish, provenance = element["finish"], "global"
    if observed is not None:
        finish, provenance = observed, "observed"
    else:
        matches = (
            rule for rule in element.get("variants", ()) if _fits(rule, region, year)
        )
        rule = max(matches, key=_specificity, default=None)
        if rule is not None:
            finish, provenance = rule["finish"], rule["reference"]
    return ElementRecipe(**catalog["finishes"][finish], provenance=provenance)
