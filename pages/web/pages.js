// Static transport for the shared Leaflet viewer. Tiles contain disjoint samples.
const pagesCache = new Map();
async function pagesTile([name, bounds, count], signal) {
  if (pagesCache.has(name)) return pagesCache.get(name);
  const response = await fetch(name, { signal });
  if (!response.ok) throw Error("Nie udało się odczytać kafla " + name);
  const stream = response.body.pipeThrough(new DecompressionStream("gzip"));
  const buf = await new Response(stream).arrayBuffer();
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
  const near = map
    .getBounds()
    .pad(pad / Math.min(map.getSize().x, map.getSize().y));
  const box = [
    near.getWest(),
    near.getSouth(),
    near.getEast(),
    near.getNorth(),
  ].map((x) => x * 1e7);
  const intersects = ([w, s, e, n], x, y, X, Y) =>
    Math.min(x, X) <= e &&
    Math.max(x, X) >= w &&
    Math.min(y, Y) <= n &&
    Math.max(y, Y) >= s;
  const whole = +q.top && q.whole === "true";
  const categories = new Set(q.categories.split(","));
  const wanted = info.tiles.filter(
    ([, bbox, , group]) =>
      whole || ((!group || categories.has(group)) && intersects(box, ...bbox)),
  );
  const tiles = await Promise.all(wanted.map((t) => pagesTile(t, signal)));
  signal.throwIfAborted();

  const search = q.search.trim().toLowerCase();
  const capacity = tiles.reduce((v, t) => v + t.count, 0);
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
  for (const { ways, a, f, count: n } of tiles) {
    const styles = ways.map(([, t, k, g]) => {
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
      if (!intersects(box, x, y, X, Y)) continue;
      const visible = intersects(bounds, x, y, X, Y);
      const style = styles[a[i + 10 * n] >> 3];
      if (visible) {
        meta.total += len;
        if (style.asphalt) meta.asphalt += len;
      }
      if (!style.ok || score < +q.low || f[i + 7 * n] < +q.wide) continue;
      data[used++] = x;
      data[used++] = y;
      data[used++] = X;
      data[used++] = Y;
      floats[used++] = score;
      data[used++] = style.style;
      data[used++] = base + i;
      if (!visible) continue;
      meta.count++;
      meta.length += len;
      if (+q.top && !whole) rank.push([score, base + i, latitude, longitude]);
      if (+q.heat) {
        const scale = +q.heat / 111320;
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
  return {
    meta,
    record: {
      detail,
      data: data.subarray(0, used),
      floats: floats.subarray(0, used),
    },
  };
}
