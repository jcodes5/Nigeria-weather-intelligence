"""Build NWI geography datasets from Natural Earth (public domain) v5.1.2.

Outputs (under datasets/geography/):
  - nigeria_states.geojson      37 state/FCT polygons with normalized names
  - west_africa_countries.geojson  regional context polygons for the basemap
  - nigeria_places.json         capitals, cities and towns gazetteer
  - GEOGRAPHY_SOURCES.md        provenance and licence notes

Run:  .venv/Scripts/python scripts/prepare_geography.py
The script is deterministic: it downloads pinned Natural Earth files once into
the system temp cache, then writes normalized, simplified GeoJSON.
"""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import unicodedata
from pathlib import Path

import requests
from shapely.geometry import shape, mapping
from shapely.ops import unary_union

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "datasets" / "geography"
CACHE_DIR = Path(tempfile.gettempdir()) / "nwi_natural_earth_cache"
NE_TAG = "v5.1.2"
NE_BASE = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{NE_TAG}/geojson/"
NE_FILES = {
    "admin1": "ne_10m_admin_1_states_provinces.geojson",
    "admin0": "ne_10m_admin_0_countries.geojson",
    "places": "ne_10m_populated_places.geojson",
}

# State code -> (canonical name, capital, capital lat, capital lon)
STATES: dict[str, tuple[str, str, float, float]] = {
    "NG-AB": ("Abia", "Umuahia", 5.5320, 7.4860),
    "NG-AD": ("Adamawa", "Yola", 9.2035, 12.4954),
    "NG-AK": ("Akwa Ibom", "Uyo", 5.0378, 7.9128),
    "NG-AN": ("Anambra", "Awka", 6.2122, 7.0740),
    "NG-BA": ("Bauchi", "Bauchi", 10.3106, 9.8439),
    "NG-BY": ("Bayelsa", "Yenagoa", 4.9267, 6.2642),
    "NG-BE": ("Benue", "Makurdi", 7.7322, 8.5391),
    "NG-BO": ("Borno", "Maiduguri", 11.8333, 13.1510),
    "NG-CR": ("Cross River", "Calabar", 4.9757, 8.3417),
    "NG-DE": ("Delta", "Asaba", 6.1980, 6.7280),
    "NG-EB": ("Ebonyi", "Abakaliki", 6.3249, 8.1137),
    "NG-ED": ("Edo", "Benin City", 6.3350, 5.6270),
    "NG-EK": ("Ekiti", "Ado-Ekiti", 7.6230, 5.2210),
    "NG-EN": ("Enugu", "Enugu", 6.4402, 7.4943),
    "NG-FC": ("Federal Capital Territory", "Abuja", 9.0579, 7.4951),
    "NG-GO": ("Gombe", "Gombe", 10.2897, 11.1711),
    "NG-IM": ("Imo", "Owerri", 5.4836, 7.0336),
    "NG-JI": ("Jigawa", "Dutse", 11.7565, 9.3387),
    "NG-KD": ("Kaduna", "Kaduna", 10.5105, 7.4165),
    "NG-KN": ("Kano", "Kano", 12.0022, 8.5920),
    "NG-KT": ("Katsina", "Katsina", 12.9908, 7.6018),
    "NG-KE": ("Kebbi", "Birnin Kebbi", 12.4539, 4.1975),
    "NG-KO": ("Kogi", "Lokoja", 7.8023, 6.7333),
    "NG-KW": ("Kwara", "Ilorin", 8.4966, 4.5421),
    "NG-LA": ("Lagos", "Ikeja", 6.6018, 3.3515),
    "NG-NA": ("Nasarawa", "Lafia", 8.4939, 8.5155),
    "NG-NI": ("Niger", "Minna", 9.6139, 6.5569),
    "NG-OG": ("Ogun", "Abeokuta", 7.1557, 3.3451),
    "NG-ON": ("Ondo", "Akure", 7.2571, 5.2058),
    "NG-OS": ("Osun", "Osogbo", 7.7719, 4.5560),
    "NG-OY": ("Oyo", "Ibadan", 7.3775, 3.9470),
    "NG-PL": ("Plateau", "Jos", 9.8965, 8.8583),
    "NG-RI": ("Rivers", "Port Harcourt", 4.8156, 7.0498),
    "NG-SO": ("Sokoto", "Sokoto", 13.0059, 5.2476),
    "NG-TA": ("Taraba", "Jalingo", 8.8833, 11.3667),
    "NG-YO": ("Yobe", "Damaturu", 11.7479, 11.9608),
    "NG-ZA": ("Zamfara", "Gusau", 12.1628, 6.6614),
}

# Natural Earth spellings -> canonical state code
NE_ADM1_TO_CODE = {
    "Abia": "NG-AB", "Adamawa": "NG-AD", "Akwa Ibom": "NG-AK", "Anambra": "NG-AN",
    "Bauchi": "NG-BA", "Bayelsa": "NG-BY", "Benue": "NG-BE", "Borno": "NG-BO",
    "Cross River": "NG-CR", "Delta": "NG-DE", "Ebonyi": "NG-EB", "Edo": "NG-ED",
    "Ekiti": "NG-EK", "Enugu": "NG-EN", "Federal Capital Territory": "NG-FC",
    "Gombe": "NG-GO", "Imo": "NG-IM", "Jigawa": "NG-JI", "Kaduna": "NG-KD",
    "Kano": "NG-KN", "Katsina": "NG-KT", "Kebbi": "NG-KE", "Kogi": "NG-KO",
    "Kwara": "NG-KW", "Lagos": "NG-LA", "Nassarawa": "NG-NA", "Niger": "NG-NI",
    "Ogun": "NG-OG", "Ondo": "NG-ON", "Osun": "NG-OS", "Oyo": "NG-OY",
    "Plateau": "NG-PL", "Rivers": "NG-RI", "Sokoto": "NG-SO", "Taraba": "NG-TA",
    "Yobe": "NG-YO", "Zamfara": "NG-ZA",
}

# Known Natural Earth gazetteer issues corrected here (documented in sources).
PLACE_STATE_OVERRIDES = {"Opobo": "NG-RI", "Koko": "NG-DE"}
PLACE_NAME_CANONICAL = {
    "Oshogbo": "Osogbo",
    "Ado Ekiti": "Ado-Ekiti",
    "Birnin Kebbi": "Birnin Kebbi",
    "Benin City": "Benin City",
}
PLACE_ALIASES = {
    "Osogbo": ["Oshogbo"],
    "Ado-Ekiti": ["Ado Ekiti"],
    "Onitsha": ["Onicha"],
    "Benin City": ["Benin"],
    "Port Harcourt": ["PH"],
    "Abuja": ["FCT"],
    "Makurdi": ["Markurdi"],
    "Yenagoa": ["Yenegoa"],
    "Umuahia": ["Umuahia-Ibeku"],
}
STATE_ALIASES = {
    "NG-FC": ["FCT", "Abuja"],
    "NG-NA": ["Nassarawa"],
}

COUNTRY_CODES = [
    "NGA", "BEN", "NER", "TCD", "CMR", "TGO", "GHA", "BFA", "MLI", "CAF",
    "GNQ", "GAB", "COG", "CIV", "LBR", "SLE", "GIN", "SEN", "GMB", "GNB",
    "MRT", "STP",
]


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def download(name: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / name
    if not path.exists() or path.stat().st_size == 0:
        r = requests.get(NE_BASE + name, timeout=120)
        r.raise_for_status()
        path.write_bytes(r.content)
        print(f"downloaded {name}: {len(r.content):,} bytes")
    return path


def round_coords(obj, ndigits=4):
    if isinstance(obj, float):
        return round(obj, ndigits)
    if isinstance(obj, (list, tuple)):
        return [round_coords(v, ndigits) for v in obj]
    return obj


def simplify_geometry(geom, tolerance: float):
    simplified = geom.simplify(tolerance, preserve_topology=True)
    if simplified.is_empty:
        simplified = geom
    return simplified


def build_states(admin1: dict) -> dict:
    features = []
    seen = set()
    for f in admin1["features"]:
        p = f["properties"]
        if p.get("adm0_a3") != "NGA" and p.get("iso_a2") != "NG":
            continue
        code = p.get("iso_3166_2")
        if code not in STATES:
            code = NE_ADM1_TO_CODE.get(p.get("name"))
        if code not in STATES:
            raise ValueError(f"Unmapped Natural Earth admin-1 feature: {p.get('name')} / {code}")
        name, capital, cap_lat, cap_lon = STATES[code]
        geom = shape(f["geometry"])
        # Multi-part states: keep all parts in one MultiPolygon.
        if geom.geom_type == "Polygon":
            from shapely.geometry import MultiPolygon

            geom = MultiPolygon([geom])
        centroid = geom.centroid
        if not geom.contains(centroid):
            centroid = geom.representative_point()
        simple = simplify_geometry(geom, 0.003)
        feature = {
            "type": "Feature",
            "properties": {
                "code": code,
                "name": name,
                "capital": capital,
                "capital_lat": cap_lat,
                "capital_lon": cap_lon,
                "centroid_lat": round(centroid.y, 4),
                "centroid_lon": round(centroid.x, 4),
                "area_sqkm": round(float(p.get("area_sqkm") or geom.area * 111.32 * 110.57), 0),
                "aliases": STATE_ALIASES.get(code, []),
                "source": f"Natural Earth {NE_TAG} admin-1 states/provinces (public domain)",
            },
            "geometry": round_coords(mapping(simple)["coordinates"] if False else mapping(simple)),
        }
        # round coordinates inside geometry mapping
        feature["geometry"] = {
            "type": mapping(simple)["type"],
            "coordinates": round_coords(mapping(simple)["coordinates"]),
        }
        seen.add(code)
        features.append(feature)
    missing = set(STATES) - seen
    if missing:
        raise ValueError(f"Missing Nigerian states in Natural Earth data: {sorted(missing)}")
    features.sort(key=lambda f: f["properties"]["name"])
    return {"type": "FeatureCollection", "name": "nigeria_states", "features": features}


def build_countries(admin0: dict) -> dict:
    features = []
    for f in admin0["features"]:
        p = f["properties"]
        code = p.get("ADM0_A3")
        if code not in COUNTRY_CODES:
            continue
        geom = shape(f["geometry"])
        simple = simplify_geometry(geom, 0.01)
        features.append({
            "type": "Feature",
            "properties": {
                "code": code,
                "name": p.get("NAME") or p.get("ADMIN"),
                "is_nigeria": code == "NGA",
            },
            "geometry": {
                "type": mapping(simple)["type"],
                "coordinates": round_coords(mapping(simple)["coordinates"], 3),
            },
        })
    features.sort(key=lambda f: f["properties"]["name"])
    return {"type": "FeatureCollection", "name": "west_africa_countries", "features": features}


def build_places(places: dict, states_fc: dict) -> list[dict]:
    entries: dict[str, dict] = {}

    def add(entry: dict):
        key = entry["id"]
        if key in entries:
            # Merge: keep curated capital metadata authoritative.
            existing = entries[key]
            existing["aliases"] = sorted(set(existing.get("aliases", [])) | set(entry.get("aliases", [])))
            return
        entries[key] = entry

    # 1) Curated state capitals (coordinates and administrative roles verified).
    for code, (state_name, capital, lat, lon) in STATES.items():
        add({
            "id": f"{slugify(capital)}-{slugify(code)}",
            "name": capital,
            "state_code": code,
            "state_name": state_name,
            "type": "capital",
            "is_state_capital": True,
            "lat": lat,
            "lon": lon,
            "population": None,
            "aliases": PLACE_ALIASES.get(capital, []),
            "source": "NWI curated capitals; Natural Earth populated places for settlements",
        })

    # 2) Natural Earth populated places (cities and towns).
    for f in places["features"]:
        p = f["properties"]
        if p.get("ADM0_A3") != "NGA":
            continue
        name = PLACE_NAME_CANONICAL.get(p.get("NAME"), p.get("NAME"))
        ne_adm1 = p.get("ADM1NAME")
        code = PLACE_STATE_OVERRIDES.get(name, NE_ADM1_TO_CODE.get(ne_adm1))
        if code is None:
            raise ValueError(f"Unmapped place state: {name} / {ne_adm1}")
        state_name = STATES[code][0]
        lon, lat = f["geometry"]["coordinates"][:2]
        capital_name = STATES[code][1]
        is_capital = slugify(name) == slugify(capital_name)
        city_id = f"{slugify(name)}-{slugify(code)}"
        pop = p.get("POP_MAX")
        pop = int(pop) if isinstance(pop, (int, float)) and not math.isnan(pop) else None
        if is_capital:
            # Capital already added; enrich population/aliases only.
            existing = entries.get(city_id)
            if existing:
                existing["population"] = pop
                existing["aliases"] = sorted(set(existing["aliases"]) | set(PLACE_ALIASES.get(name, [])))
                continue
        add({
            "id": city_id,
            "name": name,
            "state_code": code,
            "state_name": state_name,
            "type": "city" if (pop or 0) >= 100_000 else "town",
            "is_state_capital": is_capital,
            "lat": round(float(lat), 4),
            "lon": round(float(lon), 4),
            "population": pop,
            "aliases": PLACE_ALIASES.get(name, []),
            "source": f"Natural Earth {NE_TAG} populated places (public domain)",
        })

    # Keep only coordinates inside Nigeria's bounding box (sanity check).
    out = []
    for entry in sorted(entries.values(), key=lambda e: (e["state_name"], e["name"])):
        if not (2.5 <= entry["lon"] <= 15.0 and 4.0 <= entry["lat"] <= 14.2):
            raise ValueError(f"Place outside Nigeria bounds: {entry['name']} ({entry['lat']}, {entry['lon']})")
        out.append(entry)
    return out


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    admin1 = json.loads(download(NE_FILES["admin1"]).read_text(encoding="utf-8"))
    admin0 = json.loads(download(NE_FILES["admin0"]).read_text(encoding="utf-8"))
    places = json.loads(download(NE_FILES["places"]).read_text(encoding="utf-8"))

    states_fc = build_states(admin1)
    countries_fc = build_countries(admin0)
    gazetteer = build_places(places, states_fc)

    (OUT_DIR / "nigeria_states.geojson").write_text(
        json.dumps(states_fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    (OUT_DIR / "west_africa_countries.geojson").write_text(
        json.dumps(countries_fc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    (OUT_DIR / "nigeria_places.json").write_text(
        json.dumps(gazetteer, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Report area coverage sanity (sum of state areas vs Nigeria polygon if present).
    state_union = unary_union([shape(f["geometry"]) for f in states_fc["features"]])
    print(f"states: {len(states_fc['features'])}, union area (deg^2): {state_union.area:.2f}")
    capitals = [g for g in gazetteer if g["type"] == "capital"]
    print(f"places: {len(gazetteer)} (capitals: {len(capitals)})")
    print(f"nigeria_states.geojson: {(OUT_DIR / 'nigeria_states.geojson').stat().st_size:,} bytes")
    print(f"west_africa_countries.geojson: {(OUT_DIR / 'west_africa_countries.geojson').stat().st_size:,} bytes")
    missing_caps = set(STATES) - {g["state_code"] for g in capitals}
    if missing_caps:
        raise ValueError(f"Missing capitals for: {sorted(missing_caps)}")

    sources_md = f"""# Geography data sources and licences

| Dataset | Source | Licence | Notes |
| --- | --- | --- | --- |
| `nigeria_states.geojson` | Natural Earth {NE_TAG} Admin-1 States/Provinces | Public domain | 37 Nigerian state/FCT polygons, simplified to 0.003 degrees, names normalized, centroids computed. |
| `west_africa_countries.geojson` | Natural Earth {NE_TAG} Admin-0 Countries | Public domain | Regional context geometry for the basemap, simplified to 0.01 degrees. |
| `nigeria_places.json` | NWI curated state capitals + Natural Earth {NE_TAG} Populated Places | Public domain + curated data | 37 state capitals with verified coordinates; cities/towns from Natural Earth. Curated corrections: Opobo assigned to Rivers State, Koko assigned to Delta State; Lagos State capital is Ikeja. Population figures are Natural Earth estimates and are not used for forecasting. |

Natural Earth: https://www.naturalearthdata.com/ (terms of use: public domain, no restrictions).

## Known limitations

- Natural Earth populated places are a general reference gazetteer, not an official
  Nigerian settlement register. It is not exhaustive (many towns and all LGAs are
  absent). A licensed, validated LGA/ward boundary dataset is required before LGA
  search or LGA summaries can be enabled.
- Boundary geometries are simplified for web rendering and must not be used for
  surveying, legal or administrative boundary determinations.
- Rebuild with `python scripts/prepare_geography.py` (deterministic, pinned tag).
"""
    (OUT_DIR / "GEOGRAPHY_SOURCES.md").write_text(sources_md, encoding="utf-8")


if __name__ == "__main__":
    main()
