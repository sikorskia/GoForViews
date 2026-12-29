"""Subtract published all-road coverages from the PRG boundary in EPSG:2180."""

import collections
import sys
import time
import xml.etree.ElementTree as ET

import shapely as s
from numba import config as numba_config

import catalog as c
import merged
import worker


def boundary():
    root = ET.parse(c.ROOT / "import/malopolska.gml")
    assert root.findtext(".//{*}JPT_KOD_JE") == "12"
    rings = [
        list(zip(*[iter(map(float, t.text.replace(",", " ").split()))] * 2))
        for t in root.findall(".//{*}LinearRing/{*}coordinates")
    ]
    region = s.Polygon(rings[0], rings[1:])
    assert region.is_valid and 15000 < region.area / 1e6 < 15300
    return region


def plan():
    province = boundary()
    results = [
        r
        for r in merged.members()
        if r["config"]["kinds"] == ["roads"] and not r["config"]["asphalt_only"]
    ]
    if not results or results[0]["profile"] != "web-srtmgl1-v1":
        raise ValueError("Potrzebna jest zgodna mapa bazowa SRTM.")
    config = results[0]["config"]
    if config["weights"] != [30, 25, 15, 10, 10, 10]:
        raise ValueError("Wymagany jest standardowy profil wag.")
    coverage = s.union_all([c.shape(a) for r in results for a in r["config"]["areas"]])
    missing = province.difference(coverage)
    print(
        "PRG",
        province.area / 1e6,
        "missing km2",
        missing.area / 1e6,
        "results",
        len(results),
    )
    for i, j in sorted(c.grid(missing)):
        part = missing.intersection(
            s.box(i * 10000, j * 10000, (i + 1) * 10000, (j + 1) * 10000)
        )
        if part.area < 0.000001:
            continue
        # A seed at the centre selects just this source cell and its dependencies.
        # Only the actual difference polygon is used for clipping roads.
        point = c.REV.transform(i * 10000 + 5000, j * 10000 + 5000)
        area = dict(
            name=f"Małopolska {i}-{j}",
            geometry=dict(type="Point", coordinates=point),
            radius=1,
        )
        yield (
            i,
            j,
            part,
            dict(
                config,
                areas=[area],
                threads=min(numba_config.NUMBA_NUM_THREADS, 12),
                batch=5000,
            ),
        )


def sources(reqs):
    rows = {}
    for i, j, part, req in reqs:
        for r in c.plan(req, verify=False):
            rows[r["id"]] = r
    todo = [r for r in rows.values() if r["state"] != "ready"]
    print(
        len(reqs),
        "regions",
        len(rows),
        "sources",
        collections.Counter(r["unit"][0] for r in todo),
    )
    return todo


def fetch(reqs):
    for i, r in enumerate(sources(reqs)):
        print(time.strftime("%H:%M:%S"), i, r["id"], flush=True)
        try:
            with worker.execution_slot(wait=True):
                c.download(r)
        except (RuntimeError, ValueError, OSError) as e:
            print("ERROR", r["id"], repr(e), flush=True)


if __name__ == "__main__":
    reqs = list(plan())
    if "fetch" in sys.argv:
        fetch(reqs)
    else:
        sources(reqs)
