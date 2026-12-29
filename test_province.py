import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import shapely as s

import catalog as c
import merged
import region_atlas as region


class ProvinceTests(unittest.TestCase):
    def test_clipped_samples_match_standard_engine(self):
        outer = s.box(500000, 200000, 500052, 200080)
        coverage = s.box(500011, 200000, 500019, 200080)
        gap = outer.difference(coverage)
        ways = {
            "1": [
                {"highway": "residential", "routes": {}},
                s.LineString(
                    [(499996, 200010), (500026, 200010), (500060, 200030)]
                ).wkb_hex,
            ],
            "2": [
                {"highway": "track", "routes": {}},
                s.LineString([(500032, 200010), (500030, 200041)]).wkb_hex,
            ],
            "3": [
                {"highway": "construction"},
                s.LineString([(500022, 200010), (500033, 200041)]).wkb_hex,
            ],
        }
        req = dict(areas=[{}], kinds=["roads"], asphalt_only=False, step=10)
        with (
            patch.object(c, "load", return_value=ways),
            patch.object(c, "shape", return_value=gap),
        ):
            expected = list(c.generate_samples(req, [{"unit": ["roads", 50, 20]}]))
        table, versions, keys, spans, coords = region.samples(gap, ways, 10)
        self.assertEqual(len(expected), len(coords))
        self.assertEqual(set(versions), {"1", "2"})
        for p, index, interval, row in zip(expected, keys, spans, coords):
            self.assertEqual(table[index][0], p["way"])
            self.assertEqual(versions[p["way"]], p["version"])
            self.assertAlmostEqual(interval.mean(), p["d"])
            self.assertAlmostEqual(interval[1] - interval[0], p["length"])
            np.testing.assert_allclose(row[4:], [p["x"], p["y"]], rtol=0, atol=1e-8)
            np.testing.assert_allclose(
                [c.REV.transform(*row[:2]), c.REV.transform(*row[2:4])], p["coords"]
            )
            self.assertTrue(gap.covers(s.Point(row[4:])))

    def test_incomplete_or_incompatible_map_is_not_attached(self):
        with TemporaryDirectory() as folder, patch.object(c, "ROOT", Path(folder)):
            base = [dict(id="old")]
            self.assertIsNone(merged.province_index(base))
            index = dict(base=["old"], blocks=[])
            region.atomic(c.ROOT / "malopolska-index.json", index)
            self.assertIsNone(merged.province_index([dict(id="other")]))
            self.assertEqual(merged.province_index(base), index)
