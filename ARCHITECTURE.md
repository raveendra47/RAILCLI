# RAILCLI Architecture

```
python main.py          # Interactive menu
python main.py <cmd> …  # CLI mode (JSON output)
```

## Layout

```
main.py
  ├── CLI mode (sys.argv >= 2)
  │     fare cancel refund status station trains
  │       │     │      │      │      │       │
  │       └──┬──┘      │      │      │       │
  │          │         │      │      │       │
  │    ┌─────┴──────┐  │      │      │       │
  │    │  Services  │  │      │      │       │
  │    │ (business  │  │      │      │       │
  │    │  logic)    │  │      │      │       │
  │    └─────┬──────┘  │      │      │       │
  │          │         │      │      │       │
  │    ┌─────┴──────┐  │      │      │       │
  │    │  Display   │  │      │      │       │
  │    │ (rich/ANSI)│  │      │      │       │
  │    └────────────┘  │      │      │       │
  │                    │      │      │       │
  │              External APIs   │      │     │
  │         (RailYatri / erail)  │      │     │
  └────────────────────┴──────┴──────┴───────┘
```

---

## Entry Point — `main.py`

Two dispatch paths:

| Invocation | Mode | Output |
|---|---|---|
| `python main.py fare <train> …` | CLI | `json.dumps()` |
| `python main.py` (no args) | Interactive | `rich` Panels / TUI |

Interactive runs a `while True` loop: the custom `_run_launcher()` prompt_toolkit screen (module menu, recent/saved pane, alert-channel toggles, Ctrl+K command palette) chooses a module → `interactive_*()` → `pause_prompt()` → loop. Modules can also jump to each other (e.g. PNR ticket → Coach Position → Live Train Status) via pending actions.

---

## Layer 1: CLI (`src/cli/`)

Each CLI function receives `sys.argv[2:]`, validates via `src/services/validators.py`, calls a service, and prints JSON.

| Function | CLI Signature | Service Called |
|---|---|---|
| `cli_fare(args)` | `python main.py fare <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [pmode] [adults] [children]` | `FareCalculator.calculate_fare()` |
| `cli_cancel(args)` | `python main.py cancel <base_fare> <class> <hours> [quota] [status]` | `CancellationCalculator.calc_cancellation()` |
| `cli_refund(args)` | `python main.py refund <train> <from> <to> <class> [quota] [payment] [gateway] [peak] [date] [hours] [status] [pax] [pmode]` | `FareCalculator` + `CancellationCalculator` |
| `cli_status(args)` | `python main.py status <train> [date]` | `LiveStatus.get_status()` |
| `cli_station(args)` | `python main.py station <code>` | `StationLive.get_station_status()` |
| `cli_trains(args)` | `python main.py trains <from> <to> [category] [--connections]` | `TrainsBetweenStations.find_trains()` (+ `find_connections()` with the flag) |
| `cli_peak(args)` | `python main.py peak <train>` | `FareCalculator.peak_lean_summary()` |
| `cli_pnr(args)` | `python main.py pnr <number> [--watch]` | `PNRLookup` + optional `watch_pnr()` |
| `cli_coach(args)` | `python main.py coach <train> [--station CODE] [--coach CODE] [--rake]` | `CoachPosition.get_coach_position()` |

Validators all return `(bool, value_or_error)` tuples. Errors print a message with usage hint and exit.

---

## Layer 2: Interactive (`src/interactive/`)

Uses `prompt_toolkit` (custom `rounded_menu`, `multi_column_select`, `_date_picker`, `_station_pair_prompt`) and `questionary` for standardized selectors.

| Function | Prompts | Widgets Used |
|---|---|---|
| `interactive_fare()` | Train, stations, class, quota, date, adults/children, peak, payment | `_station_pair_prompt`, `multi_column_select`, `_date_picker`, `_prompt_payment` |
| `interactive_refund()` | Train, stations, class, quota, date, status, hours, passengers | Same + `questionary.select` for status |
| `interactive_status()` | Train (5-digit), date (today/yesterday/day-before) | `questionary.select` |
| `interactive_station()` | Station code, time window (12/6/4/2h) | `questionary.select` |
| `interactive_trains()` | From/to station (autocomplete), date, quota | `_station_pair_prompt` (with `StationCompleter`), `_date_picker`, `_quota_dropdown` |
| `interactive_pnr()` | 10-digit PNR, optional watch (interval/trigger/channels) | `multi_column_select`, `questionary` |
| `interactive_coach()` | Train, optional station/coach highlight | `questionary.select`, date/station prompts |

`interactive_trains()` is the most complex: shows a table of matching trains, lets user pick one, then batch-fetches availability across classes × quotas via `ThreadPoolExecutor(5)` with `rich.progress` bar.

---

## Layer 3: Services (`src/services/`)

### FareCalculator (`fare.py`)

```python
class FareCalculator:
    def __init__(self, scrape_dir=None)

    # Lazy-loaded data
    @property categories       # categorized_trains.json
    @property cat_lookup       # train_number → category
    @property fare_rates       # fare_rates.json (16 tables)
    @property surcharges       # surcharges.json
    @property tatkal_rules     # tatkal_rules.json

    def get_fare_table(category, train_name, class_code) → str
    def get_base_fare(table_name, class_code, distance_km, peak_season=None) → int
    def calc_tatkal(base_fare, class_code, distance_km, quota) → int
    def calc_surcharges(class_code, category, payment_method="upi", gateway=None, payment_mode=None) → dict
    def calc_gst(base_fare, tatkal_charge, superfast_surcharge, reservation_fee, class_code) → int
    def calculate_fare(train, from_stn, to_stn, class_code, quota="GN",
                       payment_method="upi", gateway=None, peak_season=None,
                       journey_date=None, payment_mode=None) → dict
```

**`calculate_fare()` flow:**
1. Auto-detect peak season from `journey_date` if `peak_season` is `None`
2. `find_train()` → lookup category + route from timetable JSONs
3. `get_distance()` → km between stations from route
4. `get_fare_table()` → determine which of 16 fare tables to use (special routes: Vande Bharat → CC3/EC3 columns, Amrit Bharat → Amrit_Bharat table, etc.)
5. `get_base_fare()` → binary search on sorted distance slabs, handles `_Peak`/`_Lean` class variants
6. `calc_tatkal()` → percentage of base fare at min-distance slab, clamped to min/max per class
7. `calc_surcharges()` → reservation fee + superfast surcharge + convenience fee + PG charge (per-gateway percentage or flat)
8. `calc_gst()` → `ceil(5%)` on fare subtotal, `round(18%)` on convenience/PG fees
9. Returns dict with all components, per-adult + per-pax columns, and grand total

**Fare table routing (16 tables):**
```
Rajdhani → Rajdhani table (2A 1A have _Peak/_Lean)
Tejas_Rajdhani → Tejas_Rajdhani table
Duronto → Duronto table (shared classes match Rajdhani)
Shatabdi → Shatabdi_Vande table
Vande Bharat → Shatabdi_Vande table (CC→CC3, EC→EC3 columns)
Jan_Shatabdi → Jan_Shatabdi table
Mail/Express AC → Mail_Express_AC table
Mail/Express NonAC → Mail_Express_NonAC table
Ordinary → Ordinary_NonSuburban table
Humsafar → Humsafar table (SL, 3A only)
Mahamana → Mahamana table
Garib Rath → Garib_Rath table
Antyodaya → Antyodaya table
Amrit Bharat → Amrit_Bharat table
Namo Bharat RRTS → Namo_Bharat_RRTS table (per-km slabs)
Executive Anubhuti (EA) → Executive table
AC Vistadome (EV) → AC_Vistadome table
```

**Special train type detection** (by name substring within category):
- "AMRIT BHARAT" → Amrit_Bharat table
- "NAMO BHARAT" → Namo_Bharat_RRTS table
- "TEJAS" (in Rajdhani) → Tejas_Rajdhani table
- "ANTYODAYA" → Antyodaya table
- "MAHAMANA" → Mahamana table

### CancellationCalculator (`refund.py`)

```python
class CancellationCalculator:
    def calc_cancellation(base_fare, class_code, hours_before, quota="GN", status="confirmed") → dict
```

**Rules** (Mar 2026 Reform Express):
| Status | Hours ≥ 72 | Hours ≥ 24 | Hours ≥ 8 | Hours < 8 |
|---|---|---|---|---|
| Confirmed | flat only | max(flat, 25%) | max(flat, 50%) | full forfeit |
| RAC/WL | min(60, base_fare) clerkage | same | same | same |
| Premium Tatkal | full forfeit | full forfeit | full forfeit | full forfeit |

### LiveStatus (`live_status.py`)

```python
class LiveStatus:
    BASE = "https://www.railyatri.in/live-train-status"

    def get_status(train_no, jdate=None, start_day=0) → dict
    def _parse_response(html) → dict
    def _build_stations_from_schedule(tt_data, schedule, source, dest, lts) → list
```

**Flow:**
1. `cloudscraper` GET to RailYatri SSR page (bypasses Cloudflare)
2. Extract `<script id="__NEXT_DATA__" type="application/json">` JSON
3. Parse `ltsData` (live tracking: `previous_stations`, `current_station_code`, `upcoming_stations`, delays)
4. Parse `timeTableData` (full schedule with all route entries)
5. If live data exists: merge prev/current/upcoming into unified station list with delays
6. If no live data (`at_src=True`): build full station list from timetable `route[]` filtered to `stop=True`
7. Return `{train_number, train_name, date, train_status, route, current_station_code, stations[]}`

Each station: `{station_code, station_name, platform, scheduled_arrival/departure, actual_arrival/departure, delay_arrival/departure (min), distance_km, status, day}`.

### StationLive (`station_live.py`)

```python
class StationLive:
    BASE = "https://erail.in/station-live"

    def get_station_status(station_code, window_hours=12, _retry=True) → dict
```

**Flow:**
1. `requests.Session().get()` with MD5 nonce for cache busting
2. Parse HTML with BeautifulSoup + **`lxml` parser** (required — erail.in omits `</td>` closing tags)
3. Extract table rows: train number, name, category, origin/destination, platform, scheduled/actual times, delay from inline `style="color:red"`
4. Return `{station_code, station_name, trains[]}` with per-train delay in minutes

### TrainsBetweenStations (`train_between.py`)

```python
class TrainsBetweenStations:
    def find_trains(from_station, to_station, category=None) → list[dict]   # incl. run_days
    def find_connections(from_station, to_station, category=None) → list[dict]
```

**Flow:** Scans all 13 timetable JSONs (or a specific category) for trains where `from_stn` appears before `to_stn` in the route. Computes distance, duration (`Xh Ym`), parses times. Sorts: Rajdhani first, Passenger/Local last, then by train number. Zero network calls. `find_connections` ports the web one-change finder (≥25m buffer, ≤12h layover, real-halt hubs on both legs, one card per train pair). `run_days` comes from `scripts/backfill_run_days.py` (RailRadar train API).

Also provides `StationCompleter` (`prompt_toolkit.Completer`) for autocomplete in station pair prompts.

### SeatAvailability (`seat_availability.py`)

```python
class SeatAvailability:
    def get_availability(train_no, date_str, from_stn, to_stn, class_code, quota="GN") → dict
    def get_multi_quota(train_no, date_str, from_stn, to_stn, class_code, quotas=None) → list[dict]
    def get_all_classes(train_no, date_str, from_stn, to_stn, classes, quotas=None) → dict
```

**Flow:**
1. GET `https://sa.railyatri.in/api/v3/seat/availability/{train}/{date}/{from}/{to}/{class}/{quota}.json?device_type_id=6&user_id=-2345434`
2. Parse 6 consecutive dates with status/fare per date
3. Normalize status via `_shortform()`: `AVAILABLE-42` → `AVBL 42`, `GNWL137/WL65` → `WL 65`

Valid seat quotas: `GN`, `TQ`, `LD`, `SS`, `PH`, `DP`. The fare calculator uses a different set (`GN`, `TATKAL`, `PREMIUM_TATKAL`). `/api/availability` accepts `TATKAL` as an alias of `TQ` and rejects `PREMIUM_TATKAL`. `class=ALL` calls `get_all_classes(..., quotas=[code])` and unwraps the single-quota list so each class is one availability object.

`GET /api/fare` adds `peak_lean` when any class on the train has peak/lean slabs. That object is the same mid-route sample `peak` prints: class, fare table, peak fare, lean fare.

### PNRLookup (`pnr_lookup.py`)

```python
class PNRLookup:
    def get_pnr_data(pnr) → dict   # ConfirmTKT ctpro/mweb, GET /api/v1/pnr fallback
```

Parses the ConfirmTKT node (`_parse_confirmtkt_node`): train, stations (`"CODE | Name"`), journey date, class/quota, chart-prepared flag, departure/arrival times and dates, fare, expected platform, and per-passenger booking/current status (`norm_status`/`norm_kind`: CNF/RAC/WL/CAN), coach/berth + berth code (stripped for WL, berth stripped for RAC), and WL/RAC confirmation predictions. Missing times/dates are enriched from the static timetable (`_enrich_route_times`). Shared helpers (`overall_status`, `chart_sub_text`, `format_inr`) feed both the CLI panel and the interactive PNR screen. `pnr_alert.py` adds watching: transition detection (`find_transitions`, triggers `rac_to_cnf`/`to_cnf`/`any_change`) with console/Telegram/email notifiers and persisted state.

### CoachPosition (`coach_position.py`)

```python
class CoachPosition:
    def get_coach_position(train_no, station_code="") → dict
```

Fetches RailRadar's keyless coaches backend and normalizes the rake (`kind_for`, `detect_rake_profile`: standard/push-pull/vande-bharat aero ends, front/rear locos). Per-station formations flip at reversal stations (`select_formation`). Used by `cli_coach`, `interactive_coach`, and the `--coach` flag on live status (highlight your coach, optionally with platform-layout rendering from `platform_layout.py`).

---

## Layer 4: Display (`src/display/`)

All output via `_rich_console` (a `rich.console.Console(file=sys.__stdout__, force_terminal=True)`).

| Function | Output |
|---|---|
| `print_fare_result()` | `rich.Panel` with two inner tables: header (train/class/route/quota/mode) + data (base→total with ₹ prefixes, GST breakdown). Per-adult + per-pax columns. |
| `print_refund_result()` | `rich.Panel` with Text-based sections: PAID (+) / CANCELLATION (-) / REFUND (=). |
| `print_status_result()` | `rich.Panel` with ANSI-colored text: train info, current/next station, overall delay, `route_strip()` visualization. |
| `route_strip()` | Multi-line visual: passed `●` (dim), current `◉` (yellow), upcoming `○` (white), separated by `──`. Legend at bottom. |
| `print_station_result()` | Manual box-drawing grid (`┏━┓│┗━┛`) with 7 columns: TRAIN, NAME, DIRECTION, PF, ARR, DEP, DELAY. ASCII fallback. |

---

## UI Widgets (`src/services/ui.py` — 810 lines)

| Widget | Description |
|---|---|
| `rounded_menu()` | Custom `prompt_toolkit.Application` with `╭─╮` box, arrow keys + number shortcuts (1-N), description line, Esc to exit |
| `multi_column_select()` | Grid selector with `↑↓` row nav, `←→` column nav, Enter to confirm |
| `_date_picker()` | Interactive calendar: month nav `◀▶`, arrow keys, mouse clicks, OK/Today/X buttons |
| `_station_pair_prompt()` | Two-buffer autocomplete form (source/dest) with Tab switching, `StationCompleter` |
| `_prompt_payment()` | Three-step: mode → payment type → gateway selection, gateway filtered by mode |

---

## Web — RailTools

`railtools-web/` is a dependency-free static PWA (vanilla JS: `app.js`, `static-api.js` fare/refund/trains engine, `availability-api.js`, `live-train-api.js`, `coach-position.js`, `map-view.js`) with seven tabs: Fare, Refund, PNR Status (digital-ticket result), Station board, Station Info, Live Train, and Trains + Seats (direct trains with running-days pill/strip, plus 1-connection itineraries). `scripts/build_railtools_pages.py` generates the static data shards (train index/shards, station shards, map geometry, config) into `.pages-build/`; `.github/workflows/deploy-railtools-web.yml` builds and deploys that to GitHub Pages on push to `main`. Live data comes from the same third-party APIs the CLI uses (ConfirmTKT, RailRadar, RailYatri), called directly from the browser.

`live_server.py` is the optional local bridge (port 8765) serving `.pages-build/` when a Pages build exists (otherwise the legacy `web/` frontend; override with `--web`) plus `/api/catalog|train|station|fare|refund|trains|availability|live|station-live|pnr` JSON endpoints over the Python services. `live-api/api/` holds serverless station/coach handlers, and `cloudflare-coach-worker/` is a small CORS/proxy worker for the coach endpoint. Tests: `node --test tests/railtools_web_static.test.cjs` and the Python suites under `tests/` (CI: `.github/workflows/test.yml`).

## Data Storage

### Reference Data (316 KB total)
| File | Size | Content |
|---|---|---|
| `data/reference/fare_rates.json` | 307 KB | 16 tables, each: `slab_key → {class: price}`. Slab keys like `"1-150"`, `"151-155"`. Classes include `_Peak`/`_Lean` variants. |
| `data/reference/surcharges.json` | 7 KB | Reservation fees, convenience fees (per mode), superfast surcharges, 13-gateway PG charges, cancellation rules |
| `data/reference/tatkal_rules.json` | 2 KB | Regular + premium tatkal: charge %, min distance, min/max caps per class |

### Timetables (55 MB total across 13 files)
| File | Size | Category |
|---|---|---|
| `Express_Mail.json` | 20 MB | Express/Mail trains |
| `Passenger_Local.json` | 24 MB | Passenger/Local trains |
| `Superfast.json` | 9 MB | Superfast trains |
| 10 others (Rajdhani, Duronto, Shatabdi, Vande_Bharat, Jan_Shatabdi, Humsafar, Garib_Rath, Suvidha, Amrit_Bharat, Namo_Bharat) | < 1 MB each | Per-category |

### Processed Data
| File | Content |
|---|---|
| `data/processed/categorized_trains.json` | Train number → category mapping (built from scrapers) |
| `data/processed/stations_master.json` | Station code → name mapping |
| `data/processed/stations_enriched.json` | Station code → name/zone/state |
| `data/processed/discovered_express_mail.json` | Latest category-wide Express/Mail discovery list |
| `data/processed/express_mail_discovery_report.json` | Machine-readable comparison against `Express_Mail.json` |
| `data/processed/express_mail_discovery_report.md` | Human-readable new, removed, renamed, and endpoint differences |

### Category Discovery

Discover etrain.info category listings and compare them with an existing timetable file:

```powershell
python -m src.scrapers.discover_category_trains --category "Express/Mail" --pages 1
python -m src.scrapers.discover_category_trains --category "Express/Mail"
```

The script scrapes all 95 Express/Mail pages by default, writes the discovered train list and JSON/Markdown reports, and does not modify timetable or category JSON. Use `--pages N` for a bounded test. Passenger/Local discovery is also registered through `--category "Passenger/Local"`.

### Applying Reviewed Express/Mail Changes

Use the actionable apply script after reviewing the discovery and verification reports:

```powershell
python -m src.scrapers.apply_express_mail_updates --dry-run
python -m src.scrapers.apply_express_mail_updates --apply
```

The apply script targets only new trains, renamed trains, and endpoint/route-changed trains. It does not remove trains already missing from the source list. It creates timestamped backups of `Express_Mail.json` and `categorized_trains.json`, writes only valid schedules, and records the result in `express_mail_apply_report.json`.

### Loading Pattern
All JSON loaded lazily via `@property` decorators in service classes:
```python
@property
def fare_rates(self):
    if self._fare_rates is None:
        self._fare_rates = load_json("data/reference/fare_rates.json")
    return self._fare_rates
```
Loaded once, held in memory for the lifetime of the service instance. No database, no schema enforcement.

---

## External APIs

| API | Endpoint | Service | Auth |
|---|---|---|---|
| RailYatri Live Status | `GET www.railyatri.in/live-train-status/{no}` | `LiveStatus` | None (cloudscraper) |
| RailYatri Seat Availability | `GET sa.railyatri.in/api/v3/seat/availability/{train}/{date}/{from}/{to}/{class}/{quota}.json` | `SeatAvailability` | `user_id=-2345434` (hardcoded) |
| erail.in Station Live | `GET erail.in/station-live/{CODE}` | `StationLive` | None (requests + Chrome UA) |
| ConfirmTKT PNR | `POST cttrainsapi.confirmtkt.com/api/v2/ctpro/mweb/{pnr}` | `PNRLookup` | None (browser-like headers) |
| RailRadar Coaches | `GET railradar.in/app/v1/trains/{no}/coaches` | `CoachPosition` / web `coach-position.js` | None |

All three are read-only with no authentication tokens, no captcha, no CSRF dance.

---

## Fare Calculation — Full Flow

```
calculate_fare(train, from, to, class, quota, payment, gateway, peak, date, pmode)
  │
  ├─ 1. Auto-detect peak season from date (or use explicit peak_season)
  │     Peak: Apr 1 – Jul 31, Sep 1 – Jan 31
  │     Lean: Feb 1 – Mar 31, Aug 1 – Aug 31
  │
  ├─ 2. find_train(train)
  │     → train route data + category
  │
  ├─ 3. get_distance(from, to, route)
  │     → km between stations (absolute diff)
  │
  ├─ 4. get_fare_table(category, train_name, class_code)
  │     → table name (16 possibilities)
  │     Special routing:
  │       Vande Bharat + CC  → Shatabdi_Vande table, CC3 column
  │       Vande Bharat + EC  → Shatabdi_Vande table, EC3 column
  │       Amrit Bharat name  → Amrit_Bharat table
  │       Namo Bharat name   → Namo_Bharat_RRTS table
  │       Tejas in Rajdhani  → Tejas_Rajdhani table
  │       EV class           → AC_Vistadome table
  │
  ├─ 5. get_base_fare(table, class_code, distance, peak_season)
  │     → binary search on sorted slabs
  │     → append _Peak/_Lean to class code when applicable
  │
  ├─ 6. calc_tatkal(base_fare, class_code, distance, quota)
  │     → percentage of base at min-distance slab (not actual distance)
  │     → clamped to min/max per class
  │     → TQ only (PT = premium, different rules)
  │
  ├─ 7. calc_surcharges(class, category, payment, gateway, pmode)
  │     → reservation fee (class-based: 1A=60, 2A=50, 3A=40, SL=20, 2S=15)
  │     → superfast surcharge (if SF category)
  │     → convenience fee (mode-based: 30/15 regular, 20/10 UPI)
  │     → PG charge (gateway × method percentage/flat)
  │
  ├─ 8. calc_gst(fare_subtotal, class_code)
  │     → ceil(5% of base+tatkal+superfast+reservation) on AC classes
  │     → round(18% of convenience_fee, 2)
  │     → round(18% of pg_charge, 2)
  │
  └─ 9. Return dict
        ├── per_pax: base, tatkal, superfast, reservation, gst, convenience, pg
        ├── totals: total_per_pax, total_all_pax
        └── labels: train, class, route, quota, peak/lean tag
```

---

## Cancellation Rules

```
calc_cancellation(base_fare, class_code, hours_before, quota, status)
  │
  ├─ Premium Tatkal (PT) → 100% forfeiture
  ├─ Confirmed Tatkal    → 100% forfeiture
  │
  ├─ RAC / Waitlisted
  │     → clerkage = min(60, base_fare)
  │     → refund = base_fare - clerkage
  │
  └─ Confirmed (non-tatkal)
        hours ≥ 72   → flat charge only (class-based: 1A=120, 2A=100, …)
        hours ≥ 24   → max(flat, ceil(25% of base))
        hours ≥ 8    → max(flat, ceil(50% of base))
        hours < 8    → 100% forfeiture
```

Flat charges and percentage rates per class in `surcharges.json["cancellation"]`.

---

## Key Constants (`src/constants.py`)

| Constant | Value |
|---|---|
| `CLS_ATTR` | `["1A", "2A", "3A", "3E", "SL", "CC", "EC", "EA", "EV", "2S", "UG", "GS", "FC", "VS"]` |
| `AC_CLASSES` | `{"1A", "2A", "3A", "3E", "CC", "EC", "EA", "EV"}` |
| `CLASS_ALIASES` | `{"UG": "GS", "CC2": "CC", "CC3": "CC", "EC2": "EC", "EC3": "EC"}` |
| `CATEGORY_TO_FILE` | 14 mappings: `"Rajdhani" → "Rajdhani.json"`, `"Express/Mail" → "Express_Mail.json"`, … |
| `CLASS_LABELS` | 14 class code → display name mappings |

---

## Dependency Graph

```
main.py
  ├── src.services.ui           (rounded_menu, _make_output, pause_prompt)
  ├── src.services.banner       (show_banner)
  ├── src.cli.*                 (9 CLI handlers, including peak, pnr and coach)
  ├── src.interactive.*         (7 interactive handlers, including pnr and coach)
  └── live_server.py            (web UI on :8765; same services)

src/cli/*.py
  ├── src.services.*            (all service classes)
  ├── src.services.validators   (14 validate_* functions)
  └── src.display.*             (print_* functions)

src/interactive/*.py
  ├── src.services.*            (all service classes)
  ├── src.display.*             (print_* functions)
  ├── src.services.ui           (widget helpers)
  └── src.services.validators

src/services/fare.py
  ├── src.paths, src.utils, src.constants
  └── json, os, math, bisect

src/services/live_status.py
  ├── cloudscraper
  └── re, json, time, datetime

src/services/station_live.py
  ├── requests, bs4, lxml
  └── re, time, random, hashlib

src/services/train_between.py
  ├── src.paths, src.utils, src.constants
  └── prompt_toolkit.completion

src/services/seat_availability.py
  └── requests, re

src/services/ui.py
  ├── prompt_toolkit (Application, FormattedText, Buffer, Layout, KeyBindings, …)
  ├── colorama
  └── rich.console

src/display/*.py
  ├── rich (Panel, Table, Text, Box)
  └── src.services.ui (_rich_console)
```
