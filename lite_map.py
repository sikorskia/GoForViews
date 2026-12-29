"""Raster pyramid for the portable default view. All geometry is local."""

import base64
import gzip
import io
import json

import numpy as np
from PIL import Image, ImageDraw

import terrain

ZOOM = 12
TILE = 512
COLORS = {"forest": 1, "water": 2, "stream": 3, "river": 3, "street": 4, "main": 5}
BASE = [
    (248, 246, 236),
    (208, 228, 196),
    (162, 210, 226),
    (155, 204, 222),
    (216, 211, 198),
    (221, 185, 139),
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
        print(f"Powiększenie {z} · zapisano {out.tell()/1e6:.2f} MB", flush=True)
        if z > 8:
            if z == 12:
                bg = bg.copy()
                bg[bg == 4] = 0
                bg[bg == 3] = 0
            bg = np.maximum(
                np.maximum(bg[::2, ::2], bg[1::2, ::2]),
                np.maximum(bg[::2, 1::2], bg[1::2, 1::2]),
            )
    return {
        "bounds": limits,
        "labels": [a for a in labels if a[3] in ("city", "town", "village")],
        "towns": info["config"].get("towns", []),
    }
