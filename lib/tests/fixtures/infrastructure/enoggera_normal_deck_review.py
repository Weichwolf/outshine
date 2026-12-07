"""Check the ordinary site assembler at the Enoggera motorway joint."""

import json

import numpy as np
import shapely
from outshine.terrain.ground_surface import indexed_surface_elevations
from outshine.world.road_deck_repairs import measure_deck_transition

from .enoggera_diverge_review import _load_reference
from .enoggera_interchange_review import _frame_change
from .route_review import _assemble


def main():
    config, _, snapshot, pins, cache = _load_reference()
    design = config["enoggera_interchange"]["upper_join"]
    anchor = None
    for ordinal, window in enumerate(design["normal_windows"]):
        source, world = _assemble(
            window, snapshot, pins, cache, automatic_overpasses=True
        )
        (mounted,) = world.architecture.road_deck_transitions
        ways = [
            [approach.deck.outline_id, approach.source_way]
            for approach in (mounted.joint.departure, mounted.joint.arrival)
        ]
        if ways != design["expected_evidence"]:
            raise ValueError(f"The selected transition changed: {ways}")
        if any(
            not any(deck is terminal.deck for deck in world.architecture.viaducts)
            for terminal in mounted.terminals
        ):
            raise ValueError("The published deck seats differ from the fitted plan")
        report = measure_deck_transition(world, mounted.connection, mounted.width)
        if report["minimum_road_clearance_m"] is None:
            raise ValueError("The normal assembly must retain the lower ground roads")
        roof = mounted.connection.road.top
        if anchor is None:
            anchor = source
            axis = mounted.connection.road.axes[0]
            xy = shapely.get_coordinates(
                shapely.line_interpolate_point(
                    axis, np.linspace(0.03, 0.97, 513), normalized=True
                )
            )
            heights = mounted.connection.road.height(xy)
        scale, shift, datum = _frame_change(anchor, source)
        later = indexed_surface_elevations((roof.vertices, roof.triangles))(
            xy * scale + shift
        )
        disagreement = float(np.max(abs(heights + datum - later)))
        if not np.isfinite(disagreement) or disagreement > 0.006:
            raise ValueError("The normal transition shifts between overlapping windows")
        print(
            json.dumps(
                {
                    "window": ordinal,
                    **report,
                    "frame_difference_m": disagreement,
                    "setbacks_m": mounted.setbacks_m,
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
