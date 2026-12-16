"""Mapped waterfronts and building shells where the relief grid is visible at eye resolution."""

import numpy as np
import shapely
from shapely.geometry import box, shape

from outshine.architecture.buildings.building_colours import (
    facade_colours,
    facade_finishes,
    wall_material,
)
from outshine.architecture.buildings.building_envelope import (
    building_groups,
    stacked_facade_bases,
)
from outshine.architecture.buildings.building_foundations import SINK_M
from outshine.architecture.buildings.building_roofs import plan_roofs
from outshine.architecture.buildings.facade import (
    BAY_PITCH_M,
    HALL_PITCH_M,
    STOREY_PITCH_M,
    clerestory_bounds,
    has_window_bays,
    window_proportions,
)
from outshine.architecture.buildings.roof_finish import pitched_finish
from outshine.architecture.buildings.setback import TOWER_MIN_M, tower_crown
from outshine.architecture.buildings.structures import suppressed
from outshine.architecture.buildings.tower_spandrels import regional_panels
from outshine.geometry.geodesy import axes, ecef, local_metric
from outshine.geometry.polygons import individual_polygons
from outshine.sources.tiles import tile_geography
from outshine.terrain.ground_surface import terrain_triangles
from outshine.terrain.wall_ground import perimeter_minima

SKYLINE_MIN_PIXEL_HEIGHT = 2.0


def metric_polygons(group, nw, se, key, *, preserve_ids=False, project=None):
    shapes, values = [], []
    for f in group.get("features", []):
        prop = f["properties"]
        if preserve_ids and "id" not in prop and f.get("id"):
            prop = prop | {"id": f["id"]}
        value = key(prop)
        if value is not None and f["geometry"]["type"] in ("Polygon", "MultiPolygon"):
            shapes.append(shape(f["geometry"]))
            values.append(value)
    if not shapes:
        return np.empty(0, dtype=object), np.empty(0)
    geoms = shapely.transform(
        np.asarray(shapes, dtype=object),
        project or (lambda xy: nw + xy / group["extent"] * (se - nw)),
    )
    return geoms, np.asarray(values)


def building_shells(
    data, nw, se, source, dem, radius, focal, *, distant=False, ground=(), tile_id=None
):
    group = data.get("building", {})
    tile = box(nw[0], se[1], se[0], nw[1])
    minimum_height = (
        SKYLINE_MIN_PIXEL_HEIGHT * tile.distance(shapely.Point(0, 0)) / focal
        if distant
        else 0
    )

    def interval(p):
        high = p.get("render_height", 0)
        low = p.get("render_min_height", 0)
        return (
            (low, high)
            if high > low and high >= minimum_height and not suppressed(p)
            else None
        )

    def project(xy):
        lat, lon = tile_geography(xy, group["extent"], tile_id)
        return local_metric(lon, lat, (source.lon, source.lat), source.metres)

    geoms, properties = metric_polygons(
        group,
        nw,
        se,
        lambda p: p if interval(p) or (not distant and suppressed(p)) else None,
        preserve_ids=not distant,
        project=project if tile_id is not None else None,
    )
    geoms, owners = individual_polygons(geoms)
    if not len(geoms):
        return []
    properties = properties[owners]
    groups = {} if distant else building_groups(geoms, properties)
    colours = np.asarray(
        facade_colours(geoms, properties)
        if distant
        else facade_finishes(geoms, properties, source, groups),
        dtype=object,
    )
    heights = np.asarray([interval(p) or (0.0, 0.0) for p in properties])
    renderable = heights[:, 1] > heights[:, 0]
    local = box(-radius, -radius, radius, radius)
    if distant:
        distance = shapely.distance(geoms, shapely.Point(0, 0))
        renderable &= heights[:, 1] * focal >= SKYLINE_MIN_PIXEL_HEIGHT * distance
    else:
        # The local survey builds whole footprints, including overhanging parts.
        renderable &= ~shapely.intersects(local, geoms)
    outlines, attributes = geoms, properties
    geoms, heights, colours, properties = (
        geoms[renderable],
        heights[renderable],
        colours[renderable],
        properties[renderable],
    )
    if not len(geoms):
        return []
    # Tile buffers contain duplicate source footprints. Each tile owns its interior.
    domain = tile.difference(local) if distant else tile
    partial = ~shapely.covered_by(geoms, domain)
    clipped = geoms.copy()
    clipped[partial] = shapely.intersection(geoms[partial], domain)
    polys, index = shapely.get_parts(clipped, return_index=True)
    valid = (shapely.get_type_id(polys) == 3) & ~shapely.is_empty(polys)
    polys = shapely.orient_polygons(polys[valid])
    index = index[valid]
    if not len(polys):
        return []
    visible, first, remap = np.unique(index, return_index=True, return_inverse=True)
    anchors = shapely.point_on_surface(geoms[visible])
    xy = shapely.get_coordinates(anchors)
    lon, lat = (xy / source.metres + [source.lon, source.lat]).T
    base, _ = dem.sample_with_zoom(lat, lon, allow_missing=True)
    missing = ~np.isfinite(base)
    if missing.any():
        xy[missing] = shapely.get_coordinates(
            shapely.point_on_surface(polys[first[missing]])
        )
        fallback_lon, fallback_lat = (
            xy[missing] / source.metres + [source.lon, source.lat]
        ).T
        base[missing] = dem.sample(fallback_lat, fallback_lon)
    if distant:
        base -= source.datum
    else:
        base -= source.datum + np.sum(xy * xy, axis=1) / (2 * 6371000.0)
    low = base[remap] + heights[index, 0]
    high = base[remap] + heights[index, 1]
    names = np.asarray([wall_material("regional walls", c) for c in colours])
    products, pitched, eaves = (
        regional_pitched_roofs(
            polys, index, low, high, heights, partial, properties, names, focal, source
        )
        if not distant
        else ([], np.zeros(len(polys), dtype=bool), high)
    )
    decks = polys[~pitched]
    if not distant:
        crowns = regional_crowns(
            polys, low, high, pitched | partial[index], properties[index], focal
        )
        if crowns:
            eaves = eaves.copy()
            deck_index = np.cumsum(~pitched) - 1
            for i, crown in crowns.items():
                eaves[i] = crown.base
                decks[deck_index[i]] = polys[i].difference(crown.plan)
            products.extend(crown_shells(crowns, high))
    # Batches preserve courtyards, recessed corners and actual roof silhouettes.
    tris, parent = shapely.get_parts(
        shapely.constrained_delaunay_triangles(decks), return_index=True
    )
    parent = np.flatnonzero(~pitched)[parent]
    coords = shapely.get_coordinates(shapely.orient_polygons(tris)).reshape(-1, 4, 2)[
        :, :3
    ]
    roofs = np.dstack(
        (coords, np.broadcast_to(eaves[parent, None], coords.shape[:2]))
    ).reshape(-1, 3)
    rings, parent = shapely.get_rings(polys, return_index=True)
    pts, owner = shapely.get_coordinates(rings, return_index=True)
    edge = np.flatnonzero(owner[:-1] == owner[1:])
    a, b = pts[edge], pts[edge + 1]
    parent = parent[owner[edge]]
    grounded = heights[index, 0] == 0
    if groups:
        lots = np.flatnonzero(renderable)[index]
        bases = stacked_facade_bases(
            outlines, groups, lots, grounded & ~pitched, low, high
        )
        grounded &= bases == low
        low = bases
    sole = wall_footings(a, b, parent, low, grounded, ground)
    walls = np.stack(
        (
            np.c_[a, sole[parent]],
            np.c_[b, sole[parent]],
            np.c_[b, eaves[parent]],
            np.c_[a, eaves[parent]],
        ),
        axis=1,
    )
    products.insert(0, ("regional roofs", roofs, np.arange(len(roofs)).reshape(-1, 3)))
    edge_material = names[index[parent]]
    for name in np.unique(edge_material):
        vertices = walls[edge_material == name].reshape(-1, 3)
        products.append((name, vertices, np.arange(len(vertices)).reshape(-1, 4)))
    if distant:
        anchor = ecef(source.lat, source.lon, source.datum)
        enu = axes(source.lat, source.lon).T
        for i, (name, vertices, faces) in enumerate(products):
            geo = vertices[:, :2] / source.metres + [source.lon, source.lat]
            xyz = ecef(geo[:, 1], geo[:, 0], vertices[:, 2] + source.datum)
            products[i] = name, (xyz - anchor) @ enu, faces
        return products

    def proportions(use):
        lots = np.flatnonzero(renderable)[index[parent[use]]]
        unique, remap = np.unique(lots, return_inverse=True)
        families = []
        for lot in unique:
            if not has_window_bays(outlines[lot], attributes[lot]):
                families.append((0.0, 0.0, False, 0))
                continue
            key = groups.get(lot, lot)
            windows = window_proportions(attributes[key], outlines[key], source)
            families.append(
                (
                    windows.width,
                    windows.height,
                    windows.clerestory,
                    windows.pier_spacing,
                )
            )
        return np.asarray(families)[remap].T

    # Clipping adds closure walls along the tile and local scene boundaries.
    # Only a source facade may carry openings.
    lots = index[parent]
    cut = partial[lots]
    exterior = np.ones(len(a), dtype=bool)
    if cut.any():
        exterior[cut] = shapely.dwithin(
            shapely.points((a[cut] + b[cut]) / 2),
            shapely.boundary(geoms[lots[cut]]),
            1e-6,
        )
    windows = visible_windows(
        a, b, low[parent], eaves[parent], exterior, focal, proportions, panels=products
    )
    if windows is not None:
        products.append(windows)
    return products


def regional_crowns(polys, low, high, excluded, tags, focal):
    candidates = np.flatnonzero(~excluded & (high - low >= TOWER_MIN_M))
    if not len(candidates):
        return {}
    index = shapely.STRtree(polys)
    crowns = {}
    for i in candidates:
        crown = tower_crown(polys[i], high[i] - low[i], high[i], tags[i])
        if crown is None or (
            high[i] - crown.base
        ) * focal < SKYLINE_MIN_PIXEL_HEIGHT * polys[i].distance(shapely.Point(0, 0)):
            continue
        other = index.query(polys[i], predicate="intersects")
        if np.any((other != i) & (high[other] > crown.base) & (low[other] <= high[i])):
            continue
        crowns[i] = crown
    return crowns


def crown_shells(crowns, tops):
    """Batch the four screen faces, the top fascia and the roof of each plant room."""
    ring = np.stack([shapely.get_coordinates(c.plan)[:4] for c in crowns.values()])
    top = tops[list(crowns)]
    base = np.array([c.base for c in crowns.values()])

    def rim(level):
        return np.dstack((ring, np.broadcast_to(level[:, None], ring.shape[:2])))

    upper = rim(top)
    yield (
        "roof membrane",
        upper.reshape(-1, 3),
        np.arange(len(upper) * 4).reshape(-1, 4),
    )
    lip = rim(top - 0.45)
    for material, a, b in (("roof coping", lip, upper), ("frame", rim(base), lip)):
        points = np.stack(
            (a, np.roll(a, -1, axis=1), np.roll(b, -1, axis=1), b), axis=2
        )
        yield (
            material,
            points.reshape(-1, 3),
            np.arange(points.size // 3).reshape(-1, 4),
        )


def wall_footings(a, b, parent, low, grounded, ground):
    """Extend at-grade shells through the lowest fitted perimeter contact."""
    if not ground or not grounded.any():
        return low
    active = grounded[parent]
    if not active.any():
        return low
    a, b, parent = a[active], b[active], parent[active]
    # Each ring is closed, so its starts contain every endpoint.
    limits = a.min(axis=0), a.max(axis=0)
    triangles = []
    for vertices, faces in ground:
        if not len(faces):
            continue
        faces = np.asarray(faces, dtype=int)
        xyz = np.asarray(vertices)[
            terrain_triangles(faces) if faces.shape[1] == 4 else faces
        ]
        overlaps = np.all(
            (xyz[..., :2].max(axis=1) >= limits[0])
            & (xyz[..., :2].min(axis=1) <= limits[1]),
            axis=1,
        )
        triangles.append(xyz[overlaps])
    if not triangles:
        return low
    sole = perimeter_minima(a, b, parent, low, np.concatenate(triangles))
    sole[sole < low] -= SINK_M
    return sole


def regional_pitched_roofs(
    polys, owners, low, tops, heights, partial, props, names, focal, source
):
    distance = shapely.distance(polys, shapely.Point(0, 0))
    eligible = (heights[owners, 0] == 0) & ~partial[owners]
    eligible &= np.minimum(4.5, (tops - low) * 0.27) * focal >= 1.4 * distance
    eaves, roofs = plan_roofs(
        polys,
        low,
        tops,
        props[owners],
        eligible,
        minimum_rise=1.4 * distance / focal,
        infer_hip=False,
    )
    batches = {}
    for i, roof in roofs:
        finish = pitched_finish(props[owners[i]], polys[i], source)
        batches.setdefault(finish.field, []).append(roof.surface)
        if len(roof.ends):
            batches.setdefault(names[owners[i]], []).append(roof.ends)
    result = []
    for material, chunks in batches.items():
        points = np.concatenate(chunks)
        result.append((str(material), points, np.arange(len(points)).reshape(-1, 3)))
    return result, eaves < tops, eaves


def visible_windows(a, b, bottom, top, exterior, focal, proportions, *, panels=None):
    delta = b - a
    length = np.linalg.norm(delta, axis=1)
    outward = np.column_stack((delta[:, 1], -delta[:, 0])) / np.maximum(
        length[:, None], 1e-6
    )
    middle = (a + b) * 0.5
    distance = np.maximum(np.linalg.norm(middle, axis=1), 1.0)
    facing = -np.sum(outward * middle, axis=1) / distance
    h = top - bottom
    projected = length * facing * focal / distance
    use = (
        (length > 2.5)
        & (h > 2.8)
        & (1.6 * focal / distance > 1.15)
        & (projected > 1.15)
        & exterior
    )
    if not use.any():
        return None
    width, height, clerestory, spacing = proportions(use)
    occupied = width > 0
    if not occupied.any():
        return None
    use[use] = occupied
    width, height, clerestory = width[occupied], height[occupied], clerestory[occupied]
    a, delta, outward, h, bottom = a[use], delta[use], outward[use], h[use], bottom[use]
    halls = clerestory.astype(bool)
    pitch = np.where(halls, HALL_PITCH_M, BAY_PITCH_M)
    cols = np.maximum(1, np.rint(length[use] / pitch).astype(int))
    # Merge unresolved bays within a storey without changing its total glass area.
    resolved = np.maximum(1, (projected[use] * width / 1.15).astype(int))
    spacing = np.where(resolved >= cols, spacing[occupied], 0).astype(int)
    cols = np.minimum(cols, resolved)
    floors = np.maximum(1, np.rint(h / STOREY_PITCH_M).astype(int))
    floors[halls] = 1
    counts = cols * floors
    owner = np.repeat(np.arange(len(counts)), counts)
    i = np.arange(len(owner)) - np.repeat(np.cumsum(counts) - counts, counts)
    column = i % cols[owner]
    u = (column + 0.5) / cols[owner]
    grouped = spacing[owner] > 1
    if grouped.any():
        selected = owner[grouped]
        pitch = spacing[selected]
        position = column[grouped] % pitch
        size = np.minimum(pitch, cols[selected] - column[grouped] + position)
        # Pull panes towards their group centre to reserve wider structural piers.
        u[grouped] += (
            (0.5 * (size - 1) - position)
            * (1 - width[selected])
            * 0.65
            / cols[selected]
        )
    start = a[owner] + delta[owner] * u[:, None] + outward[owner] * 0.035
    half = delta[owner] * (width[owner] / (2 * cols[owner]))[:, None]
    rows = i // cols[owner]
    mid = bottom[owner] + (rows + 0.5) * h[owner] / floors[owner]
    dz = height[owner] * h[owner] / (2 * floors[owner])
    if halls.any():
        selected = halls[owner]
        owners = owner[selected]
        sill, head = clerestory_bounds(h[owners])
        mid[selected] = bottom[owners] + (sill + head) / 2
        dz[selected] = (head - sill) / 2
    verts = np.stack(
        (
            np.c_[start - half, mid - dz],
            np.c_[start + half, mid - dz],
            np.c_[start + half, mid + dz],
            np.c_[start - half, mid + dz],
        ),
        axis=1,
    ).reshape(-1, 3)
    if panels is not None:
        strips = regional_panels(
            verts.reshape(-1, 4, 3), owner, rows, floors, cols, spacing, outward
        )
        if strips is not None:
            panels.append(strips)
    return "glass", verts, np.arange(len(verts)).reshape(-1, 4)
