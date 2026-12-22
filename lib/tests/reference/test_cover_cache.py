from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipIf
from unittest.mock import patch

import numpy as np
from outshine.geometry import packed_arrays, partition_cache
from outshine.terrain import cover_cache


class CoverCacheTest(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "cover.npz"
        self.field = np.tile([0., -0., np.inf, np.nan, np.nextafter(.5, 1.)], (4096, 1))[:, ::-1]
        self.spec = [("field", self.field.shape, self.field.dtype)]

    def test_cover_key_tracks_layout_and_every_byte_of_strided_inputs(self):
        source = SimpleNamespace(lat=0., lon=0.)

        def key(values):
            return cover_cache.cover_key(source, "recipe", (values,))

        field = self.field
        original = key(field)
        self.assertEqual(original, key(field.copy()))
        self.assertNotEqual(original, key(field.view(np.uint64)))
        self.assertNotEqual(original, key(field.ravel()))
        for row in (0, len(field) // 2, -1):
            changed = field.copy()
            changed[row, 1] = 0.  # Same numerical value, different sign bit.
            self.assertNotEqual(original, key(changed))

    def test_plain_fields_remain_readable_with_and_without_codec(self):
        with patch.object(packed_arrays, "_blosc", None):
            cover_cache._store(self.path, "cover", field=self.field)
            plain, = cover_cache._read(self.path, "cover", self.spec)
        self.assertEqual(plain.tobytes(), self.field.tobytes())
        loaded, = cover_cache._read(self.path, "cover", self.spec)
        self.assertEqual(loaded.tobytes(), self.field.tobytes())

    @skipIf(packed_arrays._blosc is None, "Requires Blosc in imagecodecs")
    def test_packed_fields_share_the_budget_and_preserve_mutable_bit_patterns(self):
        other = self.path.with_name("other.npz")
        with patch.object(partition_cache, "_CACHE_BYTES", self.field.nbytes):
            cover_cache._store(self.path, "cover", field=self.field)
            cover_cache._store(other, "other", field=self.field)
        self.assertLess(self.path.stat().st_size + other.stat().st_size, self.field.nbytes)
        loaded, = cover_cache._read(self.path, "cover", self.spec)
        self.assertEqual(loaded.tobytes(), self.field.tobytes())
        loaded[:] = 0
        self.assertIsNone(cover_cache._read(self.path, "cover", [("field", self.field.T.shape, np.float64)]))
        self.assertIsNone(cover_cache._read(self.path, "cover", [("field", self.field.shape, np.int64)]))
        with patch.object(packed_arrays, "_blosc", None):
            self.assertIsNone(cover_cache._read(self.path, "cover", self.spec))

    @skipIf(packed_arrays._blosc is None, "Requires Blosc in imagecodecs")
    def test_incomplete_packed_field_is_a_cache_miss(self):
        name = packed_arrays._packed_name(*self.spec[0])
        short = packed_arrays._blosc.blosc_encode(np.zeros(8192, np.uint8), numthreads=1)
        for data in (short, short[:8]):
            np.savez(self.path, key="cover", **{name: np.frombuffer(data, np.uint8)})
            self.assertIsNone(cover_cache._read(self.path, "cover", self.spec))
