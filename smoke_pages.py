"""Run the zipped Pages release under a repository subpath, without internet."""

import mimetypes
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from playwright.sync_api import sync_playwright


def check():
    with ZipFile("widoki-pages.zip") as archive:
        files = {name: archive.read(name) for name in archive.namelist()}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            key = path.removeprefix("/widoki/") or "index.html"
            if not path.startswith("/widoki/") or key not in files:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header(
                "Content-Type",
                mimetypes.guess_type(key)[0] or "application/octet-stream",
            )
            self.end_headers()
            self.wfile.write(files[key])

        def log_message(self, *args):
            pass

    with (
        ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server,
        sync_playwright() as pw,
    ):
        server.request_queue_size = 64
        threading.Thread(target=server.serve_forever, daemon=True).start()
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.set_default_timeout(12000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("response", lambda r: errors.append(r.url) if r.status >= 400 else None)
        page.route("https://**/*", lambda r: r.abort())
        page.goto(
            f"http://127.0.0.1:{server.server_port}/widoki/",
            wait_until="domcontentloaded",
        )

        def wait():
            page.wait_for_function(
                "document.querySelector('#loadingView')?.hidden && record?.screen"
            )
            print(page.inner_text("#stats"), flush=True)

        try:
            wait()
            assert (
                page.locator("#map").evaluate("el=>getComputedStyle(el).cursor")
                == "crosshair"
            )
            initial = page.evaluate("record.data.length")
            assert page.evaluate(
                "![...pagesCache.keys()].some(k=>k.includes('track')||k.includes('walk'))"
            )
            assert page.is_checked("#class-service")
            assert not page.is_checked("#extra-track") and not page.is_checked(
                "#extra-walk"
            )
            assert not page.locator("#class-fast").count()
            page.click("#scoring summary")
            assert "undefined" not in page.inner_text("#scoreDescription")
            page.check("#extra-track")
            wait()
            tracks = page.evaluate("record.data.length")
            assert tracks > initial and page.is_checked("#class-track")
            page.check("#extra-walk")
            wait()
            assert page.evaluate(
                "record.data.length/7===overviewRegion.samples && record.data.length>"
                + str(tracks)
            )
            page.click("#restore")
            wait()
            assert page.evaluate("record.data.length") == initial
            assert page.input_value("#low") == "15" and page.input_value("#wood") == "0"
            assert not page.is_checked("#asphaltOnly") and page.is_checked(
                "#class-national"
            )
            assert page.evaluate("record.detail(record.data[6])[2][0]>=15")
            page.evaluate("()=>{map.setView([49.70618,20.42168],15,{animate:false})}")
            wait()
            assert page.evaluate("record.data.length>0")
            # Reuse the bitmap on a short pan, preserving exact screen hits.
            page.evaluate("""() => {
                window.previousScreen=record.screen;
                map.panBy([64,16],{animate:false});
            }""")
            wait()
            assert page.evaluate("""() => {
                if (record.screen!==previousScreen) return false;
                const f=record.screen;
                for(let j=0;j<f.length;j+=4){
                    const x=f[j]-64,y=f[j+1]-16;
                    if(!(x>50 && x<700 && y>50 && y<600)) continue;
                    const id=record.data[j/4*7+6];
                    const [lon,lat]=record.detail(id)[0];
                    const pt=map.latLngToContainerPoint([lat,lon]);
                    let hit=false;
                    atlasHit((other,u,v)=>{if(id===other && Math.hypot(u-pt.x,v-pt.y)<1)hit=true},x,y);
                    return hit;
                }
                return false;
            }""")
            page.evaluate("()=>{map.panBy([190,0],{animate:false})}")
            wait()
            assert page.evaluate("record.screen!==previousScreen")
            page.check("#top")
            page.locator("#ranking button").first.wait_for()
            page.fill("#low", "100")
            page.wait_for_function("record.data.length===0")
            page.click("#restore")
            page.wait_for_function("record.data.length>0")
            page.set_viewport_size({"width": 390, "height": 830})
            page.click("#home")
            page.wait_for_function("n=>record.data.length===n", arg=initial)
            assert not errors, errors
        finally:
            print(
                errors[:3],
                page.inner_text("#error"),
                page.locator("#loadingView").text_content(),
            )
            browser.close()
            server.shutdown()


def check_lite():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        file = Path(tmp) / "Lekka mapa.html"
        shutil.copyfile("GoForViews.html", file)
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(offline=True)
        errors, requests = [], []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        try:
            page.goto(file.as_uri())
            page.wait_for_selector(".place span")
            assert (
                page.locator(".demo a").get_attribute("href")
                == "https://github.com/sikorskia/GoForViews"
            )
            assert page.locator(".demo").bounding_box()["y"] == 0
            page.wait_for_function(
                "document.querySelector('.leaflet-relief-pane img')?.naturalWidth===256"
            )
            page.uncheck("#tourist")
            assert not page.locator(".leaflet-relief-pane img").count()
            page.check("#tourist")
            page.wait_for_selector(".leaflet-relief-pane img")
            page.click("aside summary")
            assert page.is_visible(".guide")
            assert page.locator(".guide li b").count() == 6
            assert page.evaluate(
                "document.querySelector('#method').textContent.includes(data.analysis.range_km+' km')"
            )
            page.click("aside summary")
            assert not page.is_visible(".guide")
            page.wait_for_function(
                "document.querySelector('img.leaflet-tile')?.naturalWidth===512"
            )
            page.select_option("#jump", index=1)
            page.wait_for_function("map.getZoom()===13")
            page.evaluate("()=>{map.panBy([200,0],{animate:false})}")
            page.wait_for_function(
                "document.querySelector('.leaflet-tile-container:last-child img')?.naturalWidth===512"
            )
            page.wait_for_selector('img.leaflet-tile[src^="data:image/webp"]')
            for button in ("left", "right"):
                page.mouse.click(640, 430, button=button)
                coords = page.locator(".point input").input_value()
                lat, lon = coords.split(", ")
                assert (
                    page.evaluate(
                        "new URL(document.querySelector('.street').href).searchParams.get('viewpoint')"
                    )
                    == lat + "," + lon
                )
                if button == "left":
                    page.click(".leaflet-popup-close-button")
                else:
                    page.click(".addStop")
                page.wait_for_selector(".point", state="detached")
            assert (
                page.locator("#map").evaluate("el=>getComputedStyle(el).cursor")
                == "crosshair"
            )
            assert page.locator("#stops li").count() == 1
            assert not page.is_visible("#openPlan")
            for x in (710, 800):
                page.mouse.click(x, 450)
            assert page.locator(".pin").count() == 3
            page.select_option("#profile", "bike_road")
            page.click("#loop")

            def params():
                return page.evaluate(
                    "Object.fromEntries(new URL(document.querySelector('#openPlan').href).searchParams)"
                )

            route = params()
            assert route["start"] == route["end"] == lon + "," + lat
            assert route["routeType"] == "bike_road"
            via = route["waypoints"].split(";")
            assert len(via) == 2 and via[0] != via[1]
            page.click('[aria-label="Przesuń punkt 3 wcześniej"]')
            assert params()["waypoints"] == ";".join(reversed(via))
            page.click('[aria-label="Usuń punkt 2"]')
            assert params()["waypoints"] == via[0]
            page.click("#finish")
            assert page.locator(".pin").count() == 3
            page.click("#restore")
            page.wait_for_function("map.getZoom()<13")
            assert not errors, errors
            assert requests == [file.as_uri()], requests
        finally:
            browser.close()


def check_html():
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        file = Path(tmp) / "Moja mapa.html"
        shutil.copyfile("GoForViews-Interaktywny.html", file)
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(offline=True)
        errors = []
        requests = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("request", lambda r: requests.append(r.url))
        try:
            page.goto(file.as_uri(), wait_until="domcontentloaded")

            def ready():
                page.wait_for_function(
                    "document.querySelector('#loadingView')?.hidden && record?.screen"
                )
                print(page.inner_text("#stats"), flush=True)

            ready()
            assert page.evaluate("window.preview.bundle && !map.hasLayer(tiles)")
            page.check("#extra-track")
            page.check("#extra-walk")
            ready()
            assert page.evaluate("record.data.length/7===overviewRegion.samples")
            page.select_option("#jump", index=2)
            ready()
            page.evaluate("()=>{map.panBy([60,0],{animate:false})}")
            ready()
            page.uncheck("#basemap")
            page.check("#basemap")
            page.click("#restore")
            ready()
            assert not errors, errors
            assert requests == [file.as_uri()], requests
        finally:
            print(errors[:3], page.inner_text("#error"))
            browser.close()


if __name__ == "__main__":
    check_lite()
    check_html()
    check()
