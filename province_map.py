"""Local fallback and town shortcuts from the same cached OSM data."""

import collections
import json
import sys

import osmium as o
import shapely as s

import catalog as c
from local_map import encode_paths
from malopolska import boundary, plan
from region_atlas import atomic


def places():
    province = boundary()
    s.prepare(province)
    labels = []
    path = c.ROOT / "import/malopolskie-261228.osm.pbf"
    for node in o.FileProcessor(str(path), o.osm.NODE).with_filter(
        o.filter.KeyFilter("place")
    ):
        t = node.tags
        kind = t.get("place")
        name = t.get("name:pl") or t.get("name")
        if not name or kind not in {
            "city",
            "town",
            "village",
            "hamlet",
            "suburb",
            "neighbourhood",
            "isolated_dwelling",
        }:
            continue
        if s.contains_xy(province, *c.FWD.transform(node.lon, node.lat)):
            labels.append([node.lat, node.lon, name, kind])
    assert len(labels) > 100 and any(p[2] == "Kraków" for p in labels)
    atomic(c.ROOT / "malopolska-names.json", labels)
    print(len(labels), "labels")


def vectors():
    names = json.loads((c.ROOT / "malopolska-names.json").read_bytes())
    layer = []
    seen = set()
    to_web = c.pyproj.Transformer.from_crs(2180, 3857, always_xy=True)
    for i, j, part, req in plan():
        rows = c.plan(req, verify=False)
        groups = collections.defaultdict(list)
        for row in rows:
            kind, u, v = row["unit"]
            if (i, j) != (u, v) or kind not in ("roads", "obs"):
                continue
            if row["state"] != "ready":
                raise RuntimeError(row["id"])
            for key, (t, wkb) in c.load(row).items():
                if key in seen:
                    continue
                seen.add(key)
                if kind == "obs":
                    style = "forest" if t == 10 else "building"
                else:
                    h = t["highway"]
                    style = (
                        "main"
                        if h
                        in ("primary", "secondary", "motorway", "trunk", "tertiary")
                        else "path"
                        if h in ("path", "track", "footway", "steps", "cycleway")
                        else "street"
                    )
                groups[style].append(wkb)
        for style, wkbs in groups.items():
            items = s.transform(s.from_wkb(wkbs), to_web.transform, interleaved=False)
            encode_paths(layer, style, items)
    print(len(seen), "features")
    atomic(c.ROOT / "malopolska.background.json", dict(vectors=layer, labels=names))


if __name__ == "__main__":
    if "labels" in sys.argv:
        places()
    else:
        vectors()
