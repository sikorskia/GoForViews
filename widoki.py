"""Automatyzacja analiz i przeglądanie wyników z lokalnego katalogu."""

import argparse
import contextlib
import json
from pathlib import Path
import sys
import time
import socket
import webbrowser
import threading
import unicodedata
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
import app
import catalog as c
import network
import worker

ALIASES = {
    "wszystkie": "roads",
    "szlaki": "trail",
    "boczne": "side",
    "asfalt": "asphalt",
    "sciezki": "path",
    "lesne": "track",
}


def plain(value):
    return "".join(
        ch
        for ch in unicodedata.normalize("NFD", value.casefold().replace("ł", "l"))
        if not unicodedata.combining(ch)
    )


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="action", required=True)
    for name, help in [
        ("plan", "Sprawdź dane bez pobierania"),
        ("pobierz", "Uzupełnij źródła"),
        ("generuj", "Pobierz braki i zapisz analizę"),
        ("lista", "Pokaż zapisane wyniki i obszary"),
        ("podglad", "Otwórz mapę wyników"),
        ("eksport", "Zapisz HTML lub GPX"),
    ]:
        p = commands.add_parser(name, help=help)
        if name == "podglad":
            p.add_argument(
                "id", nargs="?", help="ID lub początek ID, domyślnie przegląd regionów"
            )
            p.add_argument("--port", default=8766, type=int)
            p.add_argument("--bez-przegladarki", action="store_true")
            p.add_argument(
                "--offline", action="store_true", help="Bez internetowego podkładu mapy"
            )
            continue
        p.add_argument(
            "--json",
            action="store_true",
            help="Jeden obiekt JSON na stdout, postęp na stderr",
        )
        if name == "lista":
            continue
        if name == "eksport":
            p.add_argument("id")
            p.add_argument(
                "--miejscowosci",
                action="store_true",
                help="Uzupełnij brakujące nazwy miejscowości z OSM",
            )
            p.add_argument(
                "--podklad",
                action="store_true",
                help="Zbuduj lokalny podkład z cache OSM",
            )
            p.add_argument("plik", type=Path, help="Nowy plik .html lub .gpx")
            continue
        p.add_argument(
            "miejsce",
            help="Nazwa lub ID zapisanego obszaru albo etykieta dla --lat i --lon",
        )
        p.add_argument("--lat", type=float, help="Szerokość geograficzna WGS84")
        p.add_argument("--lon", type=float, help="Długość geograficzna WGS84")
        p.add_argument("--promien", type=float, help="Promień koła w km")
        p.add_argument(
            "--drogi",
            nargs="+",
            default=["wszystkie"],
            help="wszystkie, szlaki, asfalt, boczne, sciezki, lesne, tertiary, service",
        )
        p.add_argument("--tylko-asfalt", action="store_true")
        p.add_argument("--model", choices=["srtm", "classic", "hybrid"], default="srtm")
        p.add_argument("--zasieg", type=int, default=5, help="Horyzont w km (5–100)")
        p.add_argument("--krok", type=int, default=10)
        p.add_argument("--kierunki", type=int, default=72)
        p.add_argument("--obserwator", type=float, default=1.7)
        p.add_argument("--las", type=float, default=10)
        p.add_argument("--budynki", type=float, default=8)
        p.add_argument(
            "--watki", type=int, default=min(8, app.config.NUMBA_NUM_THREADS)
        )
        p.add_argument("--partia", type=int, default=1000)
        p.add_argument("--wagi", type=int, nargs=6, default=[30, 25, 15, 10, 10, 10])
        p.add_argument(
            "--offline",
            action="store_true",
            help="Zatrzymaj się przy brakujących danych",
        )
    return cli


def area_for(args):
    center = None
    label = args.miejsce.strip()
    if args.lat is not None or args.lon is not None:
        if args.lat is None or args.lon is None:
            raise ValueError("Podaj obie współrzędne --lat i --lon")
        center = [args.lon, args.lat]
    else:
        key = plain(label)
        areas = app.areas()
        exact = [a for a in areas if a["id"] == label or plain(a["name"]) == key]
        choices = exact or [a for a in areas if plain(a["name"].split(" · ")[0]) == key]
        if len(choices) == 1 and (
            args.promien is None
            or choices[0]["radius"] == args.promien * 1000
            and choices[0]["geometry"]["type"] == "Point"
        ):
            return app.Area.model_validate(choices[0]).model_dump()
        if choices:
            centers = {
                tuple(a["geometry"]["coordinates"])
                for a in choices
                if a["geometry"]["type"] == "Point"
            }
            if len(centers) != 1 or any(
                a["geometry"]["type"] != "Point" for a in choices
            ):
                raise ValueError(
                    "Niejednoznaczny obszar lub prostokąt. Podaj ID bez promienia albo współrzędne."
                )
            center = list(centers.pop())
            label = choices[0]["name"].split(" · ")[0]
        elif key == "tuchow":
            label = "Tuchów"
            center = [21.053879, 49.895104]
        else:
            raise ValueError(
                "Nieznany obszar. Sprawdź lista lub podaj --lat, --lon i --promien."
            )
    if args.promien is None:
        raise ValueError("Podaj --promien w km lub dokładną nazwę zapisanego obszaru")
    return app.Area(
        name=f"{label} · {args.promien:g} km",
        geometry=dict(type="Point", coordinates=center),
        radius=args.promien * 1000,
    ).model_dump()


def resolve(args):
    area = area_for(args)
    kinds = {ALIASES.get(plain(k), plain(k)) for k in args.drogi}
    if not kinds <= network.KINDS:
        raise ValueError(
            "Nieznane kategorie: " + ", ".join(sorted(kinds - network.KINDS))
        )
    if "roads" in kinds:
        kinds = {"roads"}
    params = app.Params(
        areas=[c.digest(area)],
        kinds=sorted(kinds),
        asphalt_only=args.tylko_asfalt,
        model=args.model,
        range_km=args.zasieg,
        step=args.krok,
        directions=args.kierunki,
        observer=args.obserwator,
        building=args.budynki,
        forest=args.las,
        threads=args.watki,
        batch=args.partia,
        weights=args.wagi,
    )
    return params.resolve([area])


def describe(r):
    cfg = r["config"]
    return dict(
        id=r["id"],
        name=", ".join(a["name"] for a in cfg["areas"]),
        kinds=cfg["kinds"],
        model=cfg.get("model", "classic"),
        range_km=cfg["range_km"],
        step=cfg["step"],
        km=r["km"],
        samples=r["samples"],
    )


def select(prefix):
    results = app.results()
    if prefix is None:
        return results[0] if results else None
    hits = [r for r in results if r["id"].startswith(prefix)]
    if len(hits) != 1:
        raise ValueError("Nieznane lub niejednoznaczne ID. Sprawdź lista.")
    return hits[0]


def inspect(req):
    rows = c.plan(req)
    missing = [r["id"] for r in rows if r["state"] != "ready"]
    current = {r["id"]: r["sha"] for r in rows if r["state"] == "ready"}
    result = None
    for r in app.results():
        if not (c.ROOT / (r["id"] + ".sqlite")).is_file():
            continue
        sources = r["sources"]
        if any(sources.get(k) != v for k, v in current.items()):
            continue
        if (
            worker.signature(req, [dict(id=k, sha=v) for k, v in sources.items()])
            == r["id"]
        ):
            result = r
            break
    return rows, dict(
        area=req["areas"][0],
        kinds=req["kinds"],
        range_km=req["range_km"],
        model=req["model"],
        total=len(rows),
        ready=len(rows) - len(missing),
        missing=missing,
        existing=result["id"] if result else None,
    )


def progress(stage, done, total):
    print(stage, f"{done}/{total}" if total else done, file=sys.stderr, flush=True)


def execute(args):
    if args.action == "lista":
        return dict(areas=app.areas(), results=[describe(r) for r in app.results()])
    if args.action == "eksport":
        r = select(args.id)
        fmt = args.plik.suffix[1:].lower()
        if fmt not in ("html", "gpx"):
            raise ValueError("Wybierz .html lub .gpx")
        if args.podklad and fmt == "html":
            from local_map import render, place_labels
            from tempfile import NamedTemporaryFile

            bg = c.ROOT / (r["id"] + ".background.json")
            layer = json.loads(bg.read_bytes()) if bg.exists() else {}
            changed = "vectors" not in layer
            if changed:
                previous = layer.get("labels")
                layer = render(r["config"]["areas"])
                if previous:
                    layer["labels"] = previous
            if (
                args.miejscowosci
                and not layer.get("labels")
                and not layer.get("places_complete")
            ):
                try:
                    layer["labels"] = place_labels(layer["bounds"])
                    layer["places_complete"] = True
                    changed = True
                except RuntimeError as err:
                    print(f"Brak nazw miejscowości. {err}", file=sys.stderr)
            if changed:
                with NamedTemporaryFile(
                    dir=c.ROOT, delete=False, mode="w", encoding="utf8"
                ) as temp:
                    json.dump(layer, temp)
                Path(temp.name).replace(bg)
            del layer
        data = app.export(r["id"], fmt).body
        with args.plik.open("xb") as out:
            out.write(data)
        return dict(id=r["id"], path=str(args.plik.resolve()))
    req = resolve(args)
    if args.action == "plan":
        rows, plan = inspect(req)
        return dict(plan, estimate=worker.estimate(req, rows))
    with worker.execution_slot(wait=True):
        rows, plan = inspect(req)
        progress("Pokrycie", plan["ready"], plan["total"])
        if args.action == "generuj" and plan["existing"]:
            return dict(
                describe(app.result(plan["existing"])), downloads=0, new=0, cached=True
            )
        if args.offline and plan["missing"]:
            raise ValueError("Brak danych offline: " + ", ".join(plan["missing"]))
        if req["areas"][0] not in [
            app.Area.model_validate(a).model_dump() for a in app.areas()
        ]:
            app.create(app.Area.model_validate(req["areas"][0]))
        downloads = 0
        if plan["missing"]:
            queued = app.enqueue(req, "download", direct=True)
            if "id" in queued:
                info = worker.perform(app.read("jobs", queued["id"]), progress)
                downloads = info["downloads"]
        if args.action == "pobierz":
            rows, plan = inspect(req)
            return dict(plan, downloads=downloads, estimate=worker.estimate(req, rows))
        queued = app.enqueue(req, "analysis", direct=True)
        if "existing" in queued:
            return dict(
                describe(app.result(queued["existing"])),
                downloads=downloads,
                new=0,
                cached=True,
            )
        id = queued["id"]
        info = worker.perform(app.read("jobs", id), progress)
        return dict(
            describe(app.result(id)), downloads=downloads, new=info["new"], cached=False
        )


def viewer(selected=None, offline=False, shutdown=None):
    import atlas
    import terrain
    import secrets
    from fastapi import Header, HTTPException

    site = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    site.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"]
    )

    token = secrets.token_urlsafe(24) if shutdown else None

    @site.get("/atlas/status")
    def status():
        return {"viewer": "widoki", "offline": offline}

    if shutdown:

        @site.post("/atlas/stop")
        def stop(x_widoki: str = Header()):
            if not secrets.compare_digest(x_widoki, token):
                raise HTTPException(403)
            shutdown()
            return {"stopped": True}

    @site.get("/")
    def index():
        text = Path("web/index.html").read_text(encoding="utf8")
        config = json.dumps(dict(id=selected, offline=offline, stop=token)).replace(
            "<", "\\u003c"
        )
        return HTMLResponse(
            text.replace(
                '<script src="/web/map.js">',
                '<link rel="stylesheet" href="/web/atlas.css"><script src="/web/atlas.js"></script><script src="/web/map.js">',
            ).replace(
                "window.offline=null", "window.offline=null;window.preview=" + config
            ),
            headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
        )

    if Path("pages/index.html").is_file():
        site.mount("/pages", app.StaticFiles(directory="pages", html=True))
    site.mount("/web", app.StaticFiles(directory="web"))
    site.mount("/leaflet", app.StaticFiles(directory="node_modules/leaflet/dist"))
    for path, fn in [
        ("/atlas/overview", atlas.overview),
        ("/atlas/{id}/view", atlas.viewport),
        ("/atlas/{id}/sample/{sample}", atlas.detail),
        ("/atlas/{id}/names", terrain.names),
        ("/atlas/{id}/base/{z}/{x}/{y}.png", terrain.basemap),
        ("/relief/{z}/{x}/{y}.png", terrain.relief),
        ("/analyses", app.results),
        ("/analyses/{id}/view", app.view),
        ("/analyses/{id}/background", app.background),
        ("/analyses/{id}/top", app.top),
        ("/analyses/{id}/export", app.export),
    ]:
        site.add_api_route(path, fn, methods=["GET"])
    return site


def preview(args):
    r = select(args.id)
    if not r:
        raise ValueError("Brak zapisanych wyników. Najpierw uruchom generuj.")
    if not 1 <= args.port <= 65535:
        raise ValueError("Port poza zakresem")
    with socket.socket() as sock:
        url = f"http://127.0.0.1:{args.port}/"
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError as err:
            from http.client import HTTPConnection

            conn = HTTPConnection("127.0.0.1", args.port, timeout=2)
            try:
                conn.request("GET", "/atlas/status")
                if json.loads(conn.getresponse().read(512)) != {
                    "viewer": "widoki",
                    "offline": args.offline,
                }:
                    raise ValueError("Port zajęty. Wybierz inny przez --port.") from err
            finally:
                conn.close()
            print("Podgląd już działa", url)
            if not args.bez_przegladarki:
                webbrowser.open(
                    url + ("?region=" + r["id"] if args.id else "?region=all")
                )
            return

        def shutdown():
            server.should_exit = True

        server = uvicorn.Server(
            uvicorn.Config(
                viewer(r["id"] if args.id else None, args.offline, shutdown),
                access_log=False,
            )
        )
        print(f"Podgląd {url} · Ctrl+C zamyka serwer", flush=True)

        def launch():
            while not server.started and not server.should_exit:
                time.sleep(0.1)
            if server.started:
                webbrowser.open(url)

        if not args.bez_przegladarki:
            threading.Thread(target=launch, daemon=True).start()
        server.run(sockets=[sock])


def display(data):
    if "path" in data:
        print(data["path"])
    elif "results" in data:
        for a in data["areas"]:
            print("Obszar", a["id"], a["name"])
        for r in data["results"]:
            print(
                r["id"][:12],
                r["name"],
                ",".join(r["kinds"]),
                r["model"],
                f"{r['range_km']} km",
                f"{r['km']:.2f} km dróg",
            )
    elif "id" in data:
        print(
            data["name"],
            f"· {data['km']:.2f} km · {data['samples']} próbek · pobrano {data['downloads']} · obliczono {data['new']}",
        )
        print("Podgląd", ".\\widoki.cmd podglad", data["id"][:12])
    else:
        print(
            data["area"]["name"],
            f"· na dysku {data['ready']}/{data['total']} · braki {len(data['missing'])}",
        )
        if data.get("estimate"):
            print(
                "Próbki do ponownego użycia",
                data["estimate"]["reuse"],
                "/",
                data["estimate"]["total"],
            )
        if data.get("existing"):
            print("Zapisana analiza", data["existing"])


def main():
    args = parser().parse_args()
    try:
        c.init()
        if args.action == "podglad":
            preview(args)
            return 0
        with contextlib.redirect_stdout(sys.stderr):
            data = execute(args)
        if args.json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            display(data)
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        error = str(exc.detail if isinstance(exc, HTTPException) else exc)
        if getattr(args, "json", False):
            print(json.dumps(dict(error=error), ensure_ascii=False))
        else:
            print("Błąd:", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
