import json, math, multiprocessing, sqlite3, time, uuid
import base64, struct
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Literal
import xml.etree.ElementTree as ET
import mapbox_vector_tile
from fastapi import FastAPI, HTTPException, Response, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field, model_validator
import catalog as c
import network, worker
from numba import config


@asynccontextmanager
async def lifespan(app):
    c.init()
    with worker.execution_slot() as acquired:
        if acquired:
            worker.recover()
    proc = multiprocessing.Process(target=worker.run, daemon=True)
    proc.start()
    try:
        yield
    finally:
        proc.terminate()
        proc.join()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
)


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method != "GET" and request.headers.get("origin") not in (
        None,
        "http://" + request.headers["host"],
    ):
        return Response(status_code=403)
    return await call_next(request)


@app.get("/")
def home():
    return FileResponse("web/index.html")


app.mount("/web", StaticFiles(directory="web"))
app.mount("/leaflet", StaticFiles(directory="node_modules/leaflet/dist"))


class Area(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    geometry: dict
    radius: float = Field(default=1000, ge=100, le=40000)

    @model_validator(mode="after")
    def check(self):
        try:
            g = c.s.geometry.shape(self.geometry)
            x, y, X, Y = g.bounds
            if not (
                13 <= x <= X <= 25
                and 48 <= y <= Y <= 56
                and g.is_valid
                and not g.has_z
                and (
                    g.geom_type == "Point"
                    or g.geom_type == "Polygon"
                    and g.equals(g.envelope)
                )
            ):
                raise ValueError
            if (
                max(
                    c.shape(self.model_dump()).bounds[i + 2]
                    - c.shape(self.model_dump()).bounds[i]
                    for i in range(2)
                )
                > 80001
            ):
                raise ValueError
        except Exception:
            raise ValueError("Wybierz koło lub prostokąt w okolicach Polski do 80 km")
        return self


def read(table, id):
    with c.db() as conn:
        r = conn.execute(f"select * from {table} where id=?", (id,)).fetchone()
    if not r:
        raise HTTPException(404, "Brak zasobu")
    return dict(r)


@app.get("/areas")
def areas():
    with c.db() as conn:
        return [
            dict(id=i, **json.loads(d)) for i, d in conn.execute("select * from areas")
        ]


@app.post("/areas")
def create(a: Area):
    id = uuid.uuid4().hex
    with c.db() as conn:
        conn.execute("insert into areas values(?,?)", (id, a.model_dump_json()))
    return dict(id=id, **a.model_dump())


@app.patch("/areas/{id}")
def edit(id: str, a: Area):
    read("areas", id)
    with c.db() as conn:
        conn.execute("update areas set data=? where id=?", (a.model_dump_json(), id))
    return dict(id=id, **a.model_dump())


@app.delete("/areas/{id}")
def delete(id: str):
    with c.db() as conn:
        conn.execute("delete from areas where id=?", (id,))


class Params(BaseModel):
    areas: list[str] = Field(min_length=1, max_length=12)
    kinds: list[str] = Field(default=["trail"], min_length=1, max_length=8)
    asphalt_only: bool = False
    model: Literal["classic", "hybrid", "srtm"] = "classic"
    range_km: int = Field(default=100, ge=5, le=100)
    step: int = Field(default=10, ge=1, le=100)
    directions: Literal[8, 16, 24, 36, 48, 72, 144] = 72
    observer: float = Field(default=1.7, ge=0.1, le=30)
    building: float = Field(default=8, ge=0, le=150)
    forest: float = Field(default=10, ge=0, le=80)
    threads: int = Field(default=1, ge=1, le=config.NUMBA_NUM_THREADS)
    batch: int = Field(default=1000, ge=1, le=10000)
    weights: list[int] = Field(
        default=[30, 25, 15, 10, 10, 10], min_length=6, max_length=6
    )
    refresh: bool = False

    def resolve(self, snapshots=None):
        if min(self.weights) < 0 or max(self.weights) > 100 or not sum(self.weights):
            raise HTTPException(422, "Wagi 0–100, przynajmniej jedna dodatnia")
        if set(self.kinds) - network.KINDS:
            raise HTTPException(422, "Nieznana kategoria")
        return dict(
            self.model_dump(),
            areas=snapshots
            or [json.loads(read("areas", i)["data"]) for i in sorted(set(self.areas))],
            kinds=["roads"] if "roads" in self.kinds else sorted(set(self.kinds)),
        )


@app.post("/coverage/plan")
def plan(p: Params):
    return coverage(p, p.resolve())


def coverage(p, req):
    rows = c.plan(req)
    sig = worker.signature(req, rows)
    with c.db() as conn:
        found = conn.execute("select 1 from results where id=?", (sig,)).fetchone()
    return dict(
        estimate=worker.estimate(req, rows),
        rows=rows,
        missing=sum(r["state"] != "ready" for r in rows),
        existing=sig if found else None,
        dem_buffer=p.range_km * 1000 + 150,
        obstacle_buffer=2000,
        local_tiles=sum(r["unit"][0] in worker.hybrid.RES for r in rows),
        grid_mb=(42 if p.model == "hybrid" else 0)
        + round((2 * (5000 + p.range_km * 1000) / 25 + 9) ** 2 * 4 / 1e6 + 32),
    )


def queue(p, kind):
    return enqueue(p.resolve(), kind)


def enqueue(req, kind, *, direct=False):
    rows = c.plan(req)
    missing = [r["id"] for r in rows if r["state"] != "ready"]
    if kind == "analysis":
        if missing or req["refresh"]:
            raise HTTPException(409, missing or "Najpierw odśwież źródła")
        id = worker.signature(req, rows)
    else:
        if not missing and not req["refresh"]:
            return {"ready": True}
        id = c.digest(["download", req])
    with c.db() as conn:
        conn.execute("begin immediate")
        if (
            kind == "analysis"
            and conn.execute("select 1 from results where id=?", (id,)).fetchone()
            and (c.ROOT / (id + ".sqlite")).is_file()
        ):
            return dict(existing=id)
        if direct:
            conn.execute(
                "insert or replace into jobs values(?,?,'running',?,'',0,0,'',0,?,'{}')",
                (id, kind, json.dumps(req), time.time()),
            )
            return dict(id=id)
        conn.execute(
            """insert into jobs values(?,?,'queued',?,'',0,0,'',0,?,'{}')
        on conflict(id) do update set state='queued',request=excluded.request,stop=0,error='',summary='{}',created=excluded.created where state not in ('running','queued')""",
            (id, kind, json.dumps(req), time.time()),
        )
    return dict(id=id)


@app.post("/downloads")
def downloads(p: Params):
    return queue(p, "download")


@app.post("/analyses")
def start(p: Params):
    return queue(p, "analysis")


@app.get("/jobs")
def jobs():
    with c.db() as conn:
        return [
            job(i)
            for (i,) in conn.execute(
                "select id from jobs order by created desc limit 30"
            )
        ]


@app.get("/jobs/{id}")
def job(id: str):
    r = read("jobs", id)
    return dict(r, summary=json.loads(r["summary"]), request=json.loads(r["request"]))


@app.post("/jobs/{id}/cancel")
def cancel(id: str):
    with c.db() as conn:
        conn.execute(
            "update jobs set stop=1,state=case when state='queued' then 'cancelled' else state end where id=?",
            (id,),
        )
    return job(id)


@app.post("/jobs/{id}/resume")
def resume(id: str):
    with c.db() as conn:
        conn.execute(
            "update jobs set state='queued',stop=0,error='' where id=? and state in ('failed','cancelled','interrupted')",
            (id,),
        )
    return job(id)


@app.get("/analyses")
def results():
    with c.db() as conn:
        return [
            dict(
                json.loads(m), background=(c.ROOT / (id + ".background.json")).is_file()
            )
            for id, m in conn.execute("select id,meta from results order by rowid desc")
        ]


@app.get("/analyses/{id}")
def result(id: str):
    return json.loads(read("results", id)["meta"])


def points(id, bbox=None):
    result(id)
    with closing(
        sqlite3.connect(
            (c.ROOT / (id + ".sqlite")).resolve().as_uri() + "?mode=ro", uri=True
        )
    ) as conn:
        rows = (
            conn.execute(
                "select data from bounds join points using(id) where e>=? and n>=? and w<=? and s<=?",
                bbox,
            )
            if bbox
            else conn.execute("select data from points")
        )
        for (r,) in rows:
            yield json.loads(r)


@app.get("/analyses/{id}/background")
def background(id: str):
    result(id)
    path = c.ROOT / (id + ".background.json")
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="application/json")


@app.get("/analyses/{id}/view")
def view(id: str, w: float, s: float, e: float, n: float, z: int, packed: bool = False):
    if packed:
        return Response(
            json.dumps(pack(points(id, (w, s, e, n))), separators=(",", ":")),
            media_type="application/json",
        )
    return compact(points(id, (w, s, e, n)), z)


def pack(rows, label=""):
    ways = {}
    keys = {}
    packed = bytearray()
    layout = struct.Struct("<6i4fI")
    for p in rows:
        a, b = p["coords"]
        center = c.REV.transform(p["x"], p["y"])
        way = p["way"]
        if way not in keys:
            keys[way] = len(keys)
            ways[way] = [way, p["tags"]]
        v = p["score"]
        packed.extend(
            layout.pack(
                *(round(d * 1e7) for d in (*a, *b, *center)),
                v[0],
                v[1],
                v[2],
                p["length"],
                keys[way] * 8 + v[11] * 2 + int(v[12]),
            )
        )
    payload = dict(
        label=label, ways=list(ways.values()), data=base64.b64encode(packed).decode()
    )
    return payload


def compact(rows, z=20):
    out = []
    prev = None
    for p in rows:
        a, b = p["coords"]
        score = p["score"]
        if (
            z < 14
            and prev
            and prev[1] == a
            and prev[3] == p["way"]
            and prev[2][11] == score[11]
            and abs(prev[2][0] - score[0]) < 3
            and prev[5] < 10 * 2 ** (14 - z)
        ):
            prev[1] = b
            prev[5] += p["length"]
        else:
            prev = [
                a,
                b,
                score,
                p["way"],
                p["tags"],
                p["length"],
                c.REV.transform(p["x"], p["y"]),
            ]
            out.append(prev)
    return out


@app.get("/analyses/{id}/tiles/{z}/{x}/{y}.mvt")
def tile(id: str, z: int, x: int, y: int):
    if not 0 <= z <= 20 or not 0 <= x < 2**z or not 0 <= y < 2**z:
        raise HTTPException(422)

    result(id)
    media = "application/vnd.mapbox-vector-tile"
    with c.db() as conn:
        saved = conn.execute(
            "select data from tiles where id=? and z=? and x=? and y=?", (id, z, x, y)
        ).fetchone()
        if saved:
            return Response(saved[0], media_type=media)

    def corner(i, j):
        return (
            i * 360 / 2**z - 180,
            math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * j / 2**z)))),
        )

    bbox = (*corner(x, y + 1), *corner(x + 1, y))
    tr = c.pyproj.Transformer.from_crs(4326, 3857, always_xy=True)
    features = [
        dict(
            geometry=c.s.LineString([tr.transform(*a), tr.transform(*b)]),
            properties=dict(
                score=v[0],
                panorama=v[1],
                forest=v[11],
                inside=v[12],
                way=wid,
                tags=json.dumps(tags),
            ),
        )
        for a, b, v, wid, tags, _, center in compact(points(id, bbox), z)
    ]
    data = mapbox_vector_tile.encode(
        dict(name="roads", features=features),
        default_options=dict(quantize_bounds=tr.transform_bounds(*bbox)),
    )
    with c.db() as conn:
        conn.execute(
            "insert or ignore into tiles values(?,?,?,?,?)", (id, z, x, y, data)
        )
    return Response(data, media_type=media)


@app.get("/analyses/{id}/export")
def export(id: str, format: Literal["html", "gpx"] = "html"):
    rows = points(id)
    if format == "gpx":
        root = ET.Element(
            "gpx",
            version="1.1",
            creator="GoForViews",
            xmlns="http://www.topografix.com/GPX/1/1",
        )
        ET.SubElement(
            ET.SubElement(root, "metadata"), "desc"
        ).text = "© OpenStreetMap contributors ODbL / Copernicus DEM 2021 / GUGiK / Mapzen Terrain Tiles / NASA SRTMGL1"
        chosen = []
        for p in sorted(rows, key=lambda r: -r["score"][0]):
            if all(math.hypot(p["x"] - x, p["y"] - y) >= 1400 for x, y in chosen):
                chosen.append((p["x"], p["y"]))
                lon, lat = c.REV.transform(*chosen[-1])
                ET.SubElement(
                    ET.SubElement(root, "wpt", lat=str(lat), lon=str(lon)), "name"
                ).text = f"{len(chosen)}. {p['score'][0]:.1f}/100"
                if len(chosen) == 20:
                    break
        return Response(
            ET.tostring(root, encoding="utf-8"),
            media_type="application/gpx+xml",
            headers={"Content-Disposition": "attachment; filename=widoki.gpx"},
        )
    page = Path("web/index.html").read_text(encoding="utf8")
    for tag, file in [
        (
            '<link rel="stylesheet" href="/leaflet/leaflet.css">',
            "node_modules/leaflet/dist/leaflet.css",
        ),
        ('<link rel="stylesheet" href="/web/style.css">', "web/style.css"),
        (
            '<script src="/leaflet/leaflet.js"></script>',
            "node_modules/leaflet/dist/leaflet.js",
        ),
        ('<script src="/web/map.js"></script>', "web/map.js"),
    ]:
        k = "style" if file.endswith("css") else "script"
        page = page.replace(
            tag,
            "<" + k + ">" + Path(file).read_text(encoding="utf8") + "\n</" + k + ">",
        )
    meta = result(id)
    label = ", ".join(a["name"] for a in meta["config"]["areas"])
    payload = pack(rows, label)
    bg = c.ROOT / (id + ".background.json")
    if bg.is_file():
        payload["background"] = json.loads(bg.read_text(encoding="utf8"))
    page = page.replace(
        "window.offline=null",
        "window.offline="
        + json.dumps(payload, separators=(",", ":")).replace("<", r"\u003c"),
        1,
    )
    return Response(
        page,
        media_type="text/html",
        headers={"Content-Disposition": "attachment; filename=widoki.html"},
    )


@app.get("/analyses/{id}/top")
def top(id: str, count: int = 20, gap: int = 1400):
    if not (1 <= count <= 100 and 1 <= gap <= 50000):
        raise HTTPException(422, "Zakres TOP lub odstępu")
    result(id)
    with c.db() as conn:
        saved = conn.execute(
            "select data from rankings where id=? and count=? and gap=?",
            (id, count, gap),
        ).fetchone()
        if saved:
            return json.loads(saved[0])
    chosen = []
    for p in sorted(points(id), key=lambda p: -p["score"][0]):
        if all(math.hypot(p["x"] - q["x"], p["y"] - q["y"]) >= gap for q in chosen):
            chosen.append(p)
            if len(chosen) == count:
                break
    data = compact(chosen)
    with c.db() as conn:
        conn.execute(
            "insert or replace into rankings values(?,?,?,?)",
            (id, count, gap, json.dumps(data)),
        )
    return data


@app.get("/cache")
def cache():
    with c.db() as conn:
        return dict(
            bytes=sum(f.stat().st_size for f in c.ROOT.iterdir() if f.is_file()),
            sources=conn.execute("select count(*) from sources").fetchone()[0],
            analyses=[m["id"] for m in results()],
        )


@app.delete("/cache/sources")
def clear_sources():
    with c.db() as conn:
        conn.execute("begin immediate")
        if conn.execute(
            "select 1 from jobs where state in ('queued','running')"
        ).fetchone():
            raise HTTPException(409, "Aktywne zadanie")
        conn.execute("delete from sources")
        for pattern in (
            "osm-*.gz",
            "glo30-*.tif",
            "raw-osm-*.gz",
            "pl1-*.tif",
            "skadi-glo30-*.tif",
            "srtmgl1-*.tif",
        ):
            for f in c.ROOT.glob(pattern):
                f.unlink()


@app.delete("/analyses/{id}")
def remove_result(id: str):
    result(id)
    with c.db() as conn:
        conn.execute("delete from results where id=?", (id,))
        conn.execute("delete from rankings where id=?", (id,))
        conn.execute("delete from tiles where id=?", (id,))
        conn.execute("delete from jobs where id=? and state='completed'", (id,))
        (c.ROOT / (id + ".sqlite")).unlink(missing_ok=True)
        (c.ROOT / (id + ".background.json")).unlink(missing_ok=True)


if __name__ == "__main__":
    import socket
    import uvicorn

    # Reserve the port before touching the queue of an existing instance.
    with socket.socket() as listener:
        try:
            listener.bind(("127.0.0.1", 8765))
        except OSError as exc:
            raise SystemExit(
                f"Port 8765 niedostępny. Sprawdź http://127.0.0.1:8765. {exc}"
            )
        print("GoForViews http://127.0.0.1:8765  •  Ctrl+C kończy pracę", flush=True)
        uvicorn.Server(uvicorn.Config(app, access_log=False)).run(sockets=[listener])
