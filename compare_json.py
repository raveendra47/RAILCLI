import json
import sys
from pathlib import Path


def load_trains(filename):
    with Path(filename).open(encoding="utf-8") as file:
        data = json.load(file)

    trains = {}

    def add(number, description):
        number = str(number).strip()
        if number.isdigit():
            trains.setdefault(number, []).append(description)

    # Category format: {"categories": {"Vande Bharat": ["12345", ...]}}
    if isinstance(data, dict) and isinstance(data.get("categories"), dict):
        for category, numbers in data["categories"].items():
            if isinstance(numbers, list):
                for item in numbers:
                    if isinstance(item, dict):
                        number = item.get("train_number") or item.get("number")
                    else:
                        number = item
                    add(number, f"category={category}")

    # Timetable format: {"12345": {"train_name": "...", ...}}
    elif isinstance(data, dict):
        for key, record in data.items():
            if isinstance(record, dict):
                number = record.get("train_number") or record.get("number") or key
                name = record.get("train_name", "")
                add(number, f"name={name or '(no name)'}")
            elif str(key).isdigit():
                add(key, str(record))

    # List format: [{"train_number": "12345", "train_name": "..."}, ...]
    elif isinstance(data, list):
        for item in data:
            if isinstance(item, dict):
                number = item.get("train_number") or item.get("number")
                name = item.get("train_name") or item.get("name") or "(no name)"
                add(number, f"name={name}")
            elif isinstance(item, str):
                add(item, "(no name)")

    return trains


if len(sys.argv) != 3:
    raise SystemExit(
        'Usage: python compare_train_json.py "first.json" "second.json"'
    )

first_path, second_path = sys.argv[1:]
first = load_trains(first_path)
second = load_trains(second_path)

common = sorted(first.keys() & second.keys())

print(f"Duplicates in both files ({len(common)}):")
for number in common:
    print(f"{number}:")
    print(f"  {first_path}: {', '.join(first[number])}")
    print(f"  {second_path}: {', '.join(second[number])}")

print(f"\nOnly in {first_path} ({len(first.keys() - second.keys())}):")
print(", ".join(sorted(first.keys() - second.keys())) or "(none)")

print(f"\nOnly in {second_path} ({len(second.keys() - first.keys())}):")
print(", ".join(sorted(second.keys() - first.keys())) or "(none)")