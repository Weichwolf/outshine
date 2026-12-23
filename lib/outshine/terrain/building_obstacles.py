"""Recover occupied ground and shared wall lines from overlapping building rings."""

import numpy as np
import shapely


def _collapsed_vertices(boundary, network):
    # Robust noding can collapse nearly coincident points. GEOS retains
    # those source vertices as isolated obstacles alongside the linework.
    xy, group = shapely.get_coordinates(np.concatenate((network, boundary)), return_index=True)
    original = group >= len(network)
    group[original] -= len(network)
    x, y = xy.T
    order = np.lexsort((x, y, group))
    first = np.r_[True, (np.diff(group[order]) != 0) | (np.diff(x[order]) != 0) | (np.diff(y[order]) != 0)]
    rows = order[first]
    return group[rows[original[rows]]]


def _adjacency(lines, groups, faces, owners):
    # A noded line borders the same faces throughout. Match just its first
    # segment in either direction. A courtyard borders both its enclosing
    # polygon and the face inside the hole. Never bridge consecutive rings.
    rings, parent = shapely.get_rings(faces, return_index=True)
    xy, ring = shapely.get_coordinates(rings, return_index=True)
    face = parent[ring]
    edges = np.flatnonzero(ring[:-1] == ring[1:])
    sizes = shapely.get_num_coordinates(lines)
    starts = sizes.cumsum() - sizes
    points = shapely.get_coordinates(lines)
    repeated = (points[:-1, 0] == points[1:, 0]) & (points[:-1, 1] == points[1:, 1])
    repeated[starts[1:] - 1] = False
    if repeated.any():
        return None
    a = np.vstack((xy[edges], points[starts]))
    b = np.vstack((xy[edges + 1], points[starts + 1]))
    group = np.r_[owners[face[edges]], groups]
    flip = (a[:, 0] > b[:, 0]) | ((a[:, 0] == b[:, 0]) & (a[:, 1] > b[:, 1]))
    a[flip], b[flip] = b[flip], a[flip]

    # Stable sorting puts each line immediately after its one or two faces.
    order = np.lexsort((*a.T, *b.T, group))
    same = group[order[1:]] == group[order[:-1]]
    for axis in (*a.T, *b.T):
        values = axis[order]
        same &= values[1:] == values[:-1]
    rows = np.flatnonzero(order >= len(edges))
    starts = np.where(np.r_[True, ~same], np.arange(len(order)), 0)
    count = rows - np.maximum.accumulate(starts)[rows]
    if np.any((count < 1) | (count > 2)) or same[order[:-1] >= len(edges)].any():
        return None
    outside = rows[count == 1]
    inside = rows[count == 2]
    adjacent = face[edges]
    return (
        adjacent[order[outside - 1]], order[inside] - len(edges),
        adjacent[order[inside - 1]], adjacent[order[inside - 2]],
    )


def repair_blocks(blocks, *, windows=None):
    """Batch the first two layers of linework repair on connected buildings."""
    # A handful of large blocks can contain hundreds of shared wall
    # segments. Amortize the adjacency pass over their combined linework.
    coordinates = shapely.get_num_coordinates(blocks).sum()
    direct = (
        (len(blocks) < 16 and coordinates < 192) or coordinates > 100_000
        or np.all(shapely.get_num_geometries(blocks) == 2)
    )
    # Keep the full batch's repair algorithm. Switching it after selection
    # can reorder ring vertices and change subsequent clearance buffers.
    if windows is None:
        return _repair(blocks, direct)
    rows = np.unique(shapely.STRtree(blocks).query(windows)[1])
    result = np.full(len(blocks), None)
    if len(rows):
        result[rows] = _repair(blocks[rows], direct)
    return result


def _repair(blocks, direct):
    if direct:
        return shapely.make_valid(blocks)
    boundary = shapely.boundary(blocks)
    # Node against the first vertex just as in GEOS linework repair.
    start = shapely.get_point(shapely.get_geometry(boundary, 0), 0)
    network = shapely.union(boundary, start)
    cells, cuts, dangles, invalid = shapely.polygonize_full(network[:, None], axis=1)
    faces, owners = shapely.get_parts(cells, return_index=True)
    use = ~shapely.is_empty(cells)
    use[_collapsed_vertices(boundary, network)] = False
    for residual in (cuts, dangles, invalid):
        use &= shapely.is_empty(residual)
    lines, groups = shapely.get_parts(network, return_index=True)
    if not use.any() or not np.all(shapely.get_type_id(lines) == shapely.GeometryType.LINESTRING):
        return shapely.make_valid(blocks)
    adjacency = _adjacency(lines, groups, faces, owners)
    if adjacency is None:
        return shapely.make_valid(blocks)
    outside, seams, left, right = adjacency

    # Removing the outer boundary exposes the second layer. Its faces
    # cancel from the occupied area. Deeper rings need GEOS.
    outer = np.zeros(len(faces), dtype=bool)
    outer[outside] = True
    reached = outer.copy()
    reached[left[outer[right]]] = True
    reached[right[outer[left]]] = True
    use[owners[~reached]] = False

    # Edges between faces of equal depth survive both passes as walls.
    wall = np.sort(seams[(outer[left] == outer[right]) & use[groups[seams]]])
    walls = np.full(len(blocks), None)
    if len(wall):
        shapely.multilinestrings(lines[wall], indices=groups[wall], out=walls)
    has_wall = ~shapely.is_missing(walls)
    keep = outer & use[owners]
    result = np.full(len(blocks), None)
    if keep.any():
        shapely.multipolygons(faces[keep], indices=owners[keep], out=result)
    if has_wall.any():
        merged = shapely.coverage_union_all(result[has_wall, None], axis=1)
        result[has_wall] = shapely.geometrycollections(np.column_stack((merged, walls[has_wall])))
    # A valid group touching only at corners keeps its original vertices.
    unchanged = use & ~has_wall
    unchanged[unchanged] = shapely.is_valid(blocks[unchanged])
    result[unchanged] = blocks[unchanged]
    if not use.all():
        result[~use] = shapely.make_valid(blocks[~use])
    return result
