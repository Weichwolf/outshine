"""Joshua tree, Mojave yucca and soaptree yucca architecture in metres."""

from functools import cache

import numpy as np

from outshine.geometry.mesh_buffers import MeshBuffers
from outshine.vegetation.plants.yucca._rosettes import yucca_meshes
from outshine.vegetation.plants.yucca.brevifolia import JOSHUA_TAXON, joshua_tree
from outshine.vegetation.plants.yucca.schidigera import mojave_yucca


@cache
def yucca_geometry(taxon, variant, mature, detailed):
    joshua = taxon == JOSHUA_TAXON
    rng = np.random.default_rng(0xDF29 + variant * 177 + 231 * mature + 127 * joshua)
    meshes = MeshBuffers()
    if joshua:
        joshua_tree(meshes, rng, variant, mature, detailed)
    else:
        mojave_yucca(meshes, rng, variant, detailed)
    return yucca_meshes(meshes)
