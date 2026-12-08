from .bridges import edge_guards, slab
from .lift_geometry import FLOOR, STEEL, draw_lift_shaft
from .pedestrian_overpasses import DECK_DEPTH_M
from .surface import close_surface


def draw_station_footbridge(meshes, bridge):
    slab(
        meshes,
        STEEL,
        bridge.footprint,
        bridge.height,
        DECK_DEPTH_M,
        walk_surfaces=((FLOOR, bridge.footprint),),
    )
    edge_guards(
        meshes,
        bridge.footprint,
        bridge,
        tuple(lift.upper_door for lift in bridge.lifts),
        all_edges=True,
    )
    for lift in bridge.lifts:
        draw_lift_shaft(
            meshes,
            lift.footprint,
            lift.foundation_elevation,
            lift.lower_door,
            lift.lower_elevation,
            lift.upper_door,
            bridge.elevation,
        )
        field = lift.apron
        shell = close_surface(field, 0.22)
        meshes.add(FLOOR, field.vertices, field.triangles)
        meshes.add(
            "bridge deck", shell.vertices, shell.triangles[len(field.triangles) :]
        )
