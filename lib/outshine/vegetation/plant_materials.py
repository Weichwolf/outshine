"""Collect botanical appearance records for the shared renderer tables."""

from types import MappingProxyType

from outshine.materials import deadwood
from outshine.vegetation.plants import _mangrove
from outshine.vegetation.plants.abies import kawakamii
from outshine.vegetation.plants.adansonia import digitata
from outshine.vegetation.plants.alsophila import manniana
from outshine.vegetation.plants.ambrosia import deltoidea
from outshine.vegetation.plants.asplenium import africanum
from outshine.vegetation.plants.atriplex import canescens, lindleyi, vesicaria
from outshine.vegetation.plants.avicennia import alba, germinans, marina
from outshine.vegetation.plants.betula import pubescens
from outshine.vegetation.plants.blechnum import loxense, novae_zelandiae
from outshine.vegetation.plants.bouteloua import breviseta
from outshine.vegetation.plants.carnegiea import gigantea
from outshine.vegetation.plants.carpobrotus import acinaciformis
from outshine.vegetation.plants.carpophyllum import maschalocarpum
from outshine.vegetation.plants.ceroxylon import quindiuense
from outshine.vegetation.plants.chamaecyparis import obtusa
from outshine.vegetation.plants.chamaedaphne import calyculata
from outshine.vegetation.plants.chionochloa import rigida
from outshine.vegetation.plants.cinnagrostis import intermedia
from outshine.vegetation.plants.cocos import nucifera
from outshine.vegetation.plants.coleogyne import ramosissima
from outshine.vegetation.plants.curatella import americana
from outshine.vegetation.plants.cyperus import pedunculatus
from outshine.vegetation.plants.davilla import elliptica
from outshine.vegetation.plants.dicksonia import antarctica
from outshine.vegetation.plants.dicranopteris import linearis
from outshine.vegetation.plants.dimorphotheca import pluvialis
from outshine.vegetation.plants.distichlis import spicata
from outshine.vegetation.plants.empetrum import nigrum
from outshine.vegetation.plants.eucalyptus import _crown, miniata, tetrodonta
from outshine.vegetation.plants.ficinia import spiralis
from outshine.vegetation.plants.fitzroya import cupressoides
from outshine.vegetation.plants.frankenia import pauciflora
from outshine.vegetation.plants.galium import odoratum
from outshine.vegetation.plants.gaylussacia import baccata
from outshine.vegetation.plants.gomphrena import elegans
from outshine.vegetation.plants.grewia import flavescens
from outshine.vegetation.plants.halodule import wrightii
from outshine.vegetation.plants.haloxylon import persicum
from outshine.vegetation.plants.heteropogon import contortus
from outshine.vegetation.plants.howea import forsteriana
from outshine.vegetation.plants.hymenophyllum import umbratile
from outshine.vegetation.plants.ipomoea import imperati, pes_caprae
from outshine.vegetation.plants.juniperus import virginiana
from outshine.vegetation.plants.lavandula import pedunculata
from outshine.vegetation.plants.macrocystis import pyrifera
from outshine.vegetation.plants.maireana import pyramidata
from outshine.vegetation.plants.mauritia import flexuosa
from outshine.vegetation.plants.metrosideros import polymorpha
from outshine.vegetation.plants.neoregelia import cruenta
from outshine.vegetation.plants.nothofagus import nitida
from outshine.vegetation.plants.oceana import serrulata
from outshine.vegetation.plants.oxalis import acetosella, oregana
from outshine.vegetation.plants.parkinsonia import microphylla
from outshine.vegetation.plants.paspalum import vaginatum
from outshine.vegetation.plants.picea import abies, engelmannii, mariana, rubens
from outshine.vegetation.plants.pilosocereus import arrabidae
from outshine.vegetation.plants.pinus import (
    banksiana,
    flexilis,
    jeffreyi,
    monophylla,
    sylvestris,
)
from outshine.vegetation.plants.poliomintha import incana
from outshine.vegetation.plants.polylepis import reticulata
from outshine.vegetation.plants.polystichum import munitum
from outshine.vegetation.plants.pontederia import azurea, crassipes
from outshine.vegetation.plants.populus import tremuloides
from outshine.vegetation.plants.posidonia import oceanica
from outshine.vegetation.plants.potamogeton import illinoensis
from outshine.vegetation.plants.pseudotsuga import menziesii
from outshine.vegetation.plants.purshia import tridentata
from outshine.vegetation.plants.quercus import cornelius_mulleri, rotundifolia, suber
from outshine.vegetation.plants.retama import _materials as retama_materials
from outshine.vegetation.plants.rhizophora import apiculata, mangle, mucronata
from outshine.vegetation.plants.rhus import aromatica
from outshine.vegetation.plants.scaevola import crassifolia, taccada
from outshine.vegetation.plants.schoenoplectus import americanus, californicus
from outshine.vegetation.plants.sequoia import sempervirens
from outshine.vegetation.plants.sideroxylon import spinosum
from outshine.vegetation.plants.spinifex import sericeus
from outshine.vegetation.plants.sporobolus import airoides
from outshine.vegetation.plants.syringodium import isoetifolium
from outshine.vegetation.plants.taxodium import distichum
from outshine.vegetation.plants.thalassia import testudinum
from outshine.vegetation.plants.thuja import plicata
from outshine.vegetation.plants.tsuga import heterophylla, sieboldii
from outshine.vegetation.plants.typha import domingensis
from outshine.vegetation.plants.vaccinium import angustifolium, myrtillus, vitis_idaea
from outshine.vegetation.plants.vachellia import erioloba, tortilis
from outshine.vegetation.plants.westringia import dampieri
from outshine.vegetation.plants.yucca import _rosettes, brevifolia, elata, schidigera
from outshine.vegetation.plants.yushania import niitakayamensis


def _collect_materials():
    records = {}
    for recipe in (
        _mangrove,
        digitata,
        manniana,
        arrabidae,
        deltoidea,
        africanum,
        antarctica,
        canescens,
        lindleyi,
        vesicaria,
        alba,
        germinans,
        marina,
        pubescens,
        loxense,
        novae_zelandiae,
        linearis,
        breviseta,
        gigantea,
        acinaciformis,
        pauciflora,
        baccata,
        elegans,
        flavescens,
        maschalocarpum,
        quindiuense,
        calyculata,
        obtusa,
        intermedia,
        nucifera,
        ramosissima,
        americana,
        elliptica,
        cruenta,
        pluvialis,
        nigrum,
        _crown,
        miniata,
        tetrodonta,
        spiralis,
        cupressoides,
        odoratum,
        wrightii,
        persicum,
        contortus,
        forsteriana,
        umbratile,
        imperati,
        rigida,
        niitakayamensis,
        pes_caprae,
        pedunculatus,
        virginiana,
        pedunculata,
        pyrifera,
        pyramidata,
        flexuosa,
        polymorpha,
        nitida,
        serrulata,
        acetosella,
        oregana,
        microphylla,
        abies,
        kawakamii,
        engelmannii,
        mariana,
        rubens,
        banksiana,
        flexilis,
        jeffreyi,
        monophylla,
        sylvestris,
        incana,
        reticulata,
        munitum,
        azurea,
        tremuloides,
        crassipes,
        californicus,
        domingensis,
        americanus,
        spicata,
        vaginatum,
        oceanica,
        illinoensis,
        menziesii,
        tridentata,
        cornelius_mulleri,
        rotundifolia,
        suber,
        retama_materials,
        apiculata,
        mangle,
        mucronata,
        aromatica,
        taccada,
        crassifolia,
        dampieri,
        sempervirens,
        spinosum,
        sericeus,
        airoides,
        isoetifolium,
        distichum,
        testudinum,
        plicata,
        heterophylla,
        sieboldii,
        myrtillus,
        angustifolium,
        vitis_idaea,
        erioloba,
        tortilis,
        _rosettes,
        brevifolia,
        elata,
        schidigera,
        deadwood,
    ):
        duplicates = records.keys() & recipe.MATERIALS.keys()
        if duplicates:
            raise ValueError(f"duplicate plant materials: {sorted(duplicates)}")
        records.update(recipe.MATERIALS)
    return MappingProxyType(records)


PLANT_MATERIALS = _collect_materials()
SMOOTH_PLANT_SURFACES = frozenset(
    name for name, material in PLANT_MATERIALS.items() if material.smooth
)
