"""Prepare simplified India state/UT boundaries for the RailTools network map.

Primary source: Survey of India state boundaries via the National Water Data
Portal (NWIC) — "State Boundary" dataset (state_NWIC_GeoJSON.zip,
EPSG:7755 India NSF LCC projected metres). NWIC copyright policy permits
reproduction free of charge in any format; credit Survey of India / NWIC.
This shows India at its full official extent (incl. PoK, Gilgit-Baltistan,
Aksai Chin), unlike Natural Earth's LoC-clipped J&K/Ladakh.

Fallback source: Natural Earth 1:10m admin-1 India regions (public domain,
https://www.naturalearthdata.com/about/terms-of-use/) via the PiSpace
mirror. Used only if the NWIC download fails.

Output: data/reference/india-states-simplified.geojson — shapely-simplified
(0.02deg tolerance in lon/lat), coords rounded to 4dp, properties reduced to
name/latitude/longitude (label point). This generated file is committed;
scripts/build_railtools_pages.py copies it into the Pages output as
data/india-states.json. Re-run this script only to refresh boundaries.

Requires: shapely, pyproj (pip install shapely pyproj)

Run from project root:  python scripts/prepare_india_boundaries.py
"""

from __future__ import annotations

import io
import json
import urllib.request
import zipfile
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.ops import transform as shapely_transform

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "reference" / "india-states-simplified.geojson"

NWIC_ZIP_URL = (
    "https://nwdp.nwic.gov.in/dataset/dd960900-34cc-4486-a95c-83200d2f2c7b/"
    "resource/f039e721-132c-4a24-9e5e-07af03064b4d/download/state_nwic_geojson.zip"
)
NE_MIRROR_URL = "https://maps.pispace.eu/data-download/?set=india&file=india-regions.geojson"
SIMPLIFY_TOLERANCE = 0.02

NAME_FIXES = {
    "Arunanchal Pradesh": "Arunachal Pradesh",
    "Andaman & Nicobar Island": "Andaman and Nicobar Islands",
    "Jammu & Kashmir": "Jammu and Kashmir",
    "Dadra & Nagar Havelli and Daman & Diu": "Dadra and Nagar Haveli and Daman and Diu",
}


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"},
    )
    with urllib.request.urlopen(req, timeout=180) as response:
        return response.read()


def fetch_soi_features() -> list[dict]:
    """NWIC zip -> lon/lat features (EPSG:7755 projected metres -> EPSG:4326)."""
    from pyproj import Transformer

    data = fetch_bytes(NWIC_ZIP_URL)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        geojson = json.loads(z.read(z.infolist()[0].filename))
    transformer = Transformer.from_crs("EPSG:7755", "EPSG:4326", always_xy=True)

    def to_lonlat(xs, ys, zs=None):  # shapely ops.transform callback
        lons, lats = transformer.transform(xs, ys)
        return lons, lats

    features = []
    for f in geojson.get("features", []):
        geom = shapely_transform(to_lonlat, shape(f["geometry"]))
        props = f.get("properties") or {}
        features.append({
            "type": "Feature",
            "properties": {
                "name": NAME_FIXES.get(props.get("state_name", ""), props.get("state_name", "Unknown")),
            },
            "geometry": geom,
        })
    return features


def fetch_ne_features() -> list[dict]:
    raw = json.loads(fetch_bytes(NE_MIRROR_URL))
    features = []
    for f in raw.get("features", []):
        props = f.get("properties") or {}
        features.append({
            "type": "Feature",
            "properties": {
                "name": props.get("name") or props.get("name_en") or "Unknown",
                "latitude": props.get("latitude"),
                "longitude": props.get("longitude"),
            },
            "geometry": shape(f["geometry"]),
        })
    return features


def round_coords(obj):
    if isinstance(obj, (list, tuple)):
        if obj and all(isinstance(v, (int, float)) for v in obj):
            return [round(float(v), 4) for v in obj]
        return [round_coords(v) for v in obj]
    return obj


def main() -> None:
    source = "Survey of India via NWIC (EPSG:7755 -> EPSG:4326)"
    try:
        features = fetch_soi_features()
        if len(features) < 30:
            raise RuntimeError(f"SOI download yielded only {len(features)} features")
    except Exception as exc:  # noqa: BLE001 - fall back to Natural Earth
        print(f"SOI source failed ({exc}); falling back to Natural Earth mirror")
        source = "Natural Earth 1:10m admin-1 (fallback)"
        features = fetch_ne_features()
    print(f"source: {source}; features: {len(features)}")

    out_features = []
    for f in features:
        geom = f["geometry"].simplify(SIMPLIFY_TOLERANCE, preserve_topology=True)
        if geom.is_empty:
            continue
        props = f["properties"]
        label = geom.representative_point()
        mapped = mapping(geom)
        mapped["coordinates"] = round_coords(mapped["coordinates"])
        out_features.append({
            "type": "Feature",
            "properties": {
                "name": props.get("name", "Unknown"),
                "latitude": props.get("latitude") if props.get("latitude") is not None else round(label.y, 4),
                "longitude": props.get("longitude") if props.get("longitude") is not None else round(label.x, 4),
            },
            "geometry": {"type": mapped["type"], "coordinates": mapped["coordinates"]},
        })

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        json.dumps({"type": "FeatureCollection", "features": out_features}, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {len(out_features)} features -> {OUT} ({OUT.stat().st_size // 1024} KB)")

    for name in ("Jammu and Kashmir", "Ladakh", "Arunachal Pradesh"):
        f = next((x for x in out_features if x["properties"]["name"] == name), None)
        if not f:
            print(f"WARNING: {name} missing")
            continue
        polys = f["geometry"]["coordinates"] if f["geometry"]["type"] == "MultiPolygon" else [f["geometry"]["coordinates"]]
        pts = [p for poly in polys for ring in poly for p in ring]
        print(f"{name}: lon {min(p[0] for p in pts):.2f}..{max(p[0] for p in pts):.2f} "
              f"lat {min(p[1] for p in pts):.2f}..{max(p[1] for p in pts):.2f}")


if __name__ == "__main__":
    main()
