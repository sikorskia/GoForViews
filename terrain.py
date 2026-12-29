"""Terrain and local OSM fallback tiles, from on-disk sources only."""

import base64
import io
import json
import threading
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import map_coordinates, gaussian_filter
import rasterio
from fastapi import Response, HTTPException
import catalog as c
import app
import merged

lock = threading.Lock()


@lru_cache(maxsize=6)
def heights(path):
    with rasterio.open(path) as src:
        return src.read(1).astype("f4")


def response(image):
    stream = io.BytesIO()
    image.save(stream, format="PNG", compress_level=2)
    return Response(
        stream.getvalue(),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=86400"},
    )


def validate(z, x, y):
    if not (0 <= z <= 20 and 0 <= x < 2**z and 0 <= y < 2**z):
        raise HTTPException(422)


def slope_tile(z: int, x: int, y: int):
    validate(z, x, y)
    scale = 256 * 2**z
    u = np.arange(-3, 259) + 0.5
    lon = (x * 256 + u) / scale * 360 - 180
    lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (y * 256 + u) / scale))))
    h = np.full((262, 262), np.nan, dtype="f4")
    with c.db() as db:
        for i in np.unique(np.floor(lon).astype(int)):
            for j in np.unique(np.floor(lat).astype(int)):
                row = db.execute(
                    "select path from sources where id=?", (f"srtmgl1-{i}-{j}",)
                ).fetchone()
                if not row or not (c.ROOT / row[0]).exists():
                    continue
                cols = np.where((lon >= i) & (lon < i + 1))[0]
                rows = np.where((lat >= j) & (lat < j + 1))[0]
                with lock:
                    dem = heights(c.ROOT / row[0])
                coords = np.meshgrid(
                    (j + 1 - lat[rows]) * (dem.shape[0] - 1),
                    (lon[cols] - i) * (dem.shape[1] - 1),
                    indexing="ij",
                )
                h[np.ix_(rows, cols)] = map_coordinates(
                    dem, coords, order=1, mode="nearest"
                )
    ok = np.isfinite(h) & (h > -500)
    h = gaussian_filter(np.where(ok, h, 0), 0.7, truncate=2)
    m = 40075016.69 * np.cos(np.radians(lat[131])) / scale
    dy, dx = np.gradient(h, m)
    shade = (dx + dy) * 0.65
    return h, ok, m, dx, dy, shade


def relief(z: int, x: int, y: int):
    h, ok, m, dx, dy, shade = slope_tile(z, x, y)
    pixels = np.empty((262, 262, 4), dtype="uint8")
    pixels[:, :, :3] = np.where((shade > 0)[:, :, None], [255, 253, 231], [40, 56, 60])
    pixels[:, :, 3] = np.minimum(102, np.abs(shade) * 230)
    if z >= 12:
        interval = 50 if z < 14 else 20
        contour = (
            np.abs((h + interval / 2) % interval - interval / 2)
            < np.hypot(dx, dy) * m * 0.48
        )
        pixels[contour] = [130, 83, 45, 95]
    pixels[~ok] = 0
    return response(Image.fromarray(pixels[3:-3, 3:-3]))


@lru_cache(maxsize=8)
def background(path, stamp):
    data = json.loads(path.read_bytes())
    layers = []
    for kind, count, encoded in data.get("vectors", []):
        a = np.frombuffer(base64.b64decode(encoded), dtype="<i4")
        pts = a[count:].reshape(-1, 2)
        offsets = np.r_[0, np.cumsum(a[:count])]
        lo = np.minimum.reduceat(pts, offsets[:-1], axis=0)
        hi = np.maximum.reduceat(pts, offsets[:-1], axis=0)
        layers.append((kind, pts, offsets, lo, hi))
    return layers, data.get("labels", [])


@lru_cache(maxsize=1)
def combined_background(files):
    """Reuse the merged layer even when it spans more than eight source maps."""
    labels = {}
    layers = []
    seen = set()
    for key, path, stamp in files:
        if key in seen:
            continue
        vectors, names = background(path, stamp)
        if vectors:
            seen.add(key)
        layers.extend(vectors)
        for name in names:
            labels[tuple(name)] = name
    order = ("forest", "water", "river", "stream", "building", "path", "street", "main")
    layers.sort(key=lambda group: order.index(group[0]))
    return layers, sorted(
        labels.values(),
        key=lambda name: {"city": 0, "town": 1, "village": 2}.get(name[3], 3),
    )


def local(id):
    if id == "merged":
        files = []
        members = merged.members()
        path = c.ROOT / "malopolska.background.json"
        if path.exists() and merged.province_index(members):
            files.append(("malopolska", path, path.stat().st_mtime_ns))
        for item in sorted(members, key=lambda r: -r["km"]):
            if item["background"]:
                path = c.ROOT / (item["id"] + ".background.json")
                key = c.digest([a["geometry"] for a in item["config"]["areas"]])
                files.append((key, path, path.stat().st_mtime_ns))
        with lock:
            return combined_background(tuple(files))
    app.result(id)
    path = c.ROOT / (id + ".background.json")
    if not path.exists():
        return [], []
    with lock:
        return background(path, path.stat().st_mtime_ns)


def names(id: str):
    return local(id)[1]


def basemap(id: str, z: int, x: int, y: int):
    validate(z, x, y)
    scale = 2 ** (20 - z)
    # OSM vectors use integer Web Mercator with a 2**28 world width.
    origin = np.array([x, y]) * 256 * scale
    tile = Image.new("RGB", (512, 512), "#f7f5ea")
    draw = ImageDraw.Draw(tile)
    styles = {
        "forest": ("#c7dfb4", 0, 0),
        "water": ("#a3d2e8", 0, 0),
        "building": ("#d7ccc1", 0, 15),
        "river": ("#80bdd8", 4, 0),
        "stream": ("#9bcede", 2, 13),
        "path": ("#b6a48b", 1, 14),
        "street": ("#c5bdb0", 2, 12),
        "main": ("#efbd73", 3, 0),
    }
    for kind, points, offset, lo, hi in local(id)[0]:
        color, width, minimum = styles[kind]
        if z < minimum:
            continue
        mask = (
            (lo[:, 0] <= origin[0] + 260 * scale)
            & (lo[:, 1] <= origin[1] + 260 * scale)
            & (hi[:, 0] >= origin[0] - 4 * scale)
            & (hi[:, 1] >= origin[1] - 4 * scale)
        )
        for i in np.flatnonzero(mask):
            xy = (
                ((points[offset[i] : offset[i + 1]] - origin) * (2 / scale))
                .ravel()
                .tolist()
            )
            if width:
                draw.line(
                    xy, color, width + (z >= 16 and kind in ("street", "main")) * 2
                )
            else:
                draw.polygon(xy, color)
    return response(tile.resize((256, 256), Image.Resampling.LANCZOS))
