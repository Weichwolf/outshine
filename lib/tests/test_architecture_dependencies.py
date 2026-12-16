"""Audit explicit imports, including local and type-only references."""

import ast
import unittest
from collections import defaultdict
from importlib.util import resolve_name
from pathlib import Path

from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components

ROOT = Path(__file__).resolve().parents[1] / "outshine"


def imports(path, module, modules):
    package = module if path.stem == "__init__" else module.rpartition(".")[0]
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            for alias in node.names:
                child = f"{base}.{alias.name}"
                yield child if child in modules else base


def import_graph(root):
    paths = {}
    for path in sorted(root.rglob("*.py")):
        name = path.parent if path.stem == "__init__" else path.with_suffix("")
        paths[".".join(name.relative_to(root.parent).parts)] = path
    return {
        name: (set(imports(path, name, paths)) & paths.keys()) - {name}
        for name, path in paths.items()
    }


def cyclic_groups(graph):
    index = {name: i for i, name in enumerate(graph)}
    columns, offsets = [], [0]
    for deps in graph.values():
        columns.extend(index[dep] for dep in deps)
        offsets.append(len(columns))
    matrix = csr_matrix(([1] * len(columns), columns, offsets), shape=(len(graph),) * 2)
    _, labels = connected_components(matrix, connection="strong")
    groups = defaultdict(set)
    for name, label in zip(graph, labels, strict=True):
        groups[label].add(name)
    return [sorted(group) for group in groups.values() if len(group) > 1]


class ArchitectureDependencies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph = import_graph(ROOT)

    def test_generation_domains_do_not_import_composition_or_rendering(self):
        domains = {
            "architecture",
            "geometry",
            "sources",
            "contracts",
            "terrain",
            "weather",
            "water",
            "vegetation",
            "materials",
        }
        forbidden = sorted(
            (name, dep)
            for name, deps in self.graph.items()
            if name.removeprefix("outshine.").split(".")[0] in domains
            for dep in deps
            if dep.removeprefix("outshine.").split(".")[0] in {"world", "rendering"}
        )
        self.assertEqual(forbidden, [])

    def test_geometry_uses_only_geometry_and_shared_contracts(self):
        self.assertEqual(
            sorted(
                (name, dependency)
                for name, imports in self.graph.items()
                if name == "outshine.geometry" or name.startswith("outshine.geometry.")
                for dependency in imports
                if dependency not in {"outshine.geometry", "outshine.contracts"}
                and not dependency.startswith("outshine.geometry.")
            ),
            [],
        )

    def test_ground_assembly_consumes_the_station_revision(self):
        assembly = self.graph["outshine.world.ground_contacts"]
        self.assertIn("outshine.architecture.station_access", assembly)
        planners = {
            f"outshine.architecture.buildings.{name}"
            for name in (
                "boarding_pads", "boarding_walks", "platform_ramps",
                "station_approaches", "station_concourses",
            )
        }
        self.assertFalse(assembly & planners)
        self.assertTrue(planners <= self.graph["outshine.architecture.station_access"])

    def test_station_plans_before_screening_and_shares_the_walk_graph(self):
        package = "outshine.architecture."
        finish = package + "station_access"
        search = package + "buildings.hall_approaches"
        gallery = package + "buildings.station_branches"
        routes = package + "buildings.hall_routes"
        transfers = package + "buildings.hall_transfers"
        checks = package + "buildings.station_contacts"
        graph = package + "transport.walk_graph"
        self.assertIn(finish, self.graph["outshine.world.mesh"])
        self.assertFalse({search, gallery, routes, transfers} & self.graph["outshine.world.mesh"])
        self.assertTrue({search, gallery, routes} <= self.graph[finish])
        self.assertTrue({graph, transfers} <= self.graph[routes])
        self.assertFalse({graph, transfers} & self.graph[search])
        self.assertFalse({gallery, search, checks} & (self.graph[routes] | self.graph[transfers]))
        self.assertIn(checks, self.graph[search])
        draft = package + "buildings.hall_draft"
        self.assertIn(draft, self.graph[finish])
        self.assertIn(checks, self.graph[draft])
        self.assertNotIn(draft, self.graph["outshine.world.mesh"])
        for name in ("station_flights", "station_landings"):
            shared = package + "buildings." + name
            self.assertIn(shared, self.graph[gallery])
            self.assertIn(shared, self.graph[transfers])
        self.assertIn(graph, self.graph[package + "transport.bridge_walk_sharing"])
        self.assertFalse(self.graph[graph])
        self.assertEqual(
            self.graph[package + "transport.grade_bounds"],
            {"outshine.geometry.surface_overlay"},
        )

    def test_walk_clearance_is_independent_of_station_and_world_assembly(self):
        transport = "outshine.architecture.transport."
        clearance = transport + "walk_clearance"
        self.assertIn(clearance, self.graph["outshine.architecture.buildings.hall_approaches"])
        self.assertIn(clearance, self.graph["outshine.world.geometry_products"])
        self.assertTrue(all(
            dependency.startswith("outshine.geometry.") or dependency == transport + "grade_bounds"
            for dependency in self.graph[clearance]
        ))

    def test_station_checker_has_no_path_back_to_station_planning(self):
        package = "outshine.architecture."
        seen = set()
        pending = [package + "buildings.station_contacts", package + "buildings.enclosure_contacts"]
        while pending:
            module = pending.pop()
            seen.add(module)
            pending.extend(self.graph[module] - seen)
        self.assertFalse(
            seen & {
                package + "station_access",
                package + "covered_access",
                package + "buildings.station_branches",
                package + "buildings.hall_transfers",
                package + "buildings.hall_draft",
                package + "buildings.hall_enclosure",
                package + "transport.stair_rests",
                package + "buildings.hall_routes",
                package + "buildings.boarding_walks",
            }
        )

    def test_hip_checks_do_not_depend_on_solver_selection_or_correction(self):
        package = "outshine.architecture.buildings.modelling."
        self.assertEqual(self.graph[package + "hip_validation"], {package + "hip_plan"})
        self.assertEqual(self.graph[package + "hip_plan"], {package + "scope"})

    def test_explicit_imports_are_acyclic(self):
        self.assertEqual(cyclic_groups(self.graph), [])


if __name__ == "__main__":
    graph = import_graph(ROOT)
    print(f"{len(graph)} modules, {sum(map(len, graph.values()))} direct dependencies")
    for group in sorted(cyclic_groups(graph), key=len, reverse=True):
        print(len(group), *group)
