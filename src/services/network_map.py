import glob
import math
import os

from src.paths import PROJECT_ROOT, TIMETABLE_DIR, DATA_MODE
from src.utils import load_json

MAX_EDGE_KM = 250.0  # bogus/sparse timetable jumps beyond this are dropped (same rule as web build)


def _haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


class NetworkMap:
    """Schematic railway network graph rebuilt from local data.

    Nodes are stations that appear in a timetable route and have coordinates
    in stations_master.json; edges are unique consecutive-station pairs
    (bogus >250 km jumps dropped). Mirrors scripts/build_railtools_pages.py
    build_map_data() so CLI and web counts stay comparable.
    """

    def __init__(self) -> None:
        self._nodes = None
        self._edges = None
        self._master_by_code = None

    def _load_master(self):
        if self._master_by_code is None:
            if DATA_MODE == "db":
                from src.services.db import get_db
                self._master_by_code = get_db().stations_lookup()
            else:
                master = load_json(os.path.join(PROJECT_ROOT, "data", "processed", "Stations", "stations_master.json"))
                rows = master.get("all_stations_list") or list((master.get("code_lookup") or {}).values())
                self._master_by_code = {x["code"]: x for x in rows}
        return self._master_by_code

    def _build(self):
        if self._nodes is not None:
            return
        by_code = self._load_master()
        if DATA_MODE == "db":
            from src.services.db import get_db
            edge_set = get_db().edges()
        else:
            edge_set = set()
            for fp in glob.glob(os.path.join(TIMETABLE_DIR, "*.json")):
                data = load_json(fp)
                trains = data.values() if isinstance(data, dict) else data
                for t in trains:
                    route = [s.get("station_code") for s in t.get("route", [])]
                    for a, b in zip(route, route[1:]):
                        if a and b and a != b:
                            edge_set.add((a, b) if a < b else (b, a))
        nodes = {}
        for code in {c for e in edge_set for c in e}:
            rec = by_code.get(code)
            if not rec:
                continue
            co = rec.get("coordinates") or {}
            lat, lon = co.get("lat"), co.get("lon")
            if lat is None or lon is None:
                continue
            nodes[code] = {
                "code": code,
                "name": rec.get("name", ""),
                "lat": lat,
                "lon": lon,
                "zone": rec.get("zone") or "",
                "state": rec.get("state") or "",
                "district": rec.get("district") or "",
                "division": rec.get("division") or "",
                "trains_passing": rec.get("trains_passing") or 0,
            }
        edges = []
        for a, b in sorted(edge_set):
            if a in nodes and b in nodes:
                na, nb = nodes[a], nodes[b]
                if _haversine_km(na["lat"], na["lon"], nb["lat"], nb["lon"]) <= MAX_EDGE_KM:
                    edges.append((a, b))
        self._nodes = nodes
        self._edges = edges

    @property
    def nodes(self):
        self._build()
        return self._nodes

    @property
    def edges(self):
        self._build()
        return self._edges

    @property
    def zones(self):
        return sorted({n["zone"] for n in self.nodes.values() if n["zone"]})

    def station_coords(self, code):
        """(lat, lon, name) from stations_master for any code, node or not."""
        rec = self._load_master().get(str(code).upper())
        if not rec:
            return None
        co = rec.get("coordinates") or {}
        if co.get("lat") is None or co.get("lon") is None:
            return None
        return co["lat"], co["lon"], rec.get("name", code)

    def _route_stops(self, train_number):
        """[(station_code, distance_km)] timetable stops for a train, or []."""
        from src.services.fare import FareCalculator

        train_data, _ = FareCalculator().find_train(str(train_number))
        if not train_data:
            return []
        stops = []
        for s in train_data.get("route", []):
            code = s.get("station_code")
            if code:
                try:
                    dist = float(s.get("distance_km") or 0)
                except (TypeError, ValueError):
                    dist = 0.0
                stops.append((code, dist))
        return stops

    def highlight_route(self, train_number):
        """Ordered station codes for a train, or None if unknown."""
        stops = self._route_stops(train_number)
        return [c for c, _ in stops] if stops else None

    def _coords_of(self, code):
        rec = self._load_master().get(str(code).upper())
        if not rec:
            return None
        co = rec.get("coordinates") or {}
        if co.get("lat") is None or co.get("lon") is None:
            return None
        return float(co["lat"]), float(co["lon"])

    @staticmethod
    def _fmt_clock(abs_min):
        if abs_min is None:
            return None
        d, rem = divmod(abs_min, 1440)
        hh, mm = divmod(rem, 60)
        return f"{hh:02d}:{mm:02d}" + (f" (+{d}d)" if d else "")

    @staticmethod
    def _parse_abs_min(hhmm):
        """'25:13' (absolute minutes from start-day midnight, LiveStatus format) -> minutes, or None."""
        try:
            h, m = str(hhmm).split(":")[:2]
            return int(h) * 60 + int(m)
        except (TypeError, ValueError):
            return None

    def _stats_fields(self, stations, codes, dist, marker_dist, upto_idx, train_name=None, train_number=None):
        """Panel statistics for the live map: route, progress, upcoming/recent halts."""
        def name_of(code):
            if not code:
                return ""
            for s in stations:
                if s.get("station_code") == code and s.get("station_name"):
                    return s["station_name"]
            rec = self._load_master().get(str(code).upper()) or {}
            return rec.get("name") or code

        total = dist.get(codes[-1]) if codes else None
        if not total and stations:
            total = stations[-1].get("distance_km") or 0
        upcoming = [{
            "code": s["station_code"],
            "name": name_of(s["station_code"]),
            "eta": self._fmt_clock(self._parse_abs_min(s.get("scheduled_arrival"))),
            "platform": s.get("platform") or "",
        } for s in stations[upto_idx + 1: upto_idx + 6]]
        recent = [{
            "code": s["station_code"],
            "name": name_of(s["station_code"]),
            "actual": s.get("actual_departure") or s.get("actual_arrival") or "",
            "delay": s.get("delay_departure") or s.get("delay_arrival") or 0,
        } for s in stations[max(0, upto_idx - 2): upto_idx + 1]]
        origin = stations[0] if stations else {}
        dest = stations[-1] if stations else {}
        return {
            "train_number": train_number,
            "train_name": train_name,
            "origin_code": origin.get("station_code") or (codes[0] if codes else None),
            "origin_name": name_of(origin.get("station_code") or (codes[0] if codes else "")),
            "dest_code": dest.get("station_code") or (codes[-1] if codes else None),
            "dest_name": name_of(dest.get("station_code") or (codes[-1] if codes else "")),
            "origin_sched_dep": self._fmt_clock(self._parse_abs_min(origin.get("scheduled_departure"))),
            "dest_sched_arr": self._fmt_clock(self._parse_abs_min(dest.get("scheduled_arrival"))),
            "total_km": round(total) if total else None,
            "progress_pct": round(100 * marker_dist / total) if total else 0,
            "upcoming": upcoming,
            "recent": recent,
        }

    def live_position(self, train_number):
        """Current-position estimate for a train, joining LiveStatus to station coordinates.

        Returns a dict with source ('live'|'scheduled'), current/prev/next codes,
        interpolation fraction along the prev->next halt segment, marker lat/lon,
        delay and speed estimates, and passed_codes (route codes at/behind the marker).
        Falls back to the scheduled origin when no live tracking is available.
        """
        from datetime import datetime

        stops = self._route_stops(train_number)
        codes = [c for c, _ in stops]
        dist = {c: d for c, d in stops}

        def scheduled(note=None, train_status=None, stations=None, train_name=None):
            cur = codes[0] if codes else None
            co = self._coords_of(cur) if cur else None
            out = {
                "source": "scheduled",
                "train_status": train_status,
                "current_code": cur,
                "prev_code": None,
                "next_code": codes[1] if len(codes) > 1 else None,
                "fraction": 0.0,
                "marker_lat": co[0] if co else None,
                "marker_lon": co[1] if co else None,
                "marker_distance_km": 0.0,
                "delay_min": None,
                "speed_kmh": None,
                "eta_next": None,
                "passed_codes": [],
                "note": note,
            }
            out.update(self._stats_fields(stations or [], codes, dist, 0.0, 0, train_name, train_number=str(train_number)))
            return out

        try:
            from src.services.live_status import LiveStatus

            status = LiveStatus().get_status(str(train_number))
        except Exception as exc:
            return scheduled(str(exc))
        if not status or status.get("error") or not status.get("stations"):
            return scheduled((status or {}).get("error"))
        if status.get("train_status") == "yet_to_start":
            return scheduled(None, train_status="yet_to_start", stations=status.get("stations") or [], train_name=status.get("train_name"))

        stations = status["stations"]
        scodes = [s["station_code"] for s in stations]
        cur_code = status.get("current_station_code") or ""
        idx = scodes.index(cur_code) if cur_code in scodes else 0

        now_abs = None
        try:
            start_date = datetime.strptime(str(status.get("date") or "")[:10], "%Y-%m-%d").date()
            now = datetime.now()
            now_abs = (now.date() - start_date).days * 1440 + now.hour * 60 + now.minute
        except Exception:
            now_abs = None

        # last halt with a believable (past) actual departure
        dep_idx = None
        for i in range(len(stations) - 1):
            dep = self._parse_abs_min(stations[i].get("actual_departure"))
            if dep is None:
                continue

            if now_abs is not None and dep > now_abs:
                continue
            dep_idx = i

        if dep_idx is None:
            # at the current station, not yet departed (or no usable actuals)
            cur = stations[idx]
            co = self._coords_of(cur["station_code"])
            out = {
                "source": "live" if cur_code else "scheduled",
                "train_status": status.get("train_status"),
                "current_code": cur["station_code"],
                "prev_code": stations[idx - 1]["station_code"] if idx > 0 else None,
                "next_code": stations[idx + 1]["station_code"] if idx + 1 < len(stations) else None,
                "fraction": 0.0,
                "marker_lat": co[0] if co else None,
                "marker_lon": co[1] if co else None,
                "marker_distance_km": dist.get(cur["station_code"], cur.get("distance_km") or 0),
                "delay_min": cur.get("delay_departure") or cur.get("delay_arrival") or None,
                "speed_kmh": None,
                "eta_next": self._fmt_clock(self._parse_abs_min(stations[idx + 1].get("scheduled_arrival"))) if idx + 1 < len(stations) else None,
                "passed_codes": codes[: codes.index(cur["station_code"])] if cur["station_code"] in codes else [],
                "note": None,
            }
            out.update(self._stats_fields(stations, codes, dist, dist.get(cur["station_code"], cur.get("distance_km") or 0), idx, status.get("train_name"), train_number=str(train_number)))
            return out

        seg_from = stations[dep_idx]
        seg_to = stations[dep_idx + 1]
        dep_min = self._parse_abs_min(seg_from.get("actual_departure"))
        arr_min = self._parse_abs_min(seg_to.get("scheduled_arrival"))
        frac = 0.0
        if now_abs is not None and dep_min is not None and arr_min is not None and arr_min > dep_min:
            frac = min(1.0, max(0.0, (now_abs - dep_min) / (arr_min - dep_min)))
        d_from = dist.get(seg_from["station_code"], seg_from.get("distance_km") or 0)
        d_to = dist.get(seg_to["station_code"], seg_to.get("distance_km") or d_from)
        marker_dist = d_from + frac * (d_to - d_from)
        speed = None
        if arr_min is not None and dep_min is not None and arr_min > dep_min and d_to > d_from:
            speed = round((d_to - d_from) / ((arr_min - dep_min) / 60.0), 1)
        c_from = self._coords_of(seg_from["station_code"])
        c_to = self._coords_of(seg_to["station_code"]) or c_from
        marker_lat = marker_lon = None
        if c_from and c_to:
            marker_lat = c_from[0] + frac * (c_to[0] - c_from[0])
            marker_lon = c_from[1] + frac * (c_to[1] - c_from[1])
        out = {
            "source": "live",
            "train_status": status.get("train_status"),
            "current_code": seg_from["station_code"],
            "prev_code": seg_from["station_code"],
            "next_code": seg_to["station_code"],
            "fraction": round(frac, 3),
            "marker_lat": marker_lat,
            "marker_lon": marker_lon,
            "marker_distance_km": round(marker_dist, 1),
            "delay_min": seg_from.get("delay_departure") or seg_from.get("delay_arrival") or None,
            "speed_kmh": speed,
            "eta_next": self._fmt_clock(arr_min),
            "passed_codes": [c for c in codes if dist.get(c, 1e18) <= marker_dist],
            "note": None,
        }
        out.update(self._stats_fields(stations, codes, dist, marker_dist, dep_idx, status.get("train_name"), train_number=str(train_number)))
        return out

    def filtered(self, zone=None, state=None, centre=None, radius_km=None, highlight_codes=None):
        """centre: (lat, lon) tuple. Returns JSON-ready graph dict."""
        nodes = self.nodes
        keep = set(nodes)
        if zone:
            z = zone.strip().upper()
            keep = {c for c in keep if nodes[c]["zone"].strip().upper() == z}
        if state:
            s = state.strip().lower()
            keep = {c for c in keep if nodes[c]["state"].strip().lower() == s}
        if centre is not None and radius_km is not None:
            clat, clon = centre
            keep = {c for c in keep if _haversine_km(clat, clon, nodes[c]["lat"], nodes[c]["lon"]) <= radius_km}
        edges = [[a, b] for a, b in self.edges if a in keep and b in keep]
        node_list = [nodes[c] for c in sorted(keep)]
        if node_list:
            bounds = {
                "min_lon": min(n["lon"] for n in node_list),
                "max_lon": max(n["lon"] for n in node_list),
                "min_lat": min(n["lat"] for n in node_list),
                "max_lat": max(n["lat"] for n in node_list),
            }
        else:
            bounds = {"min_lon": 68.0, "max_lon": 97.0, "min_lat": 8.0, "max_lat": 37.0}
        return {
            "nodes": node_list,
            "edges": edges,
            "highlight": list(highlight_codes) if highlight_codes else [],
            "bounds": bounds,
            "node_count": len(node_list),
            "edge_count": len(edges),
        }
