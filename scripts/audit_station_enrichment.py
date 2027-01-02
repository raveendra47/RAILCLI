
import csv
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MASTER_DIR = ROOT / "data/processed/stations_letter-wise_data"
ENRICHMENT_FILE = ROOT / "data/reference/station_enrichment.json"
ZONE_FILE = ROOT / "data/processed/stations_with_zone.json"

REPORT_DIR = ROOT / "reports"

# Same state-to-language mapping used by the RAILCLI builder.
STATE_LANG = {
    "andhra pradesh": "te",
    "arunachal pradesh": "en",
    "assam": "as",
    "bihar": "hi",
    "chhattisgarh": "hi",
    "goa": "gom",
    "gujarat": "gu",
    "haryana": "hi",
    "himachal pradesh": "hi",
    "jharkhand": "hi",
    "karnataka": "kn",
    "kerala": "ml",
    "madhya pradesh": "hi",
    "maharashtra": "mr",
    "manipur": "mni",
    "meghalaya": "en",
    "mizoram": "lus",
    "nagaland": "en",
    "odisha": "or",
    "orissa": "or",
    "punjab": "pa",
    "rajasthan": "hi",
    "sikkim": "ne",
    "tamil nadu": "ta",
    "telangana": "te",
    "tripura": "bn",
    "uttar pradesh": "hi",
    "uttarakhand": "hi",
    "west bengal": "bn",
    "andaman and nicobar islands": "hi",
    "chandigarh": "en",
    "dadra and nagar haveli and daman and diu": "gu",
    "delhi": "hi",
    "jammu and kashmir": "ur",
    "ladakh": "hi",
    "lakshadweep": "ml",
    "puducherry": "ta",
    "pondicherry": "ta",
}

INVALID = {"", "#N/A", "N/A", "NONE", "NULL", "UNKNOWN"}

def valid(value):
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().upper() not in INVALID
    return value != [] and value != {}

def first_valid(*values):
    for value in values:
        if valid(value):
            return value
    return ""

def load_json(path):
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)

def main():
    # 1. Load all existing RailYatri station records.
    master_rows = []

    for path in sorted(MASTER_DIR.glob("stations_*.json")):
        rows = load_json(path)
        master_rows.extend(rows)

    master = {}
    duplicates = Counter()

    for row in master_rows:
        code = str(row.get("code", "")).strip().upper()
        if not code:
            continue

        duplicates[code] += 1
        master[code] = row

    # 2. Load supplementary enrichment records.
    enrichment = load_json(ENRICHMENT_FILE)

    # 3. Load zone and division records.
    zone_lookup = {}

    if ZONE_FILE.exists():
        zone_data = load_json(ZONE_FILE)

        for zone_code, records in zone_data.items():
            for record in records:
                code = str(record.get("code", "")).strip().upper()
                if code:
                    zone_lookup[code] = {
                        "zone": record.get("zone") or zone_code,
                        "division": record.get("division", "")
                    }

    audit_rows = []

    for code, station in sorted(master.items()):
        ext = enrichment.get(code, {})
        names = ext.get("names") or {}
        zone_info = zone_lookup.get(code, {})

        state = first_valid(station.get("state"), ext.get("state"))
        district = station.get("district", "")

        state_key = str(state).strip().lower()
        local_lang = STATE_LANG.get(state_key, "hi")

        hindi = first_valid(
            station.get("name_hi"),
            ext.get("name_hi"),
            names.get("hi")
        )

        local_name = ""
        if local_lang not in ("hi", "en"):
            local_name = first_valid(
                station.get("name_local"),
                ext.get("name_local"),
                ext.get("local_name"),
                names.get(local_lang),
                names.get("kok") if local_lang == "gom" else ""
            )

        lat = first_valid(
            station.get("lat"),
            station.get("latitude"),
            ext.get("lat")
        )

        lng = first_valid(
            station.get("lng"),
            station.get("lon"),
            station.get("longitude"),
            ext.get("lng")
        )

        zone = first_valid(
            station.get("zone"),
            ext.get("zone"),
            zone_info.get("zone")
        )

        division = first_valid(
            station.get("division"),
            ext.get("division"),
            zone_info.get("division")
        )

        platforms = first_valid(
            station.get("platforms"),
            ext.get("platforms")
        )

        missing = []

        if not valid(district):
            missing.append("district")
        if not valid(state):
            missing.append("state")
        if not valid(hindi):
            missing.append("hindi_name")

        if local_lang not in ("hi", "en") and not valid(local_name):
            missing.append("regional_name")

        if not valid(lat) or not valid(lng):
            missing.append("coordinates")
        if not valid(zone):
            missing.append("zone")
        if not valid(division):
            missing.append("division")
        if not valid(platforms):
            missing.append("platforms")

        audit_rows.append({
            "code": code,
            "station_name": station.get("name", ""),
            "district": district,
            "state": state,
            "local_language": local_lang,
            "hindi_name": hindi,
            "regional_name": local_name,
            "latitude": lat,
            "longitude": lng,
            "zone": zone,
            "division": division,
            "platforms": platforms,
            "missing_fields": ", ".join(missing),
        })

    # 4. Generate detailed report.
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    audit_path = REPORT_DIR / "station_enrichment_audit.csv"

    with audit_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=audit_rows[0].keys())
        writer.writeheader()
        writer.writerows(audit_rows)

    # 5. Generate field-wise summary.
    fields = [
        "district", "state", "hindi_name", "regional_name",
        "coordinates", "zone", "division", "platforms"
    ]

    summary = [
        ("Total master records", len(master_rows)),
        ("Unique station codes", len(master)),
        ("Duplicate station codes", sum(n > 1 for n in duplicates.values())),
        ("Enrichment records", len(enrichment)),
    ]

    for field in fields:
        count = sum(
            field in row["missing_fields"].split(", ")
            for row in audit_rows
        )
        summary.append((f"Missing {field}", count))

    summary_path = REPORT_DIR / "station_enrichment_summary.csv"

    with summary_path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["Metric", "Count"])
        writer.writerows(summary)

    print("\nSTATION DATA AUDIT")
    print("=" * 40)

    for label, count in summary:
        print(f"{label:<30} {count}")

    print("\nReports saved:")
    print(audit_path)
    print(summary_path)

if __name__ == "__main__":
    main()
