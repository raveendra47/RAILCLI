"""Load verified station/platform marker data for the coach-position display.

Expected file: data/reference/platform_layouts.json
Only layouts explicitly marked ``verified: true`` are used for FOB and
walking-distance guidance. Missing or unverified layouts return None.
"""

import json
from pathlib import Path

from src.paths import REFERENCE_DIR

_LAYOUT_FILE = Path(REFERENCE_DIR) / "platform_layouts.json"
_DIRECTIONS = {"NORTH", "SOUTH", "EAST", "WEST"}


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _valid_marker(value, marker_count):
    marker = _positive_int(value)
    if marker is None or marker_count is None or marker > marker_count:
        return None
    return marker


def get_platform_layout(station_code: str, platform) -> dict | None:
    """Return a validated platform layout, or None when it is unavailable.

    JSON structure:
      {
        "stations": {
          "NDLS": {
            "platforms": {
              "3": {
                "verified": true,
                "marker_count": 22,
                "fob_stairs": {"name": "Main FOB Stairs", "marker": 10},
                "coach_wait_points": {
                  "B2": {"marker": 15, "distance_m": 45, "direction": "EAST"}
                }
              }
            }
          }
        }
      }
    """
    station = str(station_code or "").strip().upper()
    platform_key = str(platform or "").strip()
    if not station or not platform_key or not _LAYOUT_FILE.is_file():
        return None

    try:
        root = json.loads(_LAYOUT_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    raw = (
        (root.get("stations") or {})
        .get(station, {})
        .get("platforms", {})
        .get(platform_key)
    )
    if not isinstance(raw, dict) or raw.get("verified") is not True:
        return None

    marker_count = _positive_int(raw.get("marker_count"))
    if marker_count is None or marker_count > 200:
        return None

    fob_raw = raw.get("fob_stairs") or {}
    fob = None
    if isinstance(fob_raw, dict):
        fob_marker = _valid_marker(fob_raw.get("marker"), marker_count)
        if fob_marker is not None:
            fob = {
                "name": str(fob_raw.get("name") or "FOB Stairs").strip(),
                "marker": fob_marker,
            }

    wait_points = {}
    raw_wait_points = raw.get("coach_wait_points") or {}
    if isinstance(raw_wait_points, dict):
        for coach_code, entry in raw_wait_points.items():
            if not isinstance(entry, dict):
                continue
            code = str(coach_code or "").strip().upper()
            marker = _valid_marker(entry.get("marker"), marker_count)
            if not code or marker is None:
                continue

            distance = entry.get("distance_m")
            try:
                distance = float(distance) if distance is not None else None
            except (TypeError, ValueError):
                distance = None
            if distance is not None and distance < 0:
                distance = None

            direction = str(entry.get("direction") or "").strip().upper()
            if direction not in _DIRECTIONS:
                direction = ""

            wait_points[code] = {
                "marker": marker,
                "distance_m": distance,
                "direction": direction,
            }

    return {
        "marker_count": marker_count,
        "fob_stairs": fob,
        "coach_wait_points": wait_points,
        "source": str(raw.get("source") or "Verified station platform layout"),
        "verified_at": str(raw.get("verified_at") or ""),
    }
