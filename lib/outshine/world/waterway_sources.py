"""Resolve directed waterway axes at the source tile cores."""

from outshine.architecture.transport.route_seams import joined_lines


def waterway_features(tiles, project):
    for line, tags in joined_lines(tiles, project, directed=True):
        yield "waterway", line, tags
