"""Build a self-contained static data release from the local merged atlas."""

import base64
import gzip
import json
import re
import shutil
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import numpy as np
import shapely as s

import atlas
import lite_map
import road_types
import terrain

ROOT = Path(__file__).resolve().parent


def compact(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def export_data(dest):
    d = atlas.layer("merged")
    categories = (*road_types.DEFAULT, "track", "walk")
    ids = d.filter(np.arange(len(d.a)), "", "0", 15, 0, "", ",".join(categories))
    if not len(ids):
        raise ValueError("Brak wyników dla wybranych filtrów.")
    config = atlas.overview()["config"]
    # Allowlist the public fields. No local paths, job IDs or source files.
    config = {
        k: config[k]
        for k in ("areas", "step", "range_km", "directions", "towns")
        if k in config
    }
    info = {
        "id": "merged",
        "config": config,
        "samples": len(ids),
        "km": float(d.f[ids, 9].sum(dtype=float)) / 1000,
        "categories": {k: road_types.LABELS[k] for k in categories},
        "default_categories": road_types.DEFAULT,
        "tiles": [],
    }
    # One owner per segment. Use actual endpoint bounds for boundary queries.
    grid = d.a[ids, 4] // 3500000 * 10000 + d.a[ids, 5] // 2500000
    # Optional layers travel separately so the default view stays small.
    groups = ("", "track", "walk")
    codes = np.zeros(len(road_types.LABELS), dtype=np.int32)
    for code, category in enumerate(groups[1:], 1):
        codes[list(road_types.LABELS).index(category)] = code
    grid = grid * len(groups) + codes[d.categories[d.way[ids]]]
    (dest / "data").mkdir()
    for key in np.unique(grid):
        subset = ids[grid == key]
        a = d.a[subset].copy()
        ways, local = np.unique(d.way[subset], return_inverse=True)
        table = []
        for i in ways:
            osm, t = d.ways[i]
            tags = {
                k: t[k]
                for k in (
                    "name",
                    "name:pl",
                    "ref",
                    "unsigned_ref",
                    "highway",
                    "surface",
                    "road_class",
                    "routes",
                    "access",
                    "foot",
                    "bicycle",
                    "motor_vehicle",
                    "bridge",
                    "tunnel",
                )
                if k in t
            }
            way_groups = [k for k, g in d.groups.items() if g[i]]
            table.append(
                [osm, tags, list(road_types.LABELS)[d.categories[i]], way_groups]
            )
        a[:, 10] = (local << 3) | (a[:, 10] & 7)
        bbox = [int(fn(a[:, [i, i + 2]])) for fn in (np.min, np.max) for i in (0, 1)]
        header = compact(table)
        header += b" " * (-len(header) % 4)
        # Delta coding and column-major order keep exact float32 values.
        a[1:, :6] = np.diff(a[:, :6], axis=0)
        raw = (
            len(header).to_bytes(4, "little")
            + header
            + a.astype("<i4").tobytes(order="F")
        )
        cell, code = divmod(int(key), len(groups))
        group = groups[code]
        name = f"data/{cell}{group}.bin"
        (dest / name).write_bytes(gzip.compress(raw, compresslevel=6, mtime=0))
        info["tiles"].append([name, bbox, len(a), group])
    if len({tile[0] for tile in info["tiles"]}) != len(info["tiles"]):
        raise ValueError("Powtarzające się nazwy kafli.")
    (dest / "overview.json").write_bytes(compact(info))
    print(
        f"{len(ids)} próbek, {info['km']:.2f} km, {len(info['tiles'])} kafli",
        flush=True,
    )


def assets(dest):
    (dest / ".nojekyll").touch()
    (dest / "web").mkdir()
    for file in ("map.js", "atlas.js", "pages.js", "style.css", "atlas.css"):
        shutil.copyfile(ROOT / "web" / file, dest / "web" / file)
    leaflet = ROOT / "node_modules/leaflet"
    shutil.copytree(leaflet / "dist/images", dest / "leaflet/images")
    for file in ("leaflet.js", "leaflet.css"):
        shutil.copyfile(leaflet / "dist" / file, dest / "leaflet" / file)
    shutil.copyfile(leaflet / "LICENSE", dest / "leaflet/LICENSE")
    html = (ROOT / "web/index.html").read_text(encoding="utf8")
    html = html.replace('href="/', 'href="').replace('src="/', 'src="')
    html = html.replace(
        "window.offline=null", "window.offline=null;window.preview={pages:true}"
    )
    html = html.replace(
        '<script src="web/map.js">',
        '<link rel="stylesheet" href="web/atlas.css"><script src="web/pages.js"></script><script src="web/atlas.js"></script><script src="web/map.js">',
    )
    (dest / "index.html").write_text(html, encoding="utf8")


def background_data():
    """Generalize cached OSM vectors in zoom-20 pixels for the portable viewer."""
    layers, labels = terrain.local("merged")
    groups = {}
    for kind, points, offsets, lo, hi in layers:
        if kind not in {"main", "street", "forest", "water", "river", "stream"}:
            continue
        counts = np.diff(offsets)
        keep = (counts >= 2) & (
            np.max(hi - lo, axis=1) > (500 if kind == "forest" else 0)
        )
        if not keep.any():
            continue
        lines = s.linestrings(
            points[np.repeat(keep, counts)],
            indices=np.repeat(np.arange(keep.sum()), counts[keep]),
        )
        lines = s.simplify(
            lines, 90 if kind == "forest" else 20, preserve_topology=False
        )
        coords = s.get_coordinates(lines).astype("<i4")
        groups.setdefault(kind, []).append((s.get_num_coordinates(lines), coords))
    vectors = []
    for kind, parts in groups.items():
        counts = np.concatenate([p[0] for p in parts]).astype("<i4")
        coords = np.concatenate([p[1] for p in parts])
        coords[1:] = np.diff(coords, axis=0)
        raw = counts.tobytes() + coords.tobytes()
        vectors.append(
            [
                kind,
                len(counts),
                base64.b64encode(gzip.compress(raw, compresslevel=3, mtime=0)).decode(),
            ]
        )
    return {
        "labels": [
            label for label in labels if label[3] in ("city", "town", "village")
        ],
        "vectors": vectors,
    }


def inline_assets(dest, html):
    def stylesheet(match):
        css = (dest / match[1]).read_text(encoding="utf8")

        def inline_png(ref):
            png = (dest / "leaflet" / ref[1]).read_bytes()
            return "url(data:image/png;base64," + base64.b64encode(png).decode() + ")"

        return (
            "<style>"
            + re.sub(r"url\((images/[\w.-]+\.png)\)", inline_png, css)
            + "</style>"
        )

    def script(match):
        js = (dest / match[1]).read_text(encoding="utf8")
        return "<script>" + js.replace("</script", r"<\/script") + "\n</script>"

    html = re.sub(r'<link rel="stylesheet" href="([^"]+)" */?>', stylesheet, html)
    html = re.sub(r'<script src="([^"]+)"></script>', script, html)
    license_text = (dest / "leaflet/LICENSE").read_text(encoding="utf8")
    return html.replace(
        "</title>", "</title><!-- Leaflet\n" + license_text + "-->\n", 1
    )


def lightweight(dest, target):
    html = inline_assets(dest, (ROOT / "web/lite.html").read_text(encoding="utf8"))
    before, after = html.split("<!--DATA-->")
    with target.open("w", encoding="utf8", newline="\n") as out:
        out.write(before)
        info = lite_map.tiles(dest, out)
        out.write(
            '<script type="application/json" id="data">'
            + compact(info).decode().replace("<", r"\u003c")
            + "</script>"
            + after
        )


def single_file(dest, target):
    """Inline the same Pages release. Keep compressed tiles separate for lazy decoding."""
    html = (dest / "index.html").read_text(encoding="utf8")
    info = json.loads((dest / "overview.json").read_bytes())
    html = html.replace(
        "window.preview={pages:true}", "window.preview={pages:true,bundle:true}"
    )

    html = inline_assets(dest, html)
    before, after = html.split("<script>window.offline=null", 1)
    with target.open("w", encoding="utf8", newline="\n") as out:
        out.write(before)
        for key, obj in [("overview", info), ("baselayer", background_data())]:
            out.write(
                f'<script type="application/json" id="{key}">'
                + compact(obj).decode().replace("<", r"\u003c")
                + "</script>\n"
            )
        for name, *_ in info["tiles"]:
            encoded = base64.b64encode((dest / name).read_bytes()).decode()
            out.write(
                f'<script type="application/octet-stream" id="{name}">{encoded}</script>\n'
            )
        out.write("<script>window.offline=null" + after)


def main():
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".pages-build-") as folder:
        dest = Path(folder)
        export_data(dest)
        assets(dest)
        atlas.read_layer.cache_clear()
        for name, make in [
            ("GoForViews.html", lightweight),
            ("GoForViews-Interaktywny.html", single_file),
        ]:
            print(f"Tworzę {name}…", flush=True)
            standalone = dest / name
            make(dest, standalone)
            standalone.replace(ROOT / name)
        with ZipFile(dest / "widoki-pages.zip", "w", ZIP_DEFLATED) as out:
            for file in sorted(dest.rglob("*")):
                if file.is_file() and file.suffix != ".zip":
                    out.write(file, file.relative_to(dest))
        (dest / "widoki-pages.zip").replace(ROOT / "widoki-pages.zip")
        # Update generated files only. The ZIP always contains a clean release.
        shutil.copytree(dest, ROOT / "pages", dirs_exist_ok=True)
        print(
            "Gotowe: GoForViews.html, GoForViews-Interaktywny.html, pages/index.html i widoki-pages.zip"
        )


if __name__ == "__main__":
    main()
