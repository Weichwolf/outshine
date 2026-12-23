"""Tapered woodland stems with buttresses and swell at live branch unions."""

import numpy as np
import shapely

from outshine.vegetation.axis_surface import tube_mesh
from outshine.vegetation.curve_frame import arc_frame
from outshine.vegetation.tube_topology import (
    InvalidTubeSurface,
    close_rings,
    ring_faces,
)

ROOT_COLLAR_RADII = 3.2
GROUND_BLEND_RADII = 6.0


def broken_tip(vertices, sides, radius, rng):
    vertices = vertices.copy()
    rings = vertices[:-2].reshape(-1, sides, 3)
    tangent = vertices[-1] - rings[-2].mean(axis=0)
    tangent /= np.linalg.norm(tangent)
    angle = np.arange(sides) * 2 * np.pi / sides
    split = np.maximum(np.cos(angle + rng.uniform(0, 2 * np.pi)), 0) ** 3
    fracture = radius * (2.5 * split + rng.uniform(0.0, 0.88, sides))
    rings[-1] += fracture[:, None] * tangent
    vertices[-1] += 0.55 * fracture.mean() * tangent
    return vertices


def scaffold_mesh(length, bend, base_radius, tip_radius, segments, sides, *, tip_bend=None):
    """Broaden the visible branch collar while keeping its buried cap the same size."""
    t = np.linspace(0, 1, segments + 1)
    distance = t * length / base_radius
    collar = distance * np.exp(1 - distance)
    taper = t * (1.55 - 0.55 * t)
    radius = base_radius + (tip_radius - base_radius) * taper
    radius += 0.40 * base_radius * collar
    slope = (tip_radius - base_radius) * (1.55 - 1.1 * t)
    slope += 0.40 * length * (1 - distance) * np.exp(1 - distance)
    return tube_mesh(length, bend, radius, slope, sides, tip_bend=tip_bend)


def lean_tree(plan, vertices, *, oak, scale=1):
    """Shear each horizontal section so stems, limbs and leaves move together."""
    axis = plan.axis(())
    length = axis.length * scale
    height = np.clip(vertices[..., 2] / length, 0, 1)
    bend = axis.bend * height
    arc_sweep = 0.5 * bend * height * np.sinc(bend / (2 * np.pi)) ** 2
    lean = height**1.4 * (0.047 + 0.081 * np.cos(axis.phase))
    lower = (1.67 if oak else 1.35) * axis.bend * height * (1 - height) ** 2
    upper = np.sin(np.pi * height) ** 2
    bearing = axis.phase + 0.7 + 3.8 * height
    lean += lower * np.sin(bearing)
    sweep = upper * (0.045 if oak else 0.024)
    sweep += lower * np.cos(bearing)
    sweep -= (0.16 if oak else 0.35) * arc_sweep
    drift = lean[..., None] * axis.frame[:, 0] + sweep[..., None] * axis.frame[:, 2]
    return vertices + length * drift


def root_flare(azimuth, phase, radius, height, oak, rng, *, buttresses=False):
    count = rng.integers(3, 6)
    bearings = phase + np.linspace(0, 2 * np.pi, count, endpoint=False)
    bearings += rng.uniform(-0.48, 0.48, count)
    reach = rng.uniform(4.1, 6.2) if buttresses else rng.uniform(1.6, 2.6)
    reaches = rng.permutation(np.geomspace(reach, 0.54 if buttresses else 0.32, count))
    reaches *= 1.0 if oak or buttresses else 0.78
    # Filter the narrow tips to the angular resolution of the stem mesh.
    width_range = (63.0, 125.0) if buttresses else (20.0, 33.0)
    widths = np.minimum(rng.uniform(*width_range, count), (len(azimuth) / np.pi) ** 2)
    shoulder_range = (1.8, 6.0) if buttresses else (0.80, ROOT_COLLAR_RADII)
    shoulders = radius * rng.uniform(*shoulder_range, count)
    fraction = np.minimum(height[:, None] / shoulders, 1)
    bend = fraction**2 * rng.uniform(-0.50, 0.50, count)
    angle = azimuth[None, :, None] - (bearings + bend)[:, None, :]
    lobes = np.exp((np.cos(angle) - 1) * widths * (1 - 0.65 * fraction[:, None, :]))
    decay = (
        (1 - fraction) ** 1.7
        if buttresses
        else (1 - fraction) ** 2 * np.exp(-2.7 * fraction)
    )
    return radius * np.sum(decay[:, None, :] * reaches * lobes, axis=2)


def stem_knots(t, azimuth, heights, bearings, widths, radius, oak):
    """An old branch leaves a shoulder that rises into an irregular scar."""
    axial = (t[:, None, None] - heights) / widths
    angle = azimuth[None, :, None] - bearings - 0.20 * axial
    distance = axial**2 + 13 * (1 - np.cos(angle))
    shoulder = np.exp(-distance)
    stub = np.exp(-2.0 * ((axial - 0.40) ** 2 + 7 * (1 - np.cos(angle))))
    centre = np.exp(-6 * distance)
    relief = 0.14 * shoulder + (0.34 if oak else 0.14) * stub - 0.14 * centre
    return radius * relief.sum(axis=2)


def bole_sections(t, azimuth, body, phase, oak, rng):
    # Sample swell and eccentric growth at unequal heights around the bole.
    heights = np.array([0.04, 0.20, 0.39, 0.67, 0.86]) + rng.uniform(-0.035, 0.035, 5)
    width = rng.uniform(0.079, 0.15, 5)
    bulges = np.exp(-(((t[:, None] - heights) / width) ** 2))
    girth = 1 + bulges @ rng.uniform(-0.14, 0.12, 5) * np.sin(np.pi * t)
    bearing = phase + rng.uniform(-np.pi, np.pi, 5)
    eccentricity = 0.22 if oak else 0.13
    shape = eccentricity * np.cos(2 * azimuth[:, None] - bearing)
    shape += (0.14 if oak else 0.065) * np.sin(3 * azimuth[:, None] + bearing)
    cross_section = bulges @ shape.T
    flute = np.cos(azimuth[None, :] * 7 + phase + t[:, None] * 7.4)
    cross_section += (0.046 if oak else 0.018) * flute * (1 - t[:, None])
    return (body * girth)[:, None] * (1 + cross_section)


def stem_profile(plan, scale, *, oak, grounded, seed, buttresses=False):
    axis = plan.axis(())
    radius, tip = np.asarray(plan.radii(())) * scale
    length = axis.length * scale
    rng = np.random.default_rng(seed)
    branches = [plan.axis(path) for path in plan.children(())]
    joints = np.array([branch.parent_parameter for branch in branches])
    limb_radii = np.array([plan.radii(branch.path)[0] for branch in branches]) * scale
    collar_radii = 6.0 if buttresses else ROOT_COLLAR_RADII
    root_sections = (
        np.r_[0.08, 0.18, 0.32, 0.50, np.arange(0.75, collar_radii, 0.35)]
        if grounded
        else np.array([0.35, 0.9, 1.7, 3.2])
    )
    height = root_sections * radius / length
    collar_end = min(collar_radii * radius / length, 1)
    knots = np.array([0.11, 0.22, 0.34]) + rng.uniform(-0.037, 0.037, 3)
    bearings = axis.phase + np.array([0, 2.40, 4.80]) + rng.uniform(-0.8, 0.8, 3)
    widths = (radius / length) * rng.uniform(0.75, 1.25, 3)
    scar_samples = [-1.25, -0.55, 0.24, 0.7, 1.4] if grounded else [0.4]
    scar_sections = knots + widths * np.asarray(scar_samples)[:, None]
    scar_sections = scar_sections[(scar_sections > 0) & (scar_sections < 1)]
    body = np.linspace(0, 1, 43 if grounded else 10)
    t = np.unique(
        np.round(
            np.r_[
                0,
                height[height < collar_end],
                collar_end,
                body[body > collar_end],
                joints,
                scar_sections,
            ],
            10,
        )
    )
    sides = (96 if buttresses else 48) if grounded else 12
    azimuth = np.linspace(0, 2 * np.pi, sides, endpoint=False)
    centre, tangent, lateral, normal = arc_frame(length, axis.bend, 0, t)
    centre, tangent = centre @ axis.frame.T, tangent @ axis.frame.T
    lateral, normal = lateral @ axis.frame.T, normal @ axis.frame.T
    radial = (
        np.cos(azimuth)[None, :, None] * lateral[:, None, :]
        + np.sin(azimuth)[None, :, None] * normal[:, None, :]
    )
    taper = np.expm1(0.40 * np.log1p(44 * t)) / np.expm1(0.40 * np.log(45))
    body = radius + (tip - radius) * taper
    if len(joints):
        # Distribute part of the trunk section to the scaffolds at their takeoff heights.
        transfer = np.clip(0.5 + (t[:, None] - joints) / 0.14, 0, 1)
        area = limb_radii**2
        remaining = (1 - transfer**2 * (3 - 2 * transfer)) @ area / area.sum()
        body = np.sqrt(
            0.72 * body**2 + 0.28 * (tip**2 + (radius**2 - tip**2) * remaining)
        )
    sections = bole_sections(t, azimuth, body, axis.phase, oak, rng)
    sections += stem_knots(t, azimuth, knots, bearings, widths, radius, oak)
    for branch, at, limb_radius in zip(branches, joints, limb_radii, strict=True):
        _, _, side, up = arc_frame(length, axis.bend, 0, at)
        growth = axis.frame.T @ branch.frame[:, 1]
        bearing = np.arctan2(up @ growth, side @ growth)
        rise = (t - at) * length / max(limb_radius, 0.015 * length)
        shoulder = (rise + 0.65) / 3.3
        axial = np.exp(-(shoulder**2))
        around = np.exp(2.6 * (np.cos(azimuth - bearing) - 1))
        sections += limb_radius * axial[:, None] * (0.04 + 0.61 * around)
        joint = np.searchsorted(t, np.round(at, 10))
        support = np.maximum(1.04 * limb_radius - sections[joint], 0)
        sections += np.exp(-((rise / 2.8) ** 2))[:, None] * support
    flare = root_flare(
        azimuth, axis.phase, radius, t * length, oak, rng, buttresses=buttresses
    )
    return t, centre, tangent, radial, sections, flare


def stem_shell(surface, t, centre, tangent):
    along = np.gradient(surface, t, axis=0)
    around = np.roll(surface, -1, axis=1) - np.roll(surface, 1, axis=1)
    normals = np.cross(along, around)
    normals /= np.linalg.norm(normals, axis=2, keepdims=True)
    closed = close_rings(surface, normals, centre, tangent)
    closed["rings"] = closed["vertices"][:-2].reshape(surface.shape)
    return closed


def follow_ground(surface, position, height, blend_height):
    relative_z = surface[..., 2] - position[2]
    active = relative_z < blend_height
    fraction = np.clip(relative_z[active] / blend_height, 0, 1)
    collar = 1 - fraction**2 * (3 - 2 * fraction)
    base = height(position[None, :2])[0]
    surface[active, 2] += collar * (height(surface[active, :2]) - base)


def fixed_foot_collar(surface, position, height, blend_height):
    base = height(position[None, :2])[0]
    foot = height(surface[0, :, :2]) - base
    # A smoothstep falls at up to 1.5 / reach. Allow room for the uphill rings
    # to rise monotonically and defer their lateral lean on a steep cut.
    reach = max(blend_height, 2.5 * foot.max())
    relative_height = (surface[..., 2] - position[2]) / reach
    fraction = np.clip(relative_height, 0, 1)
    collar = 1 - fraction**2 * (3 - 2 * fraction)
    if reach > blend_height:
        lean = np.clip(2 * (relative_height - 1), 0, 1)
        stay = 1 - lean**2 * (3 - 2 * lean)
        xy = surface[..., :2]
        xy += (xy[0] - xy) * stay[..., None]
    surface[..., 2] += collar * foot


def trim_buttresses(foot, tips, domain):
    """Stop each radial plate at the first reserved surface along its reach."""
    if domain.covers(shapely.Polygon(tips)):
        return np.ones(len(foot))
    spokes = shapely.linestrings(np.stack((foot, tips), axis=1))
    crossings = shapely.intersection(spokes, domain.boundary)
    origins = shapely.points(foot)
    available = np.nan_to_num(shapely.distance(origins, crossings), nan=np.inf)
    length = np.linalg.norm(tips - foot, axis=1)
    fraction = np.clip((available - 0.04) / np.maximum(length, 1e-9), 0, 1)
    return np.where(shapely.covers(domain, origins), fraction, 0.0)


def stem_mesh(
    plan,
    scale,
    *,
    oak,
    position=None,
    rotation=0,
    domain=None,
    height=None,
    seed=None,
    buttresses=False,
):
    grounded = height is not None
    t, centre, tangent, radial, sections, flare = stem_profile(
        plan,
        scale,
        oak=oak,
        grounded=grounded,
        seed=plan.seed if seed is None else seed,
        buttresses=buttresses,
    )
    surface = centre[:, None, :] + radial * sections[..., None]
    surface = lean_tree(plan, surface, oak=oak, scale=scale)
    centre = lean_tree(plan, centre, oak=oak, scale=scale)
    if not grounded:
        surface += radial * flare[..., None]
        return stem_shell(surface, t, centre, tangent)

    c, s = np.cos(rotation), np.sin(rotation)
    frame = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
    centre = centre @ frame.T + position
    tangent = tangent @ frame.T
    radial = radial @ frame.T
    surface = surface @ frame.T + position
    blend_height = GROUND_BLEND_RADII * plan.radii(())[0] * scale
    if buttresses:
        foot = surface[0, :, :2]
        tips = foot + radial[0, :, :2] * flare[0, :, None]
        flare *= trim_buttresses(foot, tips, domain)[None, :]
    for extent in (1.0, 0.75, 0.5, 0.25, 0.0):
        foot = surface[0] + radial[0] * (extent * flare[0])[:, None]
        if extent and not domain.covers(shapely.Polygon(foot[:, :2])):
            continue
        following = surface + radial * (extent * flare)[..., None]
        follow_ground(following, position, height, blend_height)
        try:
            return stem_shell(following, t, centre, tangent)
        except InvalidTubeSurface:
            # On steep ground, a shorter flare can follow the slope without folding.
            continue

    # A surface seam can make successive rings sample opposite sides of a step.
    # Carry each point of the grounded foot up its own side of the collar.
    fixed_foot_collar(surface, position, height, blend_height)
    return stem_shell(surface, t, centre, tangent)


def rooted_stem(
    plan, domain, height, position, rotation, scale, *, oak, seed=None, buttresses=False
):
    return stem_mesh(
        plan,
        scale,
        oak=oak,
        position=position,
        rotation=rotation,
        domain=domain,
        height=height,
        seed=seed,
        buttresses=buttresses,
    )


def template_stem(plan, *, oak, buttresses=False):
    return stem_mesh(plan, 1, oak=oak, buttresses=buttresses)


def probe_stem_faces(vertices, faces):
    """Thin the leading template trunk for low-resolution light captures."""
    faces = np.asarray(faces)
    if not len(faces) or faces.shape[1] != 3:
        return faces
    sides = int(faces[0, 1])
    if sides != 12:
        return faces
    # A template begins with one closed stem followed by its scaffolds.
    # Verify the topology before borrowing any vertex or attribute index.
    base = np.flatnonzero(faces[:, 1] == 0)
    if not len(base):
        return faces
    cap = int(faces[base[0], 0])
    if cap % sides or cap < 12 * sides or cap + 2 > len(vertices):
        return faces
    rings = np.arange(cap).reshape(-1, sides)
    if not np.array_equal(faces[:2 * cap], ring_faces(rings, cap)):
        return faces
    # Rings cluster at flares, knots and branch collars. Sample by arc
    # length so the long intervals along the shaft still follow its bend.
    centres = np.asarray(vertices)[rings].mean(axis=1)
    length = np.cumsum(np.linalg.norm(np.diff(centres, axis=0), axis=1))
    stations = np.searchsorted(length, np.linspace(0., length[-1], 10)[1:-1]) + 1
    rows = np.unique(np.r_[0, 2, stations, len(rings) - 1])
    scaffold = faces[2 * cap:]
    # Coarse scaffolds consist of four rings with five sides per limb.
    # Span the same endpoints, keeping caps, original normals and material.
    limb = np.arange(20).reshape(4, 5)
    shell = ring_faces(limb, 20)
    if len(scaffold) and len(scaffold) % len(shell) == 0:
        offsets = cap + 2 + np.arange(len(scaffold) // len(shell))[:, None, None] * 22
        if np.array_equal(scaffold, (shell + offsets).reshape(-1, 3)):
            scaffold = (ring_faces(limb[[0, -1]], 20) + offsets).reshape(-1, 3)
    return np.vstack((ring_faces(rings[rows, ::2], cap), scaffold))
