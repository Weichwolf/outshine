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
            variants = element.get("variants", ())
            used_finishes = {element["finish"], *(rule["finish"] for rule in variants)}
            if unknown := used_finishes.difference(finishes):
                raise ValueError(
                    f"{identity}/{element_id} has unknown finishes {sorted(unknown)}"
                )
            selectors = set()
            for rule in variants:
                first, last = rule.get("from_year"), rule.get("through_year")
                if first is not None and last is not None and first > last:
                    raise ValueError(
                        f"{identity}/{element_id} has an inverted year interval"
                    )
                selector = (rule.get("region"), first, last)
                if selector in selectors:
                    raise ValueError(
                        f"{identity}/{element_id} repeats a variant selector"
                    )
                selectors.add(selector)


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
