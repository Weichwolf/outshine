"""Indexed, read-only construction recipes."""

import json
import sqlite3
from contextlib import closing
from functools import lru_cache
from importlib.resources import as_file

from outshine.contracts import immutable

SCHEMA_VERSION = 1


class RecipeCatalog:
    def __init__(self, resource):
        self._resource = resource
        self.record = lru_cache(maxsize=256)(self._read_record)

    def _read_record(self, family, identity):
        with as_file(self._resource) as path:
            uri = path.resolve().as_uri() + "?mode=ro&immutable=1"
            with closing(sqlite3.connect(uri, uri=True)) as database:
                (version,) = database.execute("PRAGMA user_version").fetchone()
                if version != SCHEMA_VERSION:
                    raise ValueError(f"Unsupported recipe catalog version {version}")
                row = database.execute(
                    "SELECT payload FROM recipes WHERE family = ? AND identity = ?",
                    (family, identity),
                ).fetchone()
        if row is None:
            raise KeyError((family, identity))
        return immutable(json.loads(row[0]))
