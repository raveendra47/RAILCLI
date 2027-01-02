import json
from pathlib import Path

CANDIDATES = [
    "data/processed/Stations/stations_master.json",
    "data/processed/stations_enriched.json",
    "data/processed/stations_with_zone.json",
    "data/reference/station_enrichment.json",
]

for path in CANDIDATES:
    p = Path(path)
    if not p.exists():
        print(f"[MISSING] {path}")
        continue
    try:
        with open(p, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        print(f"[ERROR]   {path}: {e}")
        continue

    # Detect shape
    if isinstance(data, list):
        shape = f"list[{len(data)}]"
        sample = data[0] if data else {}
    elif isinstance(data, dict):
        # Is it {code: {...}} or {"stations": [...]}?
        if "stations" in data and isinstance(data["stations"], list):
            shape = f"dict with 'stations' list[{len(data['stations'])}]"
            sample = data["stations"][0] if data["stations"] else {}
        else:
            shape = f"dict keyed by {len(data)} keys"
            first_key = next(iter(data))
            sample = data[first_key] if isinstance(data[first_key], dict) else {}
    else:
        shape = f"unknown type {type(data).__name__}"
        sample = {}

    print(f"\n=== {path} ===")
    print(f"  shape   : {shape}")
    print(f"  fields  : {list(sample.keys()) if isinstance(sample, dict) else sample}")
    if isinstance(sample, dict):
        # Show which fields are null in the first record
        nulls = [k for k, v in sample.items() if v in (None, "", [])]
        print(f"  nulls in first record: {nulls}")