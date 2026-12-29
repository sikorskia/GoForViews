const $ = (id) => document.getElementById(id),
  map = L.map("map", {
    preferCanvas: true,
    zoomControl: false,
    maxZoom: 20,
  }).setView([49.70618, 20.42168], 13);
L.control.zoom({ position: "topright" }).addTo(map);
L.control.scale({ imperial: false }).addTo(map);
map.attributionControl.addAttribution(
  '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> · Copernicus DEM 2021 · GUGiK · Mapzen Terrain Tiles · NASA SRTMGL1',
);
const standalone = window.offline;
let localBackground = null,
  localData = standalone?.background;
function decodeBytes(data) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(data);
  const raw = atob(data),
    bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

// Keep the export in its binary layout. Full rows are needed only for popups and ranking.
function indexExport(payload) {
  const { ways, data } = payload,
    buffer = decodeBytes(data).buffer;
  const ints = new Int32Array(buffer),
    floats = new Float32Array(buffer);
  const n = ints.length / 11,
    ids = new Uint32Array(n),
    coords = new Float64Array(6 * n);
  const selected = new Uint8Array(n),
    buckets = new Map();
  let west = 180,
    east = -180,
    south = 90,
    north = -90;
  for (let id = 0; id < n; id++) {
    ids[id] = id;
    const i = id * 11,
      j = id * 6;
    for (let k = 0; k < 6; k += 2) {
      const lon = ints[i + k] / 1e7,
        lat = ints[i + k + 1] / 1e7;
      coords[j + k] = lon / 360 + 0.5;
      coords[j + k + 1] =
        0.5 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / (2 * Math.PI);
      if (k < 4) {
        west = Math.min(west, lon);
        east = Math.max(east, lon);
        south = Math.min(south, lat);
        north = Math.max(north, lat);
      }
    }
    const key =
      Math.floor(coords[j + 4] * 32768) * 32768 +
      Math.floor(coords[j + 5] * 32768);
    let cell = buckets.get(key);
    if (!cell) {
      cell = {
        ids: [],
        left: Infinity,
        right: -Infinity,
        top: Infinity,
        bottom: -Infinity,
      };
      buckets.set(key, cell);
    }
    cell.ids.push(id);
    cell.left = Math.min(cell.left, coords[j], coords[j + 2], coords[j + 4]);
    cell.right = Math.max(cell.right, coords[j], coords[j + 2], coords[j + 4]);
    cell.top = Math.min(cell.top, coords[j + 1], coords[j + 3], coords[j + 5]);
    cell.bottom = Math.max(
      cell.bottom,
      coords[j + 1],
      coords[j + 3],
      coords[j + 5],
    );
  }
  function visit(size, x, y, w, h, fn, all = false) {
    const l = (x - 12) / size,
      r = (x + w + 12) / size,
      t = (y - 12) / size,
      b = (y + h + 12) / size;
    for (const cell of buckets.values()) {
      if (cell.left > r || cell.right < l || cell.top > b || cell.bottom < t)
        continue;
      for (const id of cell.ids) if (all || selected[id]) fn(id);
    }
  }
  function row(id) {
    const i = id * 11,
      f = ints[i + 10],
      v = [floats[i + 6], floats[i + 7], floats[i + 8]];
    v[11] = (f >> 1) & 3;
    v[12] = !!(f & 1);
    const pair = (k) => [ints[i + k] / 1e7, ints[i + k + 1] / 1e7];
    return [pair(0), pair(2), v, ...ways[f >>> 3], floats[i + 9], pair(4)];
  }
  return {
    ints,
    floats,
    ids,
    ways,
    coords,
    visit,
    selected,
    row,
    bounds: [
      [south, west],
      [north, east],
    ],
  };
}
const packed = standalone ? indexExport(standalone) : null;
function unpack(standalone) {
  const { data, ways } = standalone;
  const bytes = decodeBytes(data);
  const ints = new Int32Array(bytes.buffer),
    floats = new Float32Array(bytes.buffer);
  const unpacked = [];
  for (let i = 0; i < ints.length; i += 11) {
    const f = ints[i + 10],
      [way, tags] = ways[f >>> 3];
    let score = [floats[i + 6], floats[i + 7], floats[i + 8]];
    score[11] = (f >> 1) & 3;
    score[12] = !!(f & 1);
    unpacked.push([
      [ints[i] / 1e7, ints[i + 1] / 1e7],
      [ints[i + 2] / 1e7, ints[i + 3] / 1e7],
      score,
      way,
      tags,
      floats[i + 9],
      [ints[i + 4] / 1e7, ints[i + 5] / 1e7],
    ]);
  }
  return unpacked;
}
if (standalone) {
  const { label, background } = standalone;
  window.offline = packed.ids;
  standalone.data = null;
  $("scope").textContent = label;
  document.title = label + " · GoForViews";
  if (background) useBackground(background);
}
function useBackground(background) {
  localBackground?.remove();
  localBackground = L.imageOverlay(background.url, background.bounds, {
    pane: "tilePane",
    zIndex: 0,
  });
}
const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  zIndex: 2,
});
let tileErrors = 0;
tiles.on("loading", () => {
  tileErrors = 0;
});
tiles.on("tileerror", () => {
  tileErrors++;
  $("tileStatus").textContent = localBackground
    ? "Brak części kafli online. W tle lokalna mapa OSM."
    : "Nie udało się wczytać części kafli OSM.";
});
tiles.on("load", () => {
  if (!tileErrors) $("tileStatus").textContent = "";
});
// File exports cannot supply an HTTP Referer. Never request public tiles from them.
function canUseTiles() {
  return (
    !standalone &&
    ["http:", "https:"].includes(location.protocol) &&
    !window.preview?.offline &&
    !(window.preview && localBackground)
  );
}
function toggleMap() {
  const on = $("basemap").checked;
  if (on && localBackground) localBackground.addTo(map);
  else localBackground?.remove();
  if (on && canUseTiles()) tiles.addTo(map);
  else {
    tiles.remove();
    $("tileStatus").textContent = "";
  }
  if (on && localBackground && !canUseTiles())
    $("tileStatus").textContent =
      "Lokalny podkład OSM · bez połączenia z internetem";
}
$("basemap").onchange = () => {
  toggleMap();
  queuePaint();
};
if (window.preview?.offline) {
  $("basemap").checked = false;
  $("basemap").parentElement.hidden = true;
}
if (!window.preview) toggleMap();
const shapes = L.layerGroup().addTo(map),
  coverage = L.layerGroup().addTo(map),
  lines = L.layerGroup().addTo(map);
let selected = new Set(
    window.preview
      ? []
      : JSON.parse(localStorage.getItem("widokiAreas") || "[]"),
  ),
  active = new Set(),
  areas = [],
  mode,
  anchor,
  preview,
  editing,
  rows = [],
  seq = 0;
function el(tag, parent, text, cls) {
  const node = document.createElement(tag);
  node.textContent = text ?? "";
  node.className = cls || "";
  parent.append(node);
  return node;
}
function button(parent, text, fn) {
  const b = el("button", parent, text);
  b.onclick = fn;
  return b;
}
function message(e) {
  $("error").textContent = e.message || String(e);
}
window.onunhandledrejection = (e) => message(e.reason);
async function api(url, body, method = body ? "POST" : "GET") {
  const res = await fetch(url, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok)
    throw Error(
      res.status === 409
        ? "Brakuje danych. Sprawdź pokrycie."
        : JSON.stringify(data.detail),
    );
  return data;
}
function checked(parent, text, value, fn) {
  let l = el("label", parent),
    i = el("input", l);
  i.type = "checkbox";
  i.checked = value;
  i.onchange = () => fn(i.checked);
  el("span", l, text);
  return i;
}
function shape(a) {
  let style = { color: "#116555", weight: 2, fillOpacity: 0.08 };
  return a.geometry.type === "Point"
    ? L.circle([...a.geometry.coordinates].reverse(), {
        ...style,
        radius: a.radius,
      })
    : L.rectangle(L.geoJSON(a.geometry).getBounds(), style);
}
function extent(g) {
  return g.getRadius
    ? g.getLatLng().toBounds(2 * g.getRadius())
    : g.getBounds();
}
function draw(k, a) {
  mode = k;
  anchor = null;
  editing = a;
  preview?.remove();
  $("map").classList.add("drawing");
  $("hint").textContent = "Kliknij środek lub pierwszy narożnik. Esc anuluje.";
}
function clear() {
  mode = null;
  anchor = null;
  preview?.remove();
  $("map").classList.remove("drawing");
  $("hint").textContent = "Wybierz kształt i zaznacz dwa punkty na mapie.";
}
document.onkeydown = (e) => {
  if (e.key === "Escape") clear();
};
$("circle").onclick = () => draw("circle");
$("rect").onclick = () => draw("rect");
function outline(p) {
  return mode === "circle"
    ? L.circle(anchor, {
        radius: Math.max(100, Math.min(40000, anchor.distanceTo(p))),
      })
    : L.rectangle([anchor, p]);
}
map.on("mousemove", (e) => {
  if (anchor) {
    preview?.remove();
    preview = outline(e.latlng).addTo(map);
  }
});
map.on("click", async (e) => {
  if (!mode) return;
  if (!anchor) {
    anchor = e.latlng;
    $("hint").textContent = "Kliknij krawędź koła lub przeciwległy narożnik.";
    return;
  }
  let g = outline(e.latlng),
    a = {
      name: editing?.name || "Obszar " + (areas.length + 1),
      geometry: g.toGeoJSON(7).geometry,
      radius: g.getRadius?.() || 1000,
    };
  clear();
  let r = await api(
    editing ? "/areas/" + editing.id : "/areas",
    a,
    editing ? "PATCH" : "POST",
  );
  selected.add(r.id);
  await listAreas();
});
function invalidate() {
  coverage.clearLayers();
  $("coverage").replaceChildren();
  $("error").textContent = "";
}
async function listAreas() {
  areas = await api("/areas");
  selected = new Set(
    [...selected].filter((i) => areas.some((a) => a.id === i)),
  );
  $("areas").replaceChildren();
  for (let a of areas) {
    let box = el("div", $("areas"), null, "card"),
      row = el("div", box, null, "row");
    checked(row, "", selected.has(a.id), (v) => {
      v ? selected.add(a.id) : selected.delete(a.id);
      paintAreas();
    });
    let name = el("input", row);
    name.type = "text";
    name.value = a.name;
    name.onchange = async () => {
      await api("/areas/" + a.id, { ...a, name: name.value }, "PATCH");
      listAreas();
    };
    let g = shape(a),
      b = extent(g),
      p = b.getNorthWest();
    el(
      "small",
      box,
      g.getRadius
        ? "Promień " + Math.round(a.radius) + " m"
        : "Powierzchnia " +
            (
              (p.distanceTo(b.getNorthEast()) *
                p.distanceTo(b.getSouthWest())) /
              1e6
            ).toFixed(2) +
            " km²",
    );
    let bar = el("div", box, null, "row");
    button(bar, "Pokaż", () => map.fitBounds(b));
    button(bar, "Przerysuj", () => draw(g.getRadius ? "circle" : "rect", a));
    button(bar, "Usuń", async () => {
      await api("/areas/" + a.id, null, "DELETE");
      listAreas();
    });
  }
  paintAreas();
}
function paintAreas() {
  localStorage.setItem("widokiAreas", JSON.stringify([...selected]));
  invalidate();
  shapes.clearLayers();
  for (let a of areas)
    if (selected.has(a.id)) {
      let g = shape(a).addTo(shapes);
      let handle = L.marker(g.getBounds().getCenter(), {
        draggable: true,
        icon: L.divIcon({ className: "rank", html: "✥", iconSize: [26, 26] }),
      }).addTo(shapes);
      handle.on("dragend", async () => {
        let p = handle.getLatLng(),
          q = g.getBounds().getCenter(),
          geo = structuredClone(a.geometry);
        if (g.getRadius) geo.coordinates = [p.lng, p.lat];
        else
          geo.coordinates[0] = geo.coordinates[0].map(([x, y]) => [
            x + p.lng - q.lng,
            y + p.lat - q.lat,
          ]);
        await api("/areas/" + a.id, { ...a, geometry: geo }, "PATCH");
        listAreas();
      });
    }
}
const kinds = {
  roads: "Wszystkie drogi i ścieżki OSM",
  trail: "Szlaki piesze OSM",
  path: "Ścieżki piesze",
  side: "Drogi boczne",
  asphalt: "Drogi asfaltowe",
  track: "Drogi polne i leśne",
  tertiary: "Drogi klasy tertiary",
  service: "Drogi serwisowe",
};
function rule() {
  invalidate();
  $("rule").textContent =
    (Object.keys(kinds)
      .filter((k) => $(k).checked)
      .map((k) => kinds[k])
      .join(" lub ") || "Wybierz kategorię") +
    ($("only").checked ? " · tylko asfalt" : "");
}
for (let k in kinds)
  checked($("kinds"), kinds[k], k === "roads", (on) => {
    if (on && k === "roads")
      for (const other of Object.keys(kinds))
        $(other).checked = other === "roads";
    else if (on) $("roads").checked = false;
    rule();
  }).id = k;
$("only").onchange = rule;
rule();
let params = {
  range_km: ["Zasięg (km)", 100, 5, 100],
  step: ["Krok (m)", 10, 1, 100],
  directions: ["Kierunki", 72],
  observer: ["Obserwator (m)", 1.7, 0.1, 30],
  forest: ["Las (m)", 10, 0, 80],
  building: ["Zabudowa (m)", 8, 0, 150],
  threads: ["Wątki", 1, 1, 256],
  batch: ["Partia", 1000, 1, 10000],
};
for (let [id, [name, val, min, max]] of Object.entries(params)) {
  let l = el("label", $("params"), name),
    i = el(min === undefined ? "select" : "input", l);
  if (min === undefined)
    for (let v of [8, 16, 24, 36, 48, 72, 144]) i.add(new Option(v, v));
  else
    Object.assign(i, {
      type: "number",
      min,
      max,
      step: id === "observer" ? 0.1 : 1,
    });
  i.id = id;
  i.value = val;
  i.oninput = invalidate;
}
let weights = [
  "Zasięg",
  "Wyniesienie",
  "Spadek",
  "Przedziały",
  "Rozpiętość wysokości",
  "Zasięg logarytmiczny",
].map((name, n) => {
  let i = el("input", el("label", $("weights"), name));
  Object.assign(i, {
    type: "number",
    min: 0,
    max: 100,
    value: [30, 25, 15, 10, 10, 10][n],
  });
  i.oninput = invalidate;
  return i;
});
$("model").onchange = () => {
  $("modelHelp").hidden = $("model").value !== "hybrid";
  invalidate();
};
function request() {
  if (!selected.size) throw Error("Zaznacz obszar na mapie.");
  let req = {
    model: $("model").value,
    weights: weights.map((i) => +i.value),
    areas: [...selected],
    kinds: Object.keys(kinds).filter((k) => $(k).checked),
    asphalt_only: $("only").checked,
  };
  for (let k in params) req[k] = +$(k).value;
  return req;
}
$("plan").onclick = async () => {
  invalidate();
  let r = await api("/coverage/plan", request()),
    box = $("coverage");
  el(
    "p",
    box,
    "Na dysku " +
      (r.rows.length - r.missing) +
      " / " +
      r.rows.length +
      " · do pobrania " +
      r.missing +
      " · rastry ok. " +
      r.grid_mb +
      " MB RAM. " +
      (r.existing ? "Wynik gotowy." : ""),
  );
  if (r.local_tiles)
    el(
      "p",
      box,
      "Geoportal · " +
        r.local_tiles +
        " kafli NMT i NMPT. Do 500 m wysokość przeszkód wynika z pomiaru, dalej do 2 km z ustawień OSM.",
    );
  if (r.estimate)
    el(
      "p",
      box,
      r.estimate.km.toFixed(2) +
        " km · " +
        r.estimate.reuse +
        " / " +
        r.estimate.total +
        " próbek do ponownego użycia",
    );
  let detail = el("details", box);
  el("summary", detail, "Bufory i pliki");
  el("p", detail, "DEM +" + r.dem_buffer + " m · przeszkody +2000 m");
  for (let f of r.rows) {
    let [x, y, X, Y] = f.bounds;
    L.rectangle(
      [
        [y, x],
        [Y, X],
      ],
      {
        interactive: false,
        color: f.state === "ready" ? "#17775b" : "#da711b",
        weight: 1,
        fillOpacity: 0.035,
      },
    ).addTo(coverage);
    el(
      "p",
      detail,
      f.id +
        " · " +
        { missing: "brak", repair: "napraw", ready: "gotowy" }[f.state] +
        (f.size
          ? " · " +
            Math.ceil(f.size / 1024) +
            " KB · " +
            new Date(f.created * 1000).toLocaleDateString() +
            " · " +
            (new URL(f.origin).hostname || "import lokalny")
          : ""),
    );
  }
};
async function queue(kind, refresh = false) {
  invalidate();
  let r = await api("/" + kind, { ...request(), refresh });
  if (r.existing) {
    active.add(r.existing);
    show(true);
    await historyList();
    await load();
  }
  if (r.ready) $("coverage").textContent = "Wszystkie dane są na dysku.";
  await poll();
}
$("download").onclick = () => queue("downloads");
$("refresh").onclick = () => queue("downloads", true);
$("start").onclick = () => queue("analyses");
function show(v) {
  $("form").hidden = v;
  $("history").hidden = !v;
  $("setup").classList.toggle("active", !v);
  $("saved").classList.toggle("active", v);
  if (v) {
    coverage.clearLayers();
    shapes.clearLayers();
  } else paintAreas();
}
$("setup").onclick = () => show(false);
$("saved").onclick = () => {
  show(true);
  historyList();
};
let last = "";
async function poll() {
  let jobs = await api("/jobs"),
    key = JSON.stringify(jobs);
  if (last === key) return;
  last = key;
  $("jobs").replaceChildren();
  if (!jobs.length) el("p", $("jobs"), "Brak zadań");
  for (let j of jobs.slice(0, 8)) {
    let card = el("div", $("jobs"), null, "card"),
      state = {
        completed: "Gotowe",
        running: "W toku",
        queued: "W kolejce",
        cancelled: "Anulowano",
        interrupted: "Przerwano",
        failed: "Błąd",
      }[j.state];
    el(
      "b",
      card,
      (j.kind === "analysis" ? "Analiza" : "Pobieranie") +
        " · " +
        state +
        " · " +
        j.id.slice(0, 6),
    );
    if (j.error) el("p", card, j.error);
    if (j.state === "completed") {
      let s = j.summary;
      el(
        "div",
        card,
        s.km.toFixed(2) +
          " km · " +
          s.samples +
          " próbek · " +
          (s.new ?? s.downloads) +
          (j.kind === "analysis" ? " nowych" : " pobrań"),
      );
      if (j.kind === "analysis")
        button(card, "Pokaż na mapie", async () => {
          active.add(j.id);
          fit({ config: j.request });
          show(true);
          await historyList();
          load();
        });
    } else {
      let running = ["queued", "running"].includes(j.state);
      el("div", card, j.stage + " " + j.done + "/" + j.total);
      if (j.total)
        Object.assign(el("progress", card), { max: j.total, value: j.done });
      button(card, running ? "Anuluj" : "Wznów", async () => {
        await api("/jobs/" + j.id + (running ? "/cancel" : "/resume"), {});
        poll();
      });
    }
  }
  await historyList();
}
async function historyList() {
  $("results").replaceChildren();
  let list = await api("/analyses");
  if (!window.preview) {
    let cache = await api("/cache");
    $("cache").replaceChildren();
    el(
      "p",
      $("cache"),
      (cache.bytes / 1e6).toFixed(1) + " MB · " + cache.sources + " źródeł",
    );
    button($("cache"), "Usuń wszystkie źródła", async () => {
      if (
        confirm(
          "Usunąć źródła? Zapisane warstwy pozostaną. Powiązane analizy: " +
            list
              .map(
                (r) =>
                  r.config.areas.map((a) => a.name).join(", ") +
                  " (" +
                  r.id.slice(0, 6) +
                  ")",
              )
              .join("; "),
        )
      ) {
        await api("/cache/sources", null, "DELETE");
        invalidate();
        historyList();
      }
    });
  }
  if (!list.length)
    el("p", $("results"), "Nie zapisano jeszcze żadnej analizy.");
  for (let r of list) {
    let box = el("div", $("results"), null, "card");
    checked(
      box,
      r.config.areas.map((a) => a.name).join(", "),
      active.has(r.id),
      (v) => {
        if (v) {
          active.add(r.id);
          fit(r);
        } else active.delete(r.id);
        load();
      },
    );
    el(
      "p",
      box,
      r.config.kinds.map((k) => kinds[k] || k).join(", ") +
        (r.config.asphalt_only ? " · tylko asfalt" : "") +
        " · " +
        new Date(r.created * 1000).toLocaleString() +
        " · " +
        r.km.toFixed(1) +
        " km · krok " +
        r.config.step +
        " m · zasięg " +
        r.config.range_km +
        " km · " +
        (r.config.model === "hybrid"
          ? "Hybrydowy"
          : r.config.model === "srtm"
            ? "NASA SRTM"
            : "Klasyczny"),
    );
    button(box, "Przybliż", () => fit(r));
    if (!window.preview)
      button(box, "Usuń wynik", async () => {
        if (confirm("Usunąć tę warstwę? Źródła i próbki pozostaną na dysku.")) {
          await api("/analyses/" + r.id, null, "DELETE");
          active.delete(r.id);
          historyList();
          load();
          poll();
        }
      });
    for (let format of ["html", "gpx"])
      el("a", box, "↓ " + format.toUpperCase()).href =
        "/analyses/" + r.id + "/export?format=" + format;
  }
}
function fit(r) {
  map.fitBounds(
    r.config.areas.map((a) => extent(shape(a))).reduce((x, y) => x.extend(y)),
  );
}
async function load() {
  let token = ++seq,
    b = map.getBounds(),
    url =
      "/view?w=" +
      b.getWest() +
      "&s=" +
      b.getSouth() +
      "&e=" +
      b.getEast() +
      "&n=" +
      b.getNorth() +
      "&packed=true&z=" +
      map.getZoom();
  let data =
    window.offline ||
    (
      await Promise.all(
        [...active].map(async (id) =>
          unpack(await api("/analyses/" + id + url)),
        ),
      )
    ).flat();
  if (token !== seq) return;
  rows = data;
  let total = 0,
    asphalt = 0;
  for (const row of rows) {
    if (packed) {
      const i = row * 11,
        len = packed.floats[i + 9];
      total += len;
      if (packed.ways[packed.ints[i + 10] >>> 3][1].surface === "asphalt")
        asphalt += len;
      continue;
    }
    total += row[5];
    if (row[4].surface === "asphalt") asphalt += row[5];
  }
  const km = (n) =>
    (n / 1000).toLocaleString("pl-PL", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    }) + " km";
  $("roadKm").textContent = km(total);
  $("asphaltKm").textContent = km(asphalt);
  $("styles").hidden = !(window.offline || active.size);
  render();
}
if (!packed && !window.preview) map.on("moveend", load);
for (let [id, name, val, min, max] of [
  ["low", "Minimalna ocena", 0, 0, 100],
  ["wide", "Minimalna panorama", 0, 0, 360],
  ["cap", "Czerwień od", 35, 1, 100],
  ["weight", "Grubość", window.preview ? 2.5 : 3, window.preview ? 0.5 : 1, 12],
  ["opacity", "Krycie %", window.preview ? 74 : 84, 0, 100],
  ["radius", "Heatmapa m", 300, 50, 1000],
]) {
  let label = el(
      "label",
      $(id === "low" ? "threshold" : id === "wide" ? "angles" : "filters"),
    ),
    formatValue = (x) =>
      name + " " + x + (id === "low" ? " / 100" : id === "wide" ? "°" : ""),
    txt = el("span", label, formatValue(val)),
    i = el("input", label);
  Object.assign(i, { type: "range", id, min, max, value: val });
  if (window.preview && id === "weight") i.step = "0.25";
  i.oninput = () => {
    txt.textContent = formatValue(i.value);
    if (id === "low") syncPresets();
    if (id === "cap" || id === "weight" || id === "opacity") {
      $("max").textContent = $("cap").value + "+ pkt";
      queuePaint();
    } else render();
  };
}
$("selectors").append($("kind"), $("wood"), $("route"));
function resetSelection(kind, wood = "", low = 0) {
  $("kind").value = kind;
  $("wood").value = wood;
  $("route").value = "";
  $("wide").value = 0;
  $("low").value = low;
  $("dots").checked = false;
  $("wide").parentElement.querySelector("span").textContent =
    "Minimalna panorama 0°";
  $("low").oninput();
}
$("showRoads").onclick = () => resetSelection("");
$("showAsphalt").onclick = () => resetSelection("asphalt");
$("clearFilters").onclick = () => resetSelection("");
if (window.preview || window.offline) $("online").before($("styles"));
function syncPresets() {
  for (const b of $("presets").children)
    b.setAttribute("aria-pressed", b.dataset.level === $("low").value);
}
for (const level of [0, 15, 20, 25, 30, 40]) {
  const b = button($("presets"), level ? level + "+" : "Wszystkie", () => {
    $("low").value = level;
    $("low").oninput();
  });
  b.dataset.level = level;
}
syncPresets();
for (let id of [
  "kind",
  "dots",
  "wood",
  "route",
  "heat",
  "top",
  "all",
  "count",
  "gap",
])
  $(id).oninput = render;
const ll = (a) => L.latLng(a[1], a[0]);
const overlay = L.DomUtil.create(
  "canvas",
  window.preview ? "leaflet-zoom-animated" : "leaflet-zoom-hide",
  map.getPane("overlayPane"),
);
overlay.style.pointerEvents = "none";
let visible = [],
  hits = [],
  frame = 0;
const streets = new Set([
  "motorway",
  "motorway_link",
  "trunk",
  "trunk_link",
  "primary",
  "primary_link",
  "secondary",
  "secondary_link",
  "tertiary",
  "tertiary_link",
  "unclassified",
  "residential",
  "living_street",
  "service",
  "road",
  "busway",
]);
function styleGroup(tags) {
  return tags.surface === "asphalt" ? 2 : streets.has(tags.highway) ? 1 : 0;
}
const palette = [
  [57, 91, 194],
  [16, 155, 149],
  [246, 190, 54],
  [229, 64, 50],
];
const colors = Array.from({ length: 61 }, (_, n) => {
  let i = Math.min(2, Math.floor(n / 20));
  return (
    "rgb(" +
    palette[i]
      .map((x, j) => Math.round(x + (palette[i + 1][j] - x) * (n / 20 - i)))
      .join(",") +
    ")"
  );
});
function xy(a) {
  if (a[2] === undefined) {
    const lat = (a[1] * Math.PI) / 180;
    a[2] = a[0] / 360 + 0.5;
    a[3] = 0.5 - Math.asinh(Math.tan(lat)) / (2 * Math.PI);
  }
  return a;
}
function paintVectors(ctx, size, offset, w, h) {
  const scale = size / 2 ** 28;
  const west = (offset.x - 16) / scale,
    east = (offset.x + w + 16) / scale,
    north = (offset.y - 16) / scale,
    south = (offset.y + h + 16) / scale;
  const styles = {
    forest: ["#b5d9a4"],
    building: ["#d2c4bc", "#b7a59a", 1],
    water: ["#98cee6"],
    river: [null, "#8ac7e7", 10],
    stream: [null, "#8ac7e7", 2],
    path: [null, "#afa897", 1.5],
    street: [null, "#ccc6b9", 7, "white", 5],
    main: [null, "#dbac77", 12, "#ffe1a0", 9],
  };
  ctx.save();
  ctx.fillStyle = "#f4f1e7";
  ctx.fillRect(0, 0, w, h);
  ctx.lineJoin = ctx.lineCap = "round";
  for (const layer of localData.vectors) {
    const [kind, count, encoded] = layer;
    const bundle = window.preview?.bundle;
    if (
      bundle &&
      map.getZoom() < ({ forest: 11, street: 12, stream: 13 }[kind] || 0)
    )
      continue;
    if (!layer.bounds) {
      const a = (layer.data ??= new Int32Array(decodeBytes(encoded).buffer));
      layer[2] = null;
      const bounds = (layer.bounds = new Int32Array(count * 4));
      let pos = count;
      for (let i = 0; i < count; i++) {
        let x = a[pos],
          y = a[pos + 1],
          X = x,
          Y = y;
        for (let j = 0; j < a[i]; j++) {
          const u = a[pos++],
            v = a[pos++];
          x = Math.min(x, u);
          y = Math.min(y, v);
          X = Math.max(X, u);
          Y = Math.max(Y, v);
        }
        bounds.set([x, y, X, Y], 4 * i);
      }
    }
    const a = layer.data,
      b = layer.bounds,
      path = new Path2D();
    let pos = count;
    for (let i = 0; i < count; i++) {
      const end = pos + 2 * a[i],
        k = 4 * i;
      if (
        b[k] > east ||
        b[k + 1] > south ||
        b[k + 2] < west ||
        b[k + 3] < north
      ) {
        pos = end;
        continue;
      }
      path.moveTo(a[pos++] * scale - offset.x, a[pos++] * scale - offset.y);
      while (pos < end)
        path.lineTo(a[pos++] * scale - offset.x, a[pos++] * scale - offset.y);
    }
    const [fill, ...lines] = styles[kind];
    if (fill) {
      ctx.fillStyle = fill;
      ctx.fill(path, "evenodd");
    }
    for (let i = 0; i < lines.length; i += 2) {
      ctx.strokeStyle = lines[i];
      ctx.lineWidth =
        lines[i + 1] * (bundle ? Math.min(0.7, 2 ** (map.getZoom() - 14)) : 1);
      ctx.stroke(path);
    }
  }
  ctx.restore();
}
let cachedFrame;
function paint() {
  frame = 0;
  if (window.preview) return atlasPaint();
  // Leaflet translates this canvas while panning. Reuse its margin until a new region enters.
  const pad = packed ? 144 : 0,
    viewport = map.getSize(),
    w = viewport.x + 2 * pad,
    h = viewport.y + 2 * pad,
    dpr = Math.min(devicePixelRatio, 2);
  const origin = map.containerPointToLayerPoint([-pad, -pad]);
  L.DomUtil.setPosition(overlay, origin);
  overlay.style.width = w + "px";
  overlay.style.height = h + "px";
  overlay.width = w * dpr;
  overlay.height = h * dpr;
  const ctx = overlay.getContext("2d");
  ctx.scale(dpr, dpr);
  const size = 256 * 2 ** map.getZoom(),
    offset = map.getPixelOrigin().add(origin);
  cachedFrame = { zoom: map.getZoom(), offset, w, h, dpr };
  const cap = +$("cap").value,
    width = +$("weight").value,
    dots = $("dots").checked;
  const showLabels =
    localData &&
    $("basemap").checked &&
    (!canUseTiles() ||
      tileErrors ||
      (!tiles.isLoading() && !document.querySelector(".leaflet-tile-loaded")));
  const vectors =
    showLabels &&
    localData.vectors &&
    size > (4096 * 360) / (localData.bounds[1][1] - localData.bounds[0][1]);
  const raster = localBackground?.getElement();
  if (raster) raster.style.visibility = vectors ? "hidden" : "";
  if (vectors) paintVectors(ctx, size, offset, w, h);
  const paths = [0, 1, 2].map(() => colors.map(() => new Path2D()));
  const asphaltEdge = new Path2D();
  const neutral = new Path2D();
  // At overview scales multiple 10 m samples share a single pixel.
  // Keep the highest colour bin per road style in that pixel, as in the stroke order below.
  const stride = Math.ceil(w * dpr) + 24;
  let pixels =
    packed &&
    map.getZoom() <= 12 &&
    visible.length > 50000 &&
    stride * h * dpr < 5000000
      ? new Uint32Array(stride * (Math.ceil(h * dpr) + 24) * 3)
      : null;
  hits = [];
  function segment(row, base) {
    let x, y, X, Y, tags, score;
    if (packed) {
      const i = row * 11,
        j = row * 6 + (dots && !base ? 4 : 0),
        k = dots && !base ? j : j + 2,
        c = packed.coords;
      x = c[j] * size - offset.x;
      y = c[j + 1] * size - offset.y;
      X = c[k] * size - offset.x;
      Y = c[k + 1] * size - offset.y;
      tags = packed.ways[packed.ints[i + 10] >>> 3][1];
      score = packed.floats[i + 6];
    } else {
      const a = xy(dots && !base ? row[6] : row[0]),
        b = xy(dots && !base ? row[6] : row[1]);
      x = a[2] * size - offset.x;
      y = a[3] * size - offset.y;
      X = b[2] * size - offset.x;
      Y = b[3] * size - offset.y;
      tags = row[4];
      score = row[2][0];
    }
    if (
      Math.min(x, X) > w + 10 ||
      Math.max(x, X) < -10 ||
      Math.min(y, Y) > h + 10 ||
      Math.max(y, Y) < -10
    )
      return;
    const group = base ? 0 : styleGroup(tags),
      bin = Math.min(60, Math.round((score * 60) / cap));
    if (
      pixels &&
      !base &&
      Math.abs(X - x) * dpr < 1 &&
      Math.abs(Y - y) * dpr < 1
    ) {
      const index =
        ((Math.floor(((y + Y) * dpr) / 2) + 12) * stride +
          Math.floor(((x + X) * dpr) / 2) +
          12) *
          3 +
        group;
      const old = pixels[index];
      if (!old || packed.floats[(old - 1) * 11 + 6] < score)
        pixels[index] = row + 1;
      return;
    }
    const path = base ? neutral : paths[group][bin];
    if (dots && !base) {
      path.moveTo(x + width / 2, y);
      path.arc(x, y, width / 2, 0, Math.PI * 2);
    } else {
      if (!base && tags.surface === "asphalt") {
        asphaltEdge.moveTo(x, y);
        asphaltEdge.lineTo(X, Y);
      }
      path.moveTo(x, y);
      path.lineTo(X, Y);
    }
    if (!packed && !base) hits.push([row, x, y, X, Y]);
  }
  if (
    $("basemap").checked &&
    !localBackground &&
    (tileErrors || !canUseTiles())
  ) {
    if (packed)
      packed.visit(
        size,
        offset.x,
        offset.y,
        w,
        h,
        (id) => segment(id, true),
        true,
      );
    else for (let r of rows) segment(r, true);
    ctx.lineWidth = 1;
    ctx.strokeStyle = "#aab4aa";
    ctx.stroke(neutral);
  }
  if (packed)
    packed.visit(size, offset.x, offset.y, w, h, (id) => segment(id, false));
  else for (let r of visible) segment(r, false);
  if (pixels) {
    const overview = pixels;
    pixels = null;
    for (let i = 0; i < overview.length; i++)
      if (overview[i]) segment(overview[i] - 1, false);
  }
  ctx.globalAlpha = +$("opacity").value / 100;
  ctx.lineWidth = width;
  ctx.lineCap = "round";
  const detailed = $("kind").value !== "" || $("route").value.trim();
  const scale = Math.max(0.6, Math.min(1, (map.getZoom() - 8) / 5));
  paths.forEach((layer, group) => {
    ctx.lineWidth =
      width * (detailed || dots ? 1 : [0.54, 0.82, 1.36][group] * scale);
    if (group === 2 && !dots) {
      ctx.strokeStyle = "#fffef5";
      const previous = ctx.lineWidth;
      ctx.lineWidth += 1.8;
      ctx.stroke(asphaltEdge);
      ctx.lineWidth = previous;
    }
    layer.forEach((p, i) => {
      ctx.fillStyle = ctx.strokeStyle = colors[i];
      dots ? ctx.fill(p) : ctx.stroke(p);
    });
  });
  if (showLabels) {
    ctx.globalAlpha = 1;
    const used = [];
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineWidth = 4;
    ctx.strokeStyle = "#fff";
    ctx.fillStyle = "#344a3c";
    for (const [lat, lon, name, kind] of localData.labels) {
      const size =
        kind === "town" || kind === "city" ? 17 : kind === "village" ? 13 : 11;
      if (size === 11 && map.getZoom() < 13) continue;
      const position = map.latLngToContainerPoint([lat, lon]);
      const x = position.x + pad,
        y = position.y + pad;
      if (!localBackground.getBounds().contains([lat, lon])) continue;
      ctx.font = "bold " + size + "px system-ui";
      const half = ctx.measureText(name).width / 2 + 6;
      if (x < half || y < 12 || x > w - half || y > h - 12) continue;
      if (
        used.some(
          ([a, b, d]) => Math.abs(a - x) < half + d && Math.abs(b - y) < 24,
        )
      )
        continue;
      used.push([x, y, half]);
      ctx.strokeText(name, x, y);
      ctx.fillText(name, x, y);
    }
  }
}
function queuePaint() {
  if (!frame) frame = requestAnimationFrame(paint);
}
if (!window.preview) tiles.on("load tileerror", queuePaint);
map.on("moveend resize", () => {
  if (window.preview?.pages) return;
  const f = cachedFrame;
  if (
    packed &&
    f &&
    f.zoom === map.getZoom() &&
    f.dpr === Math.min(devicePixelRatio, 2)
  ) {
    const pos = map.containerPointToLayerPoint([0, 0]),
      v = map.getSize();
    const delta = pos.add(map.getPixelOrigin()).subtract(f.offset);
    if (
      delta.x >= 0 &&
      delta.y >= 0 &&
      delta.x + v.x <= f.w &&
      delta.y + v.y <= f.h
    ) {
      L.DomUtil.setPosition(overlay, pos.subtract(delta));
      return;
    }
  }
  queuePaint();
});
const pins = L.layerGroup().addTo(map),
  stops = [];
function planRoute() {
  pins.clearLayers();
  $("stops").replaceChildren();
  $("pointCount").textContent = stops.length;
  $("loop").hidden =
    stops.length < 2 ||
    stops.length >= 17 ||
    stops[0].coord === stops.at(-1).coord;
  $("openPlan").hidden = !stops.length;
  $("planInfo").textContent =
    stops.length === 17
      ? "Limit Mapy.com to 15 punktów pośrednich."
      : stops.length === 1
        ? "Dodaj metę lub wybierz ją w Mapy.com."
        : "";
  if (!stops.length) return;
  const params = new URLSearchParams({
    mapset: "outdoor",
    routeType: $("profile").value,
    start: stops[0].coord,
  });
  if (stops.length > 1) params.set("end", stops.at(-1).coord);
  if (stops.length > 2)
    params.set(
      "waypoints",
      stops
        .slice(1, -1)
        .map((s) => s.coord)
        .join(";"),
    );
  $("openPlan").href = "https://mapy.com/fnc/v1/route?" + params;
  stops.forEach(({ latlng, name }, i) => {
    const li = document.createElement("li");
    $("stops").append(li);
    const button = (label, title, action) => {
      const b = document.createElement("button");
      b.type = "button";
      b.title = title;
      b.textContent = label;
      b.onclick = action;
      li.append(b);
      return b;
    };
    button(i + 1 + ". " + name, "Pokaż na mapie", () => map.panTo(latlng));
    button("↑", "Przesuń wcześniej", () => {
      stops.splice(i - 1, 0, stops.splice(i, 1)[0]);
      planRoute();
    }).disabled = i === 0;
    const remove = () => {
      stops.splice(i, 1);
      planRoute();
    };
    button("×", "Usuń punkt", remove);
    const icon = L.divIcon({
      className: "stopPin",
      html: String(i + 1),
      iconSize: [26, 26],
    });
    L.marker(latlng, { icon, title: name })
      .addTo(pins)
      .on("click", () => map.panTo(latlng));
  });
}
$("profile").onchange = planRoute;
$("loop").onclick = () => addStop(stops[0]);
function addStop(point) {
  map.closePopup();
  $("planner").open = true;
  if (stops.length < 17) stops.push(point);
  planRoute();
}
function locationPoint(latlng, name) {
  const lat = latlng.lat.toFixed(6),
    lon = latlng.lng.toFixed(6);
  return { latlng, name: name || lat + ", " + lon, coord: lon + "," + lat };
}
function locationActions(panel, point) {
  const { latlng } = point;
  const links = document.createElement("div");
  links.className = "locationActions";
  const street = document.createElement("a");
  street.textContent = "Google Street View ↗";
  street.target = "_blank";
  street.rel = "noopener noreferrer";
  street.href =
    "https://www.google.com/maps/@?" +
    new URLSearchParams({
      api: 1,
      map_action: "pano",
      viewpoint: latlng.lat.toFixed(6) + "," + latlng.lng.toFixed(6),
    });
  const add = document.createElement("button");
  add.textContent =
    stops.length >= 17
      ? "Limit 17 punktów"
      : stops.length
        ? "Dodaj punkt do Mapy.com"
        : "Dodaj start do Mapy.com";
  add.disabled = stops.length >= 17;
  add.onclick = () => addStop(point);
  links.append(street, add);
  panel.append(links);
}

map.on("click contextmenu", async (ev) => {
  if (mode || $("styles").hidden) return;
  const context = ev.type === "contextmenu";
  let target = ev.latlng;

  let { x, y } = ev.containerPoint,
    dist = 100,
    found;
  function consider(row, a, b, c, d) {
    let u = c - a,
      v = d - b,
      k = Math.max(
        0,
        Math.min(1, ((x - a) * u + (y - b) * v) / (u * u + v * v || 1)),
      );
    let m = (x - a - u * k) ** 2 + (y - b - v * k) ** 2;
    if (m < dist) {
      dist = m;
      found = row;
      target = map.containerPointToLatLng([a + u * k, b + v * k]);
    }
  }
  if (packed) {
    const size = 256 * 2 ** map.getZoom(),
      o = map.getPixelOrigin().add(map.containerPointToLayerPoint([0, 0])),
      dots = $("dots").checked;
    packed.visit(size, o.x + x, o.y + y, 0, 0, (id) => {
      const j = id * 6 + (dots ? 4 : 0),
        k = dots ? j : j + 2,
        c = packed.coords;
      consider(
        id,
        c[j] * size - o.x,
        c[j + 1] * size - o.y,
        c[k] * size - o.x,
        c[k + 1] * size - o.y,
      );
    });
    if (found !== undefined) found = packed.row(found);
  } else if (window.preview) {
    atlasHit(consider, x, y);
    if (found !== undefined) found = await atlasDetail(found);
  } else for (const hit of hits) consider(...hit);
  const point = locationPoint(target, found?.[4].name || found?.[4].ref);
  if (context) {
    const panel = document.createElement("div");
    panel.textContent = point.name;
    locationActions(panel, point);
    L.popup().setLatLng(target).setContent(panel).openOn(map);
    return;
  }
  if ($("quickAdd").checked) return addStop(point);
  if (!found || !+$("opacity").value) return;
  let [, , v, w, t, , center] = found;
  let p = document.createElement("div");
  p.textContent = [
    [t.name, t.ref || t.unsigned_ref].filter(Boolean).join(" · "),
    v[0].toFixed(1) + "/100 · panorama " + v[1] + "° · łuk " + v[2] + "°",
    ["Teren otwarty", "Skraj", "Głębia"][v[11]] +
      " · " +
      (v[12] ? "w lesie" : "poza lasem"),
    t.road_class,
    t.highway +
      " · " +
      (t.surface === "asphalt"
        ? "asfalt"
        : t.surface || "nieznana nawierzchnia"),
    Object.values(t.routes)
      .map((r) => r[0])
      .join(", "),
    center[1].toFixed(6) + " N, " + center[0].toFixed(6) + " E",
    "OSM " + w + " · Sprawdź dostęp w terenie.",
  ]
    .filter(Boolean)
    .join("\n");
  locationActions(p, point);
  L.popup().setLatLng(target).setContent(p).openOn(map);
});
function passFilter() {
  const wood = $("wood").value,
    kind = $("kind").value,
    score = +$("low").value,
    angle = +$("wide").value,
    search = $("route").value.toLowerCase().trim();
  const groups = {
    local: ["residential", "living_street", "unclassified"],
    walk: ["footway", "path", "steps", "pedestrian"],
    main: ["motorway", "trunk", "primary", "secondary", "tertiary"],
  };
  const wayMatches = (t) =>
    (!kind ||
      (kind === "street"
        ? streets.has(t.highway)
        : kind === "trail"
          ? Object.keys(t.routes).length
          : kind === "asphalt"
            ? t.surface === "asphalt"
            : groups[kind]
              ? groups[kind].includes(t.highway)
              : t.highway === kind)) &&
    (!search ||
      [
        t.name,
        t.ref,
        t["name:pl"],
        ...Object.values(t.routes).map((r) => r[0]),
      ].some((name) => name?.toLowerCase().includes(search)));
  const matches = (value, panorama, inside, forest) =>
    value >= score &&
    panorama >= angle &&
    (!wood ||
      (wood === "out" ? !inside : wood === "in" ? inside : forest === +wood));
  if (!packed)
    return ([, , v, , t]) => matches(v[0], v[1], v[12], v[11]) && wayMatches(t);
  const { ints, floats, ways, selected } = packed;
  const allowed = Uint8Array.from(ways, ([, t]) => (wayMatches(t) ? 1 : 0));
  return (id) => {
    const i = id * 11,
      f = ints[i + 10];
    return (selected[id] =
      allowed[f >>> 3] &&
      matches(floats[i + 6], floats[i + 7], f & 1, (f >> 1) & 3));
  };
}
let renderId = 0;
async function render() {
  if (window.preview) return atlasUpdate();
  let token = ++renderId;
  $("showRoads").setAttribute("aria-pressed", $("kind").value === "");
  $("showAsphalt").setAttribute("aria-pressed", $("kind").value === "asphalt");
  lines.clearLayers();
  $("ranking").replaceChildren();
  let filtered = rows.filter(passFilter()),
    sum = 0,
    grid = new Map();
  $("max").textContent = $("cap").value + "+ pkt";
  visible = filtered;
  queuePaint();
  const heat = $("heat").checked;
  for (const item of filtered) {
    const len = packed ? packed.floats[item * 11 + 9] : item[5];
    sum += len;
    if (heat) {
      const a = packed
        ? [packed.ints[item * 11] / 1e7, packed.ints[item * 11 + 1] / 1e7]
        : item[0];
      let p = map.project(ll(a), 18),
        step = +$("radius").value / (0.597 * Math.cos((a[1] * Math.PI) / 180)),
        key = Math.floor(p.x / step) + "/" + Math.floor(p.y / step);
      let cell = grid.get(key) || [ll(a), 0];
      cell[1] += len;
      grid.set(key, cell);
    }
  }
  for (let [p, len] of grid.values())
    L.circle(p, {
      radius: +$("radius").value,
      interactive: false,
      stroke: false,
      fillColor: "#ef5026",
      fillOpacity: Math.min(0.7, len / (4 * +$("radius").value)),
    }).addTo(lines);
  $("stats").textContent =
    (sum / 1000).toFixed(2) +
    " km · " +
    filtered.length.toLocaleString("pl-PL") +
    " " +
    "próbek" +
    " · " +
    (window.offline ? "cały eksport" : "bieżący widok");
  if (!$("top").checked) return;
  let gap = Math.max(1, Math.min(50000, +$("gap").value)),
    count = Math.max(1, Math.min(100, +$("count").value));
  let candidates = $("all").checked
    ? window.offline ||
      (
        await Promise.all(
          [...active].map((id) =>
            api("/analyses/" + id + "/top?count=" + count + "&gap=" + gap),
          ),
        )
      ).flat()
    : filtered;
  if (token !== renderId) return;
  let chosen = [];
  const sorted = candidates
    .slice()
    .sort(
      packed
        ? (a, b) => packed.floats[b * 11 + 6] - packed.floats[a * 11 + 6]
        : (a, b) => b[2][0] - a[2][0],
    );
  for (const item of sorted) {
    const [, , v, , , , center] = packed ? packed.row(item) : item;
    let p = ll(center);
    if (chosen.some((q) => q.distanceTo(p) < gap)) continue;
    chosen.push(p);
    L.marker(p, {
      icon: L.divIcon({
        className: "rank",
        html: String(chosen.length),
        iconSize: [26, 26],
      }),
    }).addTo(lines);
    button(
      $("ranking"),
      chosen.length + ". " + v[0].toFixed(1) + " pkt · " + v[1] + "°",
      () => map.setView(p, 16),
    );
    if (chosen.length >= count) break;
  }
}
if (window.offline) {
  $("online").hidden = true;
  map.fitBounds(packed.bounds, { maxZoom: 17 });
  load();
} else if (window.preview) {
  startAtlas();
} else {
  listAreas();
  poll();
  setInterval(poll, 2300);
}
