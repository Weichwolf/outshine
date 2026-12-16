"""Reference hosts load the implementations they actually consume."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class ReferenceImports(unittest.TestCase):
    def fresh(self, source):
        bootstrap = (
            f"import sys; sys.path.insert(0, {json.dumps(str(ROOT / 'lib'))})\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-c", bootstrap + source],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_rendering_does_not_import_generator_implementations(self):
        self.fresh("""
class BlockGenerators:
    def find_spec(self, name, *args):
        blocked = ('shapely', 'outshine.contracts', 'outshine.pipeline',
                   'outshine.architecture', 'outshine.geometry', 'outshine.vegetation')
        if name.startswith(blocked):
            raise AssertionError('rendering requested generator dependency: ' + name)
sys.meta_path.insert(0, BlockGenerators())
from outshine.rendering.blender_camera import configure_camera, verify_camera
from outshine.rendering.blender_light import configure_daylight
assert all(callable(fn) for fn in (configure_camera, verify_camera, configure_daylight))
""")

    def test_transport_inputs_do_not_load_the_planners_that_consume_them(self):
        self.fresh("""
from outshine.architecture.transport import (
    deck_clearance, rail_formation, road_connection, tram_curves, tram_rails,
)
planners = {"buried_road", "elevated_rail", "rail_approaches", "tram_routes", "viaducts"}
loaded = {name.rsplit(".", 1)[1] for name in sys.modules
          if name.startswith("outshine.architecture.transport.")}
assert not (loaded & planners), loaded & planners
""")

    def test_spruce_recipe_and_habitat_grid_load_without_stand_assembly(self):
        self.fresh("""
from outshine.sources.habitat_grid import grid_cell
assert "outshine.vegetation" not in sys.modules
from outshine.vegetation.plants.picea import rubens
assert "outshine.vegetation.woodland" not in sys.modules
""")

    def test_opening_parts_load_without_facade_assembly_or_material_palette(self):
        self.fresh("""
from outshine.architecture.buildings.facade_geometry import members
from outshine.architecture.buildings.facade_layout import STANDARD, facade_bands
from outshine.architecture.buildings.facade_openings import opening_parts
from outshine.materials.glazing import WINDOW_GLAZING
assert list(facade_bands(8., 6., 2, True, STANDARD))
assert list(opening_parts((0., 0., 1.5, 2.), WINDOW_GLAZING, True))
assert "outshine.materials.palette" not in sys.modules
for name in ("facade", "street_facade", "balcony_bays", "modelling", "interiors.window_views"):
    assert f"outshine.architecture.buildings.{name}" not in sys.modules, name
""")

    def test_channel_sections_do_not_load_transport_planning(self):
        self.fresh("""
from outshine.water import axis_channels
from outshine.geometry.route_sections import route_sections
assert axis_channels.route_sections is route_sections
loaded = [name for name in sys.modules if name.startswith("outshine.architecture")]
assert not loaded, loaded
""")

    def test_terrain_preparation_is_independent_of_world_and_rendering(self):
        self.fresh("""
from outshine.terrain import clay_badland, cover_transition, horizon_cover, sand_erosion
loaded = [name for name in sys.modules
          if name.startswith(("outshine.world", "outshine.rendering"))]
assert not loaded, loaded
""")

    def test_consumed_exports_retain_their_original_objects(self):
        self.fresh("""
import outshine as reference
from outshine import LocalFrame, PreparedWorld, architecture, geometry, vegetation
from outshine.contracts import LocalFrame as contract
from outshine.pipeline import PreparedWorld as world, prepare
assert reference.LocalFrame is LocalFrame is contract
assert reference.PreparedWorld is PreparedWorld is world
assert reference.prepare is prepare
for name, module in [('architecture', architecture), ('geometry', geometry),
                     ('vegetation', vegetation)]:
    assert getattr(reference, name) is module
""")

    def test_discovery_and_unknown_names_keep_python_module_semantics(self):
        self.fresh("""
import outshine as reference
assert set(reference.__all__) <= set(dir(reference))
assert 'outshine.contracts' not in sys.modules
try:
    reference.no_such_export
except AttributeError:
    pass
else:
    raise AssertionError('unknown package attribute was accepted')
assert 'outshine.contracts' not in sys.modules
""")


if __name__ == "__main__":
    unittest.main()
