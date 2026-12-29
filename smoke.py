"""Offline browser check with disposable sources, real worker and Edge."""

import os, time, threading
import uvicorn
from playwright.sync_api import sync_playwright
from test_app import Workflow
import app, catalog as c
from test_hybrid import prepare_tiles


def smoke():
    fixture = Workflow()
    fixture.setUp()
    os.environ["WIDOKI_DATA"] = str(c.ROOT)
    fixture.populate()
    with c.db() as conn:
        conn.execute("delete from jobs")
    server = uvicorn.Server(
        uvicorn.Config(app.app, host="127.0.0.1", port=18765, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for i in range(100):
            if server.started:
                break
            time.sleep(0.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(8000)
            page.route("https://**/*", lambda r: r.abort())
            page.goto("http://127.0.0.1:18765")
            assert page.locator("#roads").is_checked()
            page.locator("#trail").check()
            assert not page.locator("#roads").is_checked()
            page.locator("#areas input[type=checkbox]").check()
            page.locator("#rect").click()
            page.mouse.click(780, 325)
            page.mouse.click(865, 395)
            page.wait_for_timeout(500)
            print(
                errors,
                page.locator("#error").text_content(),
                page.locator("#hint").inner_text(),
            )
            page.locator("#areas .card").nth(1).wait_for()
            page.fill("#range_km", "5")
            page.select_option("#model", "hybrid")
            params = app.Params(
                areas=[a["id"] for a in app.areas()], model="hybrid", range_km=5
            )
            rows = app.plan(params)["rows"]
            prepare_tiles(rows)
            assert all(
                r["state"] == "ready" or r["unit"][0] in ("nmt2", "nmt5", "nmpt2")
                for r in rows
            )
            page.click("#download")
            page.get_by_text("Pobieranie · Gotowe", exact=False).first.wait_for(
                timeout=60000
            )
            page.click("#plan")
            page.wait_for_selector("#coverage p")
            print(page.locator("#coverage p").first.inner_text())
            page.click("#start")
            page.reload()
            page.get_by_text("Pokaż na mapie", exact=True).first.click(timeout=65000)
            page.wait_for_function(
                "document.querySelector('#stats').textContent && !document.querySelector('#stats').textContent.startsWith('0.00')"
            )
            assert app.results()[0]["config"]["model"] == "hybrid"
            page.check("#top")
            page.locator("#ranking button").first.wait_for()
            page.fill("#low", "100")
            assert "0.00" in page.locator("#stats").inner_text()
            with page.expect_download() as dl:
                page.get_by_text("↓ HTML").click()
            dest = c.ROOT / "standalone.html"
            dl.value.save_as(dest)
            page.goto(dest.resolve().as_uri())
            page.wait_for_selector("#stats")
            assert "cały eksport" in page.locator("#stats").inner_text()
            initial = page.locator("#stats").inner_text()
            page.click(".leaflet-control-zoom-in")
            page.check("#top")
            page.locator("#ranking button").first.wait_for()
            page.fill("#low", "100")
            assert "0.00" in page.locator("#stats").inner_text()
            page.click("#showRoads")
            assert page.locator("#stats").inner_text() == initial
            assert not errors, errors
            print("Offline HTML:", page.locator("#stats").inner_text())
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)
        fixture.doCleanups()


if __name__ == "__main__":
    smoke()
