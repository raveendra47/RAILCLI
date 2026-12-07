import json
import re
import time
import random
import hashlib
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta
import requests
from bs4 import BeautifulSoup


def _iso_to_hhmm(iso_str: str | None) -> str:
    if not iso_str or "T" not in str(iso_str):
        return ""
    part = str(iso_str).split("T", 1)[1]
    return part[:5] if len(part) >= 5 else ""


_DAY_ORDER = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}


def _normalize_run_days(raw_days) -> tuple[list[str], str]:
    if not isinstance(raw_days, list) or not raw_days:
        return [], ""
    cleaned = []
    seen = set()
    for d in raw_days:
        key = str(d).strip().lower()[:3]
        if key in _DAY_ORDER and key not in seen:
            seen.add(key)
            cleaned.append(key)
    cleaned.sort(key=lambda x: _DAY_ORDER[x])
    pretty = [d.capitalize() for d in cleaned]
    count = len(pretty)
    if count == 7:
        freq = "Daily"
    elif count == 1:
        freq = "Weekly"
    elif count == 2:
        freq = "Bi-Weekly"
    elif count == 3:
        freq = "Tri-Weekly"
    elif count > 0:
        freq = f"{count} Days/Wk"
    else:
        freq = ""
    return pretty, freq


def _hhmm_sort_minutes(arr_str: str, dep_str: str) -> int:
    for cand in (arr_str, dep_str):
        if cand and ":" in cand:
            parts = cand.split(":", 1)
            try:
                return int(parts[0]) * 60 + int(parts[1][:2])
            except ValueError:
                continue
    return 9999


class StationLive:
    BASE = "https://railradar.in/station"
    ERAIL_BASE = "https://erail.in/station-live"
    CATEGORIES = {"ORDINARY", "MAIL_EXPRESS", "SUPERFAST", "RAJDHANI", "SHATABDI",
                  "COMPOSITE", "SUBURBAN", "MEMU", "PASSENGER", "RAIL_MOTOR"}

    def __init__(self) -> None:
        self._session = None

    @property
    def session(self) -> requests.Session:
        if self._session is None:
            self._session = requests.Session()
        return self._session

    def _headers(self, station_code: str = ""):
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
            "Cache-Control": "no-cache",
            "DNT": "1",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Connection": "keep-alive",
        }
        if station_code:
            headers["Referer"] = f"{self.BASE}/{station_code.lower()}"
        return headers

    @staticmethod
    def _railradar_hours(window_hours: int) -> int:
        if window_hours <= 2:
            return 2
        if window_hours <= 4:
            return 4
        if window_hours <= 6:
            return 6
        return 8

    def get_station_status(self, station_code: str, window_hours: int = 6, _retry: bool = True) -> dict:
        station_code = station_code.upper().strip()
        now_utc = datetime.now(timezone.utc)
        rr_hours = self._railradar_hours(window_hours)
        url = f"{self.BASE}/{station_code.lower()}?hours={rr_hours}"

        try:
            r = self.session.get(url, headers=self._headers(station_code), timeout=30)
        except requests.RequestException as exc:
            return {"error": f"Station live request failed: {exc}"}

        if r.status_code == 404:
            return {"error": f"Station code '{station_code}' not found on railradar.in"}
        if r.status_code != 200:
            return {"error": f"railradar.in returned HTTP {r.status_code}"}

        result = self._parse_railradar_response(r.text, station_code)
        if result.get("error") and _retry:
            self._session = None
            time.sleep(0.5)
            return self.get_station_status(station_code, window_hours, _retry=False)

        result["window_hours"] = rr_hours
        result["requested_window_hours"] = window_hours
        result["fetch_time"] = r.headers.get("Date", now_utc.strftime("%a, %d %b %Y %H:%M:%S GMT"))
        result["next_refresh"] = ""
        return result

    def _parse_railradar_response(self, html: str, station_code: str) -> dict:
        soup = BeautifulSoup(html, "lxml")
        chunks = []
        for sc in soup.find_all("script"):
            txt = sc.string or ""
            if "self.__next_f.push([1," in txt:
                raw = txt[txt.find("[1,") + 3 : txt.rfind("])")]
                try:
                    chunks.append(json.loads(raw))
                except Exception:
                    continue
        big = "".join(chunks)

        win_match = re.search(r'"window"\s*:\s*\{\s*"from"\s*:', big)
        lb_start = -1
        if win_match:
            stn_match = None
            for m_stn in re.finditer(r'\{\s*"station"\s*:', big[:win_match.start()]):
                stn_match = m_stn
            if stn_match:
                lb_start = stn_match.start()
        if lb_start < 0:
            return {"station_code": station_code, "station_name": "", "trains": [], "error": "Unable to parse RailRadar station payload."}

        try:
            live_board, _ = json.JSONDecoder().raw_decode(big, lb_start)
        except Exception as exc:
            return {"station_code": station_code, "station_name": "", "trains": [], "error": f"RailRadar JSON decode failed: {exc}"}

        stn_meta = live_board.get("station") or {}
        station_name = self._sanitize(stn_meta.get("name") or stn_meta.get("city") or "")

        trains = []
        for entry in live_board.get("trains") or []:
            tr = entry.get("train") or {}
            st = entry.get("stop") or {}
            lv = entry.get("live") or {}

            train_number = str(tr.get("number") or "").strip()
            if not train_number:
                continue
            train_name = self._sanitize(tr.get("name") or "")
            category = self._sanitize(tr.get("type") or "")

            src_raw = tr.get("source")
            dst_raw = tr.get("destination")
            origin = src_raw.get("name") or src_raw.get("code") or "" if isinstance(src_raw, dict) else str(src_raw or "")
            destination = dst_raw.get("name") or dst_raw.get("code") or "" if isinstance(dst_raw, dict) else str(dst_raw or "")

            pf_raw = str(st.get("platform") or "").strip()
            platform = f"PF{pf_raw}" if pf_raw and pf_raw not in {"-", "\u2013", "\u2014"} else ""

            arr_raw = str(st.get("arrival") or "").strip()
            dep_raw = str(st.get("departure") or "").strip()
            src_code = (src_raw.get("code") if isinstance(src_raw, dict) else str(src_raw or "")).upper()
            dst_code = (dst_raw.get("code") if isinstance(dst_raw, dict) else str(dst_raw or "")).upper()

            arr_time = "SRC" if (not arr_raw or arr_raw == "-" or src_code == station_code) else arr_raw
            dep_time = "DSTN" if (not dep_raw or dep_raw == "-" or dst_code == station_code) else dep_raw

            delay_min = int(lv.get("delayMinutes") or 0)
            exp_arr = _iso_to_hhmm(lv.get("expectedArrivalTime"))
            exp_dep = _iso_to_hhmm(lv.get("expectedDepartureTime"))
            live_type = str(lv.get("type") or "").lower()

            if live_type == "cancelled":
                overall = "cancelled"
            elif delay_min > 0:
                overall = "late"
            elif arr_time == "SRC":
                overall = "departed"
            elif dep_time == "DSTN":
                overall = "arrived"
            else:
                overall = "on_time"

            run_days, freq = _normalize_run_days(tr.get("runDays"))
            trains.append({
                "train_number": train_number,
                "train_name": train_name,
                "category": category,
                "origin": self._sanitize(origin),
                "destination": self._sanitize(destination),
                "platform": self._sanitize(platform),
                "scheduled_arrival": arr_time,
                "scheduled_departure": dep_time,
                "actual_arrival": exp_arr if arr_time != "SRC" else "SRC",
                "actual_departure": exp_dep if dep_time != "DSTN" else "DSTN",
                "delay_arrival_min": delay_min if arr_time != "SRC" else 0,
                "delay_departure_min": delay_min if dep_time != "DSTN" else 0,
                "live_type": live_type,
                "run_days": run_days,
                "frequency": freq,
                "status": overall,
                "source": "railradar",
            })

        daily_schedule = []
        fbd_match = re.search(r'"fullBoardData"\s*:\s*', big)
        if fbd_match:
            try:
                full_board, _ = json.JSONDecoder().raw_decode(big, fbd_match.end())
                for entry in (full_board or {}).get("trains") or []:
                    tr = entry.get("train") or {}
                    st = entry.get("stop") or {}
                    if str(st.get("stopType") or "").lower() == "pass":
                        continue
                    train_number = str(tr.get("number") or "").strip()
                    if not train_number:
                        continue
                    src_raw = tr.get("source")
                    dst_raw = tr.get("destination")
                    origin = src_raw.get("name") or src_raw.get("code") or "" if isinstance(src_raw, dict) else str(src_raw or "")
                    destination = dst_raw.get("name") or dst_raw.get("code") or "" if isinstance(dst_raw, dict) else str(dst_raw or "")
                    arr_raw = str(st.get("arrival") or "").strip()
                    dep_raw = str(st.get("departure") or "").strip()
                    arr_val = arr_raw if arr_raw else "-"
                    dep_val = dep_raw if dep_raw else "-"
                    run_days, freq = _normalize_run_days(tr.get("runDays"))
                    daily_schedule.append({
                        "train_number": train_number,
                        "train_name": self._sanitize(tr.get("name") or ""),
                        "category": self._sanitize(tr.get("type") or ""),
                        "origin": self._sanitize(origin),
                        "destination": self._sanitize(destination),
                        "arrival": arr_val,
                        "departure": dep_val,
                        "day": str(st.get("arrivalDay") or st.get("day") or "1"),
                        "stop_index": st.get("sequence") or "",
                        "distance_km": st.get("distance") or 0,
                        "run_days": run_days,
                        "frequency": freq,
                    })
                daily_schedule.sort(
                    key=lambda row: (_hhmm_sort_minutes(row["arrival"], row["departure"]), row["train_number"])
                )
            except Exception:
                daily_schedule = []

        return {
            "station_code": station_code,
            "station_name": station_name,
            "trains": trains,
            "daily_schedule": daily_schedule,
            "railradar_window": live_board.get("window") or {},
        }

    def _parse_response(self, html, station_code):
        soup = BeautifulSoup(html, "lxml")

        ts_name = soup.select_one("#divPageContent .sl-head .ts-name")
        h1 = soup.find("h1", id="masterH1")
        if ts_name:
            station_name = ts_name.get_text(" ", strip=True)
        elif h1:
            h1_text = h1.get_text(strip=True)
            station_name = re.sub(r"\s*Station Live Status\s*(?:\([^)]*\))?\s*$", "", h1_text)
        else:
            station_name = ""

        sl_rows = soup.select("#divPageContent .sl-list a.sl-row")
        if sl_rows:
            trains = self._parse_card_rows(sl_rows)
            return {"station_code": station_code, "station_name": station_name, "trains": trains}

        table = soup.select_one("#divPageContent table.StationLive")
        if not table:
            return {"station_code": station_code, "station_name": station_name, "trains": []}

        trains = self._parse_legacy_table(table)
        return {"station_code": station_code, "station_name": station_name, "trains": trains}

    def _parse_card_rows(self, sl_rows):
        trains = []
        for row in sl_rows:
            row_classes = set(row.get("class") or [])
            no_el = row.select_one(".sl-name .sl-no")
            if not no_el:
                continue
            train_number = no_el.get_text(strip=True)

            name_div = row.select_one(".sl-name")
            train_name = ""
            category = ""
            if name_div:
                full = name_div.get_text(" ", strip=True)
                train_name = full.replace(train_number, "", 1).strip()
                for cls in (name_div.get("class") or []):
                    if cls in self.CATEGORIES:
                        category = cls
                        break

            route_el = row.select_one(".sl-route")
            origin = ""
            destination = ""
            if route_el:
                route_txt = route_el.get_text(" ", strip=True)
                if "\u2192" in route_txt:
                    parts = route_txt.split("\u2192", 1)
                    origin = parts[0].strip()
                    destination = parts[1].strip()

            pf_el = row.select_one(".sl-pf b")
            pf_raw = pf_el.get_text(strip=True) if pf_el else ""
            platform = ""
            if pf_raw and pf_raw not in {"-", "\u2013", "\u2014"}:
                platform = f"PF{pf_raw}"

            time_el = row.select_one(".sl-time b")
            main_time = time_el.get_text(strip=True) if time_el else ""

            st_el = row.select_one(".sl-meta .sl-st")
            st_text = st_el.get_text(" ", strip=True) if st_el else ""
            delay_min = self._parse_delay(st_text)

            meta_extra = ""
            for sp in row.select(".sl-meta span"):
                if "sl-st" not in (sp.get("class") or []):
                    meta_extra = sp.get_text(" ", strip=True)
                    if meta_extra:
                        break

            arr_time = ""
            dep_time = ""
            m_arr = re.search(r"Arr\s+(\d{1,2}:\d{2})", meta_extra, re.IGNORECASE)
            m_dep = re.search(r"Dep\s+(\d{1,2}:\d{2})", meta_extra, re.IGNORECASE)
            if m_arr or m_dep:
                arr_time = m_arr.group(1) if m_arr else ""
                dep_time = m_dep.group(1) if m_dep else ""
            elif "starts here" in meta_extra.lower() or ("sl-dep" in row_classes and "sl-arr" not in row_classes):
                arr_time = "SRC"
                dep_time = main_time
            elif "ends here" in meta_extra.lower() or ("sl-arr" in row_classes and "sl-dep" not in row_classes):
                arr_time = main_time
                dep_time = "DSTN"
            else:
                arr_time = main_time
                dep_time = main_time

            if "sl-can" in row_classes or "cancel" in st_text.lower():
                overall = "cancelled"
            elif "sl-late" in row_classes or delay_min > 0:
                overall = "late"
            elif arr_time == "SRC":
                overall = "departed"
            elif dep_time == "DSTN":
                overall = "arrived"
            else:
                overall = "on_time"

            trains.append({
                "train_number": train_number,
                "train_name": self._sanitize(train_name),
                "category": category,
                "origin": self._sanitize(origin),
                "destination": self._sanitize(destination),
                "platform": self._sanitize(platform),
                "scheduled_arrival": arr_time,
                "scheduled_departure": dep_time,
                "delay_arrival_min": delay_min,
                "delay_departure_min": delay_min if overall == "late" and dep_time != "DSTN" else 0,
                "status": overall,
            })
        return trains

    def _parse_legacy_table(self, table):
        trains = []
        rows = table.find_all("tr")[1:]
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 3:
                continue

            info_cell = cells[0]
            arr_cell = cells[1]
            dep_cell = cells[2]

            train_no_span = info_cell.find("span", class_="TrainNo")
            if not train_no_span:
                continue
            train_number = train_no_span.get_text(strip=True)

            name_div = info_cell.find("div", class_=re.compile(r"\bname\b"))
            train_name = ""
            category = ""
            if name_div:
                full = name_div.get_text(" ", strip=True)
                tn = train_no_span.get_text(strip=True)
                train_name = full.replace(tn, "", 1).strip()
                for cls in (name_div.get("class") or []):
                    if cls in self.CATEGORIES:
                        category = cls
                        break

            route_div = info_cell.find("div", class_="font80")
            origin = ""
            destination = ""
            platform = ""
            if route_div:
                raw = route_div.get_text(" ", strip=True)
                clean = re.sub(r"\s*PF-[\d/]*\s*$", "", raw).strip()
                if "\u2192" in clean:
                    parts = clean.split("\u2192")
                    origin = parts[0].strip()
                    destination = parts[1].strip() if len(parts) > 1 else ""
                fr_el = route_div.find("div", class_="fr")
                if fr_el:
                    platform = fr_el.get_text(strip=True)

            origin = self._sanitize(origin)
            destination = self._sanitize(destination)
            platform = self._sanitize(platform)
            train_name = self._sanitize(train_name)

            arr_style = arr_cell.get("style", "")
            raw_arr = arr_cell.get_text("\n", strip=True)
            arr_lines = raw_arr.split("\n")
            arr_time = arr_lines[0] if arr_lines else ""

            delay_span = arr_cell.find("span")
            delay_text = delay_span.get_text(strip=True) if delay_span else ""
            delay_min = self._parse_delay(delay_text)

            dep_style = dep_cell.get("style", "")
            raw_dep = dep_cell.get_text(strip=True)

            arr_status = self._detect_status(arr_style, arr_time)
            dep_status = self._detect_status(dep_style, raw_dep)

            if arr_time == "SRC":
                overall = "departed"
            elif raw_dep == "DSTN":
                overall = "arrived"
            elif arr_status == "late" or dep_status == "late":
                overall = "late"
            else:
                overall = "on_time"

            trains.append({
                "train_number": train_number, "train_name": train_name, "category": category,
                "origin": origin, "destination": destination, "platform": platform,
                "scheduled_arrival": arr_time, "scheduled_departure": raw_dep,
                "delay_arrival_min": delay_min, "delay_departure_min": 0, "status": overall,
            })

        return trains

    @staticmethod
    def _parse_delay(text):
        if not text:
            return 0
        m = re.search(r"(?:(\d+)\s*h)?\s*(\d+)\s*m", text, re.IGNORECASE)
        if m:
            total = 0
            if m.group(1):
                total += int(m.group(1)) * 60
            total += int(m.group(2))
            return total
        return 0

    @staticmethod # FIXED: "@staticmet hod"
    def _sanitize(text):
        result = []
        for c in text:
            if ord(c) < 128:
                result.append(c)
            elif c == "\u2192":
                result.append("-")
            elif c == "\xa0":
                result.append(" ")
            else:
                result.append("")
        # FIXED: Join with "", not " "
        return "".join(result)

    @staticmethod
    def _detect_status(style, value):
        return "late" if "color:red" in style else "on_time"

    @staticmethod
    def _filter_by_window(trains, window_hours):
        now = datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)
        now_min = now.hour * 60 + now.minute
        window_min = window_hours * 60 # FIXED: "win dow_min"
        filtered = []
        for t in trains:
            arr = t.get("scheduled_arrival", "")
            dep = t.get("scheduled_departure", "")
            if arr == "SRC":
                ref = dep
            elif dep == "DSTN":
                ref = arr
            else:
                ref = dep or arr
            if not ref or ":" not in ref:
                filtered.append(t)
                continue
            try:
                parts = ref.split(":")
                tm = int(parts[0]) * 60 + int(parts[1])
            except (ValueError, IndexError):
                filtered.append(t)
                continue
            diff = tm - now_min
            if diff < 0:
                if diff >= -30:
                    filtered.append(t)
                    continue
                diff += 1440
            if diff <= window_min:
                filtered.append(t)
        return filtered

