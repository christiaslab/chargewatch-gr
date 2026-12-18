"""Deterministic Greek-to-Latin city normalisation and offline ELSTAT NUTS-2 lookup."""

from __future__ import annotations

import math
import re
import unicodedata

from chargewatch_lake.elstat_regions import ELSTAT_REGIONS, Point, Ring

UNKNOWN_REGION_CODE = "UNKNOWN"
UNKNOWN_REGION_NAME = "UNKNOWN"
COASTAL_FALLBACK_KM = 5.0

_GREECE_LAT_MIN = 34.5
_GREECE_LAT_MAX = 42.0
_GREECE_LON_MIN = 19.0
_GREECE_LON_MAX = 30.0

_WHITESPACE_RE = re.compile(r"\s+")
_PUNCT_TRIM_RE = re.compile(r"^[\s,.;:/-]+|[\s,.;:/-]+$")

# Ordered Greek digraphs (uppercase, diacritics stripped) per ELOT 743 / ISO 843.
_GREEK_DIGRAPHS: tuple[tuple[str, str], ...] = (
    ("ΟΥ", "OU"),
    ("ΑΙ", "AI"),
    ("ΕΙ", "EI"),
    ("ΟΙ", "OI"),
    ("ΥΙ", "YI"),
    ("ΓΓ", "NG"),
    ("ΓΞ", "NX"),
    ("ΓΧ", "NCH"),
    ("ΤΖ", "TZ"),
    ("ΤΣ", "TS"),
)

_GREEK_LETTERS: dict[str, str] = {
    "Α": "A",
    "Β": "V",
    "Γ": "G",
    "Δ": "D",
    "Ε": "E",
    "Ζ": "Z",
    "Η": "I",
    "Θ": "TH",
    "Ι": "I",
    "Κ": "K",
    "Λ": "L",
    "Μ": "M",
    "Ν": "N",
    "Ξ": "X",
    "Ο": "O",
    "Π": "P",
    "Ρ": "R",
    "Σ": "S",
    "Τ": "T",
    "Υ": "Y",
    "Φ": "F",
    "Χ": "CH",
    "Ψ": "PS",
    "Ω": "O",
}

_GREEK_AV_EV_F_NEXT = frozenset("ΘΚΞΠΣΤΦΧΨ")

# Canonical English/Latin city names for common Greek and Latin spelling variants.
_CITY_ALIASES: dict[str, str] = {
    "ATHENS": "Athens",
    "ATHINA": "Athens",
    "ATHINAI": "Athens",
    "ATHINAION": "Athens",
    "THESSALONIKI": "Thessaloniki",
    "THESSALONIKH": "Thessaloniki",
    "SALONIKA": "Thessaloniki",
    "SALONICA": "Thessaloniki",
    "PIRAEUS": "Piraeus",
    "PIREAS": "Piraeus",
    "PEIRAIAS": "Piraeus",
    "PEIRAIEFS": "Piraeus",
    "PEIRAIEUS": "Piraeus",
    "PATRAS": "Patras",
    "PATRA": "Patras",
    "PATRAI": "Patras",
    "HERAKLION": "Heraklion",
    "HERAKLEION": "Heraklion",
    "IRAKLIO": "Heraklion",
    "IRAKLION": "Heraklion",
    "IRAKLEIO": "Heraklion",
    "IRAKLEION": "Heraklion",
    "LARISSA": "Larissa",
    "LARISA": "Larissa",
    "VOLOS": "Volos",
    "IOANNINA": "Ioannina",
    "GIANNENA": "Ioannina",
    "CHANIA": "Chania",
    "HANIA": "Chania",
    "KHANIA": "Chania",
    "CHALKIDA": "Chalkida",
    "HALKIDA": "Chalkida",
    "CHALKIS": "Chalkida",
    "CORFU": "Corfu",
    "KERKYRA": "Corfu",
    "KERKIRA": "Corfu",
    "RHODES": "Rhodes",
    "RODOS": "Rhodes",
    "CORINTH": "Corinth",
    "KORINTHOS": "Corinth",
    "KAVALA": "Kavala",
    "SERRES": "Serres",
    "ALEXANDROUPOLI": "Alexandroupoli",
    "ALEXANDROUPOLIS": "Alexandroupoli",
    "KALAMATA": "Kalamata",
    "KATERINI": "Katerini",
    "TRIKALA": "Trikala",
    "LAMIA": "Lamia",
    "KOMOTINI": "Komotini",
    "XANTHI": "Xanthi",
    "DRAMA": "Drama",
    "KOZANI": "Kozani",
    "VERIA": "Veria",
    "VEROIA": "Veria",
    "AGRINIO": "Agrinio",
    "AGRINION": "Agrinio",
    "MYTILENE": "Mytilene",
    "MYTILINI": "Mytilene",
    "MITILINI": "Mytilene",
    "CHIOS": "Chios",
    "HIOS": "Chios",
    "SAMOS": "Samos",
    "SYROS": "Syros",
    "SIROS": "Syros",
    "SANTORINI": "Santorini",
    "THIRA": "Santorini",
    "THERA": "Santorini",
    "MYKONOS": "Mykonos",
    "MIKONOS": "Mykonos",
    "RETHYMNO": "Rethymno",
    "RETHYMNON": "Rethymno",
    "RETHIMNO": "Rethymno",
    "TRIPOLI": "Tripoli",
    "TRIPOLIS": "Tripoli",
    "NAFPLIO": "Nafplio",
    "NAFPLION": "Nafplio",
    "NAUPLIO": "Nafplio",
    "SPARTA": "Sparta",
    "SPARTI": "Sparta",
    "ZAKYNTHOS": "Zakynthos",
    "ZANTE": "Zakynthos",
    "LEFKADA": "Lefkada",
    "LEFKAS": "Lefkada",
    "MAROUSI": "Marousi",
    "AMAROUSIO": "Marousi",
    "AMAROUSION": "Marousi",
    "CHALANDRI": "Chalandri",
    "HALANDRI": "Chalandri",
    "GLYFADA": "Glyfada",
    "GLIFADA": "Glyfada",
    "KIFISIA": "Kifisia",
    "KIFISSIA": "Kifisia",
    "PERISTERI": "Peristeri",
    "KALLITHEA": "Kallithea",
    "KALITHEA": "Kallithea",
    "NEA SMYRNI": "Nea Smyrni",
    "PALAIO FALIRO": "Palaio Faliro",
    "PALEO FALIRO": "Palaio Faliro",
    "GERAKAS": "Gerakas",
    "PAIANIA": "Paiania",
    "PEANIA": "Paiania",
    "SPATA": "Spata",
    "ELEFSINA": "Elefsina",
    "ELEUSIS": "Elefsina",
    "ASPROPYRGOS": "Aspropyrgos",
    "THERMI": "Thermi",
    "KALAMARIA": "Kalamaria",
    "PILAIA": "Pylaia",
    "PYLAIA": "Pylaia",
}

__all__ = [
    "COASTAL_FALLBACK_KM",
    "UNKNOWN_REGION_CODE",
    "UNKNOWN_REGION_NAME",
    "assign_elstat_region",
    "normalize_city_latin",
]


def _strip_diacritics(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def _transliterate_greek_word(word: str) -> str:
    """Transliterate one uppercase diacritic-free word from Greek to Latin."""
    out: list[str] = []
    n = len(word)
    i = 0
    while i < n:
        pair = word[i : i + 2]
        if pair in ("ΜΠ", "ΝΤ", "ΓΚ"):
            if i == 0 or i + 2 == n:
                out.append({"ΜΠ": "B", "ΝΤ": "D", "ΓΚ": "G"}[pair])
            else:
                out.append({"ΜΠ": "MP", "ΝΤ": "NT", "ΓΚ": "GK"}[pair])
            i += 2
            continue
        if pair in ("ΑΥ", "ΕΥ"):
            nxt = word[i + 2] if i + 2 < n else ""
            consonant = "F" if nxt in _GREEK_AV_EV_F_NEXT else "V"
            out.append(("A" if pair == "ΑΥ" else "E") + consonant)
            i += 2
            continue
        matched = False
        for digraph, latin in _GREEK_DIGRAPHS:
            if pair == digraph:
                out.append(latin)
                i += 2
                matched = True
                break
        if matched:
            continue
        ch = word[i]
        out.append(_GREEK_LETTERS.get(ch, ch))
        i += 1
    return "".join(out)


def normalize_city_latin(city_raw: str | None) -> str | None:
    """Normalise Greek and Latin city name variants into a single canonical Latin form."""
    if city_raw is None:
        return None
    cleaned = _PUNCT_TRIM_RE.sub("", _WHITESPACE_RE.sub(" ", city_raw).strip())
    if not cleaned:
        return None

    # Normalise final sigma (ς) via upper() after stripping combining marks.
    folded = _strip_diacritics(cleaned).replace("ς", "Σ").upper()
    tokens = [_transliterate_greek_word(tok) for tok in folded.split(" ") if tok]
    latin_upper = " ".join(tokens)
    if not latin_upper:
        return None
    if latin_upper in _CITY_ALIASES:
        return _CITY_ALIASES[latin_upper]
    return " ".join(word.capitalize() for word in latin_upper.split(" "))


def _point_in_ring(lon: float, lat: float, ring: Ring) -> bool:
    """Ray-casting point-in-polygon check (inclusive of boundary)."""
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if _point_on_segment(lon, lat, xi, yi, xj, yj):
            return True
        intersects = ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi) + xi)
        if intersects:
            inside = not inside
        j = i
    return inside


def _point_on_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> bool:
    cross = (py - ay) * (bx - ax) - (px - ax) * (by - ay)
    if abs(cross) > 1e-12:
        return False
    return min(ax, bx) - 1e-12 <= px <= max(ax, bx) + 1e-12 and (
        min(ay, by) - 1e-12 <= py <= max(ay, by) + 1e-12
    )


def _haversine_km(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    r_km = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2.0) ** 2
    return 2.0 * r_km * math.asin(min(1.0, math.sqrt(a)))


def _distance_to_segment_km(px: float, py: float, a: Point, b: Point) -> float:
    ax, ay = a
    bx, by = b
    # Equirectangular projection locally accurate around Greece (~35-42 N).
    cos_lat = math.cos(math.radians(py))
    dx = (bx - ax) * cos_lat
    dy = by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq == 0.0:
        return _haversine_km(px, py, ax, ay)
    t = max(0.0, min(1.0, (((px - ax) * cos_lat) * dx + (py - ay) * dy) / seg_len_sq))
    proj_x = ax + t * (bx - ax)
    proj_y = ay + t * (by - ay)
    return _haversine_km(px, py, proj_x, proj_y)


def _distance_to_ring_km(lon: float, lat: float, ring: Ring) -> float:
    best = math.inf
    n = len(ring)
    for i in range(n):
        dist = _distance_to_segment_km(lon, lat, ring[i], ring[(i + 1) % n])
        if dist < best:
            best = dist
    return best


def assign_elstat_region(
    latitude: float | None,
    longitude: float | None,
    *,
    coastal_fallback_km: float = COASTAL_FALLBACK_KM,
) -> tuple[str, str]:
    """Assign an ELSTAT NUTS-2 ``(code, name)`` from validated WGS84 coordinates."""
    if latitude is None or longitude is None:
        return UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME
    if not (math.isfinite(latitude) and math.isfinite(longitude)):
        return UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME
    if not (
        _GREECE_LAT_MIN <= latitude <= _GREECE_LAT_MAX
        and _GREECE_LON_MIN <= longitude <= _GREECE_LON_MAX
    ):
        return UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME

    for region in ELSTAT_REGIONS:
        for ring in region.polygons:
            if _point_in_ring(longitude, latitude, ring):
                return region.code, region.name

    best_dist = math.inf
    best_region: tuple[str, str] = (UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME)
    for region in ELSTAT_REGIONS:
        for ring in region.polygons:
            dist = _distance_to_ring_km(longitude, latitude, ring)
            if dist < best_dist:
                best_dist = dist
                best_region = (region.code, region.name)

    if best_dist <= coastal_fallback_km:
        return best_region
    return UNKNOWN_REGION_CODE, UNKNOWN_REGION_NAME
