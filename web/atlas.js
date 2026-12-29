// Shared by the local viewer and the static Pages build.
const pages = window.preview.pages;
let currentRegion,
  requestId = 0,
  controller,
  viewTimer,
  record,
  localTiles,
  reliefTiles,
  placeNames = [],
  terrainMode,
  fallback = false;
const displayNumber = (n) =>
  n.toLocaleString("pl-PL", { maximumFractionDigits: 2 });
const kmText = (n) => displayNumber(n / 1000) + " km";
function regionName(r) {
  return r.config.areas.map((a) => a.name).join(", ");
}
function atlasBase() {
  if (!terrainMode) return;
  if (window.preview.bundle) {
    $("tileStatus").textContent = $("basemap").checked
      ? "Uproszczony podkład OSM z pliku"
      : "";
    return;
  }
  if (pages) {
    if ($("basemap").checked) tiles.addTo(map);
    else tiles.remove();
    return;
  }
  for (const layer of [tiles, localTiles, reliefTiles]) layer?.remove();
  $("tileStatus").textContent = "";
  if (!$("basemap").checked) return;
  const local =
    terrainMode.value === "local" || fallback || window.preview.offline;
  if (local) {
    if (localTiles) {
      localTiles.addTo(map);
      const r = currentRegion;
      api("/atlas/" + r.id + "/names").then((names) => {
        if (r === currentRegion) {
          placeNames = names;
          queuePaint();
        }
      });
    }
    $("tileStatus").textContent = fallback
      ? "Kafle online niedostępne · lokalny podkład OSM"
      : "OSM z dysku · bez internetu";
  } else tiles.addTo(map);
  if (terrainMode.value !== "standard") reliefTiles.addTo(map);
  queuePaint();
}
let overviewRegion;
function fitAtlas(areas) {
  const bounds = areas
    .map((a) => extent(shape(a)))
    .reduce((a, b) => a.extend(b));
  map.fitBounds(bounds, { padding: [16, 16], maxZoom: 17, animate: false });
}
function setupFilters() {
  const controls = document.createElement("details");
  controls.id = "classes";
  controls.innerHTML =
    '<summary>Rodzaje dróg <span id="classCount"></span></summary><div class="row"><button id="checkAll">Zaznacz wszystkie</button><button id="uncheck">Odznacz</button></div><div id="classList"></div><small>Kategorie według OSM. Jeśli brak kategorii i numeru, przybliżenie na podstawie typu drogi. Szlaki mogą przebiegać po różnych drogach.</small>';
  const row = document.createElement("div");
  row.id = "surfaceRow";
  row.innerHTML =
    '<label><input id="asphaltOnly" type="checkbox"> Tylko asfalt</label><button id="restore">Domyślne</button>';
  const choices = document.querySelector(".roadChoices");
  const extra = document.createElement("div");
  extra.id = "extraRoads";
  choices.after(row, extra, controls);
  const defaults = overviewRegion.default_categories;
  for (const [key, name] of Object.entries(overviewRegion.categories)) {
    const input = checked(
      $("classList"),
      name,
      defaults.includes(key),
      () => {},
    );
    input.value = key;
    input.id = "class-" + key;
  }
  const shortcuts = [];
  for (const key of ["track", "walk"]) {
    const source = $("class-" + key);
    if (!source) continue;
    const toggle = checked(
      extra,
      overviewRegion.categories[key],
      source.checked,
      (on) => {
        source.checked = on;
        atlasUpdate();
      },
    );
    toggle.id = "extra-" + key;
    shortcuts.push([source, toggle]);
  }
  function syncShortcuts() {
    for (const [source, toggle] of shortcuts) toggle.checked = source.checked;
  }
  const categories = (keys) => {
    for (const input of $("classList").querySelectorAll("input"))
      input.checked = keys.includes(input.value);
    syncShortcuts();
  };
  $("checkAll").onclick = () => {
    categories(Object.keys(overviewRegion.categories));
    atlasUpdate();
  };
  $("uncheck").onclick = () => {
    categories([]);
    atlasUpdate();
  };
  $("asphaltOnly").onchange = atlasUpdate;
  $("kind").querySelector('[value="asphalt"]').remove();
  $("kind").options[0].textContent = "Bez dodatkowego ograniczenia";
  $("kind").setAttribute("aria-label", "Dodatkowy filtr typu drogi lub szlaku");
  $("restore").onclick = () => {
    categories(defaults);
    $("asphaltOnly").checked = false;
    $("weight").value = 2.5;
    $("weight").oninput();
    resetSelection("", "0", 15);
  };
  $("showRoads").onclick = $("clearFilters").onclick = () => {
    categories(Object.keys(overviewRegion.categories));
    $("asphaltOnly").checked = false;
    resetSelection("", pages ? "0" : "", pages ? 15 : 0);
  };
  $("showAsphalt").onclick = () => {
    $("asphaltOnly").checked = true;
    resetSelection("", pages ? "0" : "", pages ? 15 : 0);
  };
  $("showAsphalt").firstChild.textContent = "Asfalt w kategoriach";

  $("classList").addEventListener("change", () => {
    syncShortcuts();
    atlasUpdate();
  });
  if (pages) {
    $("showRoads").firstChild.textContent = "Sieć w eksporcie";
    $("clearFilters").textContent = "Wyczyść filtry w eksporcie";
    $("wood").value = "0";
    $("wood").disabled = true;
    $("low").min = 15;
    $("presets").querySelector('[data-level="0"]').remove();
    $("terrainMode").value = "standard";
    $("terrainMode").parentElement.remove();
    map.attributionControl.addAttribution(
      '<a href="https://www.openstreetmap.org/copyright">OSM · ODbL</a>',
    );
  }
  $("restore").onclick();
}
function classKeys() {
  return [...$("classList").querySelectorAll("input:checked")].map(
    (i) => i.value,
  );
}
function chooseRegion(r) {
  if (!window.preview.bundle) history.replaceState(null, "", "?region=" + r.id);
  record = null;
  currentRegion = r;
  active.clear();
  active.add(r.id);
  placeNames = window.preview.bundle ? localData.labels : [];
  localTiles?.remove();
  $("styles").hidden = false;
  $("scope").textContent = r.id === "merged" ? "Wspólna mapa" : regionName(r);
  $("regionMeta").textContent =
    displayNumber(r.km) +
    " km sieci · krok " +
    r.config.step +
    " m · widok do " +
    r.config.range_km +
    " km";
  const { step, directions, range_km } = r.config;
  $("scoreDescription").textContent =
    `Co około ${step} m sprawdzamy widok w ${directions} kierunkach do ${range_km} km. Uwzględniamy przeszkody terenowe, lasy i zabudowę. Więcej punktów (0–100) dostają miejsca z dalekim widokiem w wielu kierunkach lub wyraźnie wyniesione nad okolicę.`;
  $("roadKm").textContent = $("asphaltKm").textContent = "…";
  fitAtlas(r.config.areas);
  if (!pages)
    localTiles = L.tileLayer("/atlas/" + r.id + "/base/{z}/{x}/{y}.png", {
      maxZoom: 20,
      keepBuffer: 1,
      updateWhenIdle: true,
    });
  atlasBase();
  atlasUpdate();
}
async function startAtlas() {
  $("online").hidden = true;
  document.body.classList.add("atlas");
  document.title = "GoForViews · Mapa regionów";
  const panel = document.createElement("section");
  panel.id = "atlasPanel";
  panel.innerHTML =
    '<div class="row"><select id="jump" aria-label="Przybliż miejscowość"></select><button id="home">Pokaż całość</button></div><div class="baseChoice"><label for="terrainMode">Podkład</label><select id="terrainMode"><option value="tour">Turystyczny OSM</option><option value="standard">Standardowy OSM</option><option value="local">Lokalny OSM</option></select></div>';
  $("styles").before(panel);
  const explanation = el("details", panel);
  explanation.id = "scoring";
  el("summary", explanation, "Jak liczymy widokowość?");
  const description = el("p", explanation);
  description.id = "scoreDescription";
  el(
    "p",
    explanation,
    "Panorama to suma kątów, pod którymi widać co najmniej 5 km. Łuk to najszerszy ciągły fragment tej panoramy. Wynik jest szacunkiem, a widok w terenie może się zmieniać.",
  );

  $("scope").after(
    Object.assign(document.createElement("small"), { id: "regionMeta" }),
  );
  document.querySelector(".roadNote").textContent =
    "Długości dotyczą widocznego obszaru. Kolor oznacza ocenę widoku.";
  const loading = el("div", document.body, "Wczytywanie…", "atlasLoading");
  loading.id = "loadingView";
  loading.setAttribute("role", "status");
  terrainMode = $("terrainMode");
  if (window.preview.offline) {
    terrainMode.value = "local";
    terrainMode.disabled = true;
  }
  $("basemap").parentElement.hidden = false;
  const toggle = el("label", $("atlasPanel"));
  const showData = el("input", toggle);
  showData.id = "showData";
  showData.type = "checkbox";
  showData.checked = true;
  el("span", toggle, "Koloruj drogi według widoczności");
  showData.onchange = queuePaint;
  $("max").textContent = $("cap").value + "+ pkt";
  $("basemap").onchange = () => {
    atlasBase();
    queuePaint();
  };
  terrainMode.onchange = () => {
    fallback = false;
    $("basemap").checked = true;
    atlasBase();
  };
  reliefTiles = L.tileLayer("/relief/{z}/{x}/{y}.png", {
    minZoom: 8,
    maxNativeZoom: 16,
    maxZoom: 20,
    zIndex: 4,
    updateWhenIdle: true,
    keepBuffer: 1,
  });
  tiles.options.updateWhenIdle = true;
  tiles.options.maxNativeZoom = 19;
  tiles.options.maxZoom = 20;
  if (!pages)
    tiles.on("tileerror", () => {
      if (!fallback && map.hasLayer(tiles)) {
        fallback = true;
        setTimeout(atlasBase, 0);
      }
    });

  if (window.preview.stop) {
    const stop = button($("styles"), "Zatrzymaj serwer", async () => {
      if (!confirm("Zatrzymać lokalny serwer dla wszystkich otwartych kart?"))
        return;
      const res = await fetch("/atlas/stop", {
        method: "POST",
        headers: { "X-Widoki": window.preview.stop },
      });
      if (!res.ok) throw Error("Nie udało się zatrzymać serwera.");
      stop.disabled = true;
      stop.textContent = "Serwer zatrzymany. Uruchom Podglad.cmd ponownie.";
    });
    stop.id = "stopServer";
  }
  loading.textContent = "Wczytywanie wspólnej mapy…";
  overviewRegion = await (
    window.preview.bundle
      ? bundledOverview()
      : api(pages ? "overview.json" : "/atlas/overview")
  ).catch((e) => {
    loading.hidden = true;
    throw e;
  });
  setupFilters();
  const towns = (overviewRegion.config.towns || []).map(([lat, lon, name]) => ({
    name,
    geometry: { type: "Point", coordinates: [lon, lat] },
    radius: 5000,
  }));
  const places = [...overviewRegion.config.areas, ...towns].sort((a, b) =>
    a.name.localeCompare(b.name, "pl"),
  );
  $("jump").add(new Option("Cały obszar", "all"));
  places.forEach((a, i) => $("jump").add(new Option(a.name, i)));
  $("jump").onchange = () => {
    if (currentRegion.id !== "merged") chooseRegion(overviewRegion);
    const value = $("jump").value;
    fitAtlas(value === "all" ? overviewRegion.config.areas : [places[+value]]);
  };
  $("home").onclick = () => {
    $("jump").value = "all";
    $("jump").onchange();
  };
  map.on("movestart", cancelViewport);
  if (pages) map.on("moveend resize", positionPagesCanvas);
  map.on("moveend resize", atlasUpdate);
  overlay.style.transformOrigin = "0 0";
  map.on("zoomanim", (e) => {
    if (!canvasCorner) return;
    zooming = true;
    const pos = map._latLngToNewLayerPoint(canvasCorner, e.zoom, e.center);
    L.DomUtil.setTransform(overlay, pos, map.getZoomScale(e.zoom, canvasZoom));
  });
  map.on("zoomend", () => {
    zooming = false;
    if (!pages) queuePaint();
  });
  const region = window.preview.id;
  let initial = overviewRegion;
  if (region && !["all", "merged"].includes(region)) {
    initial =
      (await api("/analyses")).find((r) => r.id === region) || overviewRegion;
  }
  chooseRegion(initial);
}
let canvasCorner,
  canvasZoom,
  zooming = false;
const viewPadding = () => (pages || map.getZoom() >= 11 ? 160 : 0);

// Leaflet can move the previous image while updated statistics are pending.
function positionPagesCanvas() {
  if (!canvasCorner || zooming) return;
  const origin = map.latLngToLayerPoint(canvasCorner);
  L.DomUtil.setTransform(
    overlay,
    origin,
    map.getZoomScale(map.getZoom(), canvasZoom),
  );
}

function cancelViewport() {
  ++requestId;
  clearTimeout(viewTimer);
  controller?.abort();
}
function atlasUpdate() {
  if (!currentRegion) return;
  cancelViewport();
  const token = requestId;
  controller = new AbortController();
  $("loadingView").hidden = false;
  $("loadingView").textContent = "Wczytywanie odcinków…";
  viewTimer = setTimeout(
    () => fetchViewport(token, controller.signal),
    pages ? 25 : 65,
  );
}
async function fetchViewport(token, signal, attempt = 0) {
  const b = map.getBounds();
  const query = new URLSearchParams({
    w: Math.max(-180, b.getWest()),
    e: Math.min(180, b.getEast()),
    s: b.getSouth(),
    n: b.getNorth(),
    z: map.getZoom(),
    padding: viewPadding(),
    kind: $("kind").value,
    categories: classKeys().join(","),
    asphalt: $("asphaltOnly").checked,
    wood: $("wood").value,
    search: $("route").value.slice(0, 256),
    low: $("low").value,
    wide: $("wide").value,
    heat: $("heat").checked ? $("radius").value : 0,
    top: $("top").checked ? Math.max(1, Math.min(100, +$("count").value)) : 0,
    gap: Math.max(1, Math.min(50000, +$("gap").value)),
    whole: $("all").checked,
  });
  let retryable = true;
  try {
    let m, next, reuse;
    if (pages) {
      ({
        meta: m,
        record: next,
        reuse,
      } = await pagesViewport(overviewRegion, query, signal));
    } else {
      const res = await fetch("/atlas/" + currentRegion.id + "/view?" + query, {
        signal,
      });
      retryable = res.ok || res.status >= 500 || res.status === 429;
      if (!res.ok)
        throw Error("Nie udało się odczytać widoku (" + res.status + ").");
      const buf = await res.arrayBuffer();
      if (token !== requestId) return;
      const n = new DataView(buf).getUint32(0, true);
      m = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n)));
      next = {
        data: new Int32Array(buf, 4 + n),
        floats: new Float32Array(buf, 4 + n),
      };
    }
    if (token !== requestId) return;
    retryable = false;
    record = next;
    $("error").textContent = "";
    $("roadKm").textContent =
      pages &&
      classKeys().length < Object.keys(overviewRegion.categories).length
        ? "Pokaż wszystkie"
        : kmText(m.total);
    $("asphaltKm").textContent = kmText(m.asphalt);
    const count = classKeys().length,
      total = Object.keys(overviewRegion.categories).length;
    $("classCount").textContent = count + " / " + total;
    $("showRoads").setAttribute(
      "aria-pressed",
      !$("asphaltOnly").checked && count === total && !$("kind").value,
    );
    $("showAsphalt").setAttribute("aria-pressed", $("asphaltOnly").checked);
    document.querySelector(".roadNote").textContent = pages
      ? "Teren otwarty od 15 pkt. Eksport pomija autostrady, drogi ekspresowe i schody."
      : classKeys().join() === overviewRegion.default_categories.join()
        ? "Widoczne także drogi dojazdowe. Filtry dotyczą kolorowej warstwy."
        : "Długości dotyczą bieżącego widoku. Filtr dotyczy kolorowej warstwy.";
    $("stats").textContent =
      kmText(m.length) + " · " + displayNumber(m.count) + " próbek w widoku";
    lines.clearLayers();
    $("ranking").replaceChildren();
    for (const [lon, lat, len] of m.heat || []) {
      const radius = +$("radius").value;
      L.circle([lat, lon], {
        radius,
        interactive: false,
        stroke: false,
        fillColor: "#ef5026",
        fillOpacity: Math.min(0.7, len / (4 * radius)),
      }).addTo(lines);
    }
    for (const [i, row] of (m.top || []).entries()) {
      const point = ll(row[6]);
      L.marker(point, {
        icon: L.divIcon({
          className: "rank",
          html: String(i + 1),
          iconSize: [26, 26],
        }),
      }).addTo(lines);
      button(
        $("ranking"),
        i + 1 + ". " + row[2][0].toFixed(1) + " pkt · " + row[2][1] + "°",
        () => map.setView(point, 16),
      );
    }
    if (!reuse) queuePaint();
  } catch (e) {
    if (signal.aborted || token !== requestId) return;
    const status = $("loadingView");
    if (retryable && attempt < 2) {
      status.textContent = "Ponawiam odczyt dróg…";
      viewTimer = setTimeout(
        () => fetchViewport(token, signal, attempt + 1),
        250 * 2 ** attempt,
      );
      return;
    }
    message(e);
    status.textContent = "Widok może być niepełny. ";
    const retry = el("button", status, "Ponów");
    retry.style.pointerEvents = "auto";
    retry.onclick = atlasUpdate;
    return;
  }
  if (token === requestId) $("loadingView").hidden = true;
}

// At small scales interpolate Mercator Y every 0.001 degree. Even at 85°
// latitude the interpolation error stays below 0.001 pixel through zoom 12.
let mercatorTable;
function overviewY(lat) {
  if (!mercatorTable) {
    mercatorTable = new Float64Array(172001);
    for (let i = 0; i < mercatorTable.length; i++)
      mercatorTable[i] =
        0.5 -
        Math.asinh(Math.tan(((i - 86000) * Math.PI) / 180000)) / (2 * Math.PI);
  }
  const pos = lat / 10000 + 86000,
    i = Math.floor(pos);
  return (
    mercatorTable[i] + (mercatorTable[i + 1] - mercatorTable[i]) * (pos - i)
  );
}
function atlasPaint() {
  if (zooming) return;
  const pad = viewPadding();
  const origin = map.containerPointToLayerPoint([-pad, -pad]),
    offset = map.getPixelOrigin().add(origin);
  canvasCorner = map.layerPointToLatLng(origin);
  canvasZoom = map.getZoom();
  const { x: w, y: h } = map.getSize().add([2 * pad, 2 * pad]),
    dpr = Math.min(devicePixelRatio, 2);
  L.DomUtil.setPosition(overlay, origin);
  overlay.style.width = w + "px";
  overlay.style.height = h + "px";
  overlay.width = w * dpr;
  overlay.height = h * dpr;
  if (!currentRegion) return;
  const ctx = overlay.getContext("2d");
  ctx.scale(dpr, dpr);
  const offlineBase = window.preview.bundle && $("basemap").checked;
  if (offlineBase) paintVectors(ctx, 256 * 2 ** canvasZoom, offset, w, h);
  if (record && $("showData").checked) {
    const { data: a, floats: f } = record,
      size = 256 * 2 ** map.getZoom();
    const width = +$("weight").value,
      cap = +$("cap").value,
      dots = $("dots").checked;
    const paths = [0, 1, 2].map(() => colors.map(() => new Path2D()));
    const flat = (record.screen = new Float32Array((a.length / 7) * 4));
    const overview = pages && canvasZoom <= 12 && a.length > 7 * 20000;
    function sy(lat) {
      if (overview) return overviewY(lat) * size - offset.y;
      return (
        (0.5 - Math.asinh(Math.tan((lat * Math.PI) / 18e8)) / (2 * Math.PI)) *
          size -
        offset.y
      );
    }
    const radius = Math.max(1, width * 0.75);
    // Keep the best sample per device pixel and road style for subpixel
    // spans. Retain every original coordinate for clicks and statistics.
    const stride = Math.ceil(w * dpr),
      cells = stride * Math.ceil(h * dpr);
    const pixels =
      overview && cells < 5000000 ? new Uint32Array(cells * 3) : null;
    const occupiedPixels = pixels ? new Uint32Array(a.length / 7) : null;
    let occupiedCount = 0;
    function draw(i, x, y, X, Y) {
      const p =
        paths[a[i + 5]][Math.min(60, Math.round((f[i + 4] * 60) / cap))];
      if (dots) {
        p.moveTo(x + radius, y);
        p.arc(x, y, radius, 0, Math.PI * 2);
      } else {
        p.moveTo(x, y);
        p.lineTo(X, Y);
      }
    }
    for (let i = 0, j = 0; i < a.length; i += 7, j += 4) {
      let x = (a[i] / 36e8 + 0.5) * size - offset.x,
        y = sy(a[i + 1]),
        X = (a[i + 2] / 36e8 + 0.5) * size - offset.x,
        Y = sy(a[i + 3]);
      if (
        Math.max(x, X) < -radius ||
        Math.max(y, Y) < -radius ||
        Math.min(x, X) > w + radius ||
        Math.min(y, Y) > h + radius
      ) {
        flat[j] = NaN;
        continue;
      }
      if (dots) {
        x = X = (x + X) / 2;
        y = Y = (y + Y) / 2;
      }
      flat[j] = x - pad;
      flat[j + 1] = y - pad;
      flat[j + 2] = X - pad;
      flat[j + 3] = Y - pad;
      if (pixels && Math.abs(X - x) * dpr < 1 && Math.abs(Y - y) * dpr < 1) {
        const u = Math.floor(((x + X) * dpr) / 2),
          v = Math.floor(((y + Y) * dpr) / 2);
        if (u >= 0 && u < stride && v >= 0 && v < Math.ceil(h * dpr)) {
          const key = (v * stride + u) * 3 + a[i + 5];
          const prev = pixels[key];
          if (!prev) occupiedPixels[occupiedCount++] = key;
          if (!prev || f[prev + 3] < f[i + 4]) pixels[key] = i + 1;
          continue;
        }
      }
      draw(i, x, y, X, Y);
    }
    for (let k = 0; k < occupiedCount; k++) {
      const i = pixels[occupiedPixels[k]] - 1,
        j = (i / 7) * 4;
      draw(
        i,
        flat[j] + pad,
        flat[j + 1] + pad,
        flat[j + 2] + pad,
        flat[j + 3] + pad,
      );
    }
    ctx.lineCap = "round";
    ctx.globalAlpha = +$("opacity").value / 100;
    paths.forEach((group) => {
      ctx.lineWidth = width;
      group.forEach((path, i) => {
        ctx.strokeStyle = ctx.fillStyle = colors[i];
        if (dots) ctx.fill(path);
        else ctx.stroke(path);
      });
    });
  }
  if (offlineBase || (localTiles && map.hasLayer(localTiles))) {
    ctx.globalAlpha = 1;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.lineWidth = 3;
    ctx.strokeStyle = "#fff";
    ctx.fillStyle = "#253932";
    const occupied = [];
    for (const [lat, lon, name, kind] of placeNames) {
      const size =
        kind === "city" || kind === "town" ? 16 : kind === "village" ? 13 : 11;
      if (size < 12 && map.getZoom() < 13) continue;
      if (offlineBase && size < 16 && canvasZoom < 12) continue;
      const { x, y } = map.latLngToContainerPoint([lat, lon]).add([pad, pad]);
      if (x < 0 || x > w || y < 0 || y > h) continue;
      ctx.font = "600 " + size + "px system-ui";
      const half = ctx.measureText(name).width / 2 + 4;
      if (
        occupied.some(
          ([u, v, r]) => Math.abs(x - u) < r + half && Math.abs(y - v) < 20,
        )
      )
        continue;
      occupied.push([x, y, half]);
      ctx.strokeText(name, x, y);
      ctx.fillText(name, x, y);
    }
  }
}
function atlasHit(consider, x, y) {
  if (!$("showData").checked || !record?.screen || !+$("opacity").value) return;
  const a = record.screen;
  const scale = pages ? map.getZoomScale(map.getZoom(), canvasZoom) : 1;
  const corner = pages
    ? map.latLngToContainerPoint(canvasCorner)
    : L.point(0, 0);
  const dx = pages ? corner.x + viewPadding() * scale : 0,
    dy = pages ? corner.y + viewPadding() * scale : 0;
  const u = (x - dx) / scale,
    v = (y - dy) / scale,
    r = 10 / scale;
  for (let i = 0, j = 0; i < a.length; i += 4, j += 7) {
    if (
      !Number.isFinite(a[i]) ||
      Math.max(a[i], a[i + 2]) < u - r ||
      Math.min(a[i], a[i + 2]) > u + r ||
      Math.max(a[i + 1], a[i + 3]) < v - r ||
      Math.min(a[i + 1], a[i + 3]) > v + r
    )
      continue;
    consider(
      record.data[j + 6],
      a[i] * scale + dx,
      a[i + 1] * scale + dy,
      a[i + 2] * scale + dx,
      a[i + 3] * scale + dy,
    );
  }
}
async function atlasDetail(id) {
  if (pages) return record.detail(id);
  const r = currentRegion;
  const data = await api("/atlas/" + r.id + "/sample/" + id);
  return currentRegion === r ? data : undefined;
}
