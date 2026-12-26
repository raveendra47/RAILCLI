from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date, timedelta
import math
import os
import re
import time
from typing import Callable

from src.paths import PROCESSED_DIR
from src.services.fare import FareCalculator
from src.services.seat_availability import SeatAvailability, _parse_date
from src.services.train_between import TrainsBetweenStations, _parse_time_minutes
from src.utils import load_json

_STATIONS_MASTER_PATH = os.path.join(PROCESSED_DIR, "stations_master.json")
_DAY_RE = re.compile(r"\(Day\s*(\d+)\)", re.IGNORECASE)
_NUM_RE = re.compile(r"(\d+)")

# Same-metro station clusters (used even if road distance/state border differs slightly)
METRO_CLUSTERS: tuple[frozenset[str], ...] = (
    frozenset({"SBC", "YPR", "KJM", "SMVB", "BNC", "BAND", "YNK", "WFD"}),
    frozenset({"SC", "HYB", "KCG", "LPI", "CHZ", "BMT", "FM"}),
    frozenset({"MAS", "MS", "TBM", "PER", "AVD", "MSB"}),
    frozenset({"NDLS", "DLI", "NZM", "ANVT", "DEC", "DEE", "GZB"}),
    frozenset({"CSMT", "CSTM", "DR", "LTT", "BDTS", "MMCT", "BCT", "KYN", "TNA", "PNVL", "ADH"}),
    frozenset({"HWH", "SDAH", "KOAA", "SHM", "SRC"}),
    frozenset({"PUNE", "SVJR", "CCH", "LNL"}),
    frozenset({"BZA", "RGM", "GNT", "TEL"}),
)

_METRO_LOOKUP: dict[str, frozenset[str]] = {
    code: cluster for cluster in METRO_CLUSTERS for code in cluster
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def classify_status(status: str, raw_status: str = "") -> tuple[int, int, str]:
    """Return sortable (tier, number, pool_tag). Lower tuple = better seat."""
    short = str(status or "").strip().upper()
    raw = str(raw_status or "").strip().upper()
    combined = f"{raw} {short}".strip()

    if not short or short in ("\u2014", "-", "ERR", "ARP", "REGRET", "CANCELLED", "DEPARTED", "CHARTED"):
        return (5, 99999, short or "NONE")
    if "NOT AVAILABLE" in combined or "REGRET" in combined or "NOT RUNNING" in combined:
        return (5, 99999, "REGRET")

    m_num = _NUM_RE.search(short) or _NUM_RE.search(raw)
    num = int(m_num.group(1)) if m_num else 0

    if short.startswith(("AVBL", "CURR")) or "AVAILABLE" in raw or "CURR" in raw:
        # More available seats is slightly better on tie-break -> negate count
        return (0, -num, "AVBL")
    if short.startswith("RAC") or "RAC" in raw:
        return (1, num, "RAC")
    if "GNWL" in raw:
        return (2, num, "GNWL")
    if "RLWL" in raw or "RLGN" in raw:
        return (3, num, "RLWL")
    if "PQWL" in raw:
        return (4, num, "PQWL")
    if "TQWL" in raw or "CKWL" in raw:
        return (4, num, "TQWL")
    if "RSWL" in raw or "GNRS" in raw:
        return (4, num, "RSWL")
    if short.startswith("WL") or "WL" in raw:
        return (4, num, "WL")
    return (5, 99999, short[:10])


def format_pool_status(status: str, raw_status: str = "") -> str:
    """Preserve PRS quota prefix (GNWL/RLWL/PQWL/TQWL) instead of plain 'WL N'."""
    short = str(status or "").strip()
    tier, num, pool = classify_status(short, raw_status)
    if tier == 0:
        return short  # AVBL N / CURR N
    if tier == 1:
        return f"RAC {num}" if num else short
    if tier in (2, 3, 4) and num:
        return f"{pool} {num}"
    return short or "\u2014"


def is_needs_alternate(status: str, raw_status: str = "") -> bool:
    tier, _, _ = classify_status(status, raw_status)
    return tier >= 1  # RAC, WL, or REGRET


def is_meaningful_improvement(
    base_rank: tuple[int, int, str],
    alt_rank: tuple[int, int, str],
) -> bool:
    """Reject tiny same-pool WL diffs caused by ConfirmTkt cache staleness."""
    if alt_rank[0] >= 5:
        return False
    if alt_rank[0] < base_rank[0]:
        return True  # Real tier upgrade: WL -> RAC/AVBL or PQWL/RLWL -> GNWL
    if alt_rank[0] > base_rank[0]:
        return False
    # Same tier: for AVBL/RAC any improvement counts; for WL require >=5 seats & >=20% drop
    if alt_rank[0] <= 1:
        return alt_rank[1] < base_rank[1]
    drop = base_rank[1] - alt_rank[1]
    return drop >= 5 and drop >= max(1, int(base_rank[1] * 0.20))


def _monotonic_stop_days(route: list[dict]) -> list[int]:
    """Return 1-indexed journey day per route stop with monotonic wrap repair."""
    days: list[int] = []
    prev_abs: int | None = None
    prev_day = 1
    for stop in route:
        abs_min = None
        explicit_day = stop.get("day")
        for fld in ("departure", "arrival"):
            raw = stop.get(fld)
            t = _parse_time_minutes(raw)
            if t is not None:
                abs_min = t
                break
            if raw and explicit_day is None:
                md = _DAY_RE.search(str(raw))
                if md:
                    explicit_day = int(md.group(1))
        if abs_min is not None:
            if prev_abs is not None and abs_min < prev_abs:
                abs_min += 1440 * (-(-(prev_abs - abs_min) // 1440))
            day_num = (abs_min // 1440) + 1
            prev_abs = abs_min
            prev_day = day_num
            days.append(day_num)
        elif explicit_day is not None:
            d = max(prev_day, int(explicit_day))
            prev_day = d
            days.append(d)
        else:
            days.append(prev_day)
    return days


@dataclass
class StationMeta:
    code: str
    name: str
    state: str
    district: str
    zone: str
    trains_passing: int
    lat: float | None
    lon: float | None
    station_type: str


@dataclass
class AlternateOption:
    train_number: str
    train_name: str
    cls_code: str
    quota: str
    strategy: str            # "upstream" | "mid_split" | "extended_dest" | "nearby_dest"
    book_from: str
    book_to: str
    probe_date: date
    status: str
    raw_status: str
    pool_tag: str
    score_tier: int
    score_num: int
    base_status: str
    base_fare: int
    alt_fare: int
    fare_delta: int
    extra_km: int
    note: str
    boarding_eligible: bool = True
    # Optional fields for mid_split (2 PNRs)
    split_hub: str = ""
    leg1_status: str = ""
    leg2_status: str = ""
    leg2_date: date | None = None
    # Optional distance from requested TO for nearby_dest
    dist_from_dest_km: float | None = None


@dataclass
class AlternateScanResult:
    from_station: str
    to_station: str
    journey_date: date
    quota: str
    cls_filter: str | None
    direct_trains: list[dict] = field(default_factory=list)
    alternates: list[AlternateOption] = field(default_factory=list)
    probes_run: int = 0
    probes_failed: int = 0
    probe_log: list[dict] = field(default_factory=list)
    error: str | None = None


class StationIndex:
    """Lazy reader over data/processed/stations_master.json."""

    def __init__(self, path: str = _STATIONS_MASTER_PATH) -> None:
        self.path = path
        self._by_code: dict[str, StationMeta] | None = None

    def _load(self) -> dict[str, StationMeta]:
        if self._by_code is not None:
            return self._by_code
        by_code: dict[str, StationMeta] = {}
        if not self.path or not os.path.exists(self.path):
            self._by_code = by_code
            return by_code
        raw = load_json(self.path) or {}
        items = raw.get("all_stations_list")
        if not isinstance(items, list) and isinstance(raw.get("code_lookup"), dict):
            items = list(raw["code_lookup"].values())
        for st in items or []:
            if not isinstance(st, dict):
                continue
            code = str(st.get("code") or "").strip().upper()
            if not code:
                continue
            coords = st.get("coordinates") or {}
            lat = coords.get("lat") if isinstance(coords, dict) else None
            lon = coords.get("lon") if isinstance(coords, dict) else None
            try:
                lat_f = float(lat) if lat is not None else None
                lon_f = float(lon) if lon is not None else None
            except (TypeError, ValueError):
                lat_f, lon_f = None, None
            by_code[code] = StationMeta(
                code=code,
                name=str(st.get("name") or code).strip(),
                state=str(st.get("state") or "").strip(),
                district=str(st.get("district") or "").strip(),
                zone=str(st.get("zone") or "").strip(),
                trains_passing=int(st.get("trains_passing") or 0),
                lat=lat_f,
                lon=lon_f,
                station_type=str(st.get("station_type") or "passenger").strip().lower(),
            )
        self._by_code = by_code
        return by_code

    def get(self, code: str) -> StationMeta | None:
        return self._load().get(str(code or "").strip().upper())

    def traffic(self, code: str) -> int:
        meta = self.get(code)
        return meta.trains_passing if meta else 0

    def is_passenger(self, code: str) -> bool:
        meta = self.get(code)
        return True if meta is None else meta.station_type == "passenger"

    def distance_km(self, code_a: str, code_b: str) -> float | None:
        a, b = self.get(code_a), self.get(code_b)
        if not a or not b or a.lat is None or a.lon is None or b.lat is None or b.lon is None:
            return None
        return _haversine_km(a.lat, a.lon, b.lat, b.lon)

    def nearby_same_state_hubs(
        self,
        dest_code: str,
        radius_km: float = 100.0,
        min_traffic: int = 15,
        limit: int = 3,
    ) -> list[tuple[str, float]]:
        """Return [(station_code, km_from_dest)] in the same state or metro cluster."""
        dest = self.get(dest_code)
        if not dest:
            return []
        cluster = _METRO_LOOKUP.get(dest.code, frozenset())
        candidates: list[tuple[int, float, int, str]] = []
        for code, meta in self._load().items():
            if code == dest.code or meta.station_type != "passenger":
                continue
            in_cluster = code in cluster
            same_state = bool(dest.state and meta.state and dest.state.lower() == meta.state.lower())
            if not (in_cluster or same_state):
                continue
            dist = self.distance_km(dest.code, code)
            if dist is None:
                if not in_cluster:
                    continue
                dist = 15.0
            if not in_cluster and (dist > radius_km or meta.trains_passing < min_traffic):
                continue
            # Prefer metro-cluster stations first, then closer distance / higher traffic
            priority = 0 if in_cluster else 1
            candidates.append((priority, round(dist, 1), -meta.trains_passing, code))
        candidates.sort()
        return [(c[3], c[1]) for c in candidates[:limit]]


class AlternateSeatFinder:
    """Discover confirmed/better-quota seats by probing upstream, split, extended & nearby hubs."""

    def __init__(
        self,
        seat_availability: SeatAvailability | None = None,
        trains_between: TrainsBetweenStations | None = None,
        fare_calc: FareCalculator | None = None,
        station_index: StationIndex | None = None,
        max_workers: int = 3,
        probe_delay: float = 0.0,
    ) -> None:
        self.sa = seat_availability or SeatAvailability()
        self.tb = trains_between or TrainsBetweenStations()
        self.fc = fare_calc or FareCalculator()
        self.stations = station_index or StationIndex()
        self.max_workers = max(1, int(max_workers))
        self.probe_delay = max(0.0, float(probe_delay or 0.0))

    def _estimate_fare(
        self,
        train_no: str,
        frm: str,
        to: str,
        cls_code: str,
        quota: str,
        journey_dt: date,
        live_fare: int = 0,
    ) -> int:
        if live_fare and live_fare > 0:
            return int(live_fare)
        fare_quota = "TATKAL" if quota.upper() == "TQ" else "GN"
        res = self.fc.calculate_fare(
            train_number=train_no,
            from_station=frm,
            to_station=to,
            class_code=cls_code,
            quota=fare_quota,
            journey_date=journey_dt.strftime("%Y-%m-%d"),
        )
        if res and not res.get("error"):
            return int(round(float(res.get("total") or 0)))
        return 0

    def _select_route_candidates(
        self,
        train_no: str,
        frm: str,
        to: str,
        journey_dt: date,
        max_upstream: int = 2,
        max_splits: int = 1,
        max_extended: int = 1,
        nearby_radius_km: float = 100.0,
    ) -> dict[str, list[dict]]:
        """Offline hub selection for a single train using its local timetable route."""
        out: dict[str, list[dict]] = {
            "upstream": [],
            "mid_split": [],
            "extended_dest": [],
            "nearby_dest": [],
        }
        train_data, _cat = self.fc.find_train(train_no)
        if not train_data:
            return out
        route = train_data.get("route") or []
        if not route:
            return out

        codes = [str(s.get("station_code") or "").strip().upper() for s in route]
        try:
            f_idx = codes.index(frm)
            t_idx = codes.index(to)
        except ValueError:
            return out
        if f_idx >= t_idx:
            return out

        days = _monotonic_stop_days(route)
        from_day = days[f_idx]
        from_km = int(route[f_idx].get("distance_km") or 0)
        to_km = int(route[t_idx].get("distance_km") or 0)
        base_km = max(0, to_km - from_km)

        # 1. Upstream boarding hubs (idx < f_idx): always consider Origin + highest-traffic junctions
        if f_idx > 0:
            origin_code = codes[0]
            upstream_pool: list[tuple[int, int, str]] = []
            for idx in range(1, f_idx):
                c = codes[idx]
                if not c or c == frm or not self.stations.is_passenger(c):
                    continue
                upstream_pool.append((self.stations.traffic(c), idx, c))
            upstream_pool.sort(key=lambda x: (-x[0], -x[1]))

            picked_indices: list[int] = []
            for _, idx, _ in upstream_pool[: max(0, max_upstream - 1)]:
                picked_indices.append(idx)
            if 0 not in picked_indices and origin_code != frm:
                picked_indices.append(0)
            for _, idx, _ in upstream_pool:
                if len(picked_indices) >= max_upstream:
                    break
                if idx not in picked_indices:
                    picked_indices.append(idx)

            for idx in picked_indices[:max_upstream]:
                c = codes[idx]
                day_shift = from_day - days[idx]
                p_date = journey_dt - timedelta(days=day_shift)
                extra_km = max(0, from_km - int(route[idx].get("distance_km") or 0))
                out["upstream"].append({
                    "code": c,
                    "probe_date": p_date,
                    "day_shift": day_shift,
                    "extra_km": extra_km,
                    "is_origin": idx == 0,
                })

        # 2. Same-train mid-route splits (f_idx < mid_idx < t_idx)
        if t_idx - f_idx >= 2 and max_splits > 0:
            mid_pool: list[tuple[int, int, str]] = []
            for idx in range(f_idx + 1, t_idx):
                c = codes[idx]
                if not c or not self.stations.is_passenger(c):
                    continue
                mid_pool.append((self.stations.traffic(c), idx, c))
            mid_pool.sort(key=lambda x: -x[0])
            for _, idx, c in mid_pool[:max_splits]:
                leg2_shift = days[idx] - from_day
                out["mid_split"].append({
                    "code": c,
                    "leg1_date": journey_dt,
                    "leg2_date": journey_dt + timedelta(days=leg2_shift),
                    "extra_km": 0,
                })

        # 3. Extended destination / early alight (idx > t_idx)
        if t_idx < len(codes) - 1 and max_extended > 0:
            ext_pool: list[tuple[int, int, str]] = []
            for idx in range(t_idx + 1, len(codes)):
                c = codes[idx]
                if not c or c == to or not self.stations.is_passenger(c):
                    continue
                # Slight boost for train terminus (unlocks GNWL)
                score = self.stations.traffic(c) + (500 if idx == len(codes) - 1 else 0)
                ext_pool.append((score, idx, c))
            ext_pool.sort(key=lambda x: -x[0])
            for _, idx, c in ext_pool[:max_extended]:
                extra_km = max(0, int(route[idx].get("distance_km") or 0) - to_km)
                out["extended_dest"].append({
                    "code": c,
                    "probe_date": journey_dt,
                    "extra_km": extra_km,
                    "is_terminus": idx == len(codes) - 1,
                })

        # 4. Same-train nearby stops in the destination state (within radius_km of TO)
        dest_meta = self.stations.get(to)
        dest_cluster = _METRO_LOOKUP.get(to, frozenset())
        if dest_meta:
            near_stops: list[tuple[float, int, str]] = []
            for idx in range(f_idx + 1, len(codes)):
                c = codes[idx]
                if c == to or not self.stations.is_passenger(c):
                    continue
                meta = self.stations.get(c)
                if not meta:
                    continue
                in_cluster = c in dest_cluster
                same_state = bool(dest_meta.state and meta.state.lower() == dest_meta.state.lower())
                if not (in_cluster or same_state):
                    continue
                dist_to_dest = self.stations.distance_km(to, c)
                if dist_to_dest is None:
                    if not in_cluster:
                        continue
                    dist_to_dest = 12.0
                if in_cluster or dist_to_dest <= nearby_radius_km:
                    near_stops.append((round(dist_to_dest, 1), idx, c))
            near_stops.sort(key=lambda x: x[0])
            for dist_km, idx, c in near_stops[:2]:
                seg_km = max(0, int(route[idx].get("distance_km") or 0) - from_km)
                out["nearby_dest"].append({
                    "code": c,
                    "probe_date": journey_dt,
                    "extra_km": seg_km - base_km,
                    "dist_from_dest_km": dist_km,
                })

        return out

    def scan(
        self,
        from_stn: str,
        to_stn: str,
        date_str: str | date,
        quota: str = "GN",
        cls_code: str | None = None,
        train_filter: str | None = None,
        max_probes: int = 10,
        nearby_radius_km: float = 100.0,
        include_dest_state_hubs: bool = True,
        direct_result: dict | None = None,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> AlternateScanResult:
        frm = str(from_stn).strip().upper()
        to = str(to_stn).strip().upper()
        q = str(quota or "GN").strip().upper()
        cls_u = str(cls_code).strip().upper() if cls_code else None
        t_filter = str(train_filter).strip() if train_filter else None

        dt = _parse_date(date_str)
        if dt is None:
            return AlternateScanResult(
                from_station=frm, to_station=to, journey_date=date.today(),
                quota=q, cls_filter=cls_u, error=f"Invalid date: {date_str}",
            )

        # Step 1: Baseline live search (reuse caller's result if already loaded)
        if direct_result is None:
            direct_result = self.tb.find_trains_live(
                frm, to, dt.strftime("%Y-%m-%d"), quota=q, seat_availability=self.sa
            )
        if direct_result.get("error"):
            return AlternateScanResult(
                from_station=frm, to_station=to, journey_date=dt,
                quota=q, cls_filter=cls_u, error=str(direct_result["error"]),
            )

        direct_trains = list(direct_result.get("trains") or [])
        target_trains = [
            t for t in direct_trains
            if not t_filter or str(t.get("train_number")) == t_filter
        ]

        # Identify which (train, class) pairs actually need alternates
        need_alt: list[tuple[dict, str, dict]] = []
        for t in target_trains:
            avail_map = t.get("availability") or {}
            classes_to_check = [cls_u] if cls_u else [c for c in (t.get("classes") or []) if c != "GS"]
            for c in classes_to_check:
                entry = avail_map.get(c)
                if not entry:
                    continue
                if is_needs_alternate(entry.get("status", ""), entry.get("raw_status", "")):
                    need_alt.append((t, c, entry))

        # Step 2: Build deduplicated probe queue prioritized by frequency across WL trains
        probe_priority: dict[tuple[str, str, date, str], int] = {}
        train_candidates: dict[str, dict[str, list[dict]]] = {}

        def _register_probe(src: str, dst: str, p_dt: date, weight: int = 1) -> None:
            if src == frm and dst == to and p_dt == dt:
                return
            key = (src, dst, p_dt, q)
            probe_priority[key] = probe_priority.get(key, 0) + weight

        seen_tnums: set[str] = set()
        for t, _c, _entry in need_alt:
            tnum = str(t.get("train_number") or "")
            if not tnum or tnum in seen_tnums:
                continue
            seen_tnums.add(tnum)
            cands = self._select_route_candidates(
                tnum, frm, to, dt, nearby_radius_km=nearby_radius_km
            )
            train_candidates[tnum] = cands
            for u in cands["upstream"]:
                _register_probe(u["code"], to, u["probe_date"], weight=3)
            for nd in cands["nearby_dest"]:
                _register_probe(frm, nd["code"], nd["probe_date"], weight=2)
            for ext in cands["extended_dest"]:
                _register_probe(frm, ext["code"], ext["probe_date"], weight=2)
            for sp in cands["mid_split"]:
                _register_probe(frm, sp["code"], sp["leg1_date"], weight=1)
                _register_probe(sp["code"], to, sp["leg2_date"], weight=1)

        # Also add top nearby destination-state hubs (even for alternate trains not stopping at exact TO)
        nearby_state_hubs: list[tuple[str, float]] = []
        if include_dest_state_hubs and not t_filter:
            nearby_state_hubs = self.stations.nearby_same_state_hubs(
                to, radius_km=nearby_radius_km, limit=2
            )
            for hub_code, _km in nearby_state_hubs:
                _register_probe(frm, hub_code, dt, weight=2)

        ordered_probes = [
            k for k, _w in sorted(probe_priority.items(), key=lambda kv: -kv[1])
        ][: max(0, max_probes)]

        # Step 3: Execute deduplicated live probes with bounded concurrency (polite 3-worker pool)
        probe_results: dict[tuple[str, str, date, str], dict] = {}
        probe_log: list[dict] = []
        probes_failed = 0
        total_probes = len(ordered_probes)
        done_count = 0

        if ordered_probes:
            with ThreadPoolExecutor(max_workers=min(self.max_workers, total_probes)) as pool:
                fut_map = {}
                for (src, dst, p_dt, pq) in ordered_probes:
                    if self.probe_delay:
                        time.sleep(self.probe_delay)
                    fut_map[pool.submit(self.sa.search_route, src, dst, p_dt, pq)] = (src, dst, p_dt, pq)
                for fut in as_completed(fut_map):
                    src, dst, p_dt, pq = fut_map[fut]
                    label = f"{src}->{dst} ({p_dt.strftime('%d-%b')})"
                    try:
                        res = fut.result()
                    except Exception as exc:
                        res = {"error": str(exc), "trains": [], "by_train": {}}
                    probe_results[(src, dst, p_dt, pq)] = res
                    if res.get("error"):
                        probes_failed += 1
                    probe_log.append({
                        "from": src,
                        "to": dst,
                        "date": p_dt.strftime("%d-%m-%Y"),
                        "quota": pq,
                        "trains_returned": len(res.get("trains") or []),
                        "error": res.get("error"),
                    })
                    done_count += 1
                    if progress_cb:
                        progress_cb(done_count, total_probes, label)

        # Step 4: Score & collect meaningful improvements (filtering cache-skew noise)
        options: list[AlternateOption] = []
        dedup_seen: set[tuple[str, str, str, str, str]] = set()

        def _add_option(opt: AlternateOption) -> None:
            key = (opt.train_number, opt.cls_code, opt.strategy, opt.book_from, opt.book_to)
            if key in dedup_seen:
                return
            dedup_seen.add(key)
            options.append(opt)

        for t, c, base_entry in need_alt:
            tnum = str(t["train_number"])
            tname = str(t.get("train_name") or "")
            base_raw = str(base_entry.get("raw_status") or "")
            base_st = format_pool_status(str(base_entry.get("status") or "\u2014"), base_raw)
            base_rank = classify_status(str(base_entry.get("status") or ""), base_raw)
            base_fare = self._estimate_fare(
                tnum, frm, to, c, q, dt, live_fare=int(base_entry.get("total_fare") or 0)
            )
            cands = train_candidates.get(tnum) or {}

            # 4A. Upstream boarding
            for u in cands.get("upstream", []):
                pr = probe_results.get((u["code"], to, u["probe_date"], q)) or {}
                t_hit = (pr.get("by_train") or {}).get(tnum)
                if not t_hit:
                    continue
                e = (t_hit.get("availability") or {}).get(c)
                if not e:
                    continue
                e_raw = str(e.get("raw_status") or "")
                rank = classify_status(str(e.get("status") or ""), e_raw)
                if not is_meaningful_improvement(base_rank, rank):
                    continue
                alt_fare = self._estimate_fare(
                    tnum, u["code"], to, c, q, u["probe_date"], live_fare=int(e.get("total_fare") or 0)
                )
                eligible = rank[0] <= 1  # Confirmed or RAC only (Apr 2026 IRCTC rule)
                shift_note = f" (D-{u['day_shift']} date)" if u["day_shift"] > 0 else ""
                rule_note = (
                    f"Book {u['code']}->{to}{shift_note}, set Boarding={frm} (>=30m pre-dep, 1x)"
                    if eligible
                    else f"Better {rank[2]} pool; boarding change allowed ONLY if confirmed/RAC"
                )
                _add_option(AlternateOption(
                    train_number=tnum, train_name=tname, cls_code=c, quota=q,
                    strategy="upstream", book_from=u["code"], book_to=to,
                    probe_date=u["probe_date"],
                    status=format_pool_status(str(e.get("status") or ""), e_raw),
                    raw_status=e_raw, pool_tag=rank[2],
                    score_tier=rank[0], score_num=rank[1], base_status=base_st,
                    base_fare=base_fare, alt_fare=alt_fare,
                    fare_delta=(alt_fare - base_fare) if (alt_fare and base_fare) else 0,
                    extra_km=u["extra_km"], note=rule_note, boarding_eligible=eligible,
                ))

            # 4B. Extended destination (early alight at TO)
            for ext in cands.get("extended_dest", []):
                pr = probe_results.get((frm, ext["code"], ext["probe_date"], q)) or {}
                t_hit = (pr.get("by_train") or {}).get(tnum)
                if not t_hit:
                    continue
                e = (t_hit.get("availability") or {}).get(c)
                if not e:
                    continue
                e_raw = str(e.get("raw_status") or "")
                rank = classify_status(str(e.get("status") or ""), e_raw)
                if not is_meaningful_improvement(base_rank, rank):
                    continue
                alt_fare = self._estimate_fare(
                    tnum, frm, ext["code"], c, q, ext["probe_date"], live_fare=int(e.get("total_fare") or 0)
                )
                _add_option(AlternateOption(
                    train_number=tnum, train_name=tname, cls_code=c, quota=q,
                    strategy="extended_dest", book_from=frm, book_to=ext["code"],
                    probe_date=ext["probe_date"],
                    status=format_pool_status(str(e.get("status") or ""), e_raw),
                    raw_status=e_raw, pool_tag=rank[2],
                    score_tier=rank[0], score_num=rank[1], base_status=base_st,
                    base_fare=base_fare, alt_fare=alt_fare,
                    fare_delta=(alt_fare - base_fare) if (alt_fare and base_fare) else 0,
                    extra_km=ext["extra_km"],
                    note=f"Book {frm}->{ext['code']} & alight early at {to} (no unused-leg refund)",
                ))

            # 4C. Same-train mid-route split (2 PNRs)
            for sp in cands.get("mid_split", []):
                pr1 = probe_results.get((frm, sp["code"], sp["leg1_date"], q)) or {}
                pr2 = probe_results.get((sp["code"], to, sp["leg2_date"], q)) or {}
                t1 = (pr1.get("by_train") or {}).get(tnum)
                t2 = (pr2.get("by_train") or {}).get(tnum)
                if not t1 or not t2:
                    continue
                e1 = (t1.get("availability") or {}).get(c)
                e2 = (t2.get("availability") or {}).get(c)
                if not e1 or not e2:
                    continue
                e1_raw = str(e1.get("raw_status") or "")
                e2_raw = str(e2.get("raw_status") or "")
                r1 = classify_status(str(e1.get("status") or ""), e1_raw)
                r2 = classify_status(str(e2.get("status") or ""), e2_raw)
                worst = max(r1, r2)
                if not is_meaningful_improvement(base_rank, worst):
                    continue
                f1 = self._estimate_fare(tnum, frm, sp["code"], c, q, sp["leg1_date"], int(e1.get("total_fare") or 0))
                f2 = self._estimate_fare(tnum, sp["code"], to, c, q, sp["leg2_date"], int(e2.get("total_fare") or 0))
                comb_fare = (f1 + f2) if (f1 and f2) else 0
                l1_s = format_pool_status(str(e1.get("status") or ""), e1_raw)
                l2_s = format_pool_status(str(e2.get("status") or ""), e2_raw)
                _add_option(AlternateOption(
                    train_number=tnum, train_name=tname, cls_code=c, quota=q,
                    strategy="mid_split", book_from=frm, book_to=to,
                    probe_date=sp["leg1_date"], status=f"{l1_s} + {l2_s}",
                    raw_status=f"{e1_raw} | {e2_raw}",
                    pool_tag=worst[2], score_tier=worst[0], score_num=worst[1],
                    base_status=base_st, base_fare=base_fare, alt_fare=comb_fare,
                    fare_delta=(comb_fare - base_fare) if (comb_fare and base_fare) else 0,
                    extra_km=0,
                    note=f"2 PNRs on same train; change berth at {sp['code']}",
                    split_hub=sp["code"], leg1_status=l1_s, leg2_status=l2_s,
                    leg2_date=sp["leg2_date"],
                ))

            # 4D. Same-train nearby stop in destination state
            for nd in cands.get("nearby_dest", []):
                pr = probe_results.get((frm, nd["code"], nd["probe_date"], q)) or {}
                t_hit = (pr.get("by_train") or {}).get(tnum)
                if not t_hit:
                    continue
                e = (t_hit.get("availability") or {}).get(c)
                if not e:
                    continue
                e_raw = str(e.get("raw_status") or "")
                rank = classify_status(str(e.get("status") or ""), e_raw)
                if not is_meaningful_improvement(base_rank, rank):
                    continue
                alt_fare = self._estimate_fare(
                    tnum, frm, nd["code"], c, q, nd["probe_date"], live_fare=int(e.get("total_fare") or 0)
                )
                hub_meta = self.stations.get(nd["code"])
                hub_lbl = f"{nd['code']} ({hub_meta.name})" if hub_meta else nd["code"]
                _add_option(AlternateOption(
                    train_number=tnum, train_name=tname, cls_code=c, quota=q,
                    strategy="nearby_dest", book_from=frm, book_to=nd["code"],
                    probe_date=nd["probe_date"],
                    status=format_pool_status(str(e.get("status") or ""), e_raw),
                    raw_status=e_raw, pool_tag=rank[2],
                    score_tier=rank[0], score_num=rank[1], base_status=base_st,
                    base_fare=base_fare, alt_fare=alt_fare,
                    fare_delta=(alt_fare - base_fare) if (alt_fare and base_fare) else 0,
                    extra_km=nd["extra_km"],
                    note=f"Same state hub {hub_lbl}, ~{nd['dist_from_dest_km']:.0f} km from {to}",
                    dist_from_dest_km=nd["dist_from_dest_km"],
                ))

        # 4E. Other trains serving nearby destination-state hubs (confirmed/RAC wins)
        direct_tnums = {str(t.get("train_number")) for t in direct_trains}
        for hub_code, dist_km in nearby_state_hubs:
            pr = probe_results.get((frm, hub_code, dt, q)) or {}
            hub_meta = self.stations.get(hub_code)
            hub_lbl = f"{hub_code} ({hub_meta.name})" if hub_meta else hub_code
            for t_alt in pr.get("trains") or []:
                tnum = str(t_alt.get("train_number") or "")
                if not tnum or tnum in direct_tnums:
                    continue
                avail_map = t_alt.get("availability") or {}
                classes = [cls_u] if cls_u else [c for c in (t_alt.get("classes") or []) if c != "GS"]
                for c in classes:
                    e = avail_map.get(c)
                    if not e:
                        continue
                    e_raw = str(e.get("raw_status") or "")
                    rank = classify_status(str(e.get("status") or ""), e_raw)
                    if rank[0] > 1:  # Only surface Confirmed or RAC on alternate trains
                        continue
                    alt_fare = self._estimate_fare(
                        tnum, frm, hub_code, c, q, dt, live_fare=int(e.get("total_fare") or 0)
                    )
                    _add_option(AlternateOption(
                        train_number=tnum, train_name=str(t_alt.get("train_name") or ""),
                        cls_code=c, quota=q, strategy="nearby_dest",
                        book_from=frm, book_to=hub_code, probe_date=dt,
                        status=format_pool_status(str(e.get("status") or ""), e_raw),
                        raw_status=e_raw, pool_tag=rank[2],
                        score_tier=rank[0], score_num=rank[1],
                        base_status="NO DIRECT", base_fare=0, alt_fare=alt_fare,
                        fare_delta=0, extra_km=0,
                        note=f"Alt train to {hub_lbl} (~{dist_km:.0f} km from {to})",
                        dist_from_dest_km=dist_km,
                    ))

        # Rank: Confirmed -> RAC -> GNWL -> RLWL -> WL; then lowest fare delta / fare
        options.sort(key=lambda o: (
            o.score_tier,
            0 if o.boarding_eligible else 1,
            o.score_num,
            o.fare_delta if o.base_fare else o.alt_fare,
            o.train_number,
        ))

        return AlternateScanResult(
            from_station=frm,
            to_station=to,
            journey_date=dt,
            quota=q,
            cls_filter=cls_u,
            direct_trains=direct_trains,
            alternates=options,
            probes_run=total_probes,
            probes_failed=probes_failed,
            probe_log=probe_log,
        )