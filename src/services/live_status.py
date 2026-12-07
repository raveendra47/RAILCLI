import cloudscraper
import re
import json
import time
from datetime import datetime, date, timedelta
import requests


class LiveStatus:
    BASE = "https://www.railyatri.in/live-train-status"

    def __init__(self) -> None:
        self._scraper = None

    @property
    def scraper(self):
        if self._scraper is None:
            self._scraper = cloudscraper.create_scraper(
                browser={"browser": "chrome", "platform": "windows", "desktop": True}
            )
            self._scraper.headers.update({
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
                "DNT": "1",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
            })
        return self._scraper

    def get_status(self, train_no: str, jdate: str | None = None, start_day: int = 0) -> dict:
        if jdate is not None and start_day == 0:
            try:
                journey = datetime.strptime(str(jdate), "%Y-%m-%d").date()
                today = datetime.now().date()
                delta = (today - journey).days
                if delta >= 0:
                    start_day = delta
            except ValueError:
                pass
        url = f"{self.BASE}/{train_no}?start_day={start_day}&start_date={start_day}&_={int(time.time())}"
        try:
            r = self.scraper.get(url, timeout=30)
        except requests.RequestException as exc:
            return {"error": f"Live status request failed: {exc}"}
        if r.status_code == 404:
            return {"error": f"Train {train_no} not found on RailYatri"}
        if r.status_code != 200:
            return {"error": f"RailYatri returned HTTP {r.status_code}"}
        return self._parse_response(r.text)

    def _parse_response(self, html: str) -> dict:
        m = re.search(
            r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
            html, re.DOTALL
        )
        if not m:
            return {"error": "No SSR data found in RailYatri response"}
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            return {"error": "Failed to parse SSR JSON data"}

        page_props = data.get("props", {}).get("pageProps", {})
        lts_raw = page_props.get("ltsData", {})
        lts = lts_raw if isinstance(lts_raw, dict) else {}
        tt_data = page_props.get("timeTableData", [])

        if not lts or not lts.get("train_name"):
            tt_name = tt_data[0].get("train_name", "") if tt_data else ""
            err = {
                "error": "No live tracking data available for this train at this time",
                "train_name": tt_name,
                "train_number": str(page_props.get("trainNumber", "")),
                "date": str(page_props.get("trainStartDate", "")),
            }
            return err

        train_start = lts.get("train_start_date", "")

        schedule = {}
        for entry in tt_data:
            for stn in entry.get("route", []):
                code = stn.get("station_code", "")
                schedule[code] = {
                    "name": stn.get("station_name", ""),
                    "sta": self._min_to_time(stn.get("sta")),
                    "std": self._min_to_time(stn.get("std_min")),
                    "platform": str(stn.get("platform_number", "") or ""),
                    "distance": self._to_km(stn.get("distance_from_source")),
                    "day": stn.get("day", 1),
                    "halt": stn.get("halt", 0),
                    "stop": stn.get("stop", False),
                }

        source_code = lts.get("source", "")
        dest_code = lts.get("destination", "")
        current_code = lts.get("current_station_code", "")
        at_src = lts.get("at_src", False)
        at_dstn = lts.get("at_dstn", False)

        has_live = bool(lts.get("previous_stations") or lts.get("upcoming_stations"))

        seen_codes = set()
        raw_stations = []
        for stn in lts.get("previous_stations", []):
            code = stn.get("station_code", "")
            if code and code not in seen_codes:
                seen_codes.add(code)
                raw_stations.append((stn, "previous"))

        if not at_src and not at_dstn and current_code and current_code not in seen_codes:
            seen_codes.add(current_code)
            sch_name = schedule.get(current_code, {}).get("name", "")
            raw_name = lts.get("current_station_name", "")
            current_stn = {
                "station_code": current_code,
                "station_name": self._clean_name(sch_name or raw_name),
                "sta": lts.get("cur_stn_sta", ""),
                "std": lts.get("cur_stn_std", ""),
                "eta": lts.get("eta", ""),
                "etd": lts.get("etd", ""),
                "arrival_delay": lts.get("delay", 0),
                "departure_delay": lts.get("delay", 0),
                "platform_number": lts.get("platform_number", ""),
                "halt": lts.get("halt", 0),
                "distance_from_source": self._to_km(lts.get("distance_from_source")),
                "a_day": lts.get("a_day", 0),
            }
            raw_stations.append((current_stn, "current"))

        for stn in lts.get("upcoming_stations", []):
            code = stn.get("station_code", "")
            if code and code not in seen_codes:
                seen_codes.add(code)
                raw_stations.append((stn, "upcoming"))

        if not has_live and tt_data:
            raw_stations = self._build_stations_from_schedule(
                tt_data, schedule, source_code, dest_code, lts
            )

        if not raw_stations or raw_stations[0][0].get("station_code") != source_code:
            src_sch = schedule.get(source_code, {})
            src_name = self._clean_name(src_sch.get("name", "") or lts.get("source_stn_name", "") or source_code)
            source_entry = {
                "station_code": source_code,
                "station_name": src_name,
                "sta": src_sch.get("sta", ""),
                "std": src_sch.get("std", ""),
                "eta": "SRC",
                "etd": src_sch.get("std", ""),
                "arrival_delay": 0,
                "departure_delay": 0,
                "platform_number": src_sch.get("platform", ""),
                "halt": 0,
                "distance_from_source": 0,
                "a_day": 0,
            }
            raw_stations.insert(0, (source_entry, "current" if at_src else "previous"))

        if not raw_stations or raw_stations[-1][0].get("station_code") != dest_code:
            dst_sch = schedule.get(dest_code, {})
            dst_name = self._clean_name(dst_sch.get("name", "") or lts.get("dest_stn_name", "") or dest_code)
            dest_entry = {
                "station_code": dest_code,
                "station_name": dst_name,
                "sta": dst_sch.get("sta", ""),
                "std": dst_sch.get("std", ""),
                "eta": dst_sch.get("sta", ""),
                "etd": "DSTN",
                "arrival_delay": 0,
                "departure_delay": 0,
                "platform_number": dst_sch.get("platform", ""),
                "halt": dst_sch.get("halt", 0),
                "distance_from_source": dst_sch.get("distance", 0),
                "a_day": dst_sch.get("day", 0),
            }
            raw_stations.append((dest_entry, "upcoming" if not at_dstn else "previous"))

        stations = []
        for i, (stn_data, category) in enumerate(raw_stations):
            code = stn_data.get("station_code", "")
            sch = schedule.get(code, {})
            is_first = (i == 0)
            is_last = (i == len(raw_stations) - 1)

            sta = stn_data.get("sta", "") or sch.get("sta", "")
            std = stn_data.get("std", "") or sch.get("std", "")
            eta = stn_data.get("eta", "") or ""
            etd = stn_data.get("etd", "") or ""

            if is_first:
                actual_arrival = "SRC"
                actual_departure = etd or std
            elif is_last:
                actual_arrival = eta or sta
                actual_departure = "DSTN"
            elif category in ("previous", "current"):
                actual_arrival = eta
                actual_departure = etd
            else:
                actual_arrival = ""
                actual_departure = ""

            delay_arrival = stn_data.get("arrival_delay", 0) or 0
            delay_departure = stn_data.get("departure_delay", 0) or 0

            status = self._build_status(
                category, is_first, is_last, actual_arrival, actual_departure,
                delay_arrival, delay_departure
            )

            platform = str(stn_data.get("platform_number", "") or sch.get("platform", ""))
            if platform and not platform.startswith("PF "):
                platform = f"PF {platform}"

            distance = self._to_km(stn_data.get("distance_from_source")) or sch.get("distance", 0)
            day = stn_data.get("a_day", 0) or sch.get("day", 1)

            stations.append({
                "station_code": code,
                "station_name": self._clean_name(sch.get("name", "") or stn_data.get("station_name", "")),
                "platform": platform,
                "scheduled_arrival": sta,
                "scheduled_departure": std,
                "actual_arrival": actual_arrival,
                "actual_departure": actual_departure,
                "delay_arrival": delay_arrival,
                "delay_departure": delay_departure,
                "distance_km": distance,
                "status": status,
                "day": day,
            })

        train_status = self._detect_status(lts, at_src, at_dstn)
        src_name = (lts.get("source_stn_name") or "").split("(")[0].strip() or source_code
        dst_name = (lts.get("dest_stn_name") or "").split("(")[0].strip() or dest_code
        route = f"{src_name} - {dst_name}"

        return {
            "train_number": lts.get("train_number", ""),
            "train_name": lts.get("train_name", ""),
            "date": train_start,
            "train_status": train_status,
            "route": route,
            "current_station_code": current_code,
            "stations": stations,
        }

    def _build_stations_from_schedule(self, tt_data, schedule,
                                       source_code, dest_code, lts):
        if not tt_data or not isinstance(tt_data[0], dict):
            return []
        stations = []
        seen = set()
        route = tt_data[0].get("route", [])
        for stn in route:
            code = stn.get("station_code", "")
            if not code or code in seen:
                continue
            if not stn.get("stop", False):
                continue
            seen.add(code)
            sch = schedule.get(code, {})
            is_src = code == source_code
            is_dst = code == dest_code
            category = "current" if is_src else "upcoming"
            entry = {
                "station_code": code,
                "station_name": self._clean_name(stn.get("station_name", "")),
                "sta": sch.get("sta", ""),
                "std": sch.get("std", ""),
                "eta": "SRC" if is_src else "",
                "etd": sch.get("std", "") if is_src else ("DSTN" if is_dst else ""),
                "arrival_delay": 0,
                "departure_delay": 0,
                "platform_number": sch.get("platform", ""),
                "halt": stn.get("halt", 0),
                "distance_from_source": sch.get("distance", 0),
                "a_day": sch.get("day", 1),
                "stop": True,
            }
            stations.append((entry, category))
        return stations

    def _build_status(self, category, is_first, is_last, actual_arrival,
                      actual_departure, delay_arrival, delay_departure):
        if is_first:
            txt = f"Departed at {actual_departure}" if actual_departure else "Source station"
            if delay_departure:
                txt += f" (Late by {delay_departure} min)"
            return txt
        if is_last:
            txt = f"Arrived at {actual_arrival}" if actual_arrival else "Destination station"
            if delay_arrival:
                txt += f" (Late by {delay_arrival} min)"
            return txt
        if category == "previous":
            parts = []
            if actual_departure:
                parts.append(f"Departed at {actual_departure}")
            elif actual_arrival:
                parts.append(f"Arrived at {actual_arrival}")
            if delay_arrival and not actual_departure:
                parts.append(f"(Late by {delay_arrival} min)")
            return " ".join(parts)
        if category == "current":
            if actual_departure:
                txt = f"Departed at {actual_departure}"
                if delay_departure:
                    txt += f" (Late by {delay_departure} min)"
                return txt
            if actual_arrival:
                txt = f"Arrived at {actual_arrival}"
                if delay_arrival:
                    txt += f" (Late by {delay_arrival} min)"
                return txt
            return "Reached"
        if delay_arrival:
            return f"Delayed by {delay_arrival} min"
        return "On Time"

    def _detect_status(self, lts, at_src, at_dstn):
        if at_src:
            return "yet_to_start"
        if at_dstn:
            return "reached_destination"
        code = lts.get("status", "")
        if code in ("D", "R"):
            return "running"
        if code == "C":
            return "cancelled"
        if code == "T":
            return "terminated"
        return "running"

    def _normalize_date(self, d):
        if isinstance(d, date):
            return d.strftime("%Y-%m-%d")
        d = d.strip()
        for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(d, fmt).strftime("%Y-%m-%d")
            except ValueError:
                continue
        return d

    @staticmethod
    def _clean_name(name):
        if not name:
            return ""
        name = name.split("(")[0].strip()
        name = name.rstrip("~'\u2018\u2019\u201c\u201d\u02bc")
        return name

    @staticmethod
    def _to_km(val):
        if val is None:
            return 0
        try:
            return int(float(str(val)))
        except (ValueError, TypeError):
            return 0

    @staticmethod
    def _min_to_time(mins):
        if mins is None or mins == 0:
            return ""
        try:
            mins = int(mins)
            h = mins // 60
            m = mins % 60
            return f"{h:02d}:{m:02d}"
        except (ValueError, TypeError):
            return ""
