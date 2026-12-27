import glob
import math
import os

from src.paths import PROJECT_ROOT, TIMETABLE_DIR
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
            master = load_json(os.path.join(PROJECT_ROOT, "data", "processed", "stations_master.json"))
            rows = master.get("all_stations_list") or list((master.get("code_lookup") or {}).values())
            self._master_by_code = {x["code"]: x for x in rows}
        return self._master_by_code

    def _build(self):
        if self._nodes is not None:
            return
        by_code = self._load_master()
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

    def highlight_route(self, train_number):
        """Ordered station codes for a train, or None if unknown."""
        from src.services.fare import FareCalculator

        train_data, _ = FareCalculator().find_train(str(train_number))
        if not train_data:
            return None
        return [s.get("station_code") for s in train_data.get("route", []) if s.get("station_code")]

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
