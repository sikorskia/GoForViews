"""Union of compatible published analyses, without rerunning the visibility engine."""

import json
import os
import threading
from tempfile import NamedTemporaryFile
import numpy as np
import catalog as c
import app

lock = threading.Lock()


def members():
    results = app.results()
    if not results:
        return []

    def profile(r):
        cfg = r["config"]
        return (
            r["profile"],
            *(
                cfg.get(k)
                for k in (
                    "step",
                    "range_km",
                    "directions",
                    "observer",
                    "building",
                    "forest",
                    "weights",
                )
            ),
        )

    reference = max(results, key=lambda r: r["km"])
    return [r for r in results if profile(r) == profile(reference)]


def union_indices(keys, spans, data):
    # Sort intervals by way/version, then ascending start and descending end.
    # Previous coverage is the running maximum along each source geometry.
    order = np.lexsort((-spans[:, 1], spans[:, 0], keys))
    start, end = spans[order].T
    key = keys[order]
    grouped = np.r_[0, np.flatnonzero(key[1:] != key[:-1]) + 1, len(key)]
    prior = np.empty_like(end)
    prior[grouped[:-1]] = -np.inf
    for i, j in zip(grouped[:-1], grouped[1:]):
        if j > i + 1:
            np.maximum.accumulate(end[i : j - 1], out=prior[i + 1 : j])
    keep = end > prior + 1e-6
    # In a partial overlap retain only the uncovered tail of the second segment.
    # The score remains the measured score at the original sample.
    for k in np.flatnonzero(keep & (prior > start + 1e-6)):
        idx = order[k]
        ratio = (prior[k] - start[k]) / (end[k] - start[k])
        data[idx, :2] = np.rint(
            data[idx, :2] + ratio * (data[idx, 2:4] - data[idx, :2])
        )
        data.view("<f4")[idx, 9] = end[k] - prior[k]
    return np.sort(order[keep])


def build(paths):
    dest = c.ROOT / ("combined-v1-" + c.digest([p.name for p in paths]) + ".npz")
    with lock:
        if dest.exists():
            return dest
        ways = []
        ids = {}
        arrays = []
        spans = []
        for path in paths:
            with np.load(path, allow_pickle=False) as z:
                table = json.loads(z["ways"].item())
                versions = json.loads(z["versions"].item())
                a = z["data"]
                spans.append(z["intervals"])
            indices = []
            for way, tags in table:
                key = (way, versions[str(way)])
                if key not in ids:
                    ids[key] = len(ways)
                    ways.append([way, tags])
                else:
                    ways[ids[key]][1]["routes"].update(tags.get("routes", {}))
                indices.append(ids[key])
            a[:, 10] = (np.asarray(indices, dtype=np.int32)[a[:, 10] >> 3] << 3) | (
                a[:, 10] & 7
            )
            arrays.append(a)
        data = np.concatenate(arrays)
        intervals = np.concatenate(spans)
        del arrays, spans, ids, table, versions, indices
        unique = union_indices(data[:, 10] >> 3, intervals, data)
        del intervals
        with NamedTemporaryFile(dir=c.ROOT, delete=False) as out:
            np.savez(
                out,
                data=data[unique],
                ways=json.dumps(ways, ensure_ascii=False).encode(),
                raw=len(data),
            )
        os.replace(out.name, dest)
        return dest


def province_index(members):
    """Only attach a complete province to the profile it was built against."""
    path = c.ROOT / "malopolska-index.json"
    if not path.is_file():
        return None
    index = json.loads(path.read_bytes())
    if not set(index["base"]).issubset({r["id"] for r in members}):
        return None
    return index
