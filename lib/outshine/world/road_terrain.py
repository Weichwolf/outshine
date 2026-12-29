"""Build absolute terrain heights in world tiles before selecting a view."""

from dataclasses import dataclass
from functools import cached_property

import numpy as np
import shapely
from shapely.ops import substring

from outshine.architecture.transport.grade_constraints import corridor_faces
from outshine.architecture.transport.promenade_grades import promenade_grades
from outshine.architecture.transport.rail_parameters import (
    BALLAST_WIDTH,
    MAXIMUM_GRADE_CHANGE,
    MAXIMUM_RAIL_GRADE,
    RAIL_BORE_WIDTH_M,
    TRAM_BED_WIDTH_M,
)
from outshine.architecture.transport.rail_plaza_tracks import (
    pedestrian_plazas,
    plaza_grading_axes,
)
from outshine.architecture.transport.rail_routes import surface_rail_courses
from outshine.architecture.transport.road_crossfall import (
    WORLD_METRES,
    MercatorTile,
    geodetic,
    grade_crossfall,
)
from outshine.architecture.transport.road_grades import (
    GradeMesh,
    carriageway_axes,
    carriageway_width,
    fit_road_grades,
    ground_carriageways,
    layered_grade_contacts,
)
from outshine.architecture.transport.route_class import route_storey
from outshine.architecture.transport.route_graph import route_graph
from outshine.architecture.transport.route_tiles import WORLD_CELLS, RouteTile
from outshine.architecture.transport.street_relief import street_datum
from outshine.architecture.transport.tram_curves import tram_corners
from outshine.architecture.transport.tram_grades import fit_tram_grades
from outshine.architecture.transport.tram_switches import tram_layout
from outshine.geometry.geodesy import local_metric, metres_at
from outshine.geometry.polygons import individual_polygons
from outshine.sources.elevation import dem_longitude
from outshine.sources.tiles import (
    covering_tiles,
    mercator_samples,
    tile_geography,
    tiles_in_bounds,
)
from outshine.terrain.ground_surface import ROAD_WIDTH, route_area
from outshine.terrain.lattice import lattice, lattice_height

from .crown_surface import CrownPatch, CrownSurface
from .road_patch_cache import cached_patch, patch_inputs

TERRAIN_ZOOM = 16
VECTOR_ZOOM = 14
CELLS_PER_TILE = 128
ROAD_LAYERS = ("building", "transportation", "water")
RAIL_PORTAL_TRANSITION_M = 2 * MAXIMUM_RAIL_GRADE / MAXIMUM_GRADE_CHANGE


def terrain_tiles(latitude, longitude, radius):
    return covering_tiles(latitude, longitude, radius, TERRAIN_ZOOM)


def terrain_halo(tiles):
    side = 1 << TERRAIN_ZOOM
    return {
        (TERRAIN_ZOOM, xx % side, yy)
        for _, x, y in tiles
        for xx in range(x - 1, x + 2)
        for yy in range(max(0, y - 1), min(side, y + 2))
    }


def crossfall_tiles(tiles):
    shift = TERRAIN_ZOOM - VECTOR_ZOOM
    return {(VECTOR_ZOOM, x >> shift, y >> shift) for _, x, y in terrain_halo(tiles)}


def elevation_tiles(tiles, zoom):
    shift = TERRAIN_ZOOM - zoom
    side = 1 << zoom
    parents = set()
    for _, x, y in tiles:
        xx = {x >> shift, (x + 1) >> shift}
        yy = {y >> shift, (y + 1) >> shift}
        if x % (1 << shift) == 0:
            xx.add((x >> shift) - 1)
        if y % (1 << shift) == 0 and y:
            yy.add((y >> shift) - 1)
        parents.update((zoom, i % side, j) for i in xx for j in yy if j < side)
    return parents


@dataclass(frozen=True, slots=True)
class TerrainTile:
    longitude: np.ndarray
    latitude: np.ndarray
    height: np.ndarray
    street_adjusted: bool = False

    def __getitem__(self, indices):
        """Read flat lattice indices from an already fitted tile."""
        return self.height.ravel()[indices]


@dataclass(frozen=True, slots=True)
class _CrownedTile:
    longitude: np.ndarray
    latitude: np.ndarray
    surface: CrownSurface
    tile: tuple
    patch: CrownPatch

    @property
    def height(self):
        return self.surface.fit(self.tile, self.patch)

    def __getitem__(self, indices):
        """Resolve flat lattice indices for a crop or a group of building contacts."""
        return self.surface.fit(self.tile, self.patch, indices)


def _geography(tile):
    stations = np.arange(CELLS_PER_TILE + 1, dtype=float)
    lat, lon = tile_geography(
        np.column_stack((stations, stations[::-1])), CELLS_PER_TILE, tile
    )
    return lon, lat


def _enclosing(axis, start, end):
    left = max(0, np.searchsorted(axis, start, side="right") - 1)
    right = np.searchsorted(axis, end, side="left") + 1
    return slice(left, right)


def _quadrant(plane, row, column):
    half = CELLS_PER_TILE // 2
    return plane[
        row * half : (row + 1) * half + 1, column * half : (column + 1) * half + 1
    ]


def _vector_parent(tile):
    shift = TERRAIN_ZOOM - VECTOR_ZOOM
    return VECTOR_ZOOM, tile[1] >> shift, tile[2] >> shift


# NW, NE, SW, SE tiles in map order. Lattice rows increase northward.
_SEAM_QUADRANTS = ((0, 1), (0, 0), (1, 1), (1, 0))


def _shifted_lattice(tiles, project):
    half = CELLS_PER_TILE // 2
    northwest, northeast, southwest, _ = tiles
    longitude = np.r_[northwest.longitude[half:-1], northeast.longitude[: half + 1]]
    latitude = np.r_[southwest.latitude[half:-1], northwest.latitude[: half + 1]]
    axes = project(longitude, latitude)
    nw, ne, sw, se = (
        _quadrant(tile.height, *part)
        for tile, part in zip(tiles, _SEAM_QUADRANTS, strict=True)
    )
    south = np.hstack((sw[:, :-1], se))
    north = np.hstack((nw[:, :-1], ne))
    return lattice(axes[:, 0], axes[:, 1], np.vstack((south[:-1], north)))


def _reserved_feature(name, tags):
    return name in {"building", "water"} or (
        name == "transportation" and (
            tags.get("brunnel") or tags.get("layer") or tags.get("class") in {"rail", "transit"}
        )
    )


def _reservations(features, *, mercator=False, fit_tram=False, plazas=None, joints=None):
    buildings = []
    for feature, (name, geometry, tags) in enumerate(features):
        if name == "building":
            buildings.append(geometry)
            if len(buildings) == 4096:
                yield from individual_polygons(buildings)[0]
                buildings.clear()
            continue
        if buildings:
            yield from individual_polygons(buildings)[0]
            buildings.clear()
        if name == "water":
            yield shapely.make_valid(geometry)
        elif _reserved_feature(name, tags):
            street_tram = (
                tags.get("class") == "transit"
                and tags.get("subclass") == "tram"
                and not any(
                    tags.get(key) for key in ("brunnel", "layer", "indoor", "level")
                )
            )
            road_tunnel = (
                tags.get("brunnel") == "tunnel"
                and tags.get("class") in ROAD_WIDTH
                and tags.get("class") != "path"
            )
            if fit_tram and (street_tram or road_tunnel):
                continue
            if (
                plazas is not None
                and tags.get("class") == "transit"
                and tags.get("subclass") == "light_rail"
                and not any(
                    tags.get(key) for key in ("brunnel", "layer", "indoor", "level")
                )
            ):
                geometry = geometry.difference(plazas)
            width = ROAD_WIDTH.get(tags.get("class"), BALLAST_WIDTH)
            if mercator and not geometry.is_empty:
                _, lo, _, hi = geometry.bounds
                _, latitude = geodetic([(0, lo), (0, hi)])
                width /= np.cos(np.deg2rad(latitude)).min()
            area = route_area(geometry, width)
            if joints and feature in joints:
                area = area.difference(joints[feature])
            if not area.is_empty:
                yield area

    if buildings:
        yield from individual_polygons(buildings)[0]


def _below_ground(value):
    layer = str(value)
    return layer.startswith("-") and layer[1:].isdecimal() and int(layer) < 0


def _passage_reservations(paths, approaches, fixed, cover):
    passages, stairs = [], []
    width = ROAD_WIDTH["path"]
    for geometry, tags in paths:
        mode = tags.get("subclass")
        role = tags.get("brunnel")
        storey, indoor = route_storey(tags)
        if role in (None, "tunnel") and (not storey or _below_ground(storey)):
            if mode == "steps" and indoor and storey:
                stairs.extend(shapely.get_parts(geometry))
                continue
            if mode == "corridor" or (mode == "footway" and role == "tunnel"):
                passages.extend(
                    (line, bool(role)) for line in shapely.get_parts(geometry)
                )
                continue
        approaches.append(geometry)
        fixed.append(route_area(geometry, width))

    # Never infer a portal solely from a plan-view crossing on another floor.
    landings = set()
    if stairs:
        ends = {line.coords[i] for line, _ in passages for i in (0, -1)}
        surface = shapely.STRtree(approaches)
        for stair in stairs:
            pair = {stair.coords[0], stair.coords[-1]}
            if (
                len(pair) == 2
                and pair <= ends
                and not surface.query(stair.boundary, predicate="intersects").size
            ):
                landings.update(pair)
                cover.append(route_area(stair, width))
            else:
                fixed.append(route_area(stair, width))
    for line, tunnel in passages:
        start, end = line.coords[0] in landings, line.coords[-1] in landings
        if (not tunnel and not (start or end)) or line.length <= 2 * width:
            fixed.append(route_area(line, width))
            continue
        cover.append(route_area(line, width))
        if not start:
            fixed.append(route_area(substring(line, 0, width), width))
        if not end:
            fixed.append(
                route_area(substring(line, line.length - width, line.length), width)
            )


def _tram_reservations(features, plazas):
    fixed, cover = [], []
    paths, approaches = [], []
    for feature in features:
        name, geometry, tags = feature
        layer = str(tags.get("layer", ""))
        linear = name == "transportation" and geometry.geom_type.endswith("LineString")
        road_span = tags.get("brunnel") == "bridge" and tags.get("class") in ROAD_WIDTH
        raised_tram = (
            tags.get("class") == "transit"
            and tags.get("subclass") == "tram"
            and layer.isdecimal()
            and int(layer) > 0
            and not any(tags.get(key) for key in ("brunnel", "indoor", "level"))
        )
        rail_bore = (
            tags.get("class") in {"rail", "transit"}
            and tags.get("brunnel") == "tunnel"
            and _below_ground(layer)
        )
        if name == "transportation" and tags.get("class") == "path":
            if linear and _below_ground(layer) and not road_span:
                paths.append((geometry, tags))
                continue
            approaches.append(geometry)
        if not linear or not (road_span or rail_bore or raised_tram):
            fixed.extend(_reservations((feature,), fit_tram=True, plazas=plazas))
            continue
        if raised_tram:
            # Preserve possible tie-ins without pinning the ground below the run.
            width = reach = BALLAST_WIDTH
        elif road_span:
            # Keep one deck width of ground fixed at each landing.
            width = reach = max(ROAD_WIDTH[tags["class"]], carriageway_width(tags))
        else:
            reach, width = RAIL_PORTAL_TRANSITION_M, RAIL_BORE_WIDTH_M
        for line in shapely.get_parts(geometry):
            if line.length <= 2 * reach:
                fixed.append(route_area(line, width))
                continue
            if rail_bore:
                cover.append(route_area(line, width))
            fixed.extend(
                (
                    route_area(substring(line, 0, reach), width),
                    route_area(
                        substring(line, line.length - reach, line.length), width
                    ),
                )
            )
    _passage_reservations(paths, approaches, fixed, cover)
    return fixed, cover


class RoadTerrain:
    def __init__(self, source, vectors):
        self.source = source
        self.vectors = vectors
        self.tram_sources = {
            key
            for key, data in vectors.items()
            if any(
                feature["properties"].get("subclass") in {"tram", "light_rail"}
                for feature in data.get("transportation", {}).get("features", ())
            )
        }
        self.tiles = {}
        self.parents = {}
        self.promenades = {}
        self.tram_curves = {}
        self.route_tiles = {}
        self.raw_grades = {}
        self.edge_profiles = {}
        self.grades = {}
        self.tram_seams = {}
        self.reservations = {}
        self.prepared = {}
        self.crowns = CrownSurface(1 << TERRAIN_ZOOM, CELLS_PER_TILE, self._patch)

    def route_graph(self, tiles, *, bounds=None):
        """Share source clips across windows, resolving joins for each selection."""
        selected = {}
        for tile in tiles:
            if tile not in self.route_tiles:
                layer = self.vectors[tile]["transportation"]
                if bounds is None:
                    # A context-only tile may never be queried again.
                    selected[tile] = layer
                    continue
                self.route_tiles[tile] = RouteTile(tile, layer)
            selected[tile] = self.route_tiles[tile]
        return route_graph(selected, bounds=bounds)

    def _parent(self, parent):
        if parent not in self.parents:
            lat, lon = tile_geography([[1, 1]], 2, parent)
            origin = (float(lon[0]), float(lat[0]))
            metres = metres_at(origin[1])

            def project(longitude, latitude):
                return local_metric(longitude, latitude, origin, metres)

            def unproject(xy):
                lonlat = xy / metres + origin
                lonlat[:, 0] = dem_longitude(lonlat[:, 0])
                return lonlat

            data = self.vectors[parent]
            features = tuple(
                self.source.metric_features(
                    {"tile": parent}, ROAD_LAYERS, data, project=project
                )
            )
            index = shapely.STRtree([g for _, g, _ in features])
            transport = (parent,) if "transportation" in data else ()
            self.parents[parent] = project, features, index, transport, unproject
        return self.parents[parent]

    def _tram_corner(self, nodes):
        """Consume both interior knots only when all four source nodes match."""
        if any(node.cut is not None for node in nodes[:3]):
            return None, 1
        stride = WORLD_CELLS >> VECTOR_ZOOM
        x, y = nodes[1].point
        parent = VECTOR_ZOOM, x // stride, y // stride
        if parent not in self.vectors:
            return None, 1
        if parent not in self.tram_curves:
            project, features, _, transport, unproject = self._parent(parent)
            lat, lon = tile_geography([[0, 1], [1, 0]], 1, parent)
            lower, upper = project(lon, lat)
            boundary = shapely.box(*lower, *upper).boundary.buffer(
                TRAM_BED_WIDTH_M / 2, quad_segs=1
            )
            fixed, _ = _tram_reservations(features, None)
            turns = tram_corners(
                self.route_graph(transport),
                project,
                [boundary, *fixed],
            )
            self.tram_curves[parent] = {
                key: unproject(turn) for key, turn in turns.items()
            }
        candidates = self.tram_curves[parent]
        key = tuple(node.point for node in nodes)
        if len(nodes) == 4 and nodes[-1].cut is None:
            if (turn := candidates.get(key)) is not None:
                return turn, 2
            if (turn := candidates.get(key[::-1])) is not None:
                return turn[::-1], 2
        key = key[:3]
        turn = candidates.get(key)
        if turn is None and (turn := candidates.get(key[::-1])) is not None:
            return turn[::-1], 1
        return turn, 1

    def tram_formation(self, graph, project, features=()):
        courses = tuple(
            surface_rail_courses(
                graph, project, kind="transit", mode="tram", curves=self._tram_corner
            )
        )
        return tram_layout(graph, courses, features)

    def tram_lines(self, graph, project):
        return self.tram_formation(graph, project).axes

    def _embedded_rail(self, graph, project, features):
        plazas = pedestrian_plazas(
            (geometry, tags)
            for name, geometry, tags in features
            if name == "transportation"
        )
        return (
            (
                *self.tram_formation(graph, project, features).axes,
                *plaza_grading_axes(graph, project, plazas),
            ),
            plazas,
        )

    def _crossfall_reservations(self, parent, tile):
        frame = MercatorTile(parent)
        if parent not in self.reservations:
            features = self.source.metric_features(
                {"tile": parent},
                ROAD_LAYERS,
                self.vectors[parent],
                project=frame.project,
                select=_reserved_feature,
            )
            self.reservations[parent] = tuple(
                geom
                for geom in _reservations(features, mercator=True)
                if not geom.is_empty
            )
        geometries = self.reservations[parent]
        turn = round((tile.west - frame.west) / WORLD_METRES)
        return (
            shapely.transform(geometries, lambda xy: xy + [turn * WORLD_METRES, 0])
            if turn and geometries
            else geometries
        )

    def _crossfall(self, tile, latitude, heights):
        _, x, y = tile
        frame = MercatorTile(tile)
        parents = crossfall_tiles((tile,))
        present = sorted(parents & self.vectors.keys())
        transport = [key for key in present if "transportation" in self.vectors[key]]
        if not transport:
            return heights, None
        stride = WORLD_CELLS >> TERRAIN_ZOOM
        graph = self.route_graph(
            transport,
            bounds=(
                ((x - 1) * stride) % WORLD_CELLS,
                (y - 1) * stride,
                ((x + 2) * stride) % WORLD_CELLS,
                (y + 2) * stride,
            ),
        )
        reserved = (
            geom for key in present for geom in self._crossfall_reservations(key, frame)
        )
        absent = [frame.box(key) for key in sorted(parents - self.vectors.keys())]

        def elevation(xy):
            lon, lat = geodetic(xy)
            values, _ = self.source.dem.sample_with_zoom(
                np.clip(lat, -85.051128779, 85.051128779),
                dem_longitude(lon),
                allow_missing=True,
            )
            return values

        return grade_crossfall(
            frame, latitude, heights, graph, elevation, reserved, absent
        )

    def _initial_grade(self, tile):
        if tile not in self.raw_grades:
            self.raw_grades[tile] = self._surface_grades(tile)
        return self.raw_grades[tile]

    def _edge_profile(self, first, second, axis):
        # A corner-centred solve pins the midpoint of each original tile edge.
        # Fit the middle half first, with the same border for both neighbours.
        parents = sorted({_vector_parent(first), _vector_parent(second)})
        if self.tram_sources.isdisjoint(parents) or not all(
            p in self.vectors for p in parents
        ):
            return None
        project = self._parent(parents[0])[0]
        q = CELLS_PER_TILE // 4
        middle = slice(q, -q)

        def strip(a, b):
            return np.concatenate((a[-q - 1 : -1], b[: q + 1]))

        west_lon, south_lat = _geography(first)
        east_lon, north_lat = _geography(second)
        lon = west_lon[middle] if axis == 0 else strip(west_lon, east_lon)
        lat = strip(south_lat, north_lat) if axis == 0 else south_lat[middle]
        corners = np.array(((lon[0], lat[0]), (lon[-1], lat[-1])))
        local = tuple(self._seam_features(parents, corners, project))
        if not any(
            n == "transportation" and t.get("subclass") in {"tram", "light_rail"}
            for n, _, t in local
        ):
            return None
        stride = WORLD_CELLS >> TERRAIN_ZOOM
        x, y = first[1] * stride, second[2] * stride
        west = x + stride * (1 if axis == 0 else 3) // 4
        north = y + stride * (3 if axis == 0 else 1) // 4
        graph = self._seam_graph(parents, west, north, stride // 2)
        tracks, _ = self._embedded_rail(graph, project, local)
        if not tracks:
            return None
        axes = project(lon, lat)
        roads = tuple(
            carriageway_axes(graph.paths, project, shapely.box(*axes[0], *axes[-1]))
        )
        if not roads:
            return None
        # A seam fit needs a rail bed touching a focused face. Check the
        # complete cell bounds before solving either neighbouring tile.
        vertices, quads = lattice(axes[:, 0], axes[:, 1], np.zeros(len(axes) ** 2))
        focus = abs(
            vertices[quads, 1 - axis].mean(axis=1) - axes[q, 1 - axis]
        ) <= 4 * max(ROAD_WIDTH.values())
        points = vertices[quads[focus].ravel(), :2]
        if not len(points):
            return None
        bounds = shapely.box(*points.min(axis=0), *points.max(axis=0))
        hits, _, _ = corridor_faces(shapely.STRtree([bounds]), tracks, TRAM_BED_WIDTH_M)
        if not len(hits):
            return None
        a, b = self._initial_grade(first), self._initial_grade(second)
        if a is None or b is None or not (a.street_adjusted or b.street_adjusted):
            return None
        height = (
            strip(a.height[:, middle], b.height[:, middle])
            if axis == 0
            else strip(a.height[middle].T, b.height[middle].T).T
        )
        vertices[:, 2] = height.ravel()
        water = [g for n, g, _ in local if n == "water"]
        fitted = street_datum(
            vertices, quads, tracks, roads, water, features=local, seam=focus,
            mesh=GradeMesh(vertices, quads, lattice_width=len(axes)),
        )
        return None if fitted is vertices else fitted[:, 2].reshape(height.shape)

    def _grade_tile(self, tile, *, quadrant=None):
        if tile in self.grades:
            return self.grades[tile]
        grade = self._initial_grade(tile)
        if grade is None:
            return None
        zoom, x, y = tile
        q = CELLS_PER_TILE // 4
        height = grade.height
        for axis in (0, 1):
            for step in (-1, 1):
                # Edge profiles replace only the outer quarter of a tile.
                if quadrant is not None and quadrant[axis] != (step > 0):
                    continue
                adjacent = (
                    zoom,
                    (x + step * axis) % (1 << zoom),
                    y - step * (1 - axis),
                )
                if not 0 <= adjacent[2] < 1 << zoom:
                    continue
                key = (tile, adjacent, axis) if step > 0 else (adjacent, tile, axis)
                if key not in self.edge_profiles:
                    self.edge_profiles[key] = self._edge_profile(*key)
                patch = self.edge_profiles[key]
                if patch is None:
                    continue
                if height is grade.height:
                    height = height.copy()
                dest = slice(-q - 1, None) if step > 0 else slice(0, q + 1)
                src = slice(0, q + 1) if step > 0 else slice(q, None)
                np.moveaxis(height, axis, 0)[dest, q:-q] = np.moveaxis(patch, axis, 0)[
                    src
                ]
        if height is not grade.height:
            grade = TerrainTile(grade.longitude, grade.latitude, height, True)
        if quadrant is None:
            self.grades[tile] = grade
        return grade

    def grade_promenades(self, parent, longitude, latitude, heights):
        """Share a vector tile's profile across all terrain cells and regional views."""
        if parent not in self.vectors:
            return heights
        project, features, _, _, unproject = self._parent(parent)
        if parent not in self.promenades:
            lat, lon = tile_geography([[0, 1], [1, 0]], 1, parent)
            lower, upper = project(lon, lat)

            def sample(xy):
                lon, lat = unproject(xy).T
                return self.source.dem.sample_with_zoom(lat, lon, allow_missing=True)[0]

            cells = CELLS_PER_TILE << (TERRAIN_ZOOM - VECTOR_ZOOM)
            diagonal = np.linalg.norm(upper - lower) / cells
            self.promenades[parent] = tuple(
                promenade_grades(
                    features, shapely.box(*lower, *upper), sample, cell_diagonal=diagonal
                )
            )
        if not self.promenades[parent]:
            return heights
        xy = project(longitude.ravel(), latitude.ravel())
        correction = np.zeros(len(xy))
        for walk in self.promenades[parent]:
            walk.fit(xy, heights.ravel(), correction)
        return heights - correction.reshape(heights.shape)

    def _surface_grades(self, tile):
        _, x, y = tile
        parent = _vector_parent(tile)
        if parent not in self.vectors:
            return None
        longitude, latitude = _geography(tile)
        lam, phi = np.meshgrid(longitude, latitude)
        heights, _ = self.source.dem.sample_with_zoom(
            np.clip(phi, -85.051128779, 85.051128779),
            dem_longitude(lam),
            allow_missing=True,
        )
        if not np.isfinite(heights).all():
            return None
        project, features, index, transport, _ = self._parent(parent)
        heights = self.grade_promenades(parent, lam, phi, heights)
        axes = project(longitude, latitude)
        bounds = shapely.box(*axes[0], *axes[-1])
        nearby = bounds.buffer(max(ROAD_WIDTH.values()) / 2, quad_segs=1)
        local = tuple(
            features[i] for i in sorted(index.query(nearby, predicate="intersects"))
        )
        stride = WORLD_CELLS >> TERRAIN_ZOOM
        graph = self.route_graph(
            transport,
            bounds=(x * stride, y * stride, (x + 1) * stride, (y + 1) * stride),
        )
        trams, plazas = self._embedded_rail(graph, project, local)
        carriageways = tuple(carriageway_axes(graph.paths, project, bounds))
        roads = ground_carriageways(carriageways, bounds, local)
        adjusted = False
        if roads or trams:
            vertices, quads = lattice(axes[:, 0], axes[:, 1], heights)
            mesh = GradeMesh(vertices, quads, lattice_width=CELLS_PER_TILE + 1)
            if trams and carriageways:
                water = [shape for name, shape, _ in local if name == "water"]
                fitted = street_datum(
                    vertices, quads, trams, carriageways, water, features=local, mesh=mesh
                )
                adjusted = fitted is not vertices
                vertices = fitted
            if roads:
                joints = {}
                departures = []
                diagonal = np.linalg.norm(
                    vertices[quads[0, 2], :2] - vertices[quads[0, 0], :2]
                )
                for feature, contact, arm in layered_grade_contacts(local, diagonal):
                    joints[feature] = joints.get(feature, shapely.Polygon()).union(
                        contact
                    )
                    departures.append(arm)
                vertices = fit_road_grades(
                    vertices,
                    quads,
                    roads,
                    tuple(_reservations(local, joints=joints)),
                    axes=(*carriageways, *departures),
                    features=local,
                    mesh=mesh,
                ).vertices
            if trams:
                protected, covered = _tram_reservations(local, plazas)
                vertices = fit_tram_grades(
                    vertices,
                    quads,
                    trams,
                    carriageways,
                    protected,
                    tunnel_cover=covered,
                    mesh=mesh,
                )
            heights = vertices[:, 2].reshape(heights.shape)
        return TerrainTile(longitude, latitude, heights, adjusted)

    def _seam_graph(self, parents, west, north, span):
        transport = [key for key in parents if self.vectors[key].get("transportation") is not None]
        return self.route_graph(
            transport, bounds=(west, north, (west + span) % WORLD_CELLS, north + span)
        )

    def _seam_features(self, parents, corners, project):
        for parent in parents:
            frame, features, index, _, unproject = self._parent(parent)
            lower, upper = frame(*corners.T)
            search = shapely.box(*lower, *upper).buffer(
                max(ROAD_WIDTH.values()) / 2, quad_segs=1
            )
            for i in sorted(index.query(search, predicate="intersects")):
                name, geometry, tags = features[i]
                if frame is not project:
                    geometry = shapely.transform(
                        geometry, lambda xy, inverse=unproject: project(*inverse(xy).T)
                    )
                yield name, geometry, tags

    def _seam_grades(self, keys):
        base = tuple(self._initial_grade(key) for key in keys)
        if any(tile is None for tile in base):
            return None
        # An outside edge can still be the only reason to fit the street datum.
        if not any(tile.street_adjusted for tile in base):
            return tuple(self._grade_tile(key) for key in keys)
        return tuple(
            self._grade_tile(key, quadrant=part)
            for key, part in zip(keys, _SEAM_QUADRANTS, strict=True)
        )

    def _fit_tram_seam(self, tile):
        zoom, x, y = tile
        side = 1 << zoom
        if not 0 <= y < side - 1:
            return None
        keys = (
            tile,
            (zoom, (x + 1) % side, y),
            (zoom, x, y + 1),
            (zoom, (x + 1) % side, y + 1),
        )
        parents = sorted({_vector_parent(key) for key in keys})
        if self.tram_sources.isdisjoint(parents) or not all(
            parent in self.vectors for parent in parents
        ):
            return None
        project = self._parent(_vector_parent(tile))[0]
        south, west = tile_geography([[1, 1]], 2, keys[2])
        north, east = tile_geography([[1, 1]], 2, keys[1])
        centre_lat, centre_lon = tile_geography([[1, 1]], 1, tile)
        corners = np.array([[west[0], south[0]], [east[0], north[0]]])
        lower, upper = project(*corners.T)
        centre = project(centre_lon, centre_lat)[0]
        seams = shapely.MultiLineString(
            [
                [(centre[0], lower[1]), (centre[0], upper[1])],
                [(lower[0], centre[1]), (upper[0], centre[1])],
            ]
        )
        local = tuple(self._seam_features(parents, corners, project))
        margin = 2 * max(ROAD_WIDTH.values())
        if not any(
            name == "transportation"
            and tags.get("subclass") in {"tram", "light_rail"}
            and shapely.dwithin(geometry, seams, margin)
            for name, geometry, tags in local
        ):
            return None
        stride = WORLD_CELLS >> zoom
        west, north = x * stride + stride // 2, y * stride + stride // 2
        graph = self._seam_graph(parents, west, north, stride)
        trams, plazas = self._embedded_rail(graph, project, local)
        if not trams:
            return None
        surfaces = self._seam_grades(keys)
        if surfaces is None:
            return None
        vertices, quads = _shifted_lattice(surfaces, project)
        focus = (abs(vertices[quads, :2].mean(axis=1) - centre) <= 2 * margin).any(
            axis=1
        )
        roads = tuple(
            carriageway_axes(graph.paths, project, shapely.box(*lower, *upper))
        )
        protected, covered = _tram_reservations(local, plazas)
        original = vertices
        mesh = GradeMesh(vertices, quads, lattice_width=CELLS_PER_TILE + 1)
        if any(surface.street_adjusted for surface in surfaces):
            water = [shape for name, shape, _ in local if name == "water"]
            vertices = street_datum(
                vertices, quads, trams, roads, water, features=local, seam=focus, mesh=mesh
            )
        fit = fit_tram_grades(
            vertices,
            quads,
            trams,
            roads,
            protected,
            tunnel_cover=covered,
            focus=focus,
            mesh=mesh,
            smooth_length=max(ROAD_WIDTH.values()) / 2,
        )
        return None if fit is original else fit[:, 2].reshape((CELLS_PER_TILE + 1,) * 2)

    def _tram_seam_heights(self, tile, heights):
        zoom, x, y = tile
        result = heights
        for row in (0, 1):
            for column in (0, 1):
                shifted = zoom, (x + column - 1) % (1 << zoom), y - row
                if shifted not in self.tram_seams:
                    self.tram_seams[shifted] = self._fit_tram_seam(shifted)
                patch = self.tram_seams[shifted]
                if patch is not None:
                    if result is heights:
                        result = heights.copy()
                    _quadrant(result, row, column)[:] = _quadrant(
                        patch, 1 - row, 1 - column
                    )
        return result

    def _prepare_tile(self, tile):
        grade = self._grade_tile(tile)
        if grade is None:
            return None
        longitude, latitude = grade.longitude, grade.latitude
        heights = self._tram_seam_heights(tile, grade.height)
        target, constraints = self._crossfall(tile, latitude, heights)
        return (longitude, latitude, CrownPatch(heights, target, constraints))

    @cached_property
    def _patch_inputs(self):
        return patch_inputs(self.source, self.vectors)

    def _patch(self, tile):
        if tile not in self.prepared:
            directory = getattr(self.source, "road_cache", None)
            if directory is None or self._patch_inputs is None:
                self.prepared[tile] = self._prepare_tile(tile)
            else:
                self.prepared[tile] = cached_patch(
                    directory, self._patch_inputs, tile, _geography(tile), self._prepare_tile,
                )
        data = self.prepared[tile]
        return data[2] if data is not None else None

    def _tile(self, tile):
        if tile not in self.tiles:
            patch = self._patch(tile)
            if patch is None:
                self.tiles[tile] = None
            else:
                longitude, latitude, _ = self.prepared[tile]
                self.tiles[tile] = _CrownedTile(longitude, latitude, self.crowns, tile, patch)
        return self.tiles[tile]

    def ground_height(self, points):
        """Sample complete lots from the same fitted tiles as the street surface."""
        source = self.source
        lon, lat = (np.asarray(points) / source.metres + [source.lon, source.lat]).T
        lon = dem_longitude(lon)
        side = 1 << TERRAIN_ZOOM
        cells = np.clip(
            np.floor(mercator_samples(lat, lon) * side), 0, side - 1
        ).astype(int)
        keys, owners = np.unique(cells, axis=0, return_inverse=True)
        result = np.empty(len(points))
        for i, (x, y) in enumerate(keys):
            mask = owners == i
            tile = self._tile((TERRAIN_ZOOM, int(x), int(y)))
            if tile is None:
                result[mask] = source.covered_height(points[mask])
            else:
                result[mask] = (
                    lattice_height(
                        tile.longitude,
                        tile.latitude,
                        tile,
                        np.column_stack((lon[mask], lat[mask])),
                    )
                    - source.datum
                )
        return result

    def grid(self, radius):
        keys = terrain_tiles(self.source.lat, self.source.lon, radius)
        return self._grid(keys, (-radius, -radius, radius, radius))

    def grid_for_bounds(self, bounds):
        source = self.source
        limits = np.asarray(bounds).reshape(2, 2) / source.metres + (
            source.lon,
            source.lat,
        )
        keys = tiles_in_bounds(limits.ravel(), TERRAIN_ZOOM)
        return self._grid(keys, bounds)

    def _grid(self, keys, bounds):
        source = self.source
        rows = {}
        for key in keys:
            tile = self._tile(key)
            if tile is None:
                return None
            west = source.metric(tile.longitude[0], source.lat)[0, 0]
            rows.setdefault(key[2], []).append((west, tile))
        strips = [
            [tile for _, tile in sorted(rows[key], key=lambda part: part[0])]
            for key in sorted(rows, reverse=True)
        ]
        first = strips[0]
        lon = np.concatenate(
            [p.longitude[:-1] for p in first[:-1]] + [first[-1].longitude]
        )
        lat = np.concatenate(
            [row[0].latitude[:-1] for row in strips[:-1]] + [strips[-1][0].latitude]
        )
        east = source.metric(lon, np.full(len(lon), source.lat))[:, 0]
        north = (lat - source.lat) * source.metres[1]
        west, south, east_limit, north_limit = bounds
        x, y = _enclosing(east, west, east_limit), _enclosing(north, south, north_limit)

        def samples(window, count):
            # Assign each shared line to the tile east or north of it.
            # Only the last tile owns its far endpoint.
            for i in range(count):
                offset = i * CELLS_PER_TILE
                stop = CELLS_PER_TILE + (i == count - 1)
                yield np.arange(max(0, window.start - offset), min(stop, window.stop - offset))

        columns = tuple(samples(x, len(first)))
        rows = samples(y, len(strips))
        height = np.block([
            [
                tile[j[:, None] * (CELLS_PER_TILE + 1) + i]
                for tile, i in zip(strip, columns, strict=True) if len(i)
            ]
            for strip, j in zip(strips, rows, strict=True) if len(j)
        ])
        return lattice(east[x], north[y], height - source.datum)
