// Static transport for the shared Leaflet viewer. Tiles contain disjoint samples.
const pagesCache = new Map();
async function inflatePages(stream) {
  return new Response(
    stream.pipeThrough(new DecompressionStream("gzip")),
  ).arrayBuffer();
}
async function bundledOverview() {
  const overview = JSON.parse($("overview").textContent);
  localData = JSON.parse($("baselayer").textContent);
  $("overview").remove();
  $("baselayer").remove();
  for (const layer of localData.vectors) {
    const count = layer[1];
    const compressed = decodeBytes(layer[2]);
    layer[2] = null;
    const a = (layer.data = new Int32Array(
      await inflatePages(new Blob([compressed]).stream()),
    ));
    for (let i = count + 2; i < a.length; i++) a[i] += a[i - 2];
  }
  return overview;
}
async function pagesTile([name, bounds, count], signal) {
  if (pagesCache.has(name)) return pagesCache.get(name);
  let stream;
  if (window.preview.bundle) {
    stream = new Blob([decodeBytes($(name).textContent)]).stream();
  } else {
    const response = await fetch(name, { signal });
    if (!response.ok) throw Error("Nie udało się odczytać kafla " + name);
    stream = response.body;
  }
  const buf = await inflatePages(stream);
  const end = 4 + new DataView(buf).getUint32(0, true);
  if (buf.byteLength !== end + 44 * count)
    throw Error("Niepełny kafel " + name);
  const ways = JSON.parse(
    new TextDecoder().decode(new Uint8Array(buf, 4, end - 4)),
  );
  const a = new Int32Array(buf, end),
    f = new Float32Array(buf, end);
  for (let col = 0; col < 6; col++)
    for (let i = col * count + 1; i < (col + 1) * count; i++) a[i] += a[i - 1];
  const tile = { ways, a, f, count };
  pagesCache.set(name, tile);
  return tile;
}

async function pagesViewport(info, query, signal) {
  const q = Object.fromEntries(query);
  const bounds = [q.w, q.s, q.e, q.n].map((x) => x * 1e7);
  const pad = +q.padding;
  const view = map.getSize();
  const near = L.latLngBounds(
    map.containerPointToLatLng([-pad, -pad]),
    map.containerPointToLatLng([view.x + pad, view.y + pad]),
  );
  const box = [
    near.getWest(),
    near.getSouth(),
    near.getEast(),
    near.getNorth(),
  ].map((x) => x * 1e7);
  const low = +q.low,
    wide = +q.wide,
    heat = +q.heat,
    top = +q.top;
  const [west, south, east, north] = bounds;
  const [left, bottom, right, upper] = box;
  const whole = +q.top && q.whole === "true";
  const categories = new Set(q.categories.split(","));
  // The bitmap and its hit coordinates share a fixed geographic origin.
  // Reuse them only if both the data and the pixels cover the new viewport.
  const key = JSON.stringify([
    q.z,
    q.categories,
    q.asphalt,
    q.kind,
    q.search,
    low,
    wide,
    q.top,
    q.heat,
    q.whole,
    q.gap,
    $("dots").checked,
    $("showData").checked,
    $("weight").value,
    $("cap").value,
    $("opacity").value,
    devicePixelRatio,
  ]);
  const corner = canvasCorner && map.latLngToContainerPoint(canvasCorner);
  const reuse =
    record?.key === key &&
    record.screen &&
    canvasZoom === map.getZoom() &&
    corner &&
    corner.x <= -10 &&
    corner.y <= -10 &&
    corner.x + parseFloat(overlay.style.width) >= view.x + 10 &&
    corner.y + parseFloat(overlay.style.height) >= view.y + 10 &&
    record.near.contains(map.getBounds());
  const selected = info.tiles.filter(
    ([, , , group]) => whole || !group || categories.has(group),
  );
  const complete = selected.every(
    ([, [w, s, e, n]]) => w >= west && s >= south && e <= east && n <= north,
  );
  if (reuse && complete && record.complete)
    return { meta: record.complete, record: { ...record }, reuse: true };
  const wanted = selected.filter(
    ([, [w, s, e, n]]) =>
      whole || (w <= right && e >= left && n >= bottom && s <= upper),
  );
  const tiles = await Promise.all(wanted.map((t) => pagesTile(t, signal)));
  signal.throwIfAborted();

  const search = q.search.trim().toLowerCase();
  const capacity = reuse ? 0 : tiles.reduce((v, t) => v + t.count, 0);
  const data = new Int32Array(capacity * 7),
    floats = new Float32Array(data.buffer);
  const meta = { count: 0, total: 0, length: 0, asphalt: 0, top: [], heat: [] };
  const cells = new Map(),
    rank = [];
  let used = 0,
    base = 0;
  function detail(id) {
    for (const { a, f, ways, count: n } of tiles) {
      if (id >= n) {
        id -= n;
        continue;
      }
      const pos = (c) => [a[id + c * n] / 1e7, a[id + (c + 1) * n] / 1e7];
      const flags = a[id + 10 * n],
        [osm, tags] = ways[flags >> 3];
      const score = [
        f[id + 6 * n],
        f[id + 7 * n],
        f[id + 8 * n],
        ...Array(8).fill(0),
        (flags >> 1) & 3,
        Boolean(flags & 1),
      ];
      return [pos(0), pos(2), score, osm, tags, f[id + 9 * n], pos(4)];
    }
  }
  const styleKey = JSON.stringify([q.categories, q.kind, q.asphalt, search]);
  for (const tile of tiles) {
    const { ways, a, f, count: n } = tile;
    if (tile.styleKey !== styleKey) {
      tile.styles = ways.map(([, t, k, g]) => {
        const asphalt = t.surface === "asphalt";
        const chosen = categories.has(k);
        const ok =
          chosen &&
          (q.asphalt !== "true" || asphalt) &&
          (!q.kind || g.includes(q.kind)) &&
          (!search ||
            [
              t.name,
              t["name:pl"],
              t.ref,
              t.unsigned_ref,
              ...Object.values(t.routes).map((r) => r[0]),
            ]
              .join("\n")
              .toLowerCase()
              .includes(search));
        return {
          style: asphalt ? 2 : +g.includes("street"),
          ok,
          asphalt: chosen && asphalt,
        };
      });
      tile.styleKey = styleKey;
    }
    const styles = tile.styles;
    for (let i = 0; i < n; i++) {
      const x = a[i],
        y = a[i + n],
        X = a[i + 2 * n],
        Y = a[i + 3 * n],
        score = f[i + 6 * n],
        len = f[i + 9 * n];
      const longitude = a[i + 4 * n] / 1e7,
        latitude = a[i + 5 * n] / 1e7;
      if (whole) rank.push([score, base + i, latitude, longitude]);
      const minX = Math.min(x, X),
        maxX = Math.max(x, X),
        minY = Math.min(y, Y),
        maxY = Math.max(y, Y);
      if (minX > right || maxX < left || minY > upper || maxY < bottom)
        continue;
      const visible =
        minX <= east && maxX >= west && minY <= north && maxY >= south;
      const style = styles[a[i + 10 * n] >> 3];
      if (visible) {
        meta.total += len;
        if (style.asphalt) meta.asphalt += len;
      }
      if (!style.ok || score < low || f[i + 7 * n] < wide) continue;
      if (!reuse) {
        data[used++] = x;
        data[used++] = y;
        data[used++] = X;
        data[used++] = Y;
        floats[used++] = score;
        data[used++] = style.style;
        data[used++] = base + i;
      }
      if (!visible) continue;
      meta.count++;
      meta.length += len;
      if (top && !whole) rank.push([score, base + i, latitude, longitude]);
      if (heat) {
        const scale = heat / 111320;
        const row = Math.floor(latitude / scale);
        const lat = (row + 0.5) * scale,
          dx = scale / Math.cos((lat * Math.PI) / 180);
        const col = Math.floor(longitude / dx),
          key = row + ":" + col;
        if (!cells.has(key)) cells.set(key, [(col + 0.5) * dx, lat, 0]);
        cells.get(key)[2] += len;
      }
    }
    base += n;
  }
  meta.heat = [...cells.values()];
  rank.sort((a, b) => b[0] - a[0]);
  const chosen = [];
  for (const [, id, lat, lon] of rank) {
    const point = L.latLng(lat, lon);
    if (chosen.some((p) => p.distanceTo(point) < +q.gap)) continue;
    chosen.push(point);
    meta.top.push(detail(id));
    if (chosen.length >= +q.top) break;
  }
  if (reuse)
    return {
      meta,
      record: { ...record, complete: complete ? meta : null },
      reuse: true,
    };
  return {
    meta,
    record: {
      key,
      near,
      complete: complete ? meta : null,
      detail,
      data: data.subarray(0, used),
      floats: floats.subarray(0, used),
    },
  };
}
