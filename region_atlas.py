"""Build exact, resumable atlas blocks for uncovered parts of a PRG province."""

import json
import time
from types import SimpleNamespace

import numpy as np
import shapely as s

import catalog as c
import merged
import network
import worker
from malopolska import boundary, plan


def samples(region, roads, step):
    ways = []
    versions = {}
    geoms = []
    spans = []
    indices = []
    s.prepare(region)
    for wid, (tags, wkb) in roads.items():
        if not network.matches(tags, "roads"):
            continue
        line = s.from_wkb(wkb)
        if not region.intersects(line):
            continue
        geom = line if region.contains(line) else region.intersection(line)
        for part in s.get_parts(geom):
            length = part.length
            if length < 0.0001:
                continue
            start = line.project(s.Point(part.coords[0]))
            if (
                start + length > line.length + 0.001
                or line.interpolate(start + length).distance(s.Point(part.coords[-1]))
                > 0.01
            ):
                start = line.project(part.interpolate(length / 2)) - length / 2
            if wid not in versions:
                versions[wid] = c.digest(wkb)
                ways.append([wid, tags])
                geoms.append(line)
            end = start + length
            for n in range(int(np.floor(start / step)), int(np.ceil(end / step))):
                a, b = max(start, n * step), min(end, (n + 1) * step)
                if b - a >= 0.0001:
                    spans.append((a, b))
                    indices.append(len(ways) - 1)
    intervals = np.array(spans, dtype="d").reshape(-1, 2)
    keys = np.array(indices, dtype="i4")
    coords = np.empty((len(keys), 6), "d")
    geoms = np.asarray(geoms, dtype=object)
    for start in range(0, len(keys), 50000):
        sl = slice(start, start + 50000)
        lines = geoms[keys[sl]]
        d = intervals[sl]
        for k, pos in enumerate((d[:, 0], d[:, 1], d.mean(axis=1))):
            coords[sl, 2 * k : 2 * k + 2] = s.get_coordinates(
                s.line_interpolate_point(lines, pos)
            )
    return ways, versions, keys, intervals, coords


def compute(path, i, j, part, req, rows):
    index = worker.source_index(rows)
    roads = c.load(index[c.key("roads", i, j)])
    ways, versions, keys, intervals, coords = samples(part, roads, req["step"])
    n = len(keys)
    print(time.ctime(), i, j, "samples", n, flush=True)
    data = np.zeros((n, 11), "<i4")
    f = data.view("<f4")
    values = np.empty((n, 17), "d")
    if n:
        x, y = c.REV.transform(coords[:, 0::2].ravel(), coords[:, 1::2].ravel())
        data[:, 0:6:2] = np.rint(x * 1e7).reshape(n, 3)
        data[:, 1:6:2] = np.rint(y * 1e7).reshape(n, 3)
        q = np.ascontiguousarray(
            coords[:, 4:] - np.array([(i + 0.5) * c.SIZE, (j + 0.5) * c.SIZE])
        )
        h, obs, areas, span = worker.matrices(i, j, req, index)
        cls, inside = c.e.classify(SimpleNamespace(span=span), q, areas)
        rays = c.e.make_rays(req["range_km"], req["directions"])
        c.e.set_num_threads(req["threads"])
        for lo in range(0, n, 10000):
            sl = slice(lo, lo + 10000)
            values[sl] = c.e.visibility(q[sl], h, obs, rays, req["observer"])
        assert np.isfinite(values).all() and (abs(q) <= 5000.001).all()
        f[:, 6:9] = values[:, :3]
        f[:, 9] = intervals[:, 1] - intervals[:, 0]
        data[:, 10] = keys * 8 + cls * 2 + inside
    tmp = path.with_suffix(".part")
    with tmp.open("wb") as out:
        np.savez(
            out,
            data=data,
            intervals=intervals,
            values=values,
            versions=json.dumps(versions).encode(),
            ways=json.dumps(ways, ensure_ascii=False).encode(),
            region=part.wkb,
        )
    with np.load(tmp, allow_pickle=False) as z:
        assert np.array_equal(data, z["data"]) and len(z["values"]) == n
    tmp.replace(path)
    return dict(
        name=path.name,
        sha=c.checksum(path),
        samples=n,
        km=f[:, 9].sum(dtype=float) / 1000,
        sources={r["id"]: r["sha"] for r in rows},
    )


def atomic(path, obj):
    tmp = path.with_suffix(".part")
    tmp.write_text(json.dumps(obj), encoding="utf8")
    tmp.replace(path)


def run(watch):
    requests = list(plan())
    remaining = {(i, j): (part, req) for i, j, part, req in requests}
    done = []
    while remaining:
        before = len(remaining)
        for (i, j), (part, req) in list(remaining.items()):
            rows = c.plan(req, verify=False)
            if any(r["state"] != "ready" for r in rows):
                continue
            rows = c.plan(req)
            if any(r["state"] != "ready" for r in rows):
                continue
            key = c.digest(["province-v1", part.wkb_hex, worker.signature(req, rows)])
            path = c.ROOT / f"province-{i}-{j}-{key}.npz"
            stamp = path.with_suffix(".json")
            if (
                stamp.exists()
                and path.exists()
                and (meta := json.loads(stamp.read_bytes()))["sha"] == c.checksum(path)
            ):
                pass
            else:
                meta = compute(path, i, j, part, req, rows)
                atomic(stamp, meta)
            done.append(meta)
            del remaining[i, j]
            print(
                time.ctime(),
                len(done),
                "/",
                len(requests),
                i,
                j,
                meta["samples"],
                round(meta["km"], 2),
                "km",
                flush=True,
            )
        if len(remaining) == before:
            if not watch:
                break
            time.sleep(20)
    if remaining:
        print("Missing", len(remaining))
        return
    base = merged.members()
    target = boundary()
    coverage = s.union_all(
        [
            c.shape(a)
            for r in base
            if r["config"]["kinds"] == ["roads"] and not r["config"]["asphalt_only"]
            for a in r["config"]["areas"]
        ]
        + [part for _, _, part, _ in requests]
    )
    gap = target.difference(coverage).area
    print("Remaining m2", gap)
    if gap > 1:
        raise RuntimeError("Uncovered area")
    bounds = c.REV.transform_bounds(*target.bounds)
    area = dict(
        name="Małopolska", geometry=s.geometry.mapping(s.box(*bounds)), radius=1000
    )
    atomic(
        c.ROOT / "malopolska-index.json",
        dict(area=area, base=[r["id"] for r in base], blocks=done, gap=gap),
    )
    print("Complete", sum(x["samples"] for x in done), sum(x["km"] for x in done))


if __name__ == "__main__":
    import sys

    run("--watch" in sys.argv)
