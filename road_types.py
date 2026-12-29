"""Polish OSM road categories. Administrative tags outrank inferred road classes."""

import re

LABELS = {
    "fast": "Autostrady i ekspresowe",
    "national": "Krajowe",
    "regional": "Wojewódzkie",
    "county": "Powiatowe",
    "municipal": "Gminne i lokalne",
    "residential": "Osiedlowe",
    "service": "Dojazdowe",
    "cycle": "Rowerowe",
    "track": "Polne i leśne",
    "walk": "Ścieżki piesze",
    "steps": "Schody",
    "other": "Pozostałe",
}
ADMIN = {"1": "national", "2": "regional", "3": "county", "4": "municipal"}
BY_TYPE = {
    "primary": "national",
    "secondary": "regional",
    "tertiary": "county",
    "unclassified": "municipal",
    "residential": "residential",
    "living_street": "residential",
    "service": "service",
    "cycleway": "cycle",
    "track": "track",
    "footway": "walk",
    "pedestrian": "walk",
    "path": "walk",
    "steps": "steps",
}
DEFAULT = tuple(k for k in LABELS if k not in ("fast", "track", "walk", "steps"))


def classify(tags):
    h = tags.get("highway", "").removesuffix("_link")
    classes = {s.strip() for s in tags.get("highway:category:pl", "").split(";")}
    # A local administrative reference does not turn a track into a road.
    if h in (
        "path",
        "footway",
        "pedestrian",
        "steps",
        "cycleway",
        "track",
        "service",
    ):
        return BY_TYPE[h], False
    refs = [
        re.sub(r"\s+", "", part.upper())
        for key in ("ref", "unsigned_ref")
        for part in tags.get(key, "").split(";")
        if part.strip()
    ]
    if (
        h == "motorway"
        or tags.get("motorroad") == "yes"
        or tags.get("highway:class:pl") in ("A", "S")
        or any(re.fullmatch(r"[AS]\d+[A-Z]?", r) for r in refs)
    ):
        return "fast", False
    if "1" in classes or any(re.fullmatch(r"(?:DK)?\d{1,2}[A-Z]?", r) for r in refs):
        return "national", False
    if h == "trunk":
        return "fast", True
    for value, group in ADMIN.items():
        if value in classes:
            return group, False
    for pattern, group in [
        (r"(?:DW)?\d{3}", "regional"),
        (r"(?:[A-Z]\d{4}|\d{4}[A-Z])", "county"),
        (r"(?:[A-Z]\d{6}|\d{6}[A-Z])", "municipal"),
    ]:
        if any(re.fullmatch(pattern, r) for r in refs):
            return group, False
    return BY_TYPE.get(h, "other"), h in (
        "primary",
        "secondary",
        "tertiary",
        "unclassified",
    )
