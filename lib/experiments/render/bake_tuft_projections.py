"""Rebuild the optical transfer table from the live grass and forb meshes."""

import json

from outshine.vegetation.open_ground import (
    TUFT_TABLE,
    basal_tuft,
    ground_tuft_areas,
    measure_tuft_area,
    tuft_projection_key,
)


def main():
    table = {}

    def bake(geometry):
        key = tuft_projection_key(geometry)
        if key not in table:
            table[key] = measure_tuft_area(geometry)
        return table[key]

    ground_tuft_areas(bake)
    bake(basal_tuft())
    TUFT_TABLE.write_text(json.dumps(table, indent=2, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
