import tempfile, unittest, json
from pathlib import Path
from unittest.mock import patch
import numpy as np
import app, catalog as c, worker, network


class Workflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = patch.object(c, "ROOT", Path(tmp.name))
        root.start()
        self.addCleanup(root.stop)
        c.init()
        self.a = app.create(
            app.Area(
                name="A",
                geometry=dict(type="Point", coordinates=[20.42168, 49.70618]),
                radius=300,
            )
        )
        self.p = app.Params(areas=[self.a["id"]], range_km=5, threads=1, batch=10)

    def populate(self):
        def dem(url, path):
            with c.e.rio.open(
                path,
                "w",
                driver="GTiff",
                width=100,
                height=100,
                count=1,
                dtype="float32",
                crs="EPSG:4326",
                transform=c.e.from_origin(20, 50, 0.01, 0.01),
            ) as dst:
                dst.write(np.ones((100, 100), "f") * 500, 1)
            return path

        raw = [
            dict(
                type="way",
                id=3,
                tags=dict(highway="path", surface="asphalt"),
                geometry=[dict(lon=lon, lat=49.70618) for lon in (20.41, 20.44)],
            )
        ] + [
            dict(
                type="relation",
                id=i,
                tags=dict(name=str(i)),
                members=[dict(type="way", ref=3)],
            )
            for i in [1, 2]
        ]
        with (
            patch.object(c.e, "fetch", dem),
            patch.object(
                c.e, "query", side_effect=lambda a, q: [] if "building" in q else raw
            ) as calls,
        ):
            d = app.downloads(self.p)
            info = worker.execute(
                app.job(d["id"]) | {"request": json.dumps(self.p.resolve())}
            )
            self.assertEqual(info["downloads"], calls.call_count + 1)
            self.assertAlmostEqual(info["km"], 0.6, places=3)
            self.assertEqual(app.downloads(self.p), {"ready": True})

    def test_workflow(self):
        self.populate()
        id = app.start(self.p)["id"]
        self.assertEqual(app.start(self.p)["id"], id)
        app.cancel(id)
        self.assertEqual(app.job(id)["state"], "cancelled")
        app.resume(id)
        with c.db() as conn:
            conn.execute("update jobs set state='running' where id=?", (id,))
        worker.recover()
        self.assertEqual(app.job(id)["state"], "interrupted")
        app.resume(id)
        info = worker.execute(app.read("jobs", id))
        self.assertEqual(info["new"], info["samples"])
        self.assertEqual(app.start(self.p)["existing"], id)
        self.assertEqual(app.plan(self.p)["estimate"]["reuse"], info["samples"])
        self.assertEqual(
            app.plan(self.p.model_copy(update={"observer": 2}))["estimate"]["reuse"], 0
        )
        self.assertEqual(
            app.plan(self.p.model_copy(update={"batch": 5}))["existing"], id
        )
        weighted = app.start(self.p.model_copy(update={"weights": [1, 0, 0, 0, 0, 0]}))[
            "id"
        ]
        self.assertEqual(worker.execute(app.read("jobs", weighted))["new"], 0)
        self.assertNotEqual(
            next(app.points(weighted))["score"][0], next(app.points(id))["score"][0]
        )
        b = app.create(
            app.Area(
                name="B",
                geometry=dict(type="Point", coordinates=[20.425, 49.70618]),
                radius=300,
            )
        )
        self.p.areas.append(b["id"])
        other = app.start(self.p)["id"]
        self.assertEqual(len(list(app.points(id))), info["samples"])
        second = worker.execute(app.read("jobs", other))
        self.assertTrue(0 < second["new"] < second["samples"])
        self.assertIn(b"wpt", app.export(id, "gpx").body)
        data = app.tile(id, 0, 0, 0).body
        self.assertTrue(data)
        with patch.object(app, "points", side_effect=AssertionError):
            self.assertEqual(app.tile(id, 0, 0, 0).body, data)
        self.assertGreater(
            app.plan(self.p.model_copy(update={"range_km": 100}))["missing"], 0
        )
        self.p.kinds.append("asphalt")
        self.assertEqual(app.plan(self.p)["missing"], 1)
        row = next(r for r in app.plan(self.p)["rows"] if r["unit"][0] == "obs")
        self.assertEqual(row["items"], 0)
        (c.ROOT / row["path"]).write_bytes(b"bad")
        self.assertIn("repair", [r["state"] for r in app.plan(self.p)["rows"]])

    def test_restart_after_batch(self):
        import multiprocessing

        self.populate()
        id = app.start(self.p)["id"]
        proc = multiprocessing.get_context("spawn").Process(
            target=interrupt_after_batch, args=(str(c.ROOT), id)
        )
        proc.start()
        proc.join(90)
        if proc.is_alive():
            proc.terminate()
            proc.join()
        self.assertEqual(proc.exitcode, 17)
        worker.recover()
        self.assertEqual(app.job(id)["state"], "interrupted")
        self.assertEqual(app.plan(self.p)["estimate"]["reuse"], self.p.batch)
        app.resume(id)
        info = worker.execute(app.read("jobs", id))
        self.assertEqual(info["samples"] - info["new"], self.p.batch)
        self.assertTrue(app.top(id))
        self.assertEqual(app.top(id), json.loads(json.dumps(app.top(id))))

    def test_changed_dem(self):
        self.populate()
        id = app.start(self.p)["id"]
        worker.execute(app.read("jobs", id))
        row = next(r for r in app.plan(self.p)["rows"] if r["unit"][0] == "dem")
        path = c.ROOT / row["path"]
        with c.e.rio.open(path, "r+") as dst:
            dst.write(dst.read(1) + 1, 1)
        with c.db() as conn:
            conn.execute(
                "update sources set sha=?,size=? where id=?",
                (c.checksum(path), path.stat().st_size, row["id"]),
            )
        self.assertEqual(app.plan(self.p)["estimate"]["reuse"], 0)
        self.assertNotEqual(app.start(self.p)["id"], id)
        self.assertTrue(app.export(id, "gpx").body)

    def test_categories(self):
        t = dict(highway="residential", surface="paved")
        self.assertTrue(network.matches(t, "side"))
        self.assertFalse(network.matches(t, "asphalt"))
        self.assertFalse(network.matches(dict(highway="path", foot="no"), "path"))

    def test_missing(self):
        with self.assertRaises(app.HTTPException):
            app.start(self.p)
        self.assertFalse(app.jobs())


def interrupt_after_batch(root, id):
    c.ROOT = Path(root)
    with c.db() as conn:
        conn.execute("update jobs set state='running' where id=?", (id,))
    analyze = worker.analyze

    def stopped(req, rows, points, progress):
        def checkpoint(stage, done, total):
            progress(stage, done, total)
            if done and stage == "Widoczność":
                import os

                os._exit(17)

        return analyze(req, rows, points, checkpoint)

    worker.analyze = stopped
    worker.execute(app.read("jobs", id))
