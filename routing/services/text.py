import re

_ABBREVIATIONS = {
    "st": "saint",
    "ste": "sainte",
    "ft": "fort",
    "mt": "mount",
}


def city_key(name: str) -> str:
    """Normalise a city name so "St. Louis", "Saint Louis" and "ST LOUIS" match."""
    words = re.sub(r"[^a-z0-9 ]+", " ", name.lower()).split()
    return " ".join(_ABBREVIATIONS.get(w, w) for w in words)
