import json, sqlite3, time, traceback
from contextlib import contextmanager, closing
from collections import defaultdict
from types import SimpleNamespace
import numpy as np
import shapely as s
import catalog as c
import engine as e
import hybrid

MODEL = "web-2180-v2"


def profile(req):
    if req.get("model") == "srtm":
        return "web-srtmgl1-v1"
    return hybrid.VERSION if req.get("model") == "hybrid" else MODEL


def block(req, p):
    size = hybrid.BLOCK if req.get("model") == "hybrid" else c.SIZE
    return int(p["x"] // size), int(p["y"] // size)


def parent(req, i, j):
    ratio = c.SIZE // hybrid.BLOCK if req.get("model") == "hybrid" else 1
    return i // ratio, j // ratio


def source_index(rows):
    return {c.key(*r["unit"]): r for r in rows}


def signature(req, rows):
    return c.digest(
        [
            profile(req),
            {
                k: v
                for k, v in req.items()
                if k not in ("batch", "threads", "refresh", "model")
            },
            sorted((r["id"], r.get("sha")) for r in rows),
        ]
    )


def matrices(i, j, req, index):
    x, y = (i + 0.5) * c.SIZE, (j + 0.5) * c.SIZE
    half = int((5000 + req["range_km"] * 1000) / 25) + 4
    extent = (half + 0.5) * 25
    local = req.get("model") == "hybrid"
    h = (
        np.zeros((1, 1), "f")
        if local and req["range_km"] == 5
        else np.full((2 * half + 1,) * 2, np.nan, "f")
    )
    obstacles = {}
    for k, u, v in c.dependencies(i, j, req["range_km"], local):
        row = index[c.key(k, u, v)]
        if k == "dem":
            with e.rio.open(c.ROOT / row["path"]) as src:
                e.reproject(
                    e.rio.band(src, 1),
                    h,
                    dst_transform=e.from_origin(x - extent, y + extent, 25, 25),
                    dst_crs="EPSG:2180",
                    resampling=e.Resampling.bilinear,
                    init_dest_nodata=False,
                    num_threads=min(4, req["threads"]),
                )
        else:
            obstacles.update(c.load(row))
    if not np.isfinite(h).all():
        raise ValueError("Niepełny DEM")
    span = 7050
    box = s.box(x - span, y - span, x + span, y + span)
    areas = []
    for z, w in obstacles.values():
        g = s.from_wkb(w)
        if g.intersects(box):
            areas.append((s.affinity.translate(g, -x, -y), z))
    trees = [
        (g, req["forest"] if z == 10 else req["building"])
        for g, z in sorted(areas, key=lambda a: -a[1])
    ]
    dim = 2 * span // 5 + 1
    obs = (
        e.rasterize(
            trees,
            out_shape=(dim, dim),
            transform=e.from_origin(-span - 2.5, span + 2.5, 5, 5),
            dtype="float32",
        )
        if trees
        else np.zeros((dim, dim), "f")
    )
    return h, obs, areas, span


def dependency_key(req, index, i, j):
    local = req.get("model") == "hybrid"
    units = list(c.dependencies(*parent(req, i, j), req["range_km"], local))
    if local:
        units.extend(hybrid.units(i, j))
    return c.digest(
        [
            profile(req),
            req["directions"],
            req["range_km"],
            req["observer"],
            req["forest"],
            req["building"],
            [(k, x, y, index[c.key(k, x, y)]["sha"]) for k, x, y in units],
        ]
    )


def estimate(req, rows):
    if any(r["state"] != "ready" for r in rows):
        return None
    index = source_index(rows)
    keys = {}
    total = reuse = 0
    length = 0
    with c.db() as conn:
        for p in c.samples(req, rows):
            cell = block(req, p)
            if cell not in keys:
                keys[cell] = dependency_key(req, index, *cell)
            id = c.digest([p["way"], p["version"], p["d"], keys[cell]])
            total += 1
            length += p["length"]
            reuse += int(
                conn.execute("select 1 from scores where id=?", (id,)).fetchone()
                is not None
            )
    return dict(total=total, reuse=reuse, km=length / 1000)


def analyze(req, rows, points, progress):
    groups = defaultdict(list)
    for p in points:
        groups[block(req, p)].append(p)
    index = source_index(rows)
    local = req.get("model") == "hybrid"
    rays = e.make_rays(req["range_km"], req["directions"], local)
    e.set_num_threads(req["threads"])
    done = new = 0
    loaded = None
    for i, j in sorted(groups, key=lambda pair: parent(req, *pair)):
        group = groups[i, j]
        deps = dependency_key(req, index, i, j)
        missing = []
        with c.db() as conn:
            for p in group:
                id = c.digest([p["way"], p["version"], p["d"], deps])
                r = conn.execute("select data from scores where id=?", (id,)).fetchone()
                if r:
                    p["score"] = json.loads(r[0])
                    done += 1
                else:
                    missing.append((id, p))
        progress("Widoczność", done, len(points))
        if not missing:
            continue
        u, v = parent(req, i, j)
        if loaded != (u, v):
            h = obs = areas = None
            h, obs, areas, span = matrices(u, v, req, index)
            loaded = u, v
        cx, cy = (u + 0.5) * c.SIZE, (v + 0.5) * c.SIZE
        detail = None
        if local:
            detail = (
                *hybrid.mosaics(c.ROOT, index, c.key, i, j),
                (i + 0.5) * hybrid.BLOCK - cx,
                (j + 0.5) * hybrid.BLOCK - cy,
            )
        q = np.array([[p["x"] - cx, p["y"] - cy] for _, p in missing])
        cls, inside = e.classify(SimpleNamespace(span=span), q, areas)
        for start in range(0, len(q), req["batch"]):
            progress("Widoczność", done, len(points))
            values = e.visibility(
                q[start : start + req["batch"]], h, obs, rays, req["observer"], detail
            )
            with c.db() as conn:
                for n, val in enumerate(values, start):
                    id, p = missing[n]
                    p["score"] = (
                        val[:11].tolist()
                        + [int(cls[n]), bool(inside[n])]
                        + val[11:].tolist()
                    )
                    conn.execute(
                        "insert or replace into scores values(?,?)",
                        (id, json.dumps(p["score"])),
                    )
            done += len(values)
            new += len(values)
        del detail
    weights = req["weights"]
    if weights != [30, 25, 15, 10, 10, 10]:
        for p in points:
            score = p["score"]
            score[0] = (
                100 * sum(v * w for v, w in zip(score[13:], weights)) / sum(weights)
            )
    progress("Zapis", done, len(points))
    return new


def publish(id, points, meta, progress):
    tmp = c.ROOT / (id + ".part")
    tmp.unlink(missing_ok=True)
    conn = sqlite3.connect(tmp)
    try:
        with conn:
            conn.executescript(
                "create table points(id integer primary key,data);create virtual table bounds using rtree(id,w,e,s,n);"
            )
            for n, p in enumerate(points):
                (a, b), (x, y) = p["coords"]
                conn.execute(
                    "insert into points values(?,?)",
                    (n, json.dumps(p, allow_nan=False)),
                )
                conn.execute(
                    "insert into bounds values(?,?,?,?,?)",
                    (n, min(a, x), max(a, x), min(b, y), max(b, y)),
                )
            if conn.execute("pragma quick_check").fetchone()[0] != "ok":
                raise ValueError("Błąd zapisu")
    finally:
        conn.close()
    progress("Publikacja", len(points), len(points))
    tmp.replace(c.ROOT / (id + ".sqlite"))
    with c.db() as conn:
        conn.execute(
            "insert or replace into results values(?,?)", (id, json.dumps(meta))
        )


def execute(job, notify=None):
    id = job["id"]
    req = json.loads(job["request"])

    def progress(stage, done, total):
        with c.db() as conn:
            if conn.execute("select stop from jobs where id=?", (id,)).fetchone()[0]:
                raise InterruptedError
            conn.execute(
                "update jobs set stage=?,done=?,total=? where id=?",
                (stage, done, total, id),
            )

        if notify:
            notify(stage, done, total)

    progress("Kontrola danych", 0, 0)
    rows = c.plan(req)
    todo = [
        r
        for r in rows
        if r["state"] != "ready"
        or (req.get("refresh") and r.get("created", 0) < job["created"])
    ]
    if job["kind"] == "download":
        for n, r in enumerate(todo):
            progress(r["id"], n, len(todo))

            def notify_retry(code, seconds):
                label = (
                    f"OSM {code or ''} · ponowienie za {seconds} s · "
                    if seconds
                    else ""
                )
                progress(label + r["id"], n, len(todo))

            c.download(r, on_retry=notify_retry)
        rows = c.plan(req)
    elif todo or signature(req, rows) != id:
        raise ValueError("Dane zmieniły się. Ponów plan.")
    progress("Próbkowanie", len(todo), len(todo))
    if any(r["state"] != "ready" for r in rows):
        raise ValueError("Niepełne źródła")
    points = []
    for n, point in enumerate(c.samples(req, rows, save=True)):
        if n % 5000 == 0:
            progress("Próbkowanie", n, 0)
        points.append(point)
    progress("Próbkowanie", len(points), len(points))
    info = dict(
        samples=len(points),
        km=sum(p["length"] for p in points) / 1000,
        downloads=len(todo),
    )
    if job["kind"] == "analysis":
        if not points:
            raise ValueError("Brak pasujących dróg")
        info["new"] = analyze(req, rows, points, progress)
        publish(
            id,
            points,
            dict(
                id=id,
                created=time.time(),
                profile=profile(req),
                elevation_sources=sorted(
                    {
                        r["origin"].split("?")[0]
                        for r in rows
                        if r["unit"][0] in (*hybrid.RES, "dem")
                    }
                ),
                config=req,
                sources={r["id"]: r["sha"] for r in rows},
                **info,
            ),
            progress,
        )
    return info


def recover():
    with c.db() as conn:
        conn.execute("update jobs set state='interrupted' where state='running'")


@contextmanager
def execution_slot(wait=False):
    """OS-backed lock shared by CLI and web worker. Never lock the main database during computation."""
    with closing(sqlite3.connect(c.ROOT / "execution.sqlite", timeout=0)) as gate:
        while True:
            try:
                gate.execute("begin immediate")
                break
            except sqlite3.OperationalError as exc:
                if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                    raise
                if not wait:
                    yield False
                    return
                time.sleep(0.5)
        yield True


def perform(job, notify=None):
    info = {}
    error = ""
    state = "interrupted"
    try:
        info = execute(job, notify)
        state = "completed"
        return info
    except InterruptedError:
        state = "cancelled"
        raise
    except Exception as exc:
        error = str(exc)
        state = "failed"
        raise
    finally:
        with c.db() as conn:
            conn.execute(
                "update jobs set state=?,error=?,summary=? where id=?",
                (state, error, json.dumps(info), job["id"]),
            )


def run():
    while True:
        with execution_slot() as acquired:
            if acquired:
                with c.db() as conn:
                    job = conn.execute(
                        "update jobs set state='running' where id=(select id from jobs where state='queued' order by created limit 1) returning *"
                    ).fetchone()
                if job:
                    try:
                        perform(job)
                    except InterruptedError:
                        pass
                    except Exception:
                        traceback.print_exc()
                    continue
        time.sleep(0.4)
