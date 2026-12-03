"""Chloritic foliated metamorphic bedrock."""

from ...recipe import Substrate

GREENSCHIST = Substrate((0.235, 0.255, 0.223), 0.77, 0.16)
SCHIST = "coastal greenschist"
SCHIST_SURFACES = {
    name: f"{name} with greenschist"
    for name in ("ground", "forest floor", "grass", "meadow", "scrub", "bare rock", "sand")
}
SCHIST_BLENDS = dict.fromkeys(SCHIST_SURFACES.values(), SCHIST)
