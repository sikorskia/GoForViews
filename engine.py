import base64, gzip, hashlib, html, io, json, math, os, shutil, time, urllib.request, urllib.error
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import osmium as o
import pyproj
import shapely as s
import rasterio as rio
from rasterio.features import rasterize
from rasterio.transform import from_origin
from rasterio.warp import reproject, Resampling
from numba import njit, prange, set_num_threads
from scipy.ndimage import gaussian_filter, maximum_filter, map_coordinates
from scipy.signal import fftconvolve
from scipy.spatial import cKDTree
from PIL import Image


def log(*a):
    print(*a, flush=True)


def retry_delay(err, default):
    value = getattr(err, "headers", None)
    if value and value.get("Retry-After"):
        from email.utils import parsedate_to_datetime

        v = value["Retry-After"]
        return (
            int(v)
            if v.isdigit()
            else max(0, parsedate_to_datetime(v).timestamp() - time.time())
        )
    return default


def fetch(url, path):
    if path.is_file() and path.stat().st_size:
        return path
    log("Pobieram", path.name)
    tmp = path.with_name(path.name + f".{os.getpid()}.part")
    for n in range(3):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "ScenicMapLocal/1.0"}
            )
            with urllib.request.urlopen(req, timeout=120) as r, tmp.open("wb") as f:
                shutil.copyfileobj(r, f, 1024 * 1024)
                if (
                    not f.tell()
                    or int(r.headers.get("Content-Length", f.tell())) != f.tell()
                ):
                    raise IOError("Niepełny plik")
            tmp.replace(path)
            return path
        except OSError as err:
            tmp.unlink(missing_ok=True)
            if n == 2 or getattr(err, "code", 0) == 404:
                raise RuntimeError(f"Nie udało się pobrać {url}: {err}") from err
            time.sleep(retry_delay(err, 2**n))


def query(a, body):
    """Cache per query. Never cache a partial Overpass response."""
    import urllib.parse

    statement = "[out:json][timeout:180];" + body
    path = a.cache / (hashlib.sha256(statement.encode()).hexdigest() + ".json.gz")
    if path.exists():
        with gzip.open(path, "rt", encoding="utf8") as f:
            return json.load(f)
    for attempt in range(3):
        try:
            log("OSM:", body[:105])
            req = urllib.request.Request(
                a.overpass + "?" + urllib.parse.urlencode({"data": statement}),
                headers={"User-Agent": "ScenicTrails/1.1", "Accept-Encoding": "gzip"},
            )
            with urllib.request.urlopen(req, timeout=235) as res:
                raw = res.read()
                if raw.startswith(b"\x1f\x8b"):
                    raw = gzip.decompress(raw)
                obj = json.loads(raw)
            if obj.get("remark") or "elements" not in obj:
                raise RuntimeError(obj.get("remark", "Niepełne dane OSM"))
            tmp = path.with_suffix(f".{os.getpid()}.part")
            with gzip.open(tmp, "wt", encoding="utf8", compresslevel=2) as f:
                json.dump(obj["elements"], f, ensure_ascii=False)
            tmp.replace(path)
            return obj["elements"]
        except (OSError, EOFError, ValueError, RuntimeError) as err:
            if attempt == 2 or getattr(err, "code", 0) == 400:
                raise RuntimeError(
                    f"Overpass: {err}. Ponów później lub użyj --geofabrik albo --pbf."
                ) from err
            log("Ponawiam zapytanie OSM po błędzie:", err)
            delay = retry_delay(err, 12 * (attempt + 1))
            callback = getattr(a, "on_retry", None)
            if callback is None:
                time.sleep(delay)
            else:
                end = time.monotonic() + delay
                while (remaining := end - time.monotonic()) > 0:
                    callback(getattr(err, "code", None), math.ceil(remaining))
                    time.sleep(min(2, remaining))
                callback(None, 0)


def route_name(t, rid):
    name = (
        t.get("name:pl")
        or t.get("name")
        or t.get("ref")
        or " – ".join(v for v in (t.get("from"), t.get("to")) if v)
        or f"Szlak OSM {rid}"
    )
    color = t.get("colour") or t.get("osmc:symbol", "").split(":")[0]
    pl = dict(
        red="czerwony",
        blue="niebieski",
        green="zielony",
        black="czarny",
        yellow="żółty",
    )
    return name + (" (" + pl.get(color, color) + ")" if color else "")


def obstacle_polygon(rings):
    """Repair invalid OSM boundaries before subtracting forest clearings."""

    def polygonize(lines):
        edges = s.MultiLineString(lines)
        try:
            g = s.build_area(edges)
            if g.is_empty and not edges.is_simple:
                g = s.build_area(s.node(edges))
        except s.errors.GEOSException:
            g = s.build_area(s.node(edges))
        if not g.is_valid:
            g = s.make_valid(g)
        return s.union_all([part for part in s.get_parts(g) if part.area > 0])

    outer = polygonize(rings[0])
    if not rings[1]:
        return outer
    inner = polygonize(rings[1])
    try:
        return outer.difference(inner)
    except s.errors.GEOSException:
        return s.difference(outer, inner, grid_size=0.001)


def online(a, rect, tr, box):
    from collections import defaultdict

    ids = defaultdict(dict)
    roads, areas, places = {}, {}, {}
    # Only route members, never the entire highway network.
    around = f"(around:{a.r + 100:.0f},{a.lat},{a.lon})"
    west, south, east, north = rect.bounds
    bbox = f"({south:.7f},{west:.7f},{north:.7f},{east:.7f})"
    rels = query(
        a, 'rel["type"="route"]["route"~"^(hiking|foot)$"]' + around + ";out body;"
    )
    for rel in rels:
        for m in rel.get("members", []):
            if m["type"] == "way" and m.get("role", "") not in ("platform", "stop"):
                ids[m["ref"]][rel["id"]] = route_name(rel["tags"], rel["id"])
    if not ids:
        raise ValueError("Brak szlaków pieszych w podanym obszarze.")

    def points(obj):
        return [tr(p["lon"], p["lat"]) for p in obj.get("geometry", []) if p]

    ways = query(
        a,
        'rel["type"="route"]["route"~"^(hiking|foot)$"]'
        + around
        + ';way(r)["highway"]'
        + bbox
        + ";out geom;",
    )
    for w in ways:
        wid = w["id"]
        pts = points(w)
        if wid in ids and len(pts) > 1 and w["tags"].get("area") != "yes":
            roads[wid] = [dict(w["tags"], routes=ids[wid]), s.LineString(pts).wkb_hex]
    del ways, ids, rels
    if not roads:
        raise ValueError("Brak odcinków szlaków oznaczonych highway.")
    for w in query(
        a,
        "(node[place][name]"
        + bbox
        + ";node[natural=peak][name]"
        + bbox
        + ";);out body;",
    ):
        t = w["tags"]
        places[w["id"]] = [
            *tr(w["lon"], w["lat"]),
            t.get("name:pl", t["name"]),
            t.get("place", "peak"),
            t.get("ele", ""),
        ]
    # Partition large obstacle queries and keep multipolygon holes.
    n = math.ceil(2 * a.span / 22500)
    edges = np.linspace(-a.span, a.span, n + 1)
    for i in range(n):
        for j in range(n):
            x0, y0, x1, y1 = a.rev.transform_bounds(
                edges[i], edges[j], edges[i + 1], edges[j + 1]
            )
            b = f"({y0:.7f},{x0:.7f},{y1:.7f},{x1:.7f})"
            filters = [
                '[landuse~"^(forest|orchard)$"]',
                '[natural~"^(wood|scrub|water)$"]',
                "[building][building!=no]",
            ]
            body = (
                "("
                + "".join(
                    k + f + b + ";"
                    for k in ("way", "rel[type=multipolygon]")
                    for f in filters
                )
                + ");out geom;"
            )
            for w in query(a, body):
                key = w["type"], w["id"]
                if key in areas:
                    continue
                t = w["tags"]
                if w["type"] == "way":
                    pts = points(w)
                    if len(pts) < 4 or pts[0] != pts[-1]:
                        continue
                    g = s.Polygon(pts)
                else:
                    rings = [[], []]
                    for m in w.get("members", []):
                        pts = points(m)
                        if len(pts) >= 2:
                            rings[int(m.get("role") == "inner")].append(
                                s.LineString(pts)
                            )
                    g = obstacle_polygon(rings)
                if not g.is_valid:
                    g = s.make_valid(g)
                if g.is_empty or not g.intersects(box):
                    continue
                code = (
                    8
                    if "building" in t
                    else (
                        0
                        if t.get("natural") == "water"
                        else (
                            10
                            if t.get("landuse") == "forest"
                            or t.get("natural") == "wood"
                            else 9
                        )
                    )
                )
                areas[key] = [code, g.wkb_hex]
    return [list(roads.values()), list(areas.values()), list(places.values())]


def memberships(files):
    from collections import defaultdict

    routes = defaultdict(dict)
    for file in files:
        for rel in o.FileProcessor(str(file), o.osm.RELATION).with_filter(
            o.filter.KeyFilter("route")
        ):
            if rel.tags.get("type") != "route" or rel.tags.get("route") not in (
                "hiking",
                "foot",
            ):
                continue
            name = route_name(rel.tags, rel.id)
            for m in rel.members:
                if m.type == "w" and m.role not in ("platform", "stop"):
                    routes[m.ref][rel.id] = name
    return routes


def classify(a, q, areas):
    # Nearest mapped forest boundary, rasterised at 5 m.
    dim = 2 * (a.span // 5) + 1
    trees = [(g, 1) for g, z in areas if z == 10]
    if not trees:
        return np.zeros(len(q), int), np.zeros(len(q), bool)
    grid = rasterize(
        trees,
        out_shape=(dim, dim),
        transform=from_origin(-a.span - 2.5, a.span + 2.5, 5, 5),
        dtype="uint8",
    )
    ij = (
        np.rint(dim // 2 - q[:, 1] / 5).astype(int),
        np.rint(dim // 2 + q[:, 0] / 5).astype(int),
    )
    inside = grid[ij].astype(bool)
    y, x = np.mgrid[-3:4, -3:4]
    disk = x * x + y * y <= 9
    cls = np.zeros(len(q), int)
    for dy, dx in zip(y[disk], x[disk]):
        cls[grid[ij[0] + dy, ij[1] + dx] != inside] = 1
    cls[(cls == 0) & inside] = 2
    return cls, inside


def enrich(data, q, lines, places, a, gpx):
    peaks = [
        [n, round(x), round(y), h]
        for x, y, n, k, h in places
        if k == "peak" and x * x + y * y <= a.r * a.r
    ]
    tree = cKDTree(q)
    tracks = data["tracks"]
    names = {int(k): v for track in tracks for k, v in track.items()}
    data["tracks"] = [[int(k) for k in track] for track in tracks]
    words = {i: set() for i in names}
    for n, x, y, h in peaks:
        for idx in set(lines[tree.query_ball_point([x, y], 250), 5].astype(int)):
            for rid in data["tracks"][idx]:
                words[rid].add(n)
    data["peakwords"] = {k: " | ".join(sorted(v)) for k, v in words.items()}
    data["peaks"] = peaks
    lens = np.bincount(lines[:, 5].astype(int), weights=data["lengths"]) / 10000
    km = dict.fromkeys(names, 0.0)
    for length, track in zip(lens, data["tracks"]):
        for k in track:
            km[k] += length
    options = f'<option value="">Wszystkie szlaki ({len(names)})</option>'
    for k, n in sorted(names.items(), key=lambda kv: kv[1]):
        options += f'<option value="{k}">{html.escape(n)} · {km[k]:.1f} km</option>'
    ET.register_namespace("", "http://www.topografix.com/GPX/1/1")
    root = ET.fromstring(gpx)
    for i, (node, p) in enumerate(zip(root.findall("{*}wpt"), data["top"]), 1):
        dist, n = min(
            ((round(math.hypot(p[0] - x, p[1] - y)), n) for n, x, y, h in peaks),
            default=(999, ""),
        )
        if dist <= 700:
            node.find("{*}name").text = f"{i:02} – {n} ({dist} m od szczytu)"
    return options, ET.tostring(root, encoding="utf-8", xml_declaration=True)


def extract(files, rect, tr, box, kinds=("trail",)):
    from network import matches

    routes = memberships(files)
    roads = {}
    areas = {}
    places = {}
    west, south, east, north = rect.bounds
    fac = o.geom.WKBFactory()
    for file in files:
        log("Czytam OSM", file)
        fp = (
            o.FileProcessor(str(file))
            .with_locations()
            .with_areas()
            .with_filter(
                o.filter.KeyFilter("highway", "place", "building", "natural", "landuse")
            )
        )
        for w in fp:
            t = w.tags
            if w.is_node():
                if (
                    ("place" in t or t.get("natural") == "peak")
                    and west < w.location.lon < east
                    and south < w.location.lat < north
                    and t.get("name")
                ):
                    places[w.id] = [
                        *tr(w.location.lon, w.location.lat),
                        t["name"],
                        t.get("place", "peak"),
                        t.get("ele", ""),
                    ]
            elif w.is_way():
                if (
                    "highway" not in t
                    or not any(
                        matches(dict(t, routes=routes.get(w.id, {})), k) for k in kinds
                    )
                    or t.get("area") == "yes"
                    or len(w.nodes) < 2
                    or w.id in roads
                ):
                    continue
                pt = w.nodes[0]
                if not pt.location.valid() or not (
                    west - 0.12 < pt.lon < east + 0.12
                    and south - 0.08 < pt.lat < north + 0.08
                ):
                    continue
                if not all(n.location.valid() for n in w.nodes):
                    continue
                g = s.LineString([tr(n.lon, n.lat) for n in w.nodes])
                if g.intersects(box):
                    roads[w.id] = [dict(t, routes=routes.get(w.id, {})), g.wkb_hex]
            elif w.is_area():
                if not (
                    "building" in t
                    or t.get("landuse") in ["forest", "orchard"]
                    or t.get("natural") in ["wood", "scrub", "water"]
                ):
                    continue
                if not w.num_rings()[0] or w.id in areas:
                    continue
                pt = next(iter(w.outer_rings()))[0]
                if not pt.location.valid() or not (
                    west - 0.3 < pt.lon < east + 0.3
                    and south - 0.2 < pt.lat < north + 0.2
                ):
                    continue
                try:
                    g = s.transform(
                        s.from_wkb(fac.create_multipolygon(w)), tr, interleaved=False
                    )
                except (RuntimeError, s.errors.GEOSException):
                    continue
                if g.intersects(box):
                    areas[w.id] = [
                        (
                            8
                            if "building" in t
                            else (
                                0
                                if t.get("natural") == "water"
                                else (
                                    10
                                    if t.get("landuse") == "forest"
                                    or t.get("natural") == "wood"
                                    else 9
                                )
                            )
                        ),
                        g.wkb_hex,
                    ]
    return [list(roads.values()), list(areas.values()), list(places.values())]


def sources(a, region):
    if a.pbf:
        return a.pbf
    index = json.loads(
        fetch(
            "https://download.geofabrik.de/index-v1.json", a.cache / "index.json"
        ).read_bytes()
    )
    files = []
    remaining = region
    for ft in index["features"]:
        p = ft["properties"]
        if (
            p.get("parent") != "poland"
            and p["id"] not in ("slovakia", "czech-republic", "czechia")
        ) or not ft["geometry"]:
            continue
        poly = s.geometry.shape(ft["geometry"])
        if not remaining.intersects(poly):
            continue
        key = p["id"]
        url = p["urls"]["pbf"]
        if not key.replace("-", "").isalnum() or not url.startswith(
            "https://download.geofabrik.de/"
        ):
            raise ValueError("Nieprawidłowy indeks OSM")
        files.append(fetch(url, a.cache / (key + ".osm.pbf")))
        remaining = remaining.difference(poly)
    if not files or remaining.area > 1e-8:
        raise ValueError(
            "Obszar wychodzi poza pokrycie wycinków PL, SK, CZ. Podaj --pbf dla każdego regionu wraz z buforem 2 km."
        )
    return files


def local(a):
    a.r = a.radius * 1000
    a.span = math.ceil(max(a.r * 1.075, a.r + 2100) / 5) * 5
    a.crs = pyproj.CRS.from_proj4(
        f"+proj=aeqd +lat_0={a.lat} +lon_0={a.lon} +datum=WGS84 +units=m"
    )
    tr = pyproj.Transformer.from_crs(4326, a.crs, always_xy=True).transform
    a.rev = pyproj.Transformer.from_crs(a.crs, 4326, always_xy=True)
    box = s.box(-a.span, -a.span, a.span, a.span)
    rect = s.box(*a.rev.transform_bounds(*box.bounds))
    files = a.pbf or []
    if a.geofabrik:
        region = s.transform(
            s.Point(0, 0).buffer(a.r + 2050, quad_segs=128),
            a.rev.transform,
            interleaved=False,
        )
        files = sources(a, region)
    key = hashlib.sha256(
        str(
            (
                "trails-v1",
                a.kinds,
                a.overpass,
                a.lat,
                a.lon,
                a.r,
                [
                    (str(f.resolve()), f.stat().st_size, f.stat().st_mtime_ns)
                    for f in files
                ],
            )
        ).encode()
    ).hexdigest()[:16]
    db = a.cache / (key + ".json.gz")
    if not db.exists():
        raw = (
            extract(files, rect, tr, box, a.kinds)
            if files
            else online(a, rect, tr, box)
        )
        temp = db.with_suffix(f".{os.getpid()}.tmp")
        with gzip.open(temp, "wt", encoding="utf8", compresslevel=2) as f:
            json.dump(raw, f)
        temp.replace(db)
    else:
        with gzip.open(db, "rt", encoding="utf8") as f:
            raw = json.load(f)
    for t, _ in raw[0]:
        t["routes"] = {int(k): v for k, v in t["routes"].items()}
    roads = [(t, s.from_wkb(w)) for t, w in raw[0]]
    areas = [(s.from_wkb(w), z) for z, w in raw[1]]
    log(len(roads), "linii OSM z buforem,", len(areas), "przeszkód")
    return key, roads, areas, raw[2]


def terrain(a):
    half = math.ceil(max(a.span, a.r + a.range_km * 1000) / 25) + 4
    extent = (half + 0.5) * 25
    west, south, east, north = a.rev.transform_bounds(-extent, -extent, extent, extent)

    def tile(pair):
        y, x = pair
        name = f"{'N' if y >= 0 else 'S'}{abs(y):02d}_00_{'E' if x >= 0 else 'W'}{abs(x):03d}"
        code = f"Copernicus_DSM_COG_10_{name}_00_DEM"
        return fetch(
            f"https://copernicus-dem-30m.s3.amazonaws.com/{code}/{code}.tif",
            a.cache / (name + ".tif"),
        )

    pairs = [
        (i, j)
        for i in range(math.floor(south), math.ceil(north))
        for j in range(math.floor(west), math.ceil(east))
    ]
    h = np.full((2 * half + 1, 2 * half + 1), np.nan, dtype=np.float32)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for path in pool.map(tile, pairs):
            with rio.open(path) as src:
                reproject(
                    rio.band(src, 1),
                    h,
                    dst_transform=from_origin(-extent, extent, 25, 25),
                    dst_crs=a.crs,
                    resampling=Resampling.bilinear,
                    init_dest_nodata=False,
                    num_threads=min(4, a.threads),
                )
    if not np.isfinite(h).all():
        raise ValueError("Niepełny model terenu. Sprawdź kafle DEM w cache.")
    return h


@njit(inline="always")
def height(h, x, y, resolution=25.0):
    a = (h.shape[0] - 1) * 0.5 + x / resolution
    b = (h.shape[0] - 1) * 0.5 - y / resolution
    i, j = int(a), int(b)
    a -= i
    b -= j
    return (h[j, i] * (1 - a) + h[j, i + 1] * a) * (1 - b) + (
        h[j + 1, i] * (1 - a) + h[j + 1, i + 1] * a
    ) * b


@njit(inline="always")
def unit(x):
    return min(1.0, max(0.0, x))


def score_points(q, h, obs, rays):
    return visibility(q, h, obs, rays, 1.7)[:, :2]


@njit(parallel=True, cache=True)
def visibility(q, h, obs, rays, observer, local=None):
    # Punkt jest widoczny, gdy jego kąt wysokości przekracza dotychczasowy horyzont.
    out = np.zeros((len(q), 17), np.float64)
    mid = obs.shape[0] // 2 + 0.5
    for i in prange(len(q)):
        x, y = q[i]
        if local is None:
            eye = height(h, x, y) + observer
        else:
            ground, surface, medium, dx, dy = local
            eye = height(ground, x - dx, y - dy, 2.0) + observer
        total = 0.0
        wide = 0
        n = len(rays)
        run = first = longest = 0
        for k in range(n):
            maximum = -100.0
            far = 0.0
            drop = 0.0
            rel = 0.0
            lo = 0.0
            hi = 0.0
            last = -1
            bands = 0
            for j in range(rays.shape[1]):
                a = x + rays[k, j, 0]
                b = y + rays[k, j, 1]
                d = rays[k, j, 2]
                measured = local is not None and d <= 500
                if measured:
                    z = height(ground, a - dx, b - dy, 2.0) - eye
                elif local is not None and d <= 5000:
                    z = height(medium, a - dx, b - dy, 5.0) - eye
                else:
                    z = height(h, a, b) - eye
                if d == 100 or d == 500 or d == 1000 or d == 2000:
                    rel += -z - observer
                if measured:
                    # NMPT already includes vegetation and buildings.
                    z = max(z, height(surface, a - dx, b - dy, 2.0) - eye)
                elif d <= 2000:
                    z += obs[int(mid - b / 5), int(mid + a / 5)]
                angle = z * rays[k, j, 3] - rays[k, j, 4]
                if angle > maximum:
                    maximum = angle
                    far = d
                    if d >= 100:
                        drop = max(drop, -z)
                        lo = min(lo, z)
                        hi = max(hi, z)
                        band = (
                            0
                            if d < 500
                            else (
                                1
                                if d < 2000
                                else (
                                    2
                                    if d < 5000
                                    else 3
                                    if d < 15000
                                    else 4
                                    if d < 30000
                                    else 5
                                )
                            )
                        )
                        if band != last:
                            bands += 1
                            last = band
            if far >= 5000:
                wide += 1
                run += 1
                first += int(first == k)
                longest = max(longest, run)
                out[i, 3 + k * 8 // n] += 360 / n
            else:
                run = 0
            pano = (
                0.15 * (far >= 1000)
                + 0.25 * (far >= 3000)
                + 0.3 * (far >= 5000)
                + 0.2 * (far >= 10000)
                + 0.1 * (far >= 20000)
            )
            out[i, 11] += pano / n
            out[i, 12] += unit(rel / 300) / n
            out[i, 13] += unit(drop / 140) / n
            out[i, 14] += unit(bands / 4) / n
            out[i, 15] += unit((hi - lo) / 300) / n
            out[i, 16] += unit(math.log1p(far / 1000) / math.log(51)) / n
            total += (
                30 * pano
                + 25 * unit(rel / 300)
                + 15 * unit(drop / 140)
                + 10 * unit(bands / 4)
                + 10 * unit((hi - lo) / 300)
                + 10 * unit(math.log1p(far / 1000) / math.log(51))
            )
        out[i, 0] = total / n
        out[i, 1] = wide * 360 / n
        out[i, 2] = min(n, max(longest, run + first)) * 360 / n
    return out


def image(arr, fmt="PNG"):
    f = io.BytesIO()
    Image.fromarray(arr).save(f, fmt, quality=89)
    return (
        "data:image/"
        + fmt.lower()
        + ";base64,"
        + base64.b64encode(f.getvalue()).decode()
    )


def background(a, h, obs):
    n = min(3200, int(a.span * 2 / 5))
    v = (np.arange(n, dtype="f") + 0.5 - n / 2) * (2 * a.span / n)
    yy, xx = np.meshgrid(v, v, indexing="ij")
    e = map_coordinates(h, [len(h) // 2 + yy / 25, len(h) // 2 + xx / 25], order=1)
    dy, dx = np.gradient(gaussian_filter(e, 20 / (a.span * 2 / n)), 2 * a.span / n)
    mask = map_coordinates(
        obs, [len(obs) // 2 + yy / 5, len(obs) // 2 + xx / 5], order=0
    )
    bg = np.full((n, n, 3), [242, 240, 229], dtype="uint8")
    bg[mask == 10] = [181, 207, 181]
    bg[mask == 8] = [193, 181, 165]
    return np.clip(bg + np.clip((dy + dx) * 63, -48, 32)[:, :, None], 0, 255).astype(
        "uint8"
    )


def compute(a, key, q, areas):
    path = a.cache / f"v2-{key}-{a.step}-{a.range_km}.npz"
    sig = hashlib.sha256(q.tobytes()).hexdigest()
    if path.is_file():
        with np.load(path, allow_pickle=False) as z:
            if z["sig"].item() == sig:
                log("Wczytuję zapisane wyniki", path)
                return z["scores"], z["bg"], z["open_mask"]
    dim = int(a.span / 5) * 2 + 1
    obs = (
        rasterize(
            sorted(areas, key=lambda a: -a[1]),
            out_shape=(dim, dim),
            transform=from_origin(-a.span - 2.5, a.span + 2.5, 5, 5),
            dtype="uint8",
        )
        if areas
        else np.zeros((dim, dim), np.uint8)
    )
    row, col = (
        np.rint(dim // 2 - q[:, 1] / 5).astype(int),
        np.rint(dim // 2 + q[:, 0] / 5).astype(int),
    )
    open_mask = maximum_filter(obs, 5)[row, col] == 0
    h = terrain(a)
    rays = make_rays(a.range_km)
    set_num_threads(a.threads)
    start = time.monotonic()
    scores = np.empty((len(q), 2))
    for lo in range(0, len(q), 10000):
        scores[lo : lo + 10000] = score_points(q[lo : lo + 10000], h, obs, rays)
        log(f"{min(lo + 10000, len(q))}/{len(q)} • {time.monotonic() - start:.1f} s")
    bg = background(a, h, obs)
    tmp = path.with_suffix(f".{os.getpid()}.tmp.npz")
    np.savez_compressed(tmp, sig=sig, scores=scores, bg=bg, open_mask=open_mask)
    tmp.replace(path)
    return scores, bg, open_mask


def sample(a, roads):
    circle = s.Point(0, 0).buffer(a.r, quad_segs=200)
    parts = []
    lines = []
    tracks = []
    names = []
    lengths = []
    filters = []
    underlay = [[] for _ in range(5)]
    for t, g in roads:
        h = t["highway"]
        if h in (
            "construction",
            "proposed",
            "raceway",
            "platform",
            "elevator",
            "rest_area",
            "abandoned",
        ):
            continue
        k = (
            4
            if h in ["primary", "secondary", "trunk", "motorway"]
            else (
                3
                if h == "tertiary"
                else (
                    2
                    if h in ["unclassified", "residential", "living_street"]
                    else 1
                    if h in ["path", "track", "cycleway"]
                    else 0
                )
            )
        )
        underlay[k].append(
            np.rint(s.get_coordinates(g.simplify(1.5))).astype(int).flatten().tolist()
        )
        if not g.intersects(circle):
            continue
        cat = (
            3
            if h == "service"
            else (
                1
                if h == "track"
                else (
                    2
                    if h
                    in [
                        "path",
                        "cycleway",
                        "footway",
                        "steps",
                        "bridleway",
                        "pedestrian",
                    ]
                    else 0
                )
            )
        )
        kind = {
            "track": "droga polna lub leśna",
            "service": "droga dojazdowa",
            "footway": "droga piesza",
            "path": "ścieżka",
            "cycleway": "droga rowerowa",
            "residential": "droga osiedlowa",
            "unclassified": "droga lokalna",
            "tertiary": "droga lokalna",
            "secondary": "droga główna",
            "steps": "schody",
        }.get(h, "droga")
        restricted = (
            t.get("access") in ("no", "private", "customers", "destination")
            and t.get("foot") not in ("yes", "designated", "permissive")
        ) or t.get("foot") in ("no", "private")
        eligible = (
            not restricted
            and h not in ("service", "steps", "motorway", "primary", "trunk")
            and t.get("tunnel") != "yes"
        )
        surface = t.get("surface", "")
        surface = {
            "asphalt": "asfalt",
            "gravel": "żwir",
            "unpaved": "nieutwardzona",
            "ground": "grunt",
            "paving_stones": "kostka",
            "compacted": "utwardzona",
            "paved": "utwardzona",
        }.get(surface, surface)
        name = " · ".join(
            filter(
                None,
                [
                    " / ".join(t["routes"].values()),
                    kind,
                    surface,
                    "ograniczony dostęp" if restricted else "",
                ],
            )
        )
        for line in s.get_parts(g.intersection(circle)):
            if line.length <= 0:
                continue
            d = np.arange(min(a.step / 2, line.length / 2), line.length, a.step)
            edge = np.r_[0, (d[1:] + d[:-1]) / 2, line.length]
            xy = s.get_coordinates(s.line_interpolate_point(line, edge))
            parts.append(s.get_coordinates(s.line_interpolate_point(line, d)))
            lines.append(
                np.column_stack(
                    [
                        xy[:-1] * 10,
                        xy[1:] * 10,
                        np.full(len(d), cat),
                        np.full(len(d), len(names)),
                    ]
                )
            )
            tracks.append(t["routes"])
            names.append(name)
            filters.extend([eligible] * len(d))
            lengths.extend(np.diff(np.rint(edge * 10)).astype(int).tolist())
    if not parts:
        raise ValueError(
            "Brak szlaków pieszych w kole. Sprawdź współrzędne i zasięg PBF."
        )
    q = np.vstack(parts)
    log(len(q), "próbek,", round(sum(lengths) / 10000, 1), "km")
    return (
        q,
        np.vstack(lines),
        np.array(filters),
        dict(tracks=tracks, names=names, lengths=lengths, roads=underlay),
    )


def layers(a, q, scores, valid, coords, labels):
    def point(i):
        x, y = q[i]
        lat, lon = coords[i]
        return [
            round(x),
            round(y),
            round(float(scores[i, 0]), 1),
            int(scores[i, 1]),
            round(lat, 6),
            round(lon, 6),
        ]

    def nearby(p):
        return min(
            ((math.hypot(p[0] - x, p[1] - y), n) for n, x, y, k in labels),
            default=(0, "Punkt"),
        )[1]

    chosen = []
    for i in np.argsort(-scores[:, 0]):
        if valid[i] and all(np.linalg.norm(q[i] - q[j]) >= a.spacing for j in chosen):
            chosen.append(i)
        if len(chosen) == 20:
            break
    top = [point(i) for i in chosen]
    root = ET.Element(
        "gpx",
        version="1.1",
        creator="ScenicMap",
        xmlns="http://www.topografix.com/GPX/1/1",
    )
    m = ET.SubElement(root, "metadata")
    ET.SubElement(m, "name").text = f"{a.lat}, {a.lon} – panoramy"
    ET.SubElement(
        m, "desc"
    ).text = "© OpenStreetMap contributors (ODbL), https://www.openstreetmap.org/copyright. Contains modified Copernicus DEM data (2021). Model testowy."
    for n, p in enumerate(top, 1):
        w = ET.SubElement(root, "wpt", lat=str(p[4]), lon=str(p[5]))
        ET.SubElement(w, "name").text = f"{n:02} – {nearby(p)}"
        ET.SubElement(
            w, "desc"
        ).text = f"Ocena {p[2]:.1f}/100. Łącznie {p[3]}° z widokiem na min. 5 km."
        ET.SubElement(w, "sym").text = "Scenic Area"
    ET.indent(root)
    gpx = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    out = {}
    # Wartość piksela to liczba próbek widokowych w kole, po wygładzeniu.
    bins = min(2000, max(64, round(a.r / 5)))
    cell = 2 * a.r / bins
    radius = min(bins, math.ceil(300 / cell))
    yy, xx = np.mgrid[-radius : radius + 1, -radius : radius + 1]
    kernel = (np.hypot(yy, xx) * cell <= 300).astype(float)
    stops = [0, 0.035, 0.16, 0.34, 0.52, 0.74, 1]
    colors = np.array(
        [
            list(bytes.fromhex(c))
            for c in [
                "386aba00",
                "457de474",
                "00bdd795",
                "5ed994b0",
                "ffde42cc",
                "ff7b21e0",
                "d51137f0",
            ]
        ]
    )
    lut = np.array(
        [np.interp(np.linspace(0, 1, 256), stops, c) for c in colors.T], dtype=np.uint8
    ).T
    for threshold in [25, 30, 35, 40]:
        idx = np.where(valid & (scores[:, 0] >= threshold))[0]
        pts = q[idx]
        hot = []
        heat = np.zeros((1, 1, 4), np.uint8)
        if len(idx):
            counts = cKDTree(pts).query_ball_point(pts, 300, return_length=True)
            for j in np.argsort(-counts):
                if all(
                    math.hypot(p[0] - pts[j, 0], p[1] - pts[j, 1]) >= 900 for p in hot
                ):
                    p = point(idx[j])
                    hot.append(p + [int(counts[j]), nearby(p)])
                if len(hot) == 6:
                    break
            hist = np.histogram2d(
                -pts[:, 1], pts[:, 0], bins=bins, range=[[-a.r, a.r]] * 2
            )[0]
            z = gaussian_filter(fftconvolve(hist, kernel, mode="same"), 30 / cell)
            heat = lut[np.clip(z * 255 / counts.max(), 0, 255).astype("uint8")]
        out[threshold] = dict(heat=image(heat), count=len(idx), hot=hot)
    return out, top, gpx


def make_rays(limit, directions=72, hybrid=False):
    # Odległości co 5–100 m, refrakcja k=0,13.
    d = np.r_[
        5:300:5, 300:2000:20, 2000:10000:25, 10000:30000:50, 30000:100001:100
    ].astype(float)
    if hybrid:
        d = np.r_[2:502:2, 505:5001:5, d[d > 5000]]
    d = d[d <= limit * 1000]
    angles = np.deg2rad(np.arange(directions) * (360 / directions))[:, None]
    rays = np.stack(
        np.broadcast_arrays(
            np.sin(angles) * d, np.cos(angles) * d, d, 1 / d, d * 0.87 / 12742000
        ),
        axis=-1,
    )
    return rays
