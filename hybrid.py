"""Height sources for the hybrid profile. X and Y in EPSG:2180."""

import gzip
import zipfile
import math
import numpy as np
import rasterio as rio
from rasterio.transform import from_origin
import engine

VERSION = "hybrid-pl-v1"
RES = {"nmt2": 2, "nmpt2": 2, "nmt5": 5}
PIXELS = 1000
BLOCK = 2000


def cells(geom):
    import shapely as s

    x, y, X, Y = geom.bounds
    for i in range(math.floor(x / BLOCK), math.ceil(X / BLOCK)):
        for j in range(math.floor(y / BLOCK), math.ceil(Y / BLOCK)):
            if geom.intersects(
                s.box(i * BLOCK, j * BLOCK, (i + 1) * BLOCK, (j + 1) * BLOCK)
            ):
                yield i, j


def units(i, j):
    # Fixed interpolation halo around each observer block, independent of selection.
    for kind, res in RES.items():
        pad = (500 if res == 2 else 5000) + 2 * res
        size = PIXELS * res
        for x in range(
            (i * BLOCK - pad) // size, math.ceil(((i + 1) * BLOCK + pad) / size)
        ):
            for y in range(
                (j * BLOCK - pad) // size, math.ceil(((j + 1) * BLOCK + pad) / size)
            ):
                yield kind, x, y


def bounds(kind, i, j):
    size = PIXELS * RES[kind]
    return (i * size, j * size, (i + 1) * size, (j + 1) * size)


def wcs(kind, i, j):
    layer, code = (
        ("NMPT/GRID1/WCS/DigitalSurfaceModel", "DSM")
        if kind == "nmpt2"
        else ("NMT/GRID1/WCS/DigitalTerrainModel", "DTM")
    )
    box = ",".join(map(str, bounds(kind, i, j)))
    return (
        f"https://mapy.geoportal.gov.pl/wss/service/PZGIK/{layer}"
        "?SERVICE=WCS&VERSION=1.0.0&REQUEST=GetCoverage&FORMAT=image/x-aaigrid"
        f"&COVERAGE={code}_PL-EVRF2007-NH&BBOX={box}&CRS=EPSG:2180&RESPONSE_CRS=EPSG:2180"
        f"&WIDTH={PIXELS}&HEIGHT={PIXELS}"
    )


def write(path, a, transform, crs):
    with rio.open(
        path,
        "w",
        driver="GTiff",
        height=len(a),
        width=a.shape[1],
        count=1,
        dtype=a.dtype,
        transform=transform,
        crs=crs,
        compress="deflate",
        tiled=True,
    ) as dst:
        dst.write(a, 1)


def terrain(root, row, tmp):
    kind, i, j = row["unit"]
    res = RES[kind]
    box = bounds(kind, i, j)
    origin = wcs(kind, i, j)
    source = root / "import" / (row["id"] + ".tif")
    if source.is_file():
        origin = "file:///import/" + source.name
    else:
        source = engine.fetch(origin, tmp / "data.asc")
    with rio.open(source) as src:
        if (
            src.width != PIXELS
            or src.height != PIXELS
            or src.count != 1
            or (src.crs is not None and src.crs.to_epsg() != 2180)
            or (src.crs is None and src.driver != "AAIGrid")
            or not np.allclose(src.bounds, box, rtol=0, atol=0.01)
            or src.transform.e >= 0
            or src.transform.a <= 0
        ):
            raise ValueError(
                f"{row['id']}: oczekiwano siatki EPSG:2180 {res} m, zasięg {box}"
            )
        a = src.read(1, masked=True).astype("float32").filled(np.nan)
        if not np.isfinite(a).all() or a.min() < -100 or a.max() > 4000:
            raise ValueError(
                f"{row['id']}: niepełne dane Geoportalu. Przy granicy wybierz model globalny."
            )
    path = tmp / "data.tif"
    write(path, a, from_origin(box[0], box[3], res, res), 2180)
    return path, origin


def srtm(root, i, j, path):
    name = f"N{j:02}E{i:03}"
    filename = name + ".SRTMGL1.hgt.zip"
    url = "https://step.esa.int/auxdata/dem/SRTMGL1/" + filename
    source = root / "import" / filename
    if source.is_file():
        url = "file:///import/" + filename
    else:
        source = engine.fetch(url, path.parent / filename)
    with zipfile.ZipFile(source) as archive:
        entry = archive.getinfo(name + ".hgt")
        if entry.file_size != 3601**2 * 2:
            raise ValueError(f"{name}: błędny rozmiar SRTMGL1")
        raw = archive.read(entry)
    write_hgt(raw, i, j, path)
    return url


def skadi(root, i, j, path):
    name = f"N{j:02}E{i:03}.hgt.gz"
    url = f"https://s3.amazonaws.com/elevation-tiles-prod/skadi/N{j:02}/{name}"
    source = root / "import" / name
    if source.is_file():
        url = "file:///import/" + name
    else:
        source = engine.fetch(url, path.parent / name)
    with gzip.open(source) as stream:
        raw = stream.read(3601**2 * 2 + 1)
    write_hgt(raw, i, j, path)
    return url


def write_hgt(raw, i, j, path):
    if len(raw) != 3601**2 * 2:
        raise ValueError("Niepełny kafel HGT")
    a = np.frombuffer(raw, ">i2").reshape(3601, 3601).astype("int16")
    if a.min() == -32768:
        raise ValueError("Braki wysokości w HGT")
    step = 1 / 3600
    write(path, a, from_origin(i - step / 2, j + 1 + step / 2, step, step), 4326)


def mosaics(root, index, key, i, j):
    # Pixel centres align symmetrically around the block centre.
    arrays = {}
    for kind, res in RES.items():
        half = (BLOCK // 2 + (500 if res == 2 else 5000)) // res + 2
        a = np.full((2 * half, 2 * half), np.nan, dtype="f")
        x0 = (i * BLOCK + BLOCK // 2) // res - half
        y1 = (j * BLOCK + BLOCK // 2) // res + half
        for k, x, y in units(i, j):
            if k != kind:
                continue
            u, v = x * PIXELS - x0, y1 - (y + 1) * PIXELS
            left, top = max(0, u), max(0, v)
            right, bottom = min(len(a), u + PIXELS), min(len(a), v + PIXELS)
            with rio.open(root / index[key(k, x, y)]["path"]) as src:
                a[top:bottom, left:right] = src.read(
                    1, window=((top - v, bottom - v), (left - u, right - u))
                )
        if not np.isfinite(a).all():
            raise ValueError("Niepełna mozaika " + kind)
        arrays[kind] = a
    return arrays["nmt2"], arrays["nmpt2"], arrays["nmt5"]
