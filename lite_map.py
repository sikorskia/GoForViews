"""Raster pyramid for the portable default view. All geometry is local."""

import base64
import gzip
import io
import json

import numpy as np
import osmium
from PIL import Image, ImageDraw

import catalog
import merged
import terrain

ZOOM = 13
TILE = 512
COLORS = {
    "forest": 1,
    "water": 2,
    "stream": 3,
    "river": 3,
    "street": 4,
    "main": 5,
    "path": 6,
}
BASE = [
    (248, 246, 236),
    (208, 228, 196),
    (162, 210, 226),
    (155, 204, 222),
    (216, 211, 198),
    (221, 185, 139),
    (179, 159, 134),
]


def roads(dest, info):
    parts = []
    for name, _, count, group in info["tiles"]:
        if group:
            continue
        buf = gzip.decompress((dest / name).read_bytes())
        offset = 4 + int.from_bytes(buf[:4], "little")
        data = np.frombuffer(buf, dtype="<i4", offset=offset).reshape(11, count)
        parts.append((data[:4].cumsum(axis=1).T / 1e7, data[6].view("<f4")))
    coords, scores = (np.concatenate(x) for x in zip(*parts))
    coords = np.ascontiguousarray(coords)
    bounds = coords.reshape(-1, 2)
    limits = [bounds.min(0)[::-1].tolist(), bounds.max(0)[::-1].tolist()]
    bounds[:, 0] = 0.5 + bounds[:, 0] / 360
    bounds[:, 1] = 0.5 - np.arcsinh(np.tan(np.deg2rad(bounds[:, 1]))) / (2 * np.pi)
    bounds *= 256 << ZOOM
    # Include intermediate pixels even for longer sampling intervals.
    steps = np.ceil(abs(coords[:, :2] - coords[:, 2:]).max(1)).astype(int)
    pixels = [coords[:, :2], coords[:, 2:]]
    values = [scores, scores]
    for i in range(1, steps.max(initial=0)):
        keep = steps > i
        a = coords[keep]
        pixels.append(a[:, :2] + (a[:, 2:] - a[:, :2]) * (i / steps[keep, None]))
        values.append(scores[keep])
    return limits, np.concatenate(pixels).astype(int), np.concatenate(values)


def background(layers, origin, size):
    im = Image.new("L", tuple(size))
    draw = ImageDraw.Draw(im)
    for kind, pts, offsets, lo, hi in sorted(
        layers, key=lambda row: COLORS.get(row[0], 0)
    ):
        if kind not in COLORS:
            continue
        scale = 1 << (20 - ZOOM)
        points = pts // scale - origin
        shape = draw.polygon if kind in ("forest", "water") else draw.line
        for i in np.flatnonzero(
            (hi - lo).max(1) >= scale * (3 if kind == "forest" else 1)
        ):
            path = points[offsets[i] : offsets[i + 1]]
            if len(path) >= 2:
                shape(path.ravel().tolist(), fill=COLORS[kind])
    return np.asarray(im)


def peaks(limits, labels):
    (south, west), (north, east) = limits
    names = {
        (round(lat, 3), round(lon, 3)): [lat, lon, name, "peak"]
        for lat, lon, name, kind in labels
        if kind == "peak"
    }
    for path in sorted((catalog.ROOT / "import").glob("*.osm.pbf")):
        nodes = osmium.FileProcessor(str(path), osmium.osm.NODE).with_filter(
            osmium.filter.TagFilter(("natural", "peak"))
        )
        for node in nodes:
            if not (south <= node.lat <= north and west <= node.lon <= east):
                continue
            name = node.tags.get("name:pl") or node.tags.get("name")
            if not name:
                continue
            ele = node.tags.get("ele", "")
            if ele.replace(".", "", 1).isdigit():
                name += f" · {float(ele):.0f} m"
            names[round(node.lat, 3), round(node.lon, 3)] = [
                node.lat,
                node.lon,
                name,
                "peak",
            ]
    return list(names.values())


def topo(out, origin, size):
    for z in range(10, 13):
        stride = 256 << (ZOOM - z)
        start = origin // stride
        end = (origin + size - 1) // stride
        for ty in range(start[1], end[1] + 1):
            for tx in range(start[0], end[0] + 1):
                h, ok, m, dx, dy, shade = terrain.slope_tile(z, tx, ty)
                if not ok.any():
                    continue
                value = np.clip(236 + shade * 260, 128, 255)
                if z == 12:
                    # Half-pixel antialiasing around each 100 m contour.
                    dist = np.abs((h + 50) % 100 - 50) / np.maximum(
                        0.001, m * np.hypot(dx, dy)
                    )
                    value -= np.clip(1 - dist, 0, 1) * 73
                value[~ok] = 255
                buf = io.BytesIO()
                Image.fromarray(value[3:-3, 3:-3].astype("u1")).save(
                    buf, "WEBP", quality=52, method=2
                )
                out.write(
                    f'<script type="application/octet-stream" id="r{z}-{tx}-{ty}">'
                    + base64.b64encode(buf.getvalue()).decode()
                    + "</script>\n"
                )
        print(f"Rzeźba terenu {z} · {out.tell() / 1e6:.2f} MB", flush=True)


def tiles(dest, out):
    info = json.loads((dest / "overview.json").read_bytes())
    limits, points, scores = roads(dest, info)
    layers, labels = terrain.local("merged")
    origin = (points.min(0) // 32 - 4) * 32
    size = (points.max(0) // 32 + 5) * 32 - origin
    print("Raster", size, flush=True)
    bg = background(layers, origin, size)
    palette = BASE.copy()
    stops = np.array([[16, 155, 149], [246, 190, 54], [229, 64, 50]])
    for score in range(15, 36):
        palette.append(
            tuple(
                round(np.interp(score, [35 / 3, 70 / 3, 35], channel))
                for channel in stops.T
            )
        )
    colors = (np.clip(scores.round(), 15, 35) - 15 + len(BASE)).astype("u1")
    for z in range(ZOOM, 7, -1):
        factor = 1 << (ZOOM - z)
        ox, oy = origin // factor
        x, y = ((points - origin) // factor).T
        view = bg.copy()
        # Prefer the highest visible score when several samples share a pixel.
        for dx in [-1, 0, 1] if z >= 12 else [0, 1]:
            for dy in [-1, 0, 1] if z >= 12 else [0, 1]:
                np.maximum.at(view, (y + dy, x + dx), colors)
        im = Image.fromarray(view)
        for tx in range(ox // TILE, (ox + im.width - 1) // TILE + 1):
            for ty in range(oy // TILE, (oy + im.height - 1) // TILE + 1):
                left, top = tx * TILE - ox, ty * TILE - oy
                tile = im.crop((left, top, left + TILE, top + TILE))
                if not tile.getbbox():
                    continue
                tile.putpalette(bytes(np.array(palette, "u1")))
                buf = io.BytesIO()
                tile.convert("RGB").save(buf, "WEBP", lossless=True, method=2)
                out.write(
                    f'<script type="application/octet-stream" id="t{z}-{tx}-{ty}">'
                    + base64.b64encode(buf.getvalue()).decode()
                    + "</script>\n"
                )
        print(f"Powiększenie {z} · zapisano {out.tell() / 1e6:.2f} MB", flush=True)
        if z > 8:
            if z == 13:
                bg = bg.copy()
                bg[bg == 6] = 0
            if z == 12:
                bg = bg.copy()
                bg[bg == 4] = 0
                bg[bg == 3] = 0
            bg = np.maximum(
                np.maximum(bg[::2, ::2], bg[1::2, ::2]),
                np.maximum(bg[::2, 1::2], bg[1::2, 1::2]),
            )
    topo(out, origin, size)
    summits = peaks(limits, labels)
    weights = merged.members()[0]["config"]["weights"]
    return {
        "analysis": {k: info["config"][k] for k in ("step", "directions", "range_km")},
        "weights": [round(100 * w / sum(weights), 1) for w in weights],
        "bounds": limits,
        "nativeZoom": ZOOM,
        "labels": [a for a in labels if a[3] in ("city", "town", "village")] + summits,
        "towns": info["config"].get("towns", []),
    }
