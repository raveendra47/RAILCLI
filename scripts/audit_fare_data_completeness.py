#!/usr/bin/env python3
"""
Read-only RAILCLI fare-data coverage audit.

Run from the repository root:
    python scripts/audit_fare_data_completeness.py
    python scripts/audit_fare_data_completeness.py --json

This checks local fare-table integrity and compares timetable class metadata with
the fare-table routing currently implemented in src/services/fare.py. It does
not certify that timetable classes are genuinely offered by IRCTC, and it does
not validate tariff values against live PRS/IRCTC quotes.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TRAIN_DIR = ROOT / "data" / "processed" / "Routes"
FARE_RATES_PATH = ROOT / "data" / "reference" / "fare_rates.json"
CATEGORIES_PATH = ROOT / "data" / "processed" / "Trains" / "categorized_trains.json"

AC_CLASSES = {"1A", "2A", "3A", "3E", "CC", "EC", "EA", "EV"}
CLASS_ALIASES = {
    "UG": "GS", "CC2": "CC", "CC3": "CC", "CC4": "CC",
    "EC2": "EC", "EC3": "EC", "EC4": "EC",
}
FILE_CATEGORY = {
    "Amrit_Bharat": "Amrit Bharat",
    "Duronto": "Duronto",
    "Express_Mail": "Express/Mail",
    "Garib_Rath": "Garib Rath",
    "Humsafar": "Humsafar",
    "Jan_Shatabdi": "Jan Shatabdi",
    "Namo_Bharat": "Namo Bharat RRTS",
    "Passenger_Local": "Passenger/Local",
    "Rajdhani": "Rajdhani",
    "Shatabdi": "Shatabdi",
    "Superfast": "Superfast",
    "Suvidha": "Suvidha",
    "Vande_Bharat": "Vande Bharat",
}
SUPERFAST = {
    "Superfast", "Vande Bharat", "Shatabdi", "Jan Shatabdi",
    "Rajdhani", "Duronto", "Humsafar", "Garib Rath",
}


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def class_alias(code: str) -> str:
    code = str(code).strip().upper()
    return CLASS_ALIASES.get(code, code)


def fare_table(category: str, train_name: str, class_code: str, service_profile: str | None = None) -> str:
    """Mirror FareCalculator.get_fare_table; keep aligned when that method changes."""
    name = str(train_name or "").upper()
    cls = class_alias(class_code)
    is_ac = cls in AC_CLASSES

    if class_code == "EV":
        return "AC_Vistadome"
    if class_code == "EA":
        return "Executive"
    if category == "Amrit Bharat" or "AMRIT BHARAT" in name or "AMRITBHARAT" in name:
        return "Mail_Express_AC" if is_ac else "Amrit_Bharat"
    if category == "Namo Bharat RRTS" or "NAMO BHARAT" in name:
        return "Namo_Bharat_RRTS"
    if category == "Rajdhani":
        return "Tejas_Rajdhani" if "TEJAS" in name else "Rajdhani"
    if ("TEJAS" in name or "GATIMAAN" in name) and cls in ("CC", "EC"):
        return "Shatabdi_Vande"
    if "YUVA" in name and cls == "CC":
        return "Yuva"
    if "MAHAMANA" in name:
        return "Mahamana"
    if "ANTYODAYA" in name and cls in ("2S", "GS"):
        return "Antyodaya"
    # Primary: explicit service_profile on the train record; name heuristic is a
    # fallback for unprofiled imports (flagged in the sleeper-candidates review).
    if service_profile == "vande_bharat_sleeper" or ("VANDE BHARAT" in name and ("SLEEPER" in name or name.rstrip().endswith(" SL"))):
        return "Vande_Bharat_Sleeper"
    if category == "Vande Bharat":
        return "Shatabdi_Vande"
    if category == "Duronto":
        return "Duronto"
    if category == "Shatabdi":
        return "Shatabdi_Vande"
    if category == "Jan Shatabdi":
        return "Jan_Shatabdi"
    if category == "Humsafar":
        return "Humsafar"
    if category == "Garib Rath":
        return "Garib_Rath"
    if category == "Passenger/Local":
        return "Ordinary_NonSuburban"
    return "Mail_Express_AC" if is_ac else "Mail_Express_NonAC"


def effective_class(table: str, category: str, train_name: str, code: str) -> str:
    """Mirror FareCalculator._effective_fare_class."""
    name = str(train_name or "").upper()
    if table == "Executive" and code == "EA":
        return "EC"
    if table == "Garib_Rath" and code == "3E":
        return "3A"
    if table == "Shatabdi_Vande":
        if "TEJAS" in name:
            return {"CC": "CC2", "EC": "EC2"}.get(code, code)
        if category == "Vande Bharat" or "VANDE BHARAT" in name:
            return {"CC": "CC3", "EC": "EC3"}.get(code, code)
        if "GATIMAAN" in name:
            return {"CC": "CC4", "EC": "EC4"}.get(code, code)
    if table == "Namo_Bharat_RRTS" and code in ("GS", "UG"):
        return "CC"
    if table in {
        "Antyodaya", "Ordinary_NonSuburban", "Mail_Express_NonAC",
        "Amrit_Bharat", "Mahamana",
    } and code in ("GS", "UG"):
        return "2S"
    return code


def table_has_class(table: dict[str, Any], code: str) -> bool:
    for slab in table.values():
        if not isinstance(slab, dict):
            continue
        if code in slab:
            return True
        # Mail/Express, Rajdhani, Tejas-Rajdhani and Duronto use seasonal 1A/2A columns.
        if code in ("1A", "2A") and (
            f"{code}_Peak" in slab or f"{code}_Lean" in slab
        ):
            return True
    return False


def audit_table_integrity(fare_rates: dict[str, Any]) -> dict[str, Any]:
    issues: list[str] = []
    slab_counts: dict[str, int] = {}
    for table_name, rows in fare_rates.items():
        if not isinstance(rows, dict) or not rows:
            issues.append(f"{table_name}: empty or malformed fare table")
            continue
        parsed: list[tuple[int, int, str, dict[str, Any]]] = []
        for key, values in rows.items():
            match = re.fullmatch(r"(\d+)-(\d+)", str(key))
            if not match or not isinstance(values, dict):
                issues.append(f"{table_name}: malformed slab {key!r}")
                continue
            start, end = int(match.group(1)), int(match.group(2))
            parsed.append((start, end, str(key), values))
        parsed.sort(key=lambda item: (item[0], item[1]))
        slab_counts[table_name] = len(parsed)
        previous_end: int | None = None
        columns = set().union(*(set(row.keys()) for _, _, _, row in parsed)) if parsed else set()
        previous_values: dict[str, float] = {}
        for start, end, label, values in parsed:
            if previous_end is not None and start != previous_end + 1:
                issues.append(
                    f"{table_name}: gap/overlap before {label} (previous end {previous_end})"
                )
            previous_end = end
            for column in columns:
                value = values.get(column)
                if isinstance(value, (int, float)):
                    prior = previous_values.get(column)
                    if prior is not None and value < prior:
                        issues.append(
                            f"{table_name}.{column}: fare decreases at {label} ({prior} -> {value})"
                        )
                    previous_values[column] = float(value)
    return {
        "table_count": len(fare_rates),
        "slab_counts": slab_counts,
        "integrity_issue_count": len(issues),
        "integrity_issues": issues,
    }


def build_audit() -> dict[str, Any]:
    fare_rates = load_json(FARE_RATES_PATH)
    categories_data = load_json(CATEGORIES_PATH)
    category_lookup: dict[str, str] = {}
    for category, numbers in categories_data.get("categories", {}).items():
        for number in numbers:
            category_lookup[str(number)] = category

    source_row_count = 0
    train_records: dict[str, dict[str, Any]] = {}
    train_file_category: dict[str, str] = {}

    # Deduplicate cross-file copies before computing coverage. The processed
    # category index takes precedence over the folder's fallback category.
    for path in sorted(TRAIN_DIR.glob("*.json")):
        raw = load_json(path)
        fallback_category = FILE_CATEGORY.get(path.stem, path.stem)
        for number, train in raw.items():
            if not isinstance(train, dict):
                continue
            source_row_count += 1
            number = str(number)
            category = category_lookup.get(number, fallback_category)
            if number not in train_records:
                train_records[number] = dict(train)
                train_file_category[number] = category
            else:
                existing = train_records[number]
                merged_classes = list(existing.get("classes", []) or [])
                for class_code in train.get("classes", []) or []:
                    if class_code not in merged_classes:
                        merged_classes.append(class_code)
                existing["classes"] = merged_classes
                if not existing.get("train_name") and train.get("train_name"):
                    existing["train_name"] = train["train_name"]

    category_counts: Counter[str] = Counter()
    class_counts: Counter[str] = Counter()
    unsupported: dict[str, dict[str, Any]] = {}
    sleeper_candidates: list[dict[str, Any]] = []
    amrit_bharat_needs_profile: list[dict[str, Any]] = []
    fare_class_markers: Counter[str] = Counter()

    for number, train in train_records.items():
        name = str(train.get("train_name") or train.get("name") or "")
        category = train_file_category[number]
        category_counts[category] += 1

        if category == "Amrit Bharat" or "AMRIT BHARAT" in name.upper():
            amrit_bharat_needs_profile.append({
                "train_number": number, "train_name": name, "category": category,
            })

        if category == "Vande Bharat" and re.search(
            r"\bSLEEPER\b|\bBHARAT\s+SL\b", name.upper()
        ):
            sleeper_candidates.append({
                "train_number": number,
                "train_name": name,
                "classes": train.get("classes", []),
                "service_profile": train.get("service_profile"),
            })

        for raw_code in train.get("classes", []) or []:
            code = str(raw_code).strip().upper()
            class_counts[code] += 1
            if code == "GN":
                fare_class_markers["GN (not a fare class)"] += 1
                continue

            table_name = fare_table(category, name, code, service_profile=train.get("service_profile"))
            lookup_class = effective_class(table_name, category, name, code)
            fare_rows = fare_rates.get(table_name, {})
            if table_has_class(fare_rows, lookup_class):
                continue

            key = (category, table_name, code, lookup_class)
            group_key = "|".join(key)
            group = unsupported.setdefault(group_key, {
                "category": category,
                "fare_table_selected": table_name,
                "timetable_class": code,
                "fare_lookup_class": lookup_class,
                "count": 0,
                "example_train_numbers": [],
            })
            group["count"] += 1
            if len(group["example_train_numbers"]) < 12:
                group["example_train_numbers"].append(number)

    unsupported_groups = sorted(
        unsupported.values(),
        key=lambda row: (-row["count"], row["category"], row["timetable_class"]),
    )
    return {
        "source_file_row_count": source_row_count,
        "unique_train_count": len(train_records),
        "category_counts": dict(sorted(category_counts.items())),
        "class_occurrences": dict(sorted(class_counts.items())),
        "fare_table_integrity": audit_table_integrity(fare_rates),
        "unsupported_train_class_group_count": len(unsupported_groups),
        "unsupported_train_class_record_count": sum(
            row["count"] for row in unsupported_groups
        ),
        "unsupported_train_class_groups": unsupported_groups,
        "vande_bharat_sleeper_candidates": sleeper_candidates,
        "vande_bharat_sleeper_missing_service_profile": [
            c for c in sleeper_candidates if c.get("service_profile") != "vande_bharat_sleeper"
        ],
        "amrit_bharat_records_requiring_generation_profile": amrit_bharat_needs_profile,
        "non_fare_class_markers": dict(fare_class_markers),
        "notes": [
            "A timetable class without a fare-table column is a coverage gap, not proof that IRCTC sells that class on the train.",
            "A timetable class with a fare-table column is not proof that the resulting fare matches a live PRS/IRCTC quote.",
            "This script mirrors the fare-table selection code; rerun after fare.py or timetable data changes.",
        ],
    }


def print_markdown(result: dict[str, Any]) -> None:
    print("# RAILCLI fare-data coverage audit (generated locally)\n")
    print(f"- Unique train records: **{result['unique_train_count']:,}** (from {result['source_file_row_count']:,} category-file rows)")
    print(f"- Fare tables: **{result['fare_table_integrity']['table_count']}**")
    print(
        "- Fare-table integrity issues: "
        f"**{result['fare_table_integrity']['integrity_issue_count']}**"
    )
    print(
        "- Unsupported train/class records: "
        f"**{result['unsupported_train_class_record_count']}** across "
        f"**{result['unsupported_train_class_group_count']}** groups\n"
    )
    print("| Category | Train records |")
    print("|---|---:|")
    for category, count in result["category_counts"].items():
        print(f"| {category} | {count:,} |")
    print("\n## Unsupported train/class combinations\n")
    print("| Category | Fare table | Timetable class | Count | Example trains |")
    print("|---|---|---:|---:|---|")
    for row in result["unsupported_train_class_groups"]:
        examples = ", ".join(row["example_train_numbers"])
        print(
            f"| {row['category']} | {row['fare_table_selected']} | "
            f"{row['timetable_class']} | {row['count']} | {examples} |"
        )
    print("\n## Special-profile review\n")
    print(
        f"- Vande Bharat Sleeper candidates: "
        f"{len(result['vande_bharat_sleeper_candidates'])}"
    )
    for row in result["vande_bharat_sleeper_candidates"]:
        print(
            f"  - {row['train_number']} {row['train_name']} "
            f"(classes: {', '.join(row['classes'])})"
        )
    missing_profile = result.get("vande_bharat_sleeper_missing_service_profile") or []
    print(
        f"- Vande Bharat Sleeper candidates missing service_profile: "
        f"{len(missing_profile)}"
    )
    for row in missing_profile:
        print(f"  - {row['train_number']} {row['train_name']}")
    print(
        "- Amrit Bharat records requiring an explicit Amrit Bharat I/II profile: "
        f"{len(result['amrit_bharat_records_requiring_generation_profile'])}"
    )
    if result["fare_table_integrity"]["integrity_issues"]:
        print("\n## Fare-table integrity issues\n")
        for issue in result["fare_table_integrity"]["integrity_issues"]:
            print(f"- {issue}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--json", action="store_true",
        help="emit machine-readable JSON instead of Markdown",
    )
    args = parser.parse_args()
    try:
        result = build_audit()
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.error(str(exc))
        return 2
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print_markdown(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
