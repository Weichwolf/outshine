import ast
import unittest
from importlib import import_module
from pathlib import Path

from outshine.materials import deadwood, ground_detail, palette
from outshine.materials.plant import PlantMaterial
from outshine.vegetation import plants
from outshine.vegetation.plant_materials import PLANT_MATERIALS


class PlantMaterialsTest(unittest.TestCase):
    def test_species_records_are_registered_once_and_reach_the_renderers(self):
        authors = {}
        root = Path(plants.__file__).parent
        for path in sorted(root.rglob("*.py")):
            parts = path.relative_to(root).with_suffix("").parts
            module = ".".join(parts[:-1] if path.stem == "__init__" else parts)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            has_materials = any(
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "MATERIALS"
                    for target in node.targets
                )
                for node in tree.body
            )
            if not has_materials:
                continue
            owner = import_module(f"{plants.__name__}.{module}")
            if path.stem == "materials":
                self.assertEqual(len(parts), 3)
                species = import_module(owner.__package__)
                self.assertIs(species.MATERIALS, owner.MATERIALS)
            for name, recipe in owner.MATERIALS.items():
                with self.subTest(material=name, owner=module):
                    self.assertNotIn(name, authors)
                    authors[name] = recipe
                    self.assertIsInstance(recipe, PlantMaterial)
                    self.assertIs(PLANT_MATERIALS[name], recipe)
                    self.assertEqual(palette.surface_properties(name), (
                        name, recipe.colour, recipe.roughness,
                    ))
                    self.assertEqual(palette.DIFFUSE_TRANSMISSION.get(name), recipe.transmission)
                    self.assertEqual(palette.BACKFACE_REFLECTANCE.get(name), recipe.backface)
                    self.assertEqual(ground_detail.SURFACE_DETAIL.get(name), recipe.detail)
                    self.assertEqual(ground_detail.DETAIL_SCALES.get(name), recipe.detail_scale)
                    self.assertEqual(ground_detail.DETAIL_TINTS.get(name), recipe.detail_tint)
                    self.assertEqual(ground_detail.SURFACE_RELIEF.get(name), recipe.relief)
                    if recipe.bake_detail is not None:
                        self.assertEqual(recipe.detail, name)
                    if recipe.blend_to is not None:
                        self.assertEqual(palette.GROUND_BLENDS[name], recipe.blend_to)
                        self.assertIn(recipe.blend_to, owner.MATERIALS)
        self.assertFalse(authors.keys() & deadwood.MATERIALS.keys())
        self.assertEqual(authors | deadwood.MATERIALS, PLANT_MATERIALS)
