import unittest
from unittest.mock import patch
import numpy as np
from rasterio.transform import from_origin
import app
import catalog as c
import engine
import hybrid
import test_app
import worker


def prepare_tiles(rows):
    imports = c.ROOT / "import"
    imports.mkdir()
    for row in rows:
        k, x, y = row["unit"]
        if k not in hybrid.RES:
            continue
        res = hybrid.RES[k]
        left, _, _, top = hybrid.bounds(k, x, y)
        hybrid.write(
            imports / (row["id"] + ".tif"),
            np.full((1000, 1000), 500, "f"),
            from_origin(left, top, res, res),
            2180,
        )


class HybridTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_app.Workflow()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.p = self.fixture.p.model_copy(update={"model": "hybrid"})

    def test_profile(self):
        # The observer is on the ground, not on the surface above it.
        q = np.zeros((1, 2))
        h = np.full((491, 491), 500, "f")
        terrain = np.full((508, 508), 500, "f")
        mid = np.full((2010, 2010), 500, "f")
        obs = np.zeros((805, 805), "f")
        rays = engine.make_rays(6, 8, True)

        def run(surface):
            return engine.visibility(
                q, h, obs, rays, 2.0, (terrain, surface, mid, 0.0, 0.0)
            )[0]

        clear = run(terrain)
        obs[350:455, 350:455] = 100
        np.testing.assert_array_equal(clear, run(terrain))
        self.assertEqual(clear[1], 360)
        self.assertEqual(run(terrain + 10)[1], 0)
        mid[:, 900:915] += 150
        self.assertLess(run(terrain)[1], 360)
        mid.fill(500)
        h[:, :44] += 500
        self.assertGreater(run(terrain)[0], clear[0])

    def test_local_coverage(self):
        self.fixture.populate()
        rows = app.plan(self.p)["rows"]
        self.assertNotIn("dem", [r["unit"][0] for r in rows])
        self.assertTrue(app.plan(self.p)["local_tiles"])
        self.assertIn(
            "dem",
            [
                r["unit"][0]
                for r in app.plan(self.p.model_copy(update={"range_km": 6}))["rows"]
            ],
        )
        with self.assertRaises(app.HTTPException):
            app.start(self.p)
        prepare_tiles(rows)
        with patch.object(engine, "fetch", side_effect=AssertionError):
            job = app.downloads(self.p)
            worker.execute(app.read("jobs", job["id"]))
            self.assertEqual(app.plan(self.p)["missing"], 0)
            id = app.start(self.p)["id"]
            info = worker.execute(app.read("jobs", id))
            self.assertEqual(info["samples"], info["new"])
            self.assertEqual(app.start(self.p)["existing"], id)
            self.assertEqual(app.plan(self.p)["estimate"]["reuse"], info["samples"])
            self.assertEqual(app.result(id)["profile"], hybrid.VERSION)
            self.assertEqual(app.plan(self.fixture.p)["estimate"]["reuse"], 0)
            self.assertGreater(next(app.points(id))["score"][0], 0)

    def test_fallback(self):
        import gzip

        req = self.p.model_copy(update={"range_km": 6})
        row = next(r for r in app.plan(req)["rows"] if r["unit"][0] == "dem")

        def fetch(url, path):
            if "copernicus" in url:
                raise RuntimeError("TLS")
            with gzip.open(path, "wb") as stream:
                stream.write(np.full((3601, 3601), 500, ">i2").tobytes())
            return path

        with patch.object(engine, "fetch", fetch):
            c.download(row)
        updated = next(r for r in app.plan(req)["rows"] if r["unit"] == row["unit"])
        self.assertEqual(updated["state"], "ready")
        self.assertIn("skadi", updated["origin"])
        self.assertEqual(
            next(
                r for r in app.plan(self.fixture.p)["rows"] if r["unit"] == row["unit"]
            )["state"],
            "missing",
        )

    def test_srtm_download(self):
        import zipfile

        self.fixture.populate()
        params = self.p.model_copy(update={"model": "srtm"})
        missing = [r for r in app.plan(params)["rows"] if r["state"] != "ready"]
        self.assertEqual([r["id"] for r in missing], ["srtmgl1-20-49"])

        def fetch(url, path):
            self.assertEqual(
                url, "https://step.esa.int/auxdata/dem/SRTMGL1/N49E020.SRTMGL1.hgt.zip"
            )
            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr("N49E020.hgt", np.full((3601, 3601), 255, ">i2").tobytes())
            return path

        with patch.object(engine, "fetch", fetch):
            job = app.downloads(params)
            worker.execute(app.read("jobs", job["id"]))
        with patch.object(engine, "fetch", side_effect=AssertionError):
            self.assertEqual(app.downloads(params), {"ready": True})
            self.assertEqual(app.plan(params)["missing"], 0)
            id = app.start(params)["id"]
            worker.execute(app.read("jobs", id))
            self.assertEqual(app.result(id)["profile"], "web-srtmgl1-v1")
            self.assertEqual(app.plan(self.fixture.p)["estimate"]["reuse"], 0)
            self.assertEqual(
                app.plan(params)["estimate"]["reuse"], app.result(id)["samples"]
            )

    def test_no_data(self):
        row = next(r for r in app.plan(self.p)["rows"] if r["unit"][0] == "nmt2")

        def bad(url, path):
            k, x, y = row["unit"]
            left, _, _, top = hybrid.bounds(k, x, y)
            hybrid.write(
                path,
                np.full((1000, 1000), -9999, "f"),
                from_origin(left, top, 2, 2),
                2180,
            )
            return path

        with patch.object(engine, "fetch", bad), self.assertRaises(ValueError):
            c.download(row)
        self.assertEqual(app.plan(self.p)["rows"][0]["state"], "missing")
