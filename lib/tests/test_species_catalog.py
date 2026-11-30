"""Candidate eligibility, immutable source evidence and installed pilot records."""

import copy
import unittest
from importlib import import_module
from importlib.resources import files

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
        self.assertEqual(old.candidate_ids(("NTA",)), current.candidate_ids(("NTA",)))
        with self.assertRaisesRegex(ValueError, "matching species catalogue"):
            load_species_catalog("0" * 64)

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
        self.assertEqual(len(catalog.records), 65)
        self.assertEqual(len(catalog.aliases), 71)
        self.assertEqual(
            catalog.aliases["Acacia tortilis"], catalog.aliases["Vachellia tortilis"]
        )
        for name, region in (
            ("Alsophila manniana", "RWA"),
            ("Alsophila manniana", "UGA"),
            ("Picea abies", "SWI"),
            ("Ceroxylon quindiuense", "CLM"),
            ("Ceroxylon quindiuense", "PER"),
            ("Eucalyptus globulus", "TAS"),
            ("Eucalyptus miniata", "NTA"),
            ("Eucalyptus tetrodonta", "NTA"),
            ("Haloxylon persicum", "PAL"),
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
        ):
            self.assertIn(catalog.aliases[name], catalog.candidate_ids((region,)))
        self.assertNotIn(
            catalog.aliases["Picea abies"], catalog.candidate_ids(("CAL",))
        )
        self.assertEqual(
            catalog.aliases["Rhus trilobata"],
            catalog.aliases["Rhus aromatica var. aromatica"],
        )
        pond_cypress = catalog.aliases["Taxodium ascendens"]
        self.assertEqual(
            pond_cypress, catalog.aliases["Taxodium distichum var. imbricarium"]
        )
        self.assertEqual(catalog.records[pond_cypress]["rank"], "Variety")
        self.assertIn(pond_cypress, catalog.candidate_ids(("FLA",)))
        self.assertTrue(
            all(
                r["recipe_id"] is None and not r["visually_accepted"]
                for r in catalog.records.values()
            )
        )
        self.assertEqual(catalog.document["source"]["license"], "CC-BY-3.0")
        self.assertEqual(catalog.document["source"]["version"], "16")

    def test_recipe_paths_match_their_accepted_taxon_ids(self):
        accepted = {"outshine:taxon:worms:232231": "Macrocystis pyrifera"}
        accepted.update(
            (taxon_id, row["scientific_name"])
            for taxon_id, row in load_species_catalog().records.items()
        )
        package = "outshine.vegetation.plants"
        for genus in files(package).iterdir():
            if genus.name.startswith("_"):
                continue
            self.assertTrue(genus.is_dir(), genus.name)
            for module in genus.iterdir():
                if module.name.endswith(".py") and not module.name.startswith("_"):
                    species = module.name.removesuffix(".py")
                    recipe = f"{genus.name}.{species}"
                    with self.subTest(recipe=recipe):
                        recipe_module = import_module(f"{package}.{recipe}")
                        taxon_ids = {
                            value
                            for value in vars(recipe_module).values()
                            if isinstance(value, str)
                            and value.startswith("outshine:taxon:")
                        }
                        self.assertTrue(taxon_ids, "recipe needs a taxon ID")
                        for taxon_id in sorted(taxon_ids):
                            self.assertIn(taxon_id, accepted)
                            genus_name, epithet = accepted[taxon_id].split()[:2]
                            self.assertEqual(
                                (genus.name, species),
                                (genus_name.lower(), epithet.lower().replace("-", "_")),
                                taxon_id,
                            )


if __name__ == "__main__":
    unittest.main()
