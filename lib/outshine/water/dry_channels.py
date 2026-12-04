"""Apply bounded dry-reach observations to the fitted water surface."""

from dataclasses import replace

from outshine.geometry.polygons import polygons
from outshine.water.connected_water import OPEN_CHANNEL
from outshine.water.inventory_footprints import documented_water_footprint


def with_dry_channel_footprints(source, bodies, records):
    if not records:
        return bodies
    sections = {}
    for record in records:
        key = record["water_class"], str(record["source_id"])
        if key in sections:
            raise ValueError("one dry footprint per mapped channel required")
        sections[key] = documented_water_footprint(source, record, OPEN_CHANNEL)

    remaining = []
    for body in bodies:
        dry = sections.get((body.water_class, body.source_id))
        if not body.intermittent or dry is None or not body.footprint.intersects(dry):
            remaining.append(body)
            continue
        # Keep the fitted stage, flow profile and identity of each wet part.
        remaining.extend(replace(body, footprint=part) for part in polygons(
            body.footprint.difference(dry)
        ))
    return tuple(remaining)
