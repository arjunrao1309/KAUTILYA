"""A small public gazetteer and threat keyword vocabulary.

Only widely published place names and generic descriptors are used, so the
engine can reason about locations and threats without any private dataset.
"""
from __future__ import annotations

import re

# Canonical place name -> (latitude, longitude). Approximate city-centre points.
CITY_COORDS: dict[str, tuple[float, float]] = {
    "new delhi": (28.6139, 77.2090),
    "delhi": (28.6139, 77.2090),
    "connaught place": (28.6315, 77.2167),
    "gurugram": (28.4595, 77.0266),
    "noida": (28.5355, 77.3910),
    "mumbai": (19.0760, 72.8777),
    "thane": (19.2183, 72.9781),
    "pune": (18.5204, 73.8567),
    "nagpur": (21.1458, 79.0882),
    "bengaluru": (12.9716, 77.5946),
    "bangalore": (12.9716, 77.5946),
    "mysuru": (12.2958, 76.6394),
    "chennai": (13.0827, 80.2707),
    "coimbatore": (11.0168, 76.9558),
    "hyderabad": (17.3850, 78.4867),
    "secunderabad": (17.4399, 78.4983),
    "kolkata": (22.5726, 88.3639),
    "howrah": (22.5958, 88.2636),
    "ahmedabad": (23.0225, 72.5714),
    "surat": (21.1702, 72.8311),
    "vadodara": (22.3072, 73.1812),
    "jaipur": (26.9124, 75.7873),
    "jodhpur": (26.2389, 73.0243),
    "udaipur": (24.5854, 73.7125),
    "lucknow": (26.8467, 80.9462),
    "kanpur": (26.4499, 80.3319),
    "varanasi": (25.3176, 82.9739),
    "prayagraj": (25.4358, 81.8463),
    "patna": (25.5941, 85.1376),
    "ranchi": (23.3441, 85.3096),
    "bhopal": (23.2599, 77.4126),
    "indore": (22.7196, 75.8577),
    "raipur": (21.2514, 81.6296),
    "bhubaneswar": (20.2961, 85.8245),
    "cuttack": (20.4625, 85.8830),
    "guwahati": (26.1445, 91.7362),
    "shillong": (25.5788, 91.8933),
    "imphal": (24.8170, 93.9368),
    "agartala": (23.8315, 91.2868),
    "aizawl": (23.7271, 92.7176),
    "kohima": (25.6751, 94.1086),
    "srinagar": (34.0837, 74.7973),
    "jammu": (32.7266, 74.8570),
    "leh": (34.1526, 77.5771),
    "chandigarh": (30.7333, 76.7794),
    "amritsar": (31.6340, 74.8723),
    "ludhiana": (30.9010, 75.8573),
    "dehradun": (30.3165, 78.0322),
    "shimla": (31.1048, 77.1734),
    "goa": (15.2993, 74.1240),
    "panaji": (15.4909, 73.8278),
    "kochi": (9.9312, 76.2673),
    "thiruvananthapuram": (8.5241, 76.9366),
    "visakhapatnam": (17.6868, 83.2185),
    "vijayawada": (16.5062, 80.6480),
    "bhopal": (23.2599, 77.4126),
    "pahalgam": (34.0161, 75.3150),
    "pulwama": (33.8717, 74.8993),
    "pathankot": (32.2643, 75.6421),
    "uri": (34.0819, 74.0506),
}

# State / union-territory names, lower case.
STATE_NAMES: set[str] = {
    "andhra pradesh", "arunachal pradesh", "assam", "bihar", "chhattisgarh", "goa",
    "gujarat", "haryana", "himachal pradesh", "jharkhand", "karnataka", "kerala",
    "madhya pradesh", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland",
    "odisha", "punjab", "rajasthan", "sikkim", "tamil nadu", "telangana", "tripura",
    "uttar pradesh", "uttarakhand", "west bengal", "jammu and kashmir", "kashmir",
    "ladakh", "delhi", "puducherry", "chandigarh", "andaman and nicobar islands",
}

# Report categories used by the intake form (kept in sync with the frontend).
CATEGORIES: tuple[str, ...] = (
    "suspicious_activity",
    "armed_individual",
    "surveillance",
    "unusual_gathering",
    "suspicious_vehicle",
    "suspicious_object",
    "hostile_reconnaissance",
    "extremist_propaganda",
    "financing_activity",
    "cyber_threat",
    "other",
)

CATEGORY_LABELS: dict[str, str] = {
    "suspicious_activity": "Suspicious activity",
    "armed_individual": "Armed individual",
    "surveillance": "Surveillance / photography of a site",
    "unusual_gathering": "Unusual gathering",
    "suspicious_vehicle": "Suspicious vehicle",
    "suspicious_object": "Suspicious object or package",
    "hostile_reconnaissance": "Hostile reconnaissance",
    "extremist_propaganda": "Extremist propaganda",
    "financing_activity": "Suspicious financing",
    "cyber_threat": "Cyber threat",
    "other": "Other",
}

# Keyword -> category. Used for offline claim typing and entity tagging.
CATEGORY_KEYWORDS: dict[str, tuple[str, ...]] = {
    "armed_individual": ("gun", "pistol", "rifle", "ak-47", "ak47", "weapon", "arms", "grenade",
                         "explosive", "ied", "bomb", "knife", "ammunition", "magazine"),
    "surveillance": ("photograph", "photographing", "recording", "filming", "cctv", "camera",
                     "survey", "reconnaissance", "mapping", "sketching", "blueprint", "drone"),
    "hostile_reconnaissance": ("reconnaissance", "recon", "casing", "surveilling", "videograph",
                               "recce", "scouting"),
    "unusual_gathering": ("gathering", "crowd", "meeting", "assembly", "group of men", "rally",
                          "training", "drill"),
    "suspicious_vehicle": ("vehicle", "car", "truck", "van", "bike", "motorcycle", "suv",
                           "number plate", "registration"),
    "suspicious_object": ("bag", "suitcase", "backpack", "package", "parcel", "unattended",
                          "abandoned"),
    "extremist_propaganda": ("pamphlet", "poster", "leaflet", "propaganda", "recruitment",
                             "graffiti", "banner"),
    "financing_activity": ("hawala", "cash", "money", "transfer", "funding", "donation",
                           "courier"),
    "cyber_threat": ("hacking", "malware", "phishing", "dark web", "encrypted channel",
                     "online recruitment"),
}

# Words that hint at an adversary nationality/dialect mismatch (kept generic).
FOREIGN_DIALECT_HINTS: tuple[str, ...] = (
    "foreign accent", "not indian", "foreign language", "arabic", "pashto", "balochi", "persian",
    "mandarin", "uyghur", "turkish", "urdu accent", "nepali accent", "bangla accent",
)

# Object / behaviour tags the vision model is asked to look for.
VISION_TAGS: tuple[str, ...] = (
    "person holding a firearm", "person carrying a bag", "group of people", "vehicle",
    "uniform or insignia", "masked individual", "night-time activity", "restricted-area marker",
    "improvised device", "surveillance equipment", "crowd", "weapon",
)

# Token -> canonical token. Collapses everyday synonyms so that offline
# bag-of-words similarity tracks meaning more closely than surface spelling.
SYNONYMS: dict[str, str] = {
    # firearms and weapons
    "gun": "firearm", "guns": "firearm", "pistol": "firearm", "pistols": "firearm",
    "rifle": "firearm", "revolver": "firearm", "weapon": "firearm", "weapons": "firearm",
    "arms": "firearm", "arm": "firearm", "ak47": "firearm", "guns": "firearm",
    # people
    "man": "person", "men": "person", "woman": "person", "women": "person",
    "individual": "person", "individuals": "person", "guy": "person", "guys": "person",
    "male": "person", "female": "person", "suspect": "person", "suspects": "person",
    "people": "person", "persons": "person", "boy": "person", "girl": "person",
    # observation / photography
    "photo": "photograph", "photos": "photograph", "picture": "photograph",
    "pictures": "photograph", "snap": "photograph", "click": "photograph",
    "clicked": "photograph", "clicking": "photograph", "photographed": "photograph",
    "photographing": "photograph", "filming": "recording", "film": "recording",
    "video": "recording", "videograph": "recording", "videographing": "recording",
    "recording": "recording",
    # vehicles
    "car": "vehicle", "cars": "vehicle", "truck": "vehicle", "van": "vehicle",
    "bike": "vehicle", "motorcycle": "vehicle", "scooter": "vehicle", "suv": "vehicle",
    "jeep": "vehicle", "lorry": "vehicle", "taxi": "vehicle", "auto": "vehicle",
    # bags and packages
    "backpack": "bag", "rucksack": "bag", "suitcase": "bag", "luggage": "bag",
    "briefcase": "bag", "parcel": "package", "packet": "package",
    # places
    "location": "place", "area": "place", "spot": "place", "site": "place",
    "venue": "place", "premises": "place", "building": "structure", "structure": "structure",
    "complex": "structure", "tower": "structure",
    # qualifiers
    "suspicious": "suspicious", "questionable": "suspicious", "dubious": "suspicious",
    "odd": "suspicious", "strange": "suspicious", "unusual": "suspicious",
    "gather": "gathering", "gathered": "gathering", "assembled": "gathering",
    "assembly": "gathering", "crowd": "gathering", "rally": "gathering",
    "bomb": "explosive", "explosives": "explosive", "grenade": "explosive",
    "ied": "explosive", "tnt": "explosive", "device": "explosive",
    "recon": "reconnaissance", "recce": "reconnaissance", "casing": "reconnaissance",
    "scouting": "reconnaissance", "surveying": "reconnaissance",
}

_WORD_RE = re.compile(r"[a-z0-9\u0900-\u097F]+")


def canonicalise(text: str) -> str:
    """Lower-case, strip punctuation and map known synonyms to canonical tokens."""
    return " ".join(SYNONYMS.get(token, token) for token in _WORD_RE.findall((text or "").lower()))


def geocode(location: str | None) -> dict | None:
    """Best-effort offline geocoding of a free-text location against the gazetteer.

    Returns ``{"name", "latitude", "longitude"}`` for the longest matching place
    name, or ``None`` when nothing is recognised. Longest-match wins so that
    "new delhi" is preferred over the bare "delhi" it contains.
    """
    if not location:
        return None
    text = location.lower()
    best: tuple[int, str, tuple[float, float]] | None = None
    for name, coords in CITY_COORDS.items():
        if name in text and (best is None or len(name) > best[0]):
            best = (len(name), name, coords)
    if best is None:
        return None
    _, name, (lat, lon) = best
    return {"name": name.title(), "latitude": lat, "longitude": lon}


