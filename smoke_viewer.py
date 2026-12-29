"""Exercise a saved result in the local viewer without starting any workers."""

import threading, time
from playwright.sync_api import sync_playwright
import uvicorn
import widoki
import app


def check():
    before = app.jobs()
    result = widoki.select(None)
    assert result
    server = uvicorn.Server(
        uvicorn.Config(
            widoki.viewer(result["id"], True),
            host="127.0.0.1",
            port=18766,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for i in range(100):
            if server.started:
                break
            time.sleep(0.1)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            errors = []
            requests = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda req: requests.append(req.url))
            page.route("https://**/*", lambda r: r.abort())
            page.goto("http://127.0.0.1:18766/")
            page.wait_for_function(
                "document.querySelector('#stats').textContent && !document.querySelector('#stats').textContent.startsWith('0.00')"
            )
            assert page.locator("#form").is_hidden()
            assert page.locator("#jobs").is_hidden()
            assert (
                page.locator("#scope").inner_text()
                == result["config"]["areas"][0]["name"]
            )
            assert not page.get_by_text("Usuń wynik").count()
            print(page.locator("#stats").inner_text())
            # Fail the first read after a burst of navigation events.
            attempts = []

            def fail_once(route):
                attempts.append(route.request.url)
                if len(attempts) == 1:
                    route.fulfill(status=503)
                else:
                    route.continue_()

            page.route("**/atlas/*/view?*", fail_once)
            page.evaluate("""() => {
                map.setZoom(15, {animate:false});
                for (const x of [70,-120,100]) map.panBy([x,0],{animate:false});
            }""")
            page.wait_for_function(
                "$('loadingView').hidden && record.screen && canvasZoom === 15"
            )
            assert len(attempts) == 2 and attempts[0] == attempts[1], attempts
            assert page.evaluate("overlay.clientWidth === map.getSize().x + 320")
            page.unroute("**/atlas/*/view?*", fail_once)
            page.evaluate("() => {fitAtlas(currentRegion.config.areas)}")
            page.wait_for_function("$('loadingView').hidden")
            page.check("#top")
            page.locator("#ranking button").first.wait_for()
            page.click("#showAsphalt")
            assert page.is_checked("#asphaltOnly")
            page.fill("#route", "Tarnowska")
            page.click("#showRoads")
            assert page.input_value("#kind") == ""
            assert page.input_value("#route") == ""
            page.fill("#low", "100")
            page.wait_for_function(
                "document.querySelector('#stats').textContent.startsWith('0 km')"
            )
            page.click("#home")
            assert page.locator("#scope").inner_text() == "Wspólna mapa"
            page.wait_for_function("document.querySelector('#loadingView').hidden")
            assert not any("/background" in url or "/export" in url for url in requests)
            assert not errors, errors
            assert all(url.startswith("http://127.0.0.1:18766/") for url in requests), (
                requests
            )
            assert app.jobs() == before
            browser.close()
    finally:
        server.should_exit = True
        thread.join(10)


if __name__ == "__main__":
    check()
