VERSION = "osm-1"
RULES = {
    "side": ["residential", "living_street", "unclassified"],
    "path": ["path", "footway", "pedestrian", "steps"],
    "tertiary": ["tertiary"],
    "service": ["service"],
    "track": ["track"],
}
KINDS = {"roads", "trail", "asphalt", *RULES}


def matches(t, k):
    if not t.get("highway") or t.get("area") == "yes":
        return False
    if k == "roads":
        return t["highway"] not in {
            "construction",
            "proposed",
            "abandoned",
            "razed",
            "demolished",
            "platform",
            "rest_area",
            "services",
            "elevator",
            "raceway",
            "bus_stop",
            "crossing",
            "traffic_signals",
        }
    if k == "trail":
        return bool(t.get("routes"))
    if k == "asphalt":
        return t.get("surface") == "asphalt"
    if k == "path" and t.get("foot", t.get("access")) in ("private", "no", "customers"):
        return False
    return t["highway"] in RULES[k]


def statement(k, b):
    if k == "obs":
        return (
            "("
            + "".join(
                typ + f + b + ";"
                for typ in ("way", "rel[type=multipolygon]")
                for f in (
                    "[natural=wood]",
                    "[landuse=forest]",
                    "[building][building!=no]",
                )
            )
            + ");out geom;"
        )
    route = '["type"="route"]["route"~"^(hiking|foot)$"]'
    if k == "trail":
        return "rel" + route + b + ";out body;way(r)[highway]" + b + ";out geom;"
    f = (
        "[highway]"
        if k == "roads"
        else (
            "[highway][surface=asphalt]"
            if k == "asphalt"
            else '[highway~"^(' + "|".join(RULES[k]) + ')$"]'
        )
    )
    return "way" + f + b + ";out geom;rel(bw)" + route + ";out body;"
