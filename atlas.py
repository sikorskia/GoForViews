"""Read-only map of published analyses. Only display indexes are derived here."""

import base64
import json
import math
import os
import threading
from array import array
from functools import lru_cache
from tempfile import NamedTemporaryFile

import numpy as np
from fastapi import HTTPException, Response

import app
import catalog as c
import merged
import road_types

build_lock = threading.Lock()


def index_path(id):
    app.result(id)
    src = c.ROOT / (id + ".sqlite")
    return c.ROOT / f"atlas-v2-{id}-{src.stat().st_mtime_ns}.npz"


def prepare(id):
    path = index_path(id)
    with build_lock:
        if path.exists():
            return path
        # Preserve source order so adjacent samples of a way can be drawn together.
        intervals = array("d")
        versions = {}

        def samples():
            for p in app.points(id):
                versions[p["way"]] = p["version"]
                intervals.extend((p["d"] - p["length"] / 2, p["d"] + p["length"] / 2))
                yield p

        layer = app.pack(samples())
        data = np.frombuffer(base64.b64decode(layer["data"]), dtype="<i4").reshape(
            -1, 11
        )
        with NamedTemporaryFile(dir=c.ROOT, delete=False) as out:
            np.savez(
                out,
                data=data,
                intervals=np.frombuffer(intervals, dtype="d").reshape(-1, 2),
                versions=json.dumps(versions).encode(),
                ways=json.dumps(layer["ways"], ensure_ascii=False).encode(),
            )
        os.replace(out.name, path)
    return path


GROUPS = {
    "local": "residential living_street unclassified",
    "walk": "footway path steps pedestrian",
    "main": "motorway trunk primary secondary tertiary",
    "street": "motorway motorway_link trunk trunk_link primary primary_link secondary secondary_link tertiary tertiary_link unclassified residential living_street service road busway",
}


class Layer:
    def __init__(self, path):
        with np.load(path, allow_pickle=False) as z:
            self.a = np.asfortranarray(z["data"])
            self.ways = json.loads(z["ways"].item())
        a = self.a
        self.f = a.view("<f4")
        self.way = a[:, 10] >> 3
        tags = [t for _, t in self.ways]
        self.categories = np.empty(len(tags), dtype="u1")
        for i, t in enumerate(tags):
            category, estimated = road_types.classify(t)
            self.categories[i] = list(road_types.LABELS).index(category)
            t["road_class"] = road_types.LABELS[category] + (
                " (szacunek)" if estimated else ""
            )
        self.names = [
            "\n".join(
                str(s)
                for s in [
                    t.get("name"),
                    t.get("name:pl"),
                    t.get("ref"),
                    t.get("unsigned_ref"),
                    *(r[0] for r in t["routes"].values()),
                ]
                if s
            ).lower()
            for t in tags
        ]
        self.groups = {
            key: np.array([t["highway"] in types.split() for t in tags], bool)
            for key, types in GROUPS.items()
        }
        for key in ["track", "cycleway", "service"]:
            self.groups[key] = np.array([t["highway"] == key for t in tags], bool)
        self.groups["trail"] = np.array([bool(t["routes"]) for t in tags], bool)
        self.groups["asphalt"] = np.array(
            [t.get("surface") == "asphalt" for t in tags], bool
        )
        self.asphalt = self.groups["asphalt"][self.way]
        self.style = np.where(
            self.asphalt, 2, self.groups["street"][self.way].astype(np.int32)
        )
        # An index of 256-sample blocks avoids walking the entire area on zoom.
        self.blocks = np.arange(0, len(a), 256)
        self.bounds = [
            fn.reduceat(fn(a[:, i], a[:, i + 2]), self.blocks)
            for fn in (np.minimum, np.maximum)
            for i in (0, 1)
        ]
        self.extent = tuple(
            fn(values)
            for fn, values in zip((np.min, np.min, np.max, np.max), self.bounds)
        )

    def subset(self, w, s, e, n):
        left, bottom, right, top = self.extent
        if w <= left and s <= bottom and e >= right and n >= top:
            return np.arange(len(self.a), dtype=np.int32)
        x, y, X, Y = self.bounds
        blocks = self.blocks[(x <= e) & (y <= n) & (X >= w) & (Y >= s)]
        if len(blocks) == len(x):
            ids = np.arange(len(self.a), dtype=np.int32)
        else:
            ids = (blocks[:, None] + np.arange(256)).ravel()
            ids = ids[ids < len(self.a)]
        a = self.a
        return ids[
            ((a[ids, 0] <= e) | (a[ids, 2] <= e))
            & ((a[ids, 1] <= n) | (a[ids, 3] <= n))
            & ((a[ids, 0] >= w) | (a[ids, 2] >= w))
            & ((a[ids, 1] >= s) | (a[ids, 3] >= s))
        ]

    def filter(
        self, ids, kind, wood, low, wide, search, categories=None, asphalt=False
    ):
        if asphalt:
            ids = ids[self.asphalt[ids]]
        if categories is not None:
            keys = set(categories.split(",")) if categories else set()
            if not keys.issubset(road_types.LABELS):
                raise HTTPException(422, "Nieznana kategoria drogi")
            allowed = np.array([k in keys for k in road_types.LABELS])
            ids = ids[allowed[self.categories[self.way[ids]]]]
        if kind:
            if kind not in self.groups:
                raise HTTPException(422, "Nieznany rodzaj drogi")
            ids = ids[self.groups[kind][self.way[ids]]]
        if search:
            needle = search.strip().lower()
            allowed = np.array([needle in name for name in self.names], bool)
            ids = ids[allowed[self.way[ids]]]
        if wood:
            flags = self.a[ids, 10]
            if wood in ("in", "out"):
                ids = ids[(flags & 1) == int(wood == "in")]
            elif wood in ("0", "1", "2"):
                ids = ids[((flags >> 1) & 3) == int(wood)]
            else:
                raise HTTPException(422)
        if low or wide:
            ids = ids[(self.f[ids, 6] >= low) & (self.f[ids, 7] >= wide)]
        return ids

    def row(self, i):
        if i < 0 or i >= len(self.a):
            raise HTTPException(404)
        a = self.a[i]
        score = (
            self.f[i, 6:9].tolist() + [0] * 8 + [int((a[10] >> 1) & 3), bool(a[10] & 1)]
        )
        return [
            (a[:2] / 1e7).tolist(),
            (a[2:4] / 1e7).tolist(),
            score,
            *self.ways[self.way[i]],
            float(self.f[i, 9]),
            (a[4:6] / 1e7).tolist(),
        ]


@lru_cache(maxsize=3)
def read_layer(path):
    return Layer(path)


def layer(id):
    if id == "merged":
        members = merged.members()
        paths = [prepare(r["id"]) for r in members]
        province = merged.province_index(members)
        if province:
            paths.extend(c.ROOT / b["name"] for b in province["blocks"] if b["samples"])
        if not paths:
            raise HTTPException(404)
        return read_layer(merged.build(paths))
    return read_layer(prepare(id))


def overview():
    members = merged.members()
    d = layer("merged")
    config = members[0]["config"].copy()
    areas = {}
    for r in members:
        for a in r["config"]["areas"]:
            key = c.digest(a["geometry"])
            if key not in areas or a.get("radius", 0) > areas[key].get("radius", 0):
                areas[key] = a
    province = merged.province_index(members)
    if province:
        areas["malopolska"] = province["area"]
        names = c.ROOT / "malopolska-names.json"
        if names.exists():
            config["towns"] = [
                [lat, lon, name]
                for lat, lon, name, kind in json.loads(names.read_bytes())
                if kind in ("town", "city")
            ]
    config["areas"] = list(areas.values())
    return dict(
        id="merged",
        km=float(d.f[:, 9].sum(dtype=float)) / 1000,
        samples=len(d.a),
        config=config,
        categories=road_types.LABELS,
        default_categories=road_types.DEFAULT,
        sources=[r["id"] for r in members],
    )


if __name__ == "__main__":
    for r in app.results():
        print(prepare(r["id"]), flush=True)


def detail(id: str, sample: int):
    return layer(id).row(sample)


def ranking(data, ids, count, gap):
    if not count or not len(ids):
        return []
    order = ids[np.argsort(-data.f[ids, 6], kind="stable")]
    coords = data.a[order, 4:6] / 1e7
    lat = np.radians(coords[:, 1])
    lon = np.radians(coords[:, 0])
    positions = (
        np.column_stack(
            (np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat))
        )
        * 6371000
    )
    chosen = []
    keep = np.ones(len(order), bool)
    for i, point in enumerate(positions):
        if not keep[i]:
            continue
        chosen.append(data.row(order[i]))
        if len(chosen) >= count:
            break
        delta = positions - point
        keep &= np.einsum("ij,ij->i", delta, delta) >= gap**2
    return chosen


def viewport(
    id: str,
    w: float,
    s: float,
    e: float,
    n: float,
    z: int,
    kind: str = "",
    wood: str = "",
    low: int = 0,
    wide: int = 0,
    search: str = "",
    top: int = 0,
    gap: int = 1400,
    whole: bool = False,
    heat: int = 0,
    categories: str | None = None,
    asphalt: bool = False,
    padding: int = 0,
):
    if not (
        -180 <= w < e <= 180
        and -90 <= s < n <= 90
        and 0 <= z <= 20
        and 0 <= padding <= 192
        and 0 <= top <= 100
        and 1 <= gap <= 50000
        and (heat == 0 or 50 <= heat <= 1000)
        and len(search) <= 256
    ):
        raise HTTPException(422)
    d = layer(id)
    a, f = d.a, d.f
    ids = d.subset(w * 1e7, s * 1e7, e * 1e7, n * 1e7)
    asphalt_ids = d.filter(ids, "", "", 0, 0, "", categories, True)
    meta = dict(
        total=float(f[ids, 9].sum(dtype=float)),
        asphalt=float(f[asphalt_ids, 9].sum(dtype=float)),
    )
    if asphalt:
        ids = d.filter(asphalt_ids, kind, wood, low, wide, search)
    else:
        ids = d.filter(ids, kind, wood, low, wide, search, categories)
    meta.update(count=len(ids), length=float(f[ids, 9].sum(dtype=float)))
    if top:
        meta["top"] = ranking(d, np.arange(len(a)) if whole else ids, top, gap)
    if heat and len(ids):
        x, y = c.FWD.transform(a[ids, 4] / 1e7, a[ids, 5] / 1e7)
        keys = np.floor(x / heat).astype("i8") * 10000000 + np.floor(y / heat).astype(
            "i8"
        )
        unique, inverse = np.unique(keys, return_inverse=True)
        lon, lat = c.REV.transform(
            (unique // 10000000 + 0.5) * heat, (unique % 10000000 + 0.5) * heat
        )
        meta["heat"] = np.column_stack(
            (lon, lat, np.bincount(inverse, weights=f[ids, 9]))
        ).tolist()
    # Only the drawing layer extends beyond the viewport. Keep statistics,
    # heat and rankings tied to the exact visible bounds.
    visible_ids = ids
    if padding and z >= 11:
        delta = padding * 360 / (256 * 2**z)

        def shift(lat, degrees):
            y = math.asinh(math.tan(math.radians(lat)))
            return math.degrees(math.atan(math.sinh(y + math.radians(degrees))))

        expanded = d.subset(
            (w - delta) * 1e7,
            shift(s, -delta) * 1e7,
            (e + delta) * 1e7,
            shift(n, delta) * 1e7,
        )
        ids = d.filter(expanded, kind, wood, low, wide, search, categories, asphalt)
    # Filter at full precision first. Never join across a hidden sample or a junction.
    start = end = representative = ids
    if len(ids) > 0 and z < 14:
        left, right = ids[:-1], ids[1:]
        breaks = (
            (right != left + 1)
            | (d.way[left] != d.way[right])
            | (a[left, 2] != a[right, 0])
            | (a[left, 3] != a[right, 1])
        )
        if ids is not visible_ids:
            # Keep edge spans and their representative scores identical to
            # an unbuffered request, even where a way re-enters the view.
            visible = np.zeros(len(ids), dtype=bool)
            visible[np.searchsorted(ids, visible_ids)] = True
            breaks |= visible[1:] != visible[:-1]
        stride = min(64, 2 ** (14 - z))
        cuts = np.r_[0, np.flatnonzero(breaks | (right % stride == 0)) + 1]
        start = ids[cuts]
        end = ids[np.r_[cuts[1:] - 1, len(ids) - 1]]
        # Use the most scenic sample in each displayed span.
        scores = f[ids, 6]
        best = np.maximum.reduceat(scores, cuts)
        representative = ids[
            np.minimum.reduceat(
                np.where(
                    scores == np.repeat(best, np.diff(np.r_[cuts, len(ids)])),
                    np.arange(len(ids)),
                    len(ids),
                ),
                cuts,
            )
        ]
    # Header with exact statistics, followed by fixed-size display records.
    body = np.empty((len(start), 7), dtype="<i4")
    body[:, :2] = a[start, :2]
    body[:, 2:4] = a[end, 2:4]
    body[:, 4] = a[representative, 6]
    body[:, 5] = d.style[representative]
    body[:, 6] = representative
    header = json.dumps(meta, separators=(",", ":")).encode()
    header += b" " * (-len(header) % 4)
    return Response(
        len(header).to_bytes(4, "little") + header + body.tobytes(),
        media_type="application/octet-stream",
    )
