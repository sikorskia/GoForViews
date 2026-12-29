import contextlib
import io
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
import app
import catalog as c
import network
import test_app
import widoki
import worker


class Console(unittest.TestCase):
    def setUp(self):
        self.fixture = test_app.Workflow()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.parser = widoki.parser()

    def call(self, action, *extra):
        with contextlib.redirect_stderr(io.StringIO()):
            return widoki.execute(
                self.parser.parse_args(
                    [action, "A", "--model", "classic", "--watki", "1", *extra]
                )
            )

    def test_pipeline(self):
        self.fixture.populate()
        before = app.jobs()
        options = ("--drogi", "wszystkie")
        plan = self.call("plan", *options)
        self.assertEqual(len(plan["missing"]), 1)
        self.assertEqual(app.jobs(), before)
        with self.assertRaises(ValueError):
            self.call("generuj", *options, "--offline")

        def osm(params, statement):
            self.assertIn("way[highway](", statement)
            return [
                dict(
                    type="way",
                    id=n,
                    tags=dict(highway=h),
                    geometry=[dict(lon=lon, lat=49.70618) for lon in (20.41, 20.44)],
                )
                for n, h in enumerate(
                    ["cycleway", "residential", "construction", "primary"]
                )
            ]

        with patch.object(c.e, "query", side_effect=osm) as query:
            output = self.call("generuj", *options)
            self.assertEqual(query.call_count, 1)
        self.assertAlmostEqual(output["km"], 1.8, places=3)
        self.assertEqual(output["downloads"], 1)
        self.assertEqual(output["new"], output["samples"])
        self.assertEqual(app.job(output["id"])["state"], "completed")
        with (
            patch.object(c.e, "query", side_effect=AssertionError),
            patch.object(c.e, "visibility", side_effect=AssertionError),
        ):
            repeat = self.call("generuj", *options, "--offline")
            self.assertEqual(repeat["id"], output["id"])
            self.assertEqual((repeat["downloads"], repeat["new"]), (0, 0))
            target = c.ROOT / "offline.html"
            widoki.execute(
                self.parser.parse_args(
                    ["eksport", output["id"], str(target), "--podklad"]
                )
            )
            html = target.read_text(encoding="utf8")
            self.assertIn('"vectors":[', html)
            self.assertIn("https://mapy.com/fnc/v1/route", html)
            places = [
                dict(lat=49.706, lon=20.42, tags={"place": "town", "name": "Limanowa"})
            ]
            with patch("local_map.query", return_value=places) as lookup:
                for i in range(2):
                    out = c.ROOT / f"places-{i}.html"
                    widoki.execute(
                        self.parser.parse_args(
                            [
                                "eksport",
                                output["id"],
                                str(out),
                                "--podklad",
                                "--miejscowosci",
                            ]
                        )
                    )
                    self.assertIn('"Limanowa","town"', out.read_text(encoding="utf8"))
                lookup.assert_called_once()
            side = self.call("generuj", "--drogi", "boczne", "--offline")
            self.assertEqual((side["downloads"], side["new"]), (0, 0))
            self.assertAlmostEqual(side["km"], 0.6, places=3)
            self.assertEqual(widoki.select(side["id"][:10])["id"], side["id"])
            with c.db() as conn:
                conn.execute("delete from sources")
            self.assertTrue(self.call("generuj", *options, "--offline")["cached"])
            with TestClient(widoki.viewer(output["id"], True)) as client:
                self.assertIn("window.preview=", client.get("/").text)
                self.assertEqual(client.post("/analyses", json={}).status_code, 405)
                self.assertEqual(client.get("/jobs").status_code, 404)
                self.assertEqual(len(client.get("/analyses").json()), 2)
                merged = client.get("/atlas/overview").json()
                self.assertEqual(merged["samples"], output["samples"])
                self.assertAlmostEqual(merged["km"], output["km"], places=4)
                self.assertIn("national", merged["default_categories"])
                self.assertNotIn("track", merged["default_categories"])
                self.assertEqual(len(merged["config"]["areas"]), 1)
                import json

                base = "/atlas/" + output["id"]

                def frame(zoom, extra=""):
                    response = client.get(
                        base + f"/view?w=20&s=49&e=21&n=50&z={zoom}" + extra
                    )
                    self.assertEqual(response.status_code, 200)
                    raw = response.content
                    end = 4 + int.from_bytes(raw[:4], "little")
                    return json.loads(raw[4:end]), raw[end:]

                full, records = frame(16)
                crop = "&w=20.421&e=20.422&categories=national&top=1&heat=100"
                visible, exact = frame(16, crop)
                buffered, extended = frame(16, crop + "&padding=160")
                self.assertEqual(visible, buffered)
                self.assertGreater(len(exact), 0)
                self.assertIn(exact, extended)
                self.assertIn(frame(13, crop)[1], frame(13, crop + "&padding=160")[1])
                self.assertGreater(len(extended), len(exact))
                self.assertEqual(frame(16, "&categories=&padding=160")[1], b"")
                overview, simple = frame(10)
                self.assertEqual(full, overview)
                self.assertEqual(len(records), 28 * output["samples"])
                self.assertLess(len(simple), len(records))
                self.assertAlmostEqual(full["total"], 1800, places=1)
                self.assertEqual(frame(12, "&kind=asphalt")[0]["count"], 0)
                self.assertEqual(frame(12, "&categories=")[0]["count"], 0)
                self.assertAlmostEqual(
                    frame(12, "&categories=national")[0]["length"], 600, places=1
                )
                self.assertAlmostEqual(
                    frame(12, "&categories=cycle,residential")[0]["length"],
                    1200,
                    places=1,
                )
                self.assertTrue(frame(14, "&kind=local&top=1")[0]["top"])
                self.assertEqual(client.get(base + "/sample/0").status_code, 200)
                self.assertEqual(client.get(base + "/sample/-1").status_code, 404)
                self.assertEqual(client.get("/relief/2/5/5.png").status_code, 422)
                self.assertTrue(
                    client.get(
                        "/analyses/" + output["id"] + "/view?w=20&s=49&e=21&n=50&z=16"
                    ).json()
                )

    def test_blocking(self):
        with worker.execution_slot() as first, worker.execution_slot() as second:
            self.assertTrue(first)
            self.assertFalse(second)

    def test_plan_coordinates(self):
        with patch.object(c.e, "query", side_effect=AssertionError):
            args = self.parser.parse_args(
                ["plan", "Tuchow", "--promien", "10", "--drogi", "wszystkie"]
            )
            plan = widoki.execute(args)
            self.assertEqual(plan["area"]["radius"], 10000)
            self.assertEqual(plan["kinds"], ["roads"])
            self.assertEqual(len(app.areas()), 1)
            self.assertFalse(network.matches({"highway": "proposed"}, "roads"))
            self.assertTrue(network.matches({"highway": "cycleway"}, "roads"))
            with self.assertRaises(ValueError):
                widoki.execute(
                    self.parser.parse_args(["plan", "Nieznane", "--promien", "10"])
                )
