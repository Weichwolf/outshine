import hashlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from outshine.sources.tiles import acquire, receipt_bytes

from lib.tests.fixtures.infrastructure import development_sources as sources


class DevelopmentSourceTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.data = b"pinned"
        self.item = {
            "url": "https://example.org/original.pbf",
            "tile": [14, 2, 3],
            "bytes": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
        }

    def test_development_requirements_include_pinned_halos_only(self):
        catalog = json.loads((sources.HERE / "cases.json").read_text())
        needs, receipts = sources.requirements(catalog)
        development = [c for c in catalog["cases"] if c["split"] == "development"]
        self.assertEqual(set(needs), {c["id"] for c in development})
        self.assertEqual(len(receipts), 502)
        for case in development:
            listed = {tuple(map(int, key.split("/"))) for key in case["tiles"]}
            self.assertLessEqual(listed, needs[case["id"]])
        self.assertGreater(
            len(receipts), len({t for c in development for t in c["tiles"]})
        )

    def test_changed_provider_bytes_never_enter_the_cache(self):
        with (
            patch.object(sources, "acquire", return_value={"sha256": "changed"}),
            patch.object(sources, "_archived", return_value=b"change"),
            self.assertRaisesRegex(ValueError, "payload differs"),
        ):
            sources.verify("vector", self.item, self.root, True)
        self.assertFalse(list(self.root.iterdir()))

    def test_verified_archive_replays_offline_under_original_key(self):
        with (
            patch.object(sources, "acquire", side_effect=ValueError),
            patch.object(sources, "_archived", return_value=self.data),
        ):
            self.assertEqual(
                sources.verify("vector", self.item, self.root, True), sources.ARCHIVE
            )
        receipt = acquire(("vector", self.item["tile"], self.item["url"]), self.root)
        self.assertEqual(receipt_bytes(receipt), self.data)
        with patch.object(sources, "_download", side_effect=AssertionError):
            self.assertEqual(
                sources.verify("vector", self.item, self.root, False), "cache"
            )
            path = Path(receipt["path"])
            path.write_bytes(b"broken")
            with self.assertRaisesRegex(ValueError, "payload differs"):
                sources.verify("vector", self.item, self.root, True)
            self.assertEqual(path.read_bytes(), b"broken")

    def test_missing_cache_is_offline_by_default(self):
        with (
            patch.object(sources, "_download", side_effect=AssertionError),
            self.assertRaises(FileNotFoundError),
        ):
            sources.verify("vector", self.item, self.root, False)

    def test_archive_requires_exact_partial_response(self):
        with patch("outshine.sources.tiles.urlopen") as open_url:
            stream = open_url.return_value.__enter__.return_value
            stream.status = 206
            stream.headers = {"Content-Range": "bytes 5-10/100"}
            stream.read.return_value = self.data
            self.assertEqual(sources.archive_range(sources.ARCHIVE, 5, 6), self.data)
            stream.read.assert_called_once_with(7)
            for status, start, data in (
                (200, 5, self.data),
                (206, 6, self.data),
                (206, 5, b"short"),
            ):
                stream.status = status
                stream.headers = {"Content-Range": f"bytes {start}-{start + 5}/100"}
                stream.read.return_value = data
                with self.assertRaises(ValueError):
                    sources.archive_range(sources.ARCHIVE, 5, 6)
