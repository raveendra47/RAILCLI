<div align="center">

<img src="assets/banner.svg" alt="RAILCLI station nameboard with a train passing below at dusk" width="100%">

<br>

**A local-first Indian Railways CLI with fares, timetables, PNR, live status, and seat availability.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-1d4f91?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](#requirements)
[![Interface](https://img.shields.io/badge/Interface-CLI%20%2B%20TUI-f6c026?style=flat-square&labelColor=141414)](#cli-examples)

<br>

<img src="assets/terminal.svg" alt="Animated terminal typing the fare, status, station, trains and pnr commands" width="720">

</div>

---

## 🚏 Departure board

Pick your platform:

| Platform | Stop | What you'll find |
|:---:|---|---|
| 1 | [Features](#features) | What RAILCLI can do |
| 2 | [Requirements](#requirements) | What to have before you start |
| 3 | [Quick Start](#quick-start) | Clone, install, run |
| 4 | [CLI Examples](#cli-examples) | Every command, with a ticket-counter cheat sheet |
| 5 | [Static Train Datasets](#static-train-datasets) | Where the timetable JSON lives |
| 6 | [Dataset Update Guide](#end-to-end-dataset-update-guide) | Discover, verify, dry-run, apply |
| 7 | [Tests](#tests) | Run the test suite |

---

## Features

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>💳 Fares</h3>
      Fare, Tatkal, GST, surcharge, and refund calculations.
    </td>
    <td width="33%" valign="top">
      <h3>🗓️ Timetables</h3>
      Local static train timetables for routes and fare calculation.
    </td>
    <td width="33%" valign="top">
      <h3>📡 Live status</h3>
      Live train status and station departure/arrival information.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h3>🎫 PNR</h3>
      PNR status as a digital ticket with journey timeline, coach/berth, chart and fare — plus optional watch notifications.
    </td>
    <td valign="top">
      <h3>🔎 Search</h3>
      Trains-between-stations search (with running days) and seat availability.
    </td>
    <td valign="top">
      <h3>🖥️ Two interfaces</h3>
      Interactive terminal interface and JSON CLI output.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h3>💺 Coach Position</h3>
      Engine-to-guard rake with per-station formations and your coach highlighted (CLI <code>--coach</code>, TUI, and the web Live tab).
    </td>
    <td valign="top">
      <h3>🌐 RailTools Web</h3>
      Static web app (deployed to GitHub Pages on push to <code>main</code>): fare, refund, PNR ticket, station boards, live train map, and trains + seats with connections.
    </td>
    <td valign="top">
      <h3>📅 Running Days</h3>
      Daily / weekly frequency pill and Mon–Sun strip on every train in Trains + Seats.
    </td>
  </tr>
</table>

```mermaid
flowchart LR
    User([User]) --> CLI[main.py CLI]
    User --> TUI[Interactive TUI]

    CLI --> Services[Services]
    TUI --> Services

    Services --> Static[(Static JSON\nTimetables + Fare Rules)]
    Services --> Live[(Live APIs\nPNR + Status + Seats)]

    Static --> Fare[Fare / Refund]
    Static --> Train[Trains / Routes]
    Live --> Status[Live Status]
    Live --> PNR[PNR Watch]

    Fare --> Output[Rich Output / JSON]
    Train --> Output
    Status --> Output
    PNR --> Output
```

---

## Requirements

- Python 3.10 or newer
- Windows PowerShell is used by the included setup examples
- Pinned dependencies installed from `requirements.txt`

## Quick Start

```powershell
# Get the code
git clone https://github.com/raveendra47/RAILCLI.git
cd RAILCLI

# Create and activate a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies
pip install -r requirements.txt

# Run the interactive application
python main.py
```

---

## CLI Examples

### 🎟️ Ticket-counter cheat sheet

| I want to... | Command |
|---|---|
| Calculate a fare | `python main.py fare 02545 DJ GHUM 2S` |
| Check where a train is | `python main.py status 02545` |
| See a station's departures/arrivals | `python main.py station DJ 12` |
| Find trains between two stations | `python main.py trains DJ GHUM` |
| Look up a PNR | `python main.py pnr <10-digit-pnr>` |
| See a train's coach rake | `python main.py coach 15910 --rake --coach B4` |

<details open>
<summary><b>💳 Fare calculation</b></summary>

```powershell
python main.py fare 02545 DJ GHUM 2S
```

</details>

<details>
<summary><b>🚉 Live status and station status</b></summary>

```powershell
python main.py status 02545
python main.py station DJ 12
python main.py trains DJ GHUM
```

</details>

<details>
<summary><b>🎫 PNR lookup</b></summary>

```powershell
python main.py pnr <10-digit-pnr>
```

</details>

---

## Static Train Datasets

Timetable JSON files are stored in `data/Trains/`:

| Category | File |
|---|---|
| Express/Mail | `data/Trains/Express_Mail.json` |
| Passenger/Local | `data/Trains/Passenger_Local.json` |
| Superfast | `data/Trains/Superfast.json` |
| Vande Bharat | `data/Trains/Vande_Bharat.json` |

Train/category mappings are stored in `data/processed/categorized_trains.json`.

---

## End-to-End Dataset Update Guide

```mermaid
flowchart TD
    A[Discover category pages] --> B[Compare with local JSON]
    B --> C{New / renamed / endpoint changes?}
    C -->|No| D[No action required]
    C -->|Yes| E[Verify full timetables]
    E --> F[Review Markdown report]
    F --> G[Run apply dry-run]
    G --> H{Valid schedules?}
    H -->|No| I[Do not write files]
    H -->|Yes| J[Apply one category]
    J --> K[Automatic backup]
    K --> L[Update JSON + category mapping]
    L --> M[Run CLI smoke tests]
```

> Work through the six stops below in order. Each one matches a step in the flowchart.

<details open>
<summary><b>🚉 Stop 1 of 6: Discover source trains</b></summary>

```powershell
python -m src.scrapers.discover_category_trains --category "Passenger/Local"
python -m src.scrapers.discover_category_trains --category "Superfast"
python -m src.scrapers.discover_category_trains --category "Express/Mail"
```

Use `--pages N` for a short validation run:

```powershell
python -m src.scrapers.discover_category_trains --category "Passenger/Local" --pages 5
```

Discovery generates category-specific train lists and JSON/Markdown reports.

</details>

<details>
<summary><b>🚉 Stop 2 of 6: Review discovery results</b></summary>

Review the `*_discovery_report.md` file for:

- New trains
- Renamed trains
- Origin/destination changes
- Removed trains

Removed trains are ignored and retained in the local timetable datasets.

</details>

<details>
<summary><b>🚉 Stop 3 of 6: Verify actionable timetables</b></summary>

```powershell
python -m src.scrapers.verify_actionable_trains --category "Passenger/Local"
python -m src.scrapers.verify_actionable_trains --category "Superfast"
python -m src.scrapers.verify_actionable_trains --category "Express/Mail"
```

Verification creates `*_actionable_verification.json` and `*_actionable_verification.md` reports.

</details>

<details>
<summary><b>🚉 Stop 4 of 6: Preview with a dry-run</b></summary>

```powershell
python -m src.scrapers.apply_category_updates --category "Passenger/Local" --dry-run
python -m src.scrapers.apply_category_updates --category "Superfast" --dry-run
python -m src.scrapers.apply_category_updates --category "Express/Mail" --dry-run
```

Dry-runs fetch and validate schedules but do not modify files.

</details>

<details>
<summary><b>🚉 Stop 5 of 6: Apply one category</b></summary>

```powershell
python -m src.scrapers.apply_category_updates --category "Passenger/Local" --apply
python -m src.scrapers.apply_category_updates --category "Superfast" --apply
python -m src.scrapers.apply_category_updates --category "Express/Mail" --apply
```

Apply operations update valid schedules, category mappings, and create timestamped backups. Removed trains are retained.

</details>

<details>
<summary><b>🏁 Stop 6 of 6: Validate and publish</b></summary>

```powershell
python main.py fare 02545 DJ GHUM 2S
python main.py status 04163
python -m unittest discover -s tests

git status --short
git diff --stat
git push origin <your-branch>
```

Review apply reports and backups before committing large dataset changes.

</details>

---

## Tests

```powershell
# Python suites (fare, live services, live server, coach, PNR alerts)
python -m pytest tests/test_fare_calculator.py tests/test_live_services.py tests/test_live_server.py tests/test_coach_position.py tests/test_pnr_alert.py -q

# RailTools web suite
node --test tests/railtools_web_static.test.cjs
```

Both suites also run in CI (`.github/workflows/test.yml`) on every push and pull request.

## Architecture

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for project structure, service layers, static datasets, and CLI flow.