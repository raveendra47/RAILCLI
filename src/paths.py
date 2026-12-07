import os

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(PROJECT_ROOT, "data")
REFERENCE_DIR = os.path.join(DATA_DIR, "reference")
TIMETABLE_DIR = os.path.join(DATA_DIR, "Trains")
PROCESSED_DIR = os.path.join(DATA_DIR, "processed")
