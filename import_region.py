"""Load full OSM cells from verified regional extracts, including cross-border cells."""

import collections
import gzip
import json
import time

import numpy as np
import osmium as o
import shapely as s

import catalog as c
from malopolska import plan, sources

src = c.ROOT / "import"


def footprint(path):
    rings = []
    for line in path.read_text().splitlines()[1:]:
        if line.startswith("END"):
            continue
        coords = line.split()
        if len(coords) == 1:
            rings.append([])
        elif coords:
            rings[-1].append(tuple(map(float, coords)))
    return s.union_all([s.Polygon(r).buffer(0) for r in rings])


def save(row, data, url):
    name = row["id"]
    tmp = c.ROOT / (name + ".pbf.part")
    tmp.write_bytes(
        gzip.compress(
            json.dumps(data, sort_keys=True).encode(), compresslevel=2, mtime=0
        )
    )
    sha = c.checksum(tmp)
    path = c.ROOT / (name + "-" + sha + ".gz")
    tmp.replace(path)
    with c.db() as db:
        db.execute(
            "insert or ignore into sources values(?,?,?,?,?,?,?,?)",
            (
                name,
                json.dumps(row["bounds"]),
                sha,
                path.name,
                path.stat().st_size,
                time.time(),
                url,
                len(data),
            ),
        )


def convert(path, rows):
    print(time.ctime(), path, len(rows))
    routes = collections.defaultdict(dict)
    for rel in o.FileProcessor(str(path), o.osm.RELATION).with_filter(
        o.filter.KeyFilter("route")
    ):
        t = rel.tags
        if t.get("type") == "route" and t.get("route") in ("hiking", "foot"):
            data = [
                c.e.route_name(t, rel.id),
                t.get("colour", t.get("osmc:symbol", "").split(":")[0]),
            ]
            for m in rel.members:
                if m.type == "w" and m.role not in ("stop", "platform"):
                    routes[m.ref][rel.id] = data
    fac = o.geom.WKBFactory()
    dest = [{} for r in rows]
    indices = {
        k: s.STRtree([s.box(*r["bounds"]) if r["unit"][0] == k else None for r in rows])
        for k in ("roads", "obs")
    }
    batch = []
    invalid_relations = {}
    invalid_ways = {}

    def flush():
        if not batch:
            return
        geoms = s.from_wkb([b[3] for b in batch])
        for kind, index in indices.items():
            left, right = index.query(geoms)
            keep = np.array([b[0] == kind for b in batch])[left]
            left, right = left[keep], right[keep]
            unique, rev = np.unique(left, return_inverse=True)
            if not len(unique):
                continue
            local = s.transform(geoms[unique], c.FWD.transform, interleaved=False)
            if kind == "obs":
                invalid = ~s.is_valid(local)
                if invalid.any():
                    local[invalid] = s.make_valid(local[invalid])
            encoded = s.to_wkb(local, hex=True)
            for i, j, n in zip(left, right, rev):
                _, key, tag, _ = batch[i]
                dest[j][key] = [tag, encoded[n]]
        batch.clear()

    proc = (
        o.FileProcessor(str(path))
        .with_locations()
        .with_areas()
        .with_filter(o.filter.EntityFilter(o.osm.WAY | o.osm.AREA))
        .with_filter(o.filter.KeyFilter("highway", "landuse", "natural", "building"))
    )
    for obj in proc:
        t = obj.tags
        if obj.is_way():
            if "highway" not in t or t.get("area") == "yes" or len(obj.nodes) < 2:
                continue
            wkb = fac.create_linestring(obj, o.geom.use_nodes.ALL)
            batch.append(
                (
                    "roads",
                    str(obj.id),
                    dict(dict(t), routes=routes.get(obj.id, {})),
                    wkb,
                )
            )
        elif obj.is_area():
            b = "building" in t and t["building"] != "no"
            if not b and t.get("landuse") != "forest" and t.get("natural") != "wood":
                continue
            key = ("way" if obj.from_way() else "relation") + str(obj.orig_id())
            try:
                polygon = fac.create_multipolygon(obj)
            except RuntimeError as err:
                invalid = invalid_ways if obj.from_way() else invalid_relations
                invalid[obj.orig_id()] = 8 if b else 10
                print("Repair", err)
                continue
            batch.append(("obs", key, 8 if b else 10, polygon))
        if len(batch) >= 10000:
            flush()
    flush()
    if invalid_relations or invalid_ways:
        members = {}
        for rel in o.FileProcessor(str(path), o.osm.RELATION).with_filter(
            o.filter.IdFilter(list(invalid_relations) or [0])
        ):
            members[rel.id] = [
                (m.ref, int(m.role == "inner")) for m in rel.members if m.type == "w"
            ]
        wanted = list(
            set(invalid_ways) | {ref for seq in members.values() for ref, role in seq}
        )
        lines = {}
        for w in (
            o.FileProcessor(str(path))
            .with_locations()
            .with_filter(o.filter.EntityFilter(o.osm.WAY))
            .with_filter(o.filter.IdFilter(wanted))
        ):
            if len(w.nodes) > 1:
                lines[w.id] = s.from_wkb(fac.create_linestring(w, o.geom.use_nodes.ALL))
        for wid, height in invalid_ways.items():
            line = lines[wid]
            print("Repair way", wid, line.bounds)
            if line.is_closed and len(line.coords) >= 4:
                poly = s.make_valid(s.Polygon(line.coords))
                if poly.area > 0:
                    batch.append(("obs", "way" + str(wid), height, poly.wkb_hex))
        for rid, seq in members.items():
            rings = [[], []]
            for ref, role in seq:
                if ref in lines:
                    rings[role].append(lines[ref])
            poly = c.e.obstacle_polygon(rings)
            print("Repaired area", rid, poly.bounds)
            if not poly.is_empty:
                batch.append(
                    ("obs", "relation" + str(rid), invalid_relations[rid], poly.wkb_hex)
                )
        flush()
    return dest


def run():
    areas = {f.stem: footprint(f) for f in src.glob("*.poly")}
    rows = sources(list(plan()))
    needs = {}
    tmp = c.ROOT / "regional-parts"
    tmp.mkdir(exist_ok=True)
    for r in rows:
        box = s.box(*r["bounds"])
        matches = [name for name, g in areas.items() if g.covers(box)]
        if matches:
            matches = matches[:1]
        else:
            matches = [name for name, g in areas.items() if g.intersects(box)]
            if not s.union_all([areas[name] for name in matches]).covers(box):
                raise ValueError(f"Brak pełnego wycinka {r['id']}")
        needs[r["id"]] = matches

    def piece(r, name):
        return tmp / (r["id"] + "-" + name + "-261228.json.gz")

    for name in [
        "malopolskie",
        "slaskie",
        "swietokrzyskie",
        "slovakia",
        "podkarpackie",
    ]:
        pending = [
            r for r in rows if name in needs[r["id"]] and not piece(r, name).exists()
        ]
        if pending:
            path = src / (name + "-261228.osm.pbf")
            if not path.exists():
                raise FileNotFoundError(path)
            pieces = convert(path, pending)
            for r, data in zip(pending, pieces):
                target = piece(r, name)
                t = target.with_suffix(".part")
                with gzip.open(t, "wt", encoding="utf8", compresslevel=1) as out:
                    json.dump(data, out)
                t.replace(target)
            del pieces, data
        for r in rows.copy():
            names = needs[r["id"]]
            if not all(piece(r, n).exists() for n in names):
                continue
            data = {}
            for n in names:
                with gzip.open(piece(r, n), "rt", encoding="utf8") as f:
                    for key, v in json.load(f).items():
                        if r["unit"][0] == "roads" and key in data:
                            v[0]["routes"].update(data[key][0]["routes"])
                        data[key] = v
            if not data:
                raise ValueError(r["id"])
            urls = []
            for n in names:
                prefix = "" if n == "slovakia" else "poland/"
                urls.append(
                    f"https://download.geofabrik.de/europe/{prefix}{n}/{n}-261228.osm.pbf"
                )
            save(r, data, " ".join(urls))
            rows.remove(r)
            print(time.ctime(), r["id"], len(data), "remaining", len(rows))
    assert not rows


if __name__ == "__main__":
    run()
