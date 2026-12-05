"""Candidate eligibility, immutable source evidence and installed pilot records."""

import copy
import unittest
from ast import Constant, parse, walk
from pathlib import Path

from outshine.vegetation import SpeciesCatalog, load_species_catalog
from outshine.vegetation.species_catalog import species_catalog_digest


def document():
    return {
        "format": "outshine-species-pilot-1",
        "distribution_fields": [
            "region",
            "introduced",
            "extinct",
            "doubtful",
            "source_ids",
        ],
        "source": {"title": "own fictional controls"},
        "requests": [
            {"requested_name": "Fictiona arbor", "accepted_id": "outshine:taxon:wcvp:1"}
        ],
        "species": [
            {
                "id": "outshine:taxon:wcvp:1",
                "wcvp_id": "1",
                "scientific_name": "Fictiona arbor",
                "distribution": [
                    ["SWI", 0, 0, 0, ["10"]],
                    ["TEX", 1, 0, 0, ["11"]],
                    ["GER", 0, 1, 0, ["12"]],
                    ["AUT", 0, 0, 1, ["13"]],
                ],
            },
            {
                "id": "outshine:taxon:wcvp:2",
                "wcvp_id": "2",
                "scientific_name": "Fictiona other",
                "distribution": [["SWI", 1, 0, 0, ["20"]], ["AUT", 0, 0, 0, ["21"]]],
            },
        ],
    }


class SpeciesCatalogTests(unittest.TestCase):
    def test_compiled_atlas_can_keep_its_previous_taxonomy_snapshot(self):
        prior = "17cae7b3a1e68e82c5365bb530f67d7923a0eca652ca6f983aa48a9cc0bcd13e"
        old = load_species_catalog(prior)
        current = load_species_catalog(species_catalog_digest())
        self.assertNotIn("Haloxylon persicum", old.aliases)
        old_woodland = load_species_catalog(
            "97076c82c1605bcb19a4023de8120cebbbe9b083a0d4691f9bd7a734078cd705"
        )
        self.assertNotIn("Pinus flexilis", old_woodland.aliases)
        saltbushes = {"outshine:taxon:wcvp:2665452", "outshine:taxon:wcvp:2665906"}
        coastal_shrub = {"outshine:taxon:wcvp:2589099"}
        uluhe = {"outshine:taxon:wcvp:3143186"}
        indo_west_pacific = {
            "outshine:taxon:wcvp:18435", "outshine:taxon:wcvp:18454",
            "outshine:taxon:wcvp:2522859", "outshine:taxon:wcvp:2523209",
        }
        beach_bindweed = {current.aliases["Ipomoea imperati"]}
        cattail = current.aliases["Typha domingensis"]
        self.assertTrue(all(
            current.aliases[name] in current.candidate_ids(("PER",))
            for name in (
                "Typha domingensis", "Schoenoplectus americanus", "Distichlis spicata",
                "Paspalum vaginatum",
            )
        ))
        strand_plants = {
            current.aliases["Ipomoea pes-caprae"], current.aliases["Cyperus pedunculatus"],
        }
        self.assertEqual(
            set(current.candidate_ids(("NTA",))),
            set(old.candidate_ids(("NTA",))) | saltbushes | coastal_shrub | uluhe
            | indo_west_pacific | beach_bindweed | strand_plants | {cattail},
        )
        previous_mangroves = load_species_catalog(
            "cd07b3a395a133ea12373a15b0539672e0f0d7226a05a0b6e137fbb81a65b133"
        )
        self.assertFalse(indo_west_pacific.intersection(previous_mangroves.records))
        self.assertTrue(indo_west_pacific <= set(current.candidate_ids(("BOR",))))
        self.assertFalse(indo_west_pacific.intersection(current.candidate_ids(("FLO",))))
        previous = load_species_catalog(
            "bafae37bf444016b99700b16f096b394dc0c785b2344c6a91574ff53df99e5b3"
        )
        self.assertFalse(uluhe.intersection(previous.records))
        self.assertTrue(uluhe <= set(current.candidate_ids(("HAW",))))
        ohia = current.aliases["Metrosideros polymorpha"]
        self.assertIn(ohia, current.candidate_ids(("HAW",)))
        previous_hawaii = load_species_catalog(
            "1c6e5e5750d5195b6359bda09f6fd7df3daa634dd2a1057b12a03b45d8d761e7"
        )
        self.assertNotIn(ohia, previous_hawaii.records)
        self.assertTrue(saltbushes <= set(current.candidate_ids(("NSW",))))
        self.assertIn("outshine:taxon:wcvp:2372754", current.candidate_ids(("NSW",)))
        with self.assertRaisesRegex(ValueError, "matching species catalogue"):
            load_species_catalog("0" * 64)

    def test_loop_root_mangrove_keeps_native_and_introduced_ranges_separate(self):
        current = load_species_catalog()
        previous = load_species_catalog(
            "3bd2c417d60a2ac4a30fc6d54150b88fd9332f445e17dce52294f11d08e18f73"
        )
        taxon = current.aliases["Rhizophora mucronata"]
        self.assertNotIn(taxon, previous.records)
        self.assertEqual(current.records[taxon]["authors"], "Poir.")
        for region in ("TAN", "BOR", "NTA"):
            self.assertIn(taxon, current.candidate_ids((region,)))
        self.assertNotIn(taxon, current.candidate_ids(("CGS",)))
        self.assertIn(taxon, current.candidate_ids(("CGS",), introduced=True))

    def test_extant_certain_native_and_introduced_pools_remain_separate(self):
        catalog = SpeciesCatalog(document())
        one, two = "outshine:taxon:wcvp:1", "outshine:taxon:wcvp:2"
        self.assertEqual(catalog.candidate_ids(("SWI",)), (one,))
        self.assertEqual(catalog.candidate_ids(("SWI",), introduced=True), (two,))
        self.assertEqual(catalog.candidate_ids(("TEX",)), ())
        self.assertEqual(catalog.candidate_ids(("TEX",), introduced=True), (one,))
        self.assertEqual(catalog.candidate_ids(("GER",)), ())
        self.assertEqual(catalog.candidate_ids(("AUT",)), (two,))
        self.assertEqual(catalog.candidate_ids(("SWI", "AUT", "SWI")), (one, two))
        self.assertEqual(catalog.candidate_ids(("ZZZ",)), ())

    def test_chilean_evergreen_taxa_keep_native_ranges_and_previous_catalogue(self):
        catalog = load_species_catalog()
        previous = load_species_catalog(
            "c14522a22d91f079e4e21d84903df26e8f5e958d25f27e15c8ed515109622c91"
        )
        names = ("Nothofagus nitida", "Fitzroya cupressoides")
        coihue, alerce = (catalog.aliases[name] for name in names)
        self.assertEqual(coihue, "outshine:taxon:wcvp:135781")
        self.assertEqual(alerce, "outshine:taxon:wcvp:385383")
        self.assertNotIn(names[0], previous.aliases)
        self.assertTrue({coihue, alerce}.issubset(catalog.candidate_ids(("CLS",))))
        self.assertNotIn(coihue, catalog.candidate_ids(("AGS",)))
        self.assertIn(alerce, catalog.candidate_ids(("AGS",)))
        self.assertFalse(catalog.records[coihue]["visually_accepted"])
        self.assertFalse(catalog.records[alerce]["visually_accepted"])

    def test_valdivian_filmy_fern_preserves_the_native_records(self):
        catalog = load_species_catalog()
        previous = load_species_catalog(
            "1738bbc0771f9dba43e9ebf1b8a355f6637a2d76e369d23040bad47fd3569997"
        )
        fern = catalog.aliases["Hymenophyllum umbratile"]
        self.assertEqual(fern, "outshine:taxon:wcvp:3143287")
        self.assertIn(fern, catalog.candidate_ids(("CLS",)))
        self.assertIn(fern, catalog.candidate_ids(("AGS",)))
        self.assertNotIn("Hymenophyllum umbratile", previous.aliases)

    def test_inputs_are_copied_and_metadata_keeps_excluded_occurrence_evidence(self):
        data = document()
        before = copy.deepcopy(data)
        catalog = SpeciesCatalog(data)
        data["species"][0]["distribution"][0][1] = 1
        self.assertEqual(catalog.candidate_ids(("SWI",)), ("outshine:taxon:wcvp:1",))
        self.assertEqual(
            tuple(catalog.document["species"][0]["distribution"][2][:4]),
            ("GER", 0, 1, 0),
        )
        self.assertEqual(before["species"][0]["distribution"][0][1], 0)
        with self.assertRaises(TypeError):
            catalog.records["outshine:taxon:wcvp:1"]["scientific_name"] = "changed"
        with self.assertRaises(AttributeError):
            catalog.aliases = {}

    def test_invalid_identity_flags_and_region_inputs_refuse(self):
        for change in (
            lambda d: d["species"][0].update(id="wrong"),
            lambda d: d["species"][0]["distribution"][0].__setitem__(1, 2),
            lambda d: d["requests"][0].update(accepted_id="missing"),
        ):
            data = document()
            change(data)
            with self.assertRaises(ValueError):
                SpeciesCatalog(data)
        catalog = SpeciesCatalog(document())
        for regions in ("SWI", ("swiss",), ("swi",)):
            with self.assertRaises(ValueError):
                catalog.candidate_ids(regions)

    def test_packaged_real_pilot_and_synonym_keep_names_and_coverage_distinct(self):
        catalog = load_species_catalog()
        self.assertEqual(len(catalog.records), 141)
        self.assertIn(catalog.aliases["Yushania niitakayamensis"], catalog.candidate_ids(("TAI",)))
        argan = catalog.aliases["Sideroxylon spinosum"]
        self.assertEqual(catalog.aliases["Argania spinosa"], argan)
        self.assertIn(argan, catalog.candidate_ids(("MOR",)))
        self.assertEqual(len(catalog.aliases), 164)
        self.assertTrue({
            catalog.aliases["Vaccinium angustifolium"], catalog.aliases["Gaylussacia baccata"],
        } <= set(catalog.candidate_ids(("WVA",))))
        self.assertIn(catalog.aliases["Pinus banksiana"], catalog.candidate_ids(("ONT",)))
        self.assertNotIn(catalog.aliases["Pinus banksiana"], catalog.candidate_ids(("SWE",)))
        speargrass = catalog.aliases["Heteropogon contortus"]
        self.assertEqual(speargrass, "outshine:taxon:wcvp:418712")
        self.assertIn(speargrass, catalog.candidate_ids(("BOT",)))
        raisin = catalog.aliases["Grewia flavescens"]
        self.assertEqual(raisin, "outshine:taxon:wcvp:2833067")
        self.assertIn(raisin, catalog.candidate_ids(("BOT",)))
        gomphrena = catalog.aliases["Gomphrena elegans"]
        self.assertIn(gomphrena, catalog.candidate_ids(("BZC",)))
        pondweed = catalog.aliases["Potamogeton illinoensis"]
        self.assertIn(pondweed, catalog.candidate_ids(("BZC",)))
        jeffrey = catalog.aliases["Pinus jeffreyi"]
        self.assertEqual(jeffrey, "outshine:taxon:wcvp:379708")
        self.assertIn(jeffrey, catalog.candidate_ids(("NEV",)))
        self.assertTrue({
            catalog.aliases["Westringia dampieri"], catalog.aliases["Frankenia pauciflora"],
            catalog.aliases["Scaevola crassifolia"],
        } <= set(catalog.candidate_ids(("WAU",))))
        tussock = catalog.aliases["Chionochloa rigida"]
        nominate = catalog.aliases["Chionochloa rigida subsp. rigida"]
        self.assertEqual(catalog.aliases["Danthonia rigida"], tussock)
        self.assertEqual(catalog.records[nominate]["rank"], "Subspecies")
        self.assertNotEqual(nominate, tussock)
        self.assertTrue({tussock, nominate} <= set(catalog.candidate_ids(("NZS",))))
        fern = catalog.aliases["Asplenium africanum"]
        self.assertEqual(fern, "outshine:taxon:wcvp:3145672")
        self.assertEqual(catalog.aliases["Asplenium guineense"], fern)
        self.assertIn(fern, catalog.candidate_ids(("GHA",)))
        self.assertNotIn(fern, catalog.candidate_ids(("FLO",)))
        bromeliad = catalog.aliases["Neoregelia cruenta"]
        self.assertEqual(bromeliad, "outshine:taxon:wcvp:255337")
        self.assertIn(bromeliad, catalog.candidate_ids(("BZL",)))
        self.assertNotIn(bromeliad, catalog.candidate_ids(("FLO",)))
        self.assertIn(catalog.aliases["Pilosocereus arrabidae"], catalog.candidate_ids(("BZL",)))
        self.assertIn(catalog.aliases["Ipomoea imperati"], catalog.candidate_ids(("BZL",)))
        self.assertEqual(catalog.aliases["Remirea maritima"], catalog.aliases["Cyperus pedunculatus"])
        self.assertEqual(
            catalog.aliases["Ipomoea pes-caprae subsp. brasiliensis"],
            catalog.aliases["Ipomoea pes-caprae"],
        )
        self.assertTrue({
            catalog.aliases["Ipomoea pes-caprae"], catalog.aliases["Cyperus pedunculatus"],
        } <= set(catalog.candidate_ids(("BZL",))))
        hyacinth = catalog.aliases["Pontederia crassipes"]
        self.assertEqual(hyacinth, catalog.aliases["Eichhornia crassipes"])
        self.assertNotIn(hyacinth, catalog.candidate_ids(("KEN",)))
        self.assertIn(hyacinth, catalog.candidate_ids(("KEN",), introduced=True))
        camalote = catalog.aliases["Pontederia azurea"]
        self.assertEqual(camalote, catalog.aliases["Eichhornia azurea"])
        self.assertIn(camalote, catalog.candidate_ids(("AGE",)))
        junco = catalog.aliases["Schoenoplectus californicus"]
        self.assertEqual(junco, catalog.aliases["Scirpus californicus"])
        self.assertIn(junco, catalog.candidate_ids(("AGE",)))
        japanese_conifers = {
            catalog.aliases["Chamaecyparis obtusa"], catalog.aliases["Tsuga sieboldii"],
        }
        self.assertEqual(japanese_conifers, {"outshine:taxon:wcvp:382841", "outshine:taxon:wcvp:379425"})
        self.assertTrue(japanese_conifers <= set(catalog.candidate_ids(("JAP",))))
        serrulata = catalog.aliases["Oceana serrulata"]
        self.assertEqual(serrulata, catalog.aliases["Cymodocea serrulata"])
        self.assertIn(serrulata, catalog.candidate_ids(("NWC",)))
        self.assertIn(catalog.aliases["Syringodium isoetifolium"], catalog.candidate_ids(("NWC",)))
        buriti = catalog.aliases["Mauritia flexuosa"]
        self.assertIn(buriti, catalog.candidate_ids(("BZN",)))
        self.assertNotIn(buriti, catalog.candidate_ids(("FLO",)))
        posidonia = catalog.aliases["Posidonia oceanica"]
        self.assertIn(posidonia, catalog.candidate_ids(("COR",)))
        self.assertNotIn(posidonia, catalog.candidate_ids(("FLO",)))
        tree = catalog.aliases["Polylepis reticulata"]
        self.assertIn(tree, catalog.candidate_ids(("ECU",)))
        self.assertNotIn(tree, catalog.candidate_ids(("BOL",)))
        fern = catalog.aliases["Blechnum loxense"]
        self.assertEqual(fern, catalog.aliases["Lomaria loxensis"])
        self.assertIn(fern, catalog.candidate_ids(("ECU",)))
        grass = catalog.aliases["Cinnagrostis intermedia"]
        self.assertEqual(grass, catalog.aliases["Calamagrostis intermedia"])
        self.assertEqual(grass, catalog.aliases["Deyeuxia intermedia"])
        self.assertIn(grass, catalog.candidate_ids(("ECU",)))
        self.assertEqual(
            catalog.aliases["Acacia tortilis"], catalog.aliases["Vachellia tortilis"]
        )
        for name, region in (
            ("Alsophila manniana", "RWA"),
            ("Alsophila manniana", "UGA"),
            ("Blechnum novae-zelandiae", "NZN"),
            ("Blechnum novae-zelandiae", "NZS"),
            ("Picea abies", "SWI"),
            ("Picea mariana", "ONT"),
            ("Picea rubens", "WVA"),
            ("Polystichum munitum", "CAL"),
            ("Polystichum munitum", "WAS"),
            ("Oxalis oregana", "CAL"),
            ("Oxalis oregana", "BRC"),
            ("Oxalis acetosella", "POL"),
            ("Galium odoratum", "POL"),
            ("Chamaedaphne calyculata", "ONT"),
            ("Ceroxylon quindiuense", "CLM"),
            ("Ceroxylon quindiuense", "PER"),
            ("Eucalyptus globulus", "TAS"),
            ("Eucalyptus miniata", "NTA"),
            ("Eucalyptus tetrodonta", "NTA"),
            ("Haloxylon persicum", "PAL"),
            ("Howea forsteriana", "NFK"),
            ("Retama raetam", "PAL"),
            ("Sequoia sempervirens", "CAL"),
            ("Sequoiadendron giganteum", "CAL"),
            ("Vachellia tortilis", "KEN"),
            ("Carnegiea gigantea", "ARI"),
            ("Parkinsonia microphylla", "ARI"),
            ("Ambrosia deltoidea", "ARI"),
            ("Atriplex canescens", "NWM"),
            ("Bouteloua breviseta", "NWM"),
            ("Poliomintha incana", "NWM"),
            ("Rhus trilobata", "NWM"),
            ("Sporobolus airoides", "NWM"),
            ("Yucca elata", "NWM"),
            ("Pinus flexilis", "IDA"),
            ("Purshia tridentata", "IDA"),
            ("Curatella americana", "BZE"),
            ("Curatella americana", "BOL"),
            ("Davilla elliptica", "BZE"),
            ("Davilla elliptica", "BOL"),
            ("Quercus rotundifolia", "SPA"),
            ("Quercus suber", "SPA"),
            ("Lavandula pedunculata", "SPA"),
            ("Retama sphaerocarpa", "SPA"),
            ("Ficinia spiralis", "NZN"),
            ("Spinifex sericeus", "NZN"),
            ("Spinifex sericeus", "VIC"),
            ("Populus tremuloides", "COL"),
            ("Picea engelmannii", "COL"),
            ("Abies kawakamii", "TAI"),
        ):
            self.assertIn(catalog.aliases[name], catalog.candidate_ids((region,)))
        self.assertNotIn(
            catalog.aliases["Picea abies"], catalog.candidate_ids(("CAL",))
        )
        self.assertEqual(
            catalog.aliases["Rhus trilobata"],
            catalog.aliases["Rhus aromatica var. aromatica"],
        )
        self.assertEqual(
            catalog.aliases["Desmoschoenus spiralis"],
            catalog.aliases["Ficinia spiralis"],
        )
        self.assertNotIn(
            catalog.aliases["Ficinia spiralis"], catalog.candidate_ids(("VIC",))
        )
        self.assertEqual(
            catalog.aliases["Blechnum novae-zelandiae"],
            catalog.aliases["Parablechnum novae-zelandiae"],
        )
        pond_cypress = catalog.aliases["Taxodium ascendens"]
        self.assertEqual(
            pond_cypress, catalog.aliases["Taxodium distichum var. imbricarium"]
        )
        self.assertEqual(catalog.records[pond_cypress]["rank"], "Variety")
        self.assertIn(pond_cypress, catalog.candidate_ids(("FLA",)))
        self.assertFalse(any(r["visually_accepted"] for r in catalog.records.values()))
        self.assertEqual(
            {
                r["scientific_name"]: r["recipe_id"]
                for r in catalog.records.values()
                if r["recipe_id"]
            },
            {
                "Blechnum novae-zelandiae": "blechnum-novae-zelandiae-1",
                "Cinnagrostis intermedia": "cinnagrostis-intermedia-1",
                "Chionochloa rigida": "chionochloa-rigida-1",
                "Cocos nucifera": "coconut-palm-1",
                "Curatella americana": "curatella-americana-1",
                "Cyperus pedunculatus": "cyperus-pedunculatus-1",
                "Davilla elliptica": "davilla-elliptica-1",
                "Ficinia spiralis": "ficinia-spiralis-1",
                "Frankenia pauciflora": "frankenia-pauciflora-1",
                "Galium odoratum": "galium-odoratum-1",
                "Grewia flavescens": "grewia-flavescens-1",
                "Heteropogon contortus": "heteropogon-contortus-1",
                "Ipomoea imperati": "ipomoea-imperati-1",
                "Ipomoea pes-caprae": "ipomoea-pes-caprae-1",
                "Neoregelia cruenta": "neoregelia-cruenta-1",
                "Oxalis acetosella": "oxalis-acetosella-1",
                "Pilosocereus arrabidae": "pilosocereus-arrabidae-1",
                "Picea engelmannii": "picea-engelmannii-1",
                "Picea rubens": "picea-rubens-1",
                "Abies kawakamii": "abies-kawakamii-1",
                "Populus tremuloides": "populus-tremuloides-1",
                "Scaevola crassifolia": "scaevola-crassifolia-1",
                "Scaevola taccada": "scaevola-taccada-1",
                "Spinifex sericeus": "spinifex-sericeus-1",
                "Westringia dampieri": "westringia-dampieri-1",
            },
        )
        self.assertEqual(catalog.document["source"]["license"], "CC-BY-3.0")
        self.assertEqual(catalog.document["source"]["version"], "16")

    def test_recipe_paths_match_their_accepted_taxon_ids(self):
        accepted = {
            "outshine:taxon:worms:232231": "Macrocystis pyrifera",
            "outshine:taxon:worms:373377": "Carpophyllum maschalocarpum",
        }
        accepted.update(
            (taxon_id, row["scientific_name"])
            for taxon_id, row in load_species_catalog().records.items()
        )
        vegetation = Path(__file__).resolve().parents[1] / "outshine" / "vegetation"
        plants = vegetation / "plants"
        self.assertTrue(plants.is_dir())
        for module in sorted(vegetation.rglob("*.py")):
            source = parse(module.read_text(encoding="utf-8"), filename=str(module))
            taxon_ids = {
                node.value
                for node in walk(source)
                if isinstance(node, Constant)
                and isinstance(node.value, str)
                and node.value.startswith("outshine:taxon:")
                and node.value.rsplit(":", 1)[-1].isdigit()
            }
            if not taxon_ids:
                if not module.is_relative_to(plants):
                    continue
                parts = module.relative_to(plants).parts
                single_file = len(parts) == 2 and not module.name.startswith("_")
                species_package = len(parts) == 3 and module.name == "__init__.py"
                if not (single_file or species_package):
                    continue
            with self.subTest(recipe=module.relative_to(vegetation)):
                self.assertTrue(taxon_ids, "recipe needs a taxon ID")
                for taxon_id in sorted(taxon_ids):
                    self.assertIn(taxon_id, accepted)
                    genus, epithet = accepted[taxon_id].split()[:2]
                    genus_dir = plants / genus.lower()
                    species = genus_dir / epithet.lower().replace("-", "_")
                    self.assertIn(module, (species.with_suffix(".py"), species / "__init__.py"))
                    self.assertTrue((genus_dir / "__init__.py").is_file())


if __name__ == "__main__":
    unittest.main()
