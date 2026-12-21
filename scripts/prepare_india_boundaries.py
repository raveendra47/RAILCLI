"""Prepare simplified India state/UT boundaries for the RailTools network map.

Source: Natural Earth 1:10m admin-1 regions for India (public domain,
https://www.naturalearthdata.com/about/terms-of-use/). The primary download
URL is the PiSpace mirror of the Natural Earth India regions GeoJSON
(36 features). If that mirror is unreachable, the script falls back to the
Natural Earth vector GitHub repo world file and filters to India's bbox.

Output: data/reference/india-states-simplified.geojson — shapely-simplified
(0.02deg tolerance), coords rounded to 4dp, properties reduced to
name/latitude/longitude (label point). This generated file is committed;
scripts/build_railtools_pages.py copies it into the Pages output as
data/india-states.json. Re-run this script only to refresh boundaries.

Run from project root:  python scripts/prepare_india_boundaries.py
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

from shapely.geometry import mapping, shape

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "reference" / "india-states-simplified.geojson"

PRIMARY_URL = "https://maps.pispace.eu/data-download/?set=india&file=india-regions.geojson"
FALLBACK_URL = (
    "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/"
    "master/geojson/ne_10m_admin_1_states_provinces.geojson"
)
SIMPLIFY_TOLERANCE = 0.02


def fetch_json(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "railtools-boundaries/1.0"})
    with urllib.request.urlopen(req, timeout=120) as response:
        return json.load(response)


def is_india(feature: dict) -> bool:
    props = feature.get("properties") or {}
    for key in ("adm0_a3", "ADM0_A3", "iso_a3", "ISO_A3"):
        if str(props.get(key) or "").upper() == "IND":
            return True
    geom = feature.get("geometry") or {}
    coords = str(geom.get("coordinates") or "")[:0]
    # Bbox fallback: India's extent (incl. islands) roughly lon 68..97.5, lat 6..38.
    try:
        from shapely.geometry import shape as _shape

        bounds = _shape(geom).bounds
        return bounds[0] >= 67.0 and bounds[2] <= 98.0 and bounds[1] >= 5.0 and bounds[3] <= 38.5
    except Exception:
        return False


def round_coords(obj):
    if isinstance(obj, (list, tuple)):
        if obj and all(isinstance(v, (int, float)) for v in obj):
            return [round(float(v), 4) for v in obj]
        return [round_coords(v) for v in obj]
    return obj


def main() -> None:
    try:
        raw = fetch_json(PRIMARY_URL)
        print(f"downloaded India regions from mirror: {len(raw.get('features', []))} features")
    except Exception as exc:  # noqa: BLE001 - fall through to world file
        print(f"primary source failed ({exc}); falling back to world admin-1 file")
        world = fetch_json(FALLBACK_URL)
        raw = {"type": "FeatureCollection", "features": [f for f in world.get("features", []) if is_india(f)]}
        print(f"filtered {len(raw['features'])} India features")

    features = []
    for feature in raw.get("features", []):
        geom = shape(feature["geometry"]).simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)
        if geom.is_empty:
            continue
        props = feature.get("properties") or {}
        mapped = mapping(geom)
        mapped["coordinates"] = round_coords(mapped["coordinates"])
        features.append({
            "type": "Feature",
            "properties": {
                "name": props.get("name") or props.get("name_en") or "Unknown",
                "latitude": props.get("latitude"),
                "longitude": props.get("longitude"),
            },
            "geometry": {"type": mapped["type"], "coordinates": mapped["coordinates"]},
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {len(features)} features -> {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
