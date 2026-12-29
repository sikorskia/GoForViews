"""Render an offline basemap from local OpenStreetMap features, without tile downloads."""

import base64
import gzip
import json
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from pyproj import Transformer
import shapely as s
from rasterio.features import rasterize
from rasterio.transform import from_bounds
import catalog as c
from engine import image, query
from types import SimpleNamespace


def place_labels(bounds):
    (south, west), (north, east) = bounds
    bbox = f"({south:.6f},{west:.6f},{north:.6f},{east:.6f})"
    nodes = query(
        SimpleNamespace(
            cache=c.ROOT, overpass="https://overpass-api.de/api/interpreter"
        ),
        'node[place~"^(city|town|village|hamlet|suburb|neighbourhood|isolated_dwelling)$"][name]'
        + bbox
        + ";out body;",
    )
    labels = []
    for node in nodes:
        tags = node["tags"]
        labels.append(
            [
                node["lat"],
                node["lon"],
                tags.get("name:pl") or tags["name"],
                tags["place"],
            ]
        )

    def priority(a):
        distance = (a[0] - (south + north) / 2) ** 2 + (a[1] - (west + east) / 2) ** 2
        return (
            {"city": 0, "town": 1, "village": 2, "hamlet": 3}.get(a[3], 4),
            distance,
        )

    return sorted(labels, key=priority)


def encode_paths(vectors, kind, geometries):
    parts = s.get_parts(geometries)
    polygons = s.get_rings(parts)
    lines = parts[s.get_type_id(parts) == 1]
    paths = np.concatenate((polygons, lines))
    if not len(paths):
        return
    coords = s.get_coordinates(paths)
    coords[:, 1] *= -1
    coords = np.rint((coords / 40075016.68557849 + 0.5) * 2**28).astype("<i4")
    counts = s.get_num_coordinates(paths).astype("<i4")
    vectors.append(
        [
            kind,
            len(paths),
            base64.b64encode(counts.tobytes() + coords.tobytes()).decode(),
        ]
    )


def render(areas, features=None):
    to_web = Transformer.from_crs(2180, 3857, always_xy=True)
    from_web = Transformer.from_crs(3857, 4326, always_xy=True)
    wgs = Transformer.from_crs(4326, 3857, always_xy=True)
    region = s.union_all([c.shape(a) for a in areas])
    x, y, X, Y = to_web.transform_bounds(*region.bounds)
    side = max(X - x, Y - y) * 1.32
    x, y = (x + X - side) / 2, (y + Y - side) / 2
    box = x, y, x + side, y + side
    size = 4096
    scale = size / side
    transform = from_bounds(*box, size, size)

    def pixel(lon, lat):
        a, b = wgs.transform(lon, lat)
        return (a - x) * scale, size - (b - y) * scale

    roads = {}
    obstacles = {}
    req = dict(areas=areas, range_km=5, kinds=["roads"])
    for row in c.plan(req):
        if row["state"] != "ready":
            continue
        if row["unit"][0] == "obs":
            obstacles.update(c.load(row))
        elif row["unit"][0] == "roads":
            roads.update(c.load(row))

    def project(geoms):
        return s.transform(s.from_wkb(geoms), to_web.transform, interleaved=False)

    # Project once to fixed-point Web Mercator for sharp rendering at any zoom.
    vectors = []

    def add_paths(kind, geometries):
        encode_paths(vectors, kind, geometries)

    layer = np.zeros((size, size), "B")
    for code in (10, 8):
        items = [w for z, w in obstacles.values() if z == code]
        if items:
            shapes = project(items)
            shapes = shapes[s.intersects(shapes, s.box(*box))]
            if len(shapes):
                add_paths("forest" if code == 10 else "building", shapes)
                rasterize(((g, code) for g in shapes), out=layer, transform=transform)
    colors = np.full((256, 3), [244, 241, 231], dtype="uint8")
    colors[10] = [181, 217, 164]
    colors[8] = [195, 182, 175]
    base = Image.fromarray(colors[layer])
    draw = ImageDraw.Draw(base)
    labels = []
    water = {"water": [], "river": [], "stream": []}
    if features:
        for obj in json.loads(gzip.decompress(Path(features).read_bytes())):
            t = obj["tags"]
            if obj["type"] == "node":
                labels.append(
                    [obj["lat"], obj["lon"], t["name"], t.get("place", "peak")]
                )
            else:
                pts = [pixel(p["lon"], p["lat"]) for p in obj["geometry"] if p]
                if len(pts) < 2:
                    continue
                if t.get("natural") == "water" and len(pts) > 2:
                    water["water"].append(pts)
                    draw.polygon(pts, "#98cee6")
                elif t.get("waterway"):
                    water["river" if t["waterway"] == "river" else "stream"].append(pts)
                    draw.line(
                        pts, "#8ac7e7", width=6 if t["waterway"] == "river" else 2
                    )
    for kind, paths in water.items():
        add_paths(
            kind,
            [
                s.LineString([(x + a / scale, y + (size - b) / scale) for a, b in pts])
                for pts in paths
            ],
        )
    if roads:
        road_shapes = [[], [], []]
        groups = [[], [], []]
        geoms = project([w for t, w in roads.values()])
        for g, (t, _) in zip(geoms, roads.values()):
            h = t["highway"]
            idx = (
                2
                if h in ["primary", "secondary", "motorway", "trunk", "tertiary"]
                else 0
                if h in ["path", "track", "footway", "steps", "cycleway"]
                else 1
            )
            road_shapes[idx].append(g)
            groups[idx].append(
                [
                    ((a - x) * scale, size - (b - y) * scale)
                    for a, b in g.simplify(1.5).coords
                ]
            )
        for kind, paths in zip(["path", "street", "main"], road_shapes):
            add_paths(kind, paths)
        for lines, color, width in [
            (groups[0], "#b8b2a1", 1),
            (groups[1], "#cecac0", 4),
            (groups[1], "white", 2),
            (groups[2], "#dbac77", 8),
            (groups[2], "#ffe1a0", 5),
        ]:
            for pts in lines:
                draw.line(pts, color, width=width)
    west, south, east, north = from_web.transform_bounds(*box)
    return dict(
        url=image(np.asarray(base), "WEBP"),
        bounds=[[south, west], [north, east]],
        labels=labels,
        vectors=vectors,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("area")
    parser.add_argument("--features")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    with c.db() as conn:
        area = json.loads(
            conn.execute("select data from areas where id=?", (args.area,)).fetchone()[
                0
            ]
        )
    data = render([area], args.features)
    Path(args.output).write_text(json.dumps(data), encoding="utf8")
