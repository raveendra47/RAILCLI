import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
REFERENCE_DIR = os.path.join(DATA_DIR, "reference")
PROCESSED_DIR = os.path.join(DATA_DIR, "processed")
STATIONS_DIR = os.path.join(PROCESSED_DIR, "Stations")
TRAINS_DIR = os.path.join(PROCESSED_DIR, "Trains")
TIMETABLE_DIR = os.path.join(PROCESSED_DIR, "Routes")

# Data read mode: "json" (default, legacy files) or "db" (SQLite railways.db)
DATA_MODE = os.environ.get("RAILCLI_DATA", "db").lower()
