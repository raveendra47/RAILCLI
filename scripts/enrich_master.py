"""
enrich_master.py
Enriches data/processed/stations_master.json with zone, division, and coordinates
from local + external sources. Only fills missing values, never overwrites.
Records provenance in per-record *_source fields.

Works with:
  - shrinivas-sn/stations.json  (fields: code, zone, state, coordinates{lat,lon})
  - RailGrid India              (fields: station_code, railway_zone, railway_division,
                                          latitude, longitude, state, district)
"""

import json
from pathlib import Path
from collections import Counter

# ============================================================
# CONFIG — adjust these paths for each pass
# ============================================================
MASTER_PATH = Path("data/processed/Stations/stations_master.json")
ZONE_PATH   = Path("data/processed/stations_with_zone.json")
ENRICH_PATH = Path("data/reference/station_enrichment.json")
EXT_PATH    = Path("railgrid_stations.json")   # ← change per pass
OUT_PATH    = Path("data/processed/Stations/stations_master_enriched_final.json")
# ============================================================


def nc(v):
    """Normalize station code: strip + uppercase."""
    return str(v).strip().upper() if v is not None else ""


def is_missing(v):
    """True if value should be treated as missing."""
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    if isinstance(v, (list, dict)) and len(v) == 0:
        return True
    return False


def has_coords(c):
    """True if c is a dict with a valid lat and lon."""
    if not isinstance(c, dict):
        return False
    lat = c.get("lat", c.get("latitude"))
    lon = c.get("lon", c.get("longitude"))
    return lat is not None and lon is not None


def detect_code_field(record):
    """Find the station-code field name in a record."""
    for cand in ("code", "station_code", "stnCode", "stationCode", "stn_code", "stn"):
        if cand in record:
            return cand
    return None


def normalize_external_record(r):
    """
    Normalize an external station record to the script's internal shape:
        {
            "zone":       str | None,
            "division":   str | None,
            "state":      str | None,
            "district":   str | None,
            "coordinates": {"lat": float, "lon": float} | None,
        }
    Handles both shrinivas-sn and RailGrid field naming.
    """
    out = {}

    # --- zone ---
    out["zone"] = r.get("railway_zone") or r.get("zone")

    # --- division ---
    out["division"] = r.get("railway_division") or r.get("division")

    # --- state ---
    out["state"] = r.get("state")

    # --- district ---
    out["district"] = r.get("district")

    # --- coordinates: try nested, then flat ---
    coords = r.get("coordinates")
    if has_coords(coords):
        out["coordinates"] = {"lat": coords.get("lat"), "lon": coords.get("lon")}
    else:
        lat = r.get("latitude", r.get("lat"))
        lon = r.get("longitude", r.get("lon", r.get("lng")))
        if lat is not None and lon is not None:
            out["coordinates"] = {"lat": lat, "lon": lon}
        else:
            out["coordinates"] = None

    return out


# ============================================================
# 1. Load master (target file)
# ============================================================
with open(MASTER_PATH, encoding="utf-8") as f:
    master = json.load(f)

if "all_stations_list" not in master:
    raise SystemExit(f"{MASTER_PATH}: missing 'all_stations_list'")

stations = master["all_stations_list"]
print(f"Master: {len(stations)} stations from {MASTER_PATH}")

master_code_field = detect_code_field(stations[0])
if not master_code_field:
    raise SystemExit(f"Master: no station-code field detected in record: {stations[0]}")
print(f"Master code field: {master_code_field}")


# ============================================================
# 2. Load zone/division source
# ============================================================
with open(ZONE_PATH, encoding="utf-8") as f:
    zone_data = json.load(f)

zone_by_code = {}
for zone_key, recs in zone_data.items():
    if not isinstance(recs, list):
        continue
    for r in recs:
        c = nc(r.get("code") or r.get("station_code"))
        if c and c not in zone_by_code:
            zone_by_code[c] = {
                "zone": zone_key,
                "division": r.get("division") or r.get("railway_division"),
            }

print(f"zone+division lookups: {len(zone_by_code)} from {ZONE_PATH}")


# ============================================================
# 3. Load coordinate source
# ============================================================
with open(ENRICH_PATH, encoding="utf-8") as f:
    enr = json.load(f)

enr_by_code = {}
for c, v in enr.items():
    cc = nc(c)
    if cc and isinstance(v, dict):
        lat = v.get("lat", v.get("latitude"))
        lon = v.get("lng", v.get("lon", v.get("longitude")))
        if lat is not None and lon is not None:
            enr_by_code[cc] = {"lat": lat, "lon": lon}

print(f"coordinate lookups: {len(enr_by_code)} from {ENRICH_PATH}")


# ============================================================
# 4. Load external source (schema-normalized)
# ============================================================
with open(EXT_PATH, encoding="utf-8") as f:
    ext_raw = json.load(f)

# Support both list and {stations: [...]} shapes
if isinstance(ext_raw, dict) and "stations" in ext_raw:
    ext_records = ext_raw["stations"]
elif isinstance(ext_raw, list):
    ext_records = ext_raw
else:
    raise SystemExit(f"{EXT_PATH}: unexpected JSON shape")

if not ext_records:
    raise SystemExit(f"{EXT_PATH}: empty station list")

ext_code_field = detect_code_field(ext_records[0])
if not ext_code_field:
    raise SystemExit(
        f"{EXT_PATH}: no station-code field detected in record: {ext_records[0]}"
    )
print(f"External code field: {ext_code_field} (from {EXT_PATH})")

ext_by_code = {}
for r in ext_records:
    c = nc(r.get(ext_code_field))
    if not c or c in ext_by_code:
        continue
    ext_by_code[c] = normalize_external_record(r)

print(f"external lookups: {len(ext_by_code)} (normalized)")


# ============================================================
# 5. Fill missing fields with provenance
# ============================================================
stats = Counter()
ext_source_label = EXT_PATH.name  # e.g., "railgrid_stations.json" or "stations.json"

for rec in stations:
    code = nc(rec.get(master_code_field))
    if not code:
        continue

    zsrc = zone_by_code.get(code)
    esrc = ext_by_code.get(code)

    # --- zone: zones file first, then external ---
    if not rec.get("zone"):
        if zsrc and zsrc.get("zone") and zsrc["zone"] != "Unknown":
            rec["zone"] = zsrc["zone"]
            rec["zone_source"] = "stations_with_zone.json"
            stats["zone__zones_file"] += 1
        elif esrc and esrc.get("zone"):
            rec["zone"] = esrc["zone"]
            rec["zone_source"] = ext_source_label
            stats["zone__external"] += 1

    # --- division: zones file first, then external ---
    if not rec.get("division"):
        if zsrc and zsrc.get("division"):
            rec["division"] = zsrc["division"]
            rec["division_source"] = "stations_with_zone.json"
            stats["division__zones_file"] += 1
        elif esrc and esrc.get("division"):
            rec["division"] = esrc["division"]
            rec["division_source"] = ext_source_label
            stats["division__external"] += 1

    # --- coordinates: enrichment file first, then external ---
    if not has_coords(rec.get("coordinates")):
        cs = enr_by_code.get(code)
        if cs:
            rec["coordinates"] = {"lat": cs["lat"], "lon": cs["lon"]}
            rec["coordinates_source"] = "station_enrichment.json"
            stats["coords__enrichment"] += 1
        elif esrc and esrc.get("coordinates"):
            rec["coordinates"] = esrc["coordinates"]
            rec["coordinates_source"] = ext_source_label
            stats["coords__external"] += 1


# ============================================================
# 6. Rebuild code_lookup (keep in sync with all_stations_list)
# ============================================================
if "code_lookup" in master:
    master["code_lookup"] = {
        r[master_code_field]: r for r in stations if r.get(master_code_field)
    }


# ============================================================
# 7. Update metadata
# ============================================================
meta = master.setdefault("metadata", {})
sources = meta.setdefault("enriched_sources", [])
if "data/processed/stations_with_zone.json" not in sources:
    sources.append("data/processed/stations_with_zone.json")
if "data/reference/station_enrichment.json" not in sources:
    sources.append("data/reference/station_enrichment.json")
if EXT_PATH.name not in sources:
    sources.append(EXT_PATH.name)

meta["enriched_at_fields"] = sorted(
    set(meta.get("enriched_at_fields", [])) | {"zone", "division", "coordinates"}
)


# ============================================================
# 8. Report
# ============================================================
print("\n=== Fill stats ===")
for k, v in sorted(stats.items()):
    print(f"  {k:24s} {v:>6}")

final_zone = sum(1 for r in stations if r.get("zone"))
final_div = sum(1 for r in stations if r.get("division"))
final_coords = sum(1 for r in stations if has_coords(r.get("coordinates")))

print(f"\nAfter enrichment (of {len(stations)}):")
print(f"  zone        {final_zone}")
print(f"  division    {final_div}")
print(f"  coordinates {final_coords}")


# ============================================================
# 9. Save
# ============================================================
OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
with open(OUT_PATH, "w", encoding="utf-8") as f:
    json.dump(master, f, ensure_ascii=False, indent=2)

print(f"\nSaved: {OUT_PATH}")