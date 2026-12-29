import unittest
from types import SimpleNamespace
import numpy as np
import shapely as s
import engine as m


def benchmark():
    y, x = np.mgrid[-210:211, -210:211] * 25
    d = np.r_[5:300:5, 300:2000:20, 2000:5001:25].astype(float)
    t = np.deg2rad(np.arange(0, 360, 5))[:, None]
    rays = np.stack(
        np.broadcast_arrays(
            np.sin(t) * d, np.cos(t) * d, d, 1 / d, d * 0.87 / 12742000
        ),
        axis=-1,
    )
    return [
        m.score_points(
            np.zeros((1, 2)), h.astype("f"), np.zeros((821, 821), "B"), rays
        )[0].tolist()
        for h in (
            x * 0,
            -np.hypot(x, y) * 0.15,
            np.hypot(x, y) * 0.15,
            500 * (x == 500),
        )
    ]


class Prototype(unittest.TestCase):
    def test_profile(self):
        np.testing.assert_allclose(benchmark(), EXPECTED)

    def test_glade(self):
        forest = s.box(-90, -90, 90, 90) - s.box(-25, -25, 25, 25)
        cls, inside = m.classify(
            SimpleNamespace(span=120),
            np.array([[0, 0], [20, 0], [30, 0], [60, 0]]),
            [(forest, 10)],
        )
        self.assertEqual(cls.tolist(), [0, 1, 1, 2])
        self.assertEqual(inside.tolist(), [False, False, True, True])

    def test_crossed_boundary_with_clearing(self):
        outer = s.LineString([(0, 0), (10, 10), (0, 10), (10, 0), (0, 0)])
        clearing = s.box(4, 1, 6, 2).exterior
        forest = m.obstacle_polygon([[outer], [clearing]])
        self.assertTrue(forest.is_valid)
        self.assertAlmostEqual(forest.area, 48)
        self.assertFalse(forest.covers(s.Point(5, 1.5)))
        self.assertTrue(forest.covers(s.Point(5, 8)))

    def test_shared(self):
        road = (
            {"highway": "path", "routes": {1: "A", 2: "B"}},
            s.LineString([(0, 0), (100, 0)]),
        )
        q, _, _, data = m.sample(SimpleNamespace(r=200, step=10), [road])
        self.assertEqual(len(q), 10)
        self.assertEqual(data["tracks"], [road[0]["routes"]])


EXPECTED = [
    [35.795876994745555, 360],
    [75.95000847060093, 60],
    [40.44005173381664, 200],
    [27.770012606458057, 195],
]


class Cli(unittest.TestCase):
    def test_html_gpx(self):
        import sys, tempfile
        from pathlib import Path
        from unittest.mock import patch
        import szlaki

        with tempfile.TemporaryDirectory() as d:
            output = Path(d) / "map.html"
            argv = [
                "szlaki.py",
                "--radius",
                "0.1",
                "--range-km",
                "5",
                "--threads",
                "1",
                "--cache",
                d,
                "-o",
                str(output),
                "--gpx",
            ]
            roads = [
                [
                    dict(highway="path", routes={1: "Góra"}),
                    s.LineString([(-50, 0), (50, 0)]).wkb_hex,
                ]
            ]
            with (
                patch.object(sys, "argv", argv),
                patch.object(m, "online", return_value=[roads, [], []]),
                patch.object(m, "terrain", return_value=np.zeros((421, 421), "f")),
            ):
                szlaki.main()
                szlaki.main()
            self.assertIn("Góra", output.read_text(encoding="utf8"))
            self.assertIn("wpt", output.with_suffix(".gpx").read_text(encoding="utf8"))
