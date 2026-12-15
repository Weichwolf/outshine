"""Compile editable construction recipes into an indexed runtime catalog."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .recipe_catalog import SCHEMA_VERSION


def _validate(source):
    if source["version"] != SCHEMA_VERSION:
        raise ValueError(f"Unsupported recipe source version {source['version']}")
    finishes = source["finishes"]
    for identity, recipe in source["types"].items():
        for element_id, element in recipe["elements"].items():
            if "variants" in element:
                raise ValueError(
                    f"{identity}/{element_id} requires a single global finish"
                )
            if element["finish"] not in finishes:
                raise ValueError(
                    f"{identity}/{element_id} has unknown finish {element['finish']}"
                )


def compile_recipes(source, output):
    _validate(source)
    records = (
        (family, identity, json.dumps(record, sort_keys=True, separators=(",", ":")))
        for family in ("finishes", "types")
        for identity, record in sorted(source[family].items())
    )
    with TemporaryDirectory(dir=output.parent) as directory:
        path = Path(directory) / "recipes.sqlite3"
        with closing(sqlite3.connect(path)) as database, database:
            database.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            database.execute(
                "CREATE TABLE recipes (family TEXT, identity TEXT, payload TEXT NOT NULL,"
                " PRIMARY KEY (family, identity)) WITHOUT ROWID"
            )
            database.executemany("INSERT INTO recipes VALUES (?, ?, ?)", records)
        path.replace(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    compile_recipes(json.loads(args.source.read_text(encoding="utf-8")), args.output)


if __name__ == "__main__":
    main()
