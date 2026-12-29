import gzip, hashlib, json, math, sqlite3, tempfile, time
from pathlib import Path
from types import SimpleNamespace
import pyproj
import shapely as s
import engine as e
import hybrid
from network import VERSION, KINDS, matches, statement

import os, shutil

ROOT = Path(os.environ.get("WIDOKI_DATA", ".scenic-web"))
FWD = pyproj.Transformer.from_crs(4326, 2180, always_xy=True)
REV = pyproj.Transformer.from_crs(2180, 4326, always_xy=True)
SIZE = 10000

from contextlib import contextmanager


@contextmanager
def db():
    ROOT.mkdir(exist_ok=True)
    c = sqlite3.connect(ROOT / "catalog.sqlite", timeout=30)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


def init():
    with db() as c:
        c.executescript("""
        pragma journal_mode=WAL;
        create table if not exists sources(id primary key,bounds,sha,path,size,created,origin,items);
        create table if not exists areas(id primary key,data);
        create table if not exists jobs(id primary key,kind,state,request,stage,done,total,error,stop,created,summary);
        create table if not exists sample_sets(id primary key,path,sha);
        create table if not exists scores(id primary key,data);
        create table if not exists tiles(id,z,x,y,data blob,primary key(id,z,x,y));
        create table if not exists rankings(id,count,gap,data,primary key(id,count,gap));
        create table if not exists results(id primary key,meta);
        """)


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def checksum(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def shape(a):
    g = s.transform(s.geometry.shape(a["geometry"]), FWD.transform, interleaved=False)
    return g.buffer(a["radius"], quad_segs=128) if g.geom_type == "Point" else g


def grid(g):
    x, y, X, Y = g.bounds
    for i in range(math.floor(x / SIZE), math.ceil(X / SIZE)):
        for j in range(math.floor(y / SIZE), math.ceil(Y / SIZE)):
            if g.intersects(s.box(i * SIZE, j * SIZE, (i + 1) * SIZE, (j + 1) * SIZE)):
                yield i, j


def bounds(i, j, pad=0):
    return REV.transform_bounds(
        i * SIZE - pad, j * SIZE - pad, (i + 1) * SIZE + pad, (j + 1) * SIZE + pad
    )


def dependencies(i, j, r, local=False):
    for x in range(i - 1, i + 2):
        for y in range(j - 1, j + 2):
            yield "obs", x, y
    if local and r == 5:
        return
    x, y, X, Y = bounds(i, j, r * 1000 + 150)
    for u in range(math.floor(x), math.ceil(X)):
        for v in range(math.floor(y), math.ceil(Y)):
            yield "dem", u, v


def key(k, i, j):
    if k in hybrid.RES:
        return f"pl1-{k}-{i}-{j}"
    return f"{'glo30' if k == 'dem' else VERSION}-{k}-{i}-{j}"


def plan(req, verify=True):
    needs = {}
    local = req.get("model") == "hybrid"
    for area in req["areas"]:
        geom = shape(area)
        if local:
            for a, b in hybrid.cells(geom):
                for k, x, y in hybrid.units(a, b):
                    needs[key(k, x, y)] = [k, x, y]
        for i, j in grid(geom):
            for k, x, y in [
                *((k, i, j) for k in req["kinds"]),
                *dependencies(i, j, req["range_km"], local),
            ]:
                needs[key(k, x, y)] = [k, x, y]
    with db() as c:
        stored = {r["id"]: dict(r) for r in c.execute("select * from sources")}
    rows = []
    for id, (k, i, j) in needs.items():
        if k == "dem" and req.get("model") == "srtm":
            id = f"srtmgl1-{i}-{j}"
        rec = stored.get(id, {})
        if not rec and k in KINDS and k != "roads" and not req.get("refresh"):
            broad = stored.get(key("roads", i, j))
            if broad:
                rec = dict(broad, via=broad["id"])
        if local and k == "dem" and not rec:
            alt = "skadi-" + id
            if alt in stored:
                id = alt
                rec = stored[id]
        state = "missing"
        if rec:
            p = ROOT / rec["path"]
            state = (
                "ready"
                if p.exists()
                and p.stat().st_size == rec["size"]
                and (not verify or checksum(p) == rec["sha"])
                else "repair"
            )
        rows.append(
            dict(
                **{
                    **rec,
                    "id": id,
                    "bounds": [i, j, i + 1, j + 1]
                    if k == "dem"
                    else REV.transform_bounds(*hybrid.bounds(k, i, j))
                    if k in hybrid.RES
                    else bounds(i, j),
                },
                state=state,
                fallback=local and k == "dem",
                unit=[k, i, j],
            )
        )
    return rows


def normalize(raw, k):
    routes = {}
    for w in raw:
        if w["type"] == "relation" and k != "obs":
            t = w["tags"]
            for m in w["members"]:
                if m["type"] == "way" and m.get("role") not in ("stop", "platform"):
                    routes.setdefault(m["ref"], {})[w["id"]] = [
                        e.route_name(t, w["id"]),
                        t.get("colour", t.get("osmc:symbol", "").split(":")[0]),
                    ]

    def points(w):
        return [FWD.transform(p["lon"], p["lat"]) for p in w["geometry"]]

    result = {}
    for w in raw:
        id = w["id"]
        t = w["tags"]
        if k != "obs":
            if w["type"] != "way":
                continue
            t = dict(t, routes=routes.get(id, {}))
            if matches(t, k) or (
                k == "roads" and t.get("highway") and t.get("area") != "yes"
            ):
                result[id] = [t, s.LineString(points(w)).wkb_hex]
        else:
            if w["type"] == "way":
                pts = points(w)
                if len(pts) < 4 or pts[0] != pts[-1]:
                    continue
                g = s.Polygon(pts)
            else:
                rings = [[], []]
                for m in w["members"]:
                    if m["type"] == "way":
                        rings[int(m.get("role") == "inner")].append(
                            s.LineString(points(m))
                        )
                g = e.obstacle_polygon(rings)
            if not g.is_empty:
                result[w["type"] + str(id)] = [
                    8 if "building" in t else 10,
                    s.make_valid(g).wkb_hex,
                ]
    return result


def download(row, *, on_retry=None):
    k, i, j = row["unit"]
    id = row["id"]
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        tmp = Path(folder)
        if k in hybrid.RES:
            path, origin = hybrid.terrain(ROOT, row, tmp)
            count = 1
        elif k == "dem" and id.startswith("srtmgl1-"):
            path = tmp / "data.tif"
            origin = hybrid.srtm(ROOT, i, j, path)
            count = 1
        elif k == "dem":
            id = key(k, i, j)
            code = f"Copernicus_DSM_COG_10_N{j:02}_00_E{i:03}_00_DEM"
            origin = f"https://copernicus-dem-30m.s3.amazonaws.com/{code}/{code}.tif"
            path = tmp / "data.tif"
            legacy = Path(".scenic-cache") / f"N{j:02}_00_E{i:03}.tif"
            local = ROOT / "import" / (code + ".tif")
            if local.is_file():
                shutil.copyfile(local, path)
                origin = "file:///import/" + local.name
            elif legacy.is_file() and row.get("state") == "missing":
                shutil.copyfile(legacy, path)
                origin = "file:///cli/" + legacy.name
            else:
                try:
                    e.fetch(origin, path)
                except RuntimeError as err:
                    if not row.get("fallback"):
                        raise
                    try:
                        origin = hybrid.skadi(ROOT, i, j, path)
                    except (RuntimeError, OSError, ValueError) as backup:
                        raise ValueError(f"{err}. Skadi: {backup}") from backup
                    id = "skadi-" + id
            with e.rio.open(path) as src:
                if (
                    src.crs.to_epsg() != 4326
                    or abs(src.bounds.left - i) > 0.002
                    or abs(src.bounds.bottom - j) > 0.002
                    or abs(src.bounds.right - i - 1) > 0.002
                    or abs(src.bounds.top - j - 1) > 0.002
                ):
                    raise ValueError("Nieprawidłowy DEM")
                src.read(1)
            count = 1
        else:
            x, y, X, Y = row["bounds"]
            origin = "https://overpass-api.de/api/interpreter"
            raw = e.query(
                SimpleNamespace(cache=tmp, overpass=origin, on_retry=on_retry),
                statement(k, f"({y},{x},{Y},{X})"),
            )
            archive = tmp / "source.gz"
            archive.write_bytes(
                gzip.compress(json.dumps(raw, sort_keys=True).encode(), mtime=0)
            )
            archive.replace(ROOT / ("raw-" + id + "-" + checksum(archive) + ".gz"))
            items = normalize(raw, k)
            count = len(items)
            path = tmp / "data.gz"
            path.write_bytes(
                gzip.compress(json.dumps(items, sort_keys=True).encode(), mtime=0)
            )
        sha = checksum(path)
        dest = ROOT / (id + "-" + sha + path.suffix)
        path.replace(dest)
        with db() as c:
            c.execute(
                "insert or replace into sources values(?,?,?,?,?,?,?,?)",
                (
                    id,
                    json.dumps(row["bounds"]),
                    sha,
                    dest.name,
                    dest.stat().st_size,
                    time.time(),
                    origin,
                    count,
                ),
            )


def load(row):
    return json.loads(gzip.decompress((ROOT / row["path"]).read_bytes()))


def samples(req, rows, save=False):
    key = digest(
        [
            "samples-1",
            req["areas"],
            req["step"],
            req["asphalt_only"],
            sorted((r["id"], r["sha"]) for r in rows if r["unit"][0] in req["kinds"]),
        ]
    )
    with db() as conn:
        old = conn.execute(
            "select path,sha from sample_sets where id=?", (key,)
        ).fetchone()
    if old:
        path = ROOT / old["path"]
        if path.is_file() and checksum(path) == old["sha"]:
            with gzip.open(path, "rt", encoding="utf8") as f:
                tags = {}
                for line in f:
                    p = json.loads(line)
                    if "tags" in p:
                        tags[p["way"]] = p["tags"]
                    else:
                        p["tags"] = tags[p["way"]]
                    yield p
            return
    if not save:
        yield from generate_samples(req, rows)
        return
    dest = ROOT / ("samples-" + key + ".gz")
    tmp = dest.with_suffix(".part")
    seen = set()
    with gzip.open(tmp, "wt", encoding="utf8", compresslevel=2) as f:
        for p in generate_samples(req, rows):
            record = p.copy()
            if p["way"] in seen:
                record.pop("tags")
            seen.add(p["way"])
            print(json.dumps(record), file=f)
            yield p
    sha = checksum(tmp)
    tmp.replace(dest)
    with db() as conn:
        conn.execute(
            "insert or replace into sample_sets values(?,?,?)", (key, dest.name, sha)
        )


def generate_samples(req, rows):
    region = s.union_all([shape(a) for a in req["areas"]])
    ways = {}
    for row in rows:
        if row["unit"][0] in req["kinds"]:
            kind = row["unit"][0]
            ways.update(
                (wid, data) for wid, data in load(row).items() if matches(data[0], kind)
            )
    step = req["step"]
    for wid, (tags, wkb) in ways.items():
        if req["asphalt_only"] and tags.get("surface") != "asphalt":
            continue
        line = s.from_wkb(wkb)
        if not region.intersects(line):
            continue
        version = digest(wkb)
        for part in s.get_parts(line.intersection(region)):
            if not part.length:
                continue
            start = line.project(s.Point(part.coords[0]))
            if (
                start + part.length > line.length + 0.001
                or line.interpolate(start + part.length).distance(
                    s.Point(part.coords[-1])
                )
                > 0.01
            ):
                start = (
                    line.project(part.interpolate(part.length / 2)) - part.length / 2
                )
            end = start + part.length
            for n in range(math.floor(start / step), math.ceil(end / step)):
                a, b = max(start, n * step), min(end, (n + 1) * step)
                if b - a < 0.0001:
                    continue
                d = (a + b) / 2
                x, y = line.interpolate(d).coords[0]
                yield dict(
                    way=wid,
                    version=version,
                    d=d,
                    x=x,
                    y=y,
                    length=b - a,
                    tags=tags,
                    coords=[
                        REV.transform(*line.interpolate(v).coords[0]) for v in (a, b)
                    ],
                )
