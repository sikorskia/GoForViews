import unittest

import numpy as np

from merged import union_indices
from road_types import classify, DEFAULT


class AtlasTests(unittest.TestCase):
    def test_category(self):
        for tags, expected in [
            ({"highway": "motorway_link"}, "fast"),
            ({"highway": "trunk", "ref": "S7"}, "fast"),
            ({"highway": "primary_link"}, "national"),
            ({"highway": "secondary", "highway:category:pl": "2;1"}, "national"),
            ({"highway": "secondary", "ref": "965;28"}, "national"),
            ({"highway": "primary", "highway:category:pl": "2"}, "regional"),
            ({"highway": "residential", "unsigned_ref": "K1609"}, "county"),
            ({"highway": "residential", "ref": "201792K"}, "municipal"),
            ({"highway": "path"}, "walk"),
            ({"highway": "path", "ref": "104"}, "walk"),
            ({"highway": "cycleway", "ref": "28"}, "cycle"),
        ]:
            with self.subTest(tags=tags):
                self.assertEqual(classify(tags)[0], expected)
        self.assertTrue(classify({"highway": "tertiary"})[1])
        self.assertEqual(
            set(DEFAULT),
            {
                "national",
                "regional",
                "county",
                "municipal",
                "residential",
                "service",
                "cycle",
                "other",
            },
        )
        for highway in ["track", "footway", "steps"]:
            self.assertNotIn(
                classify(
                    {"highway": highway, "ref": "201792K", "highway:category:pl": "4"}
                )[0],
                DEFAULT,
            )
        self.assertNotIn("fast", DEFAULT)
        self.assertIn("regional", DEFAULT)

    def test_merge_overlaps_and_parallel_ways(self):
        intervals = np.array(
            [[0, 10], [0, 10], [2, 5], [8, 14], [14, 20], [0, 10], [24, 27]], float
        )
        keys = np.array([0, 0, 0, 0, 0, 1, 0])
        a = np.zeros((len(keys), 11), dtype="<i4")
        a[:, 0] = intervals[:, 0]
        a[:, 2] = intervals[:, 1]
        lengths = a.view("<f4")[:, 9]
        lengths[:] = intervals[:, 1] - intervals[:, 0]
        keep = union_indices(keys, intervals, a)
        self.assertEqual(keep.tolist(), [0, 3, 4, 5, 6])
        self.assertEqual(a[3, 0], 10)
        self.assertEqual(lengths[keep].sum(), 33)
