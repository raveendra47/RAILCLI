<div align="center">

# 🚆 RAILCLI

**A local-first Indian Railways CLI with fares, timetables, PNR, live status, and seat availability.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python&logoColor=white)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-0078D4?logo=windows&logoColor=white)](#requirements)
[![CLI](https://img.shields.io/badge/Interface-CLI%20%2B%20TUI-success)](#cli-examples)

```text
╔══════════════════════════════════════════════════════════╗
║  RAILCLI  —  Fare  •  Timetable  •  Live  •  PNR         ║
║  Fast local data  •  Live enrichment  •  JSON output      ║
╚══════════════════════════════════════════════════════════╝
```

</div>

<p align="center">
  <a href="#features">Features</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#cli-examples">CLI Examples</a> •
  <a href="#end-to-end-dataset-update-guide">Data Updates</a>
</p>

## Features

- Fare, Tatkal, GST, surcharge, and refund calculations
- Local static train timetables for routes and fare calculation
- Live train status and station departure/arrival information
- PNR status and optional PNR watch notifications
- Trains-between-stations search and seat availability
- Interactive terminal interface and JSON CLI output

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

## Requirements

- Python 3.10 or newer
- Windows PowerShell is used by the included setup examples
- Virtual environment dependencies installed from `requirements.txt`, when present

Activate the existing virtual environment:

```powershell
.\Scripts\Activate.ps1
```

Run the interactive application:

```powershell
python main.py
```

## Quick Start

```powershell
# Install dependencies
pip install -r requirements.txt

# Run the application
python main.py
```

## CLI Examples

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

## Static Train Datasets

Timetable JSON files are stored in `data/Trains/`:

| Category | File |
|---|---|
| Express/Mail | `data/Trains/Express_Mail.json` |
| Passenger/Local | `data/Trains/Passenger_Local.json` |
| Superfast | `data/Trains/Superfast.json` |
| Vande Bharat | `data/Trains/Vande_Bharat.json` |

Train/category mappings are stored in `data/processed/categorized_trains.json`.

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

<details open>
<summary><b>1️⃣ Discover source trains</b></summary>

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
<summary><b>2️⃣ Review discovery results</b></summary>

Review the `*_discovery_report.md` file for:

- New trains
- Renamed trains
- Origin/destination changes
- Removed trains

Removed trains are ignored and retained in the local timetable datasets.

</details>

<details>
<summary><b>3️⃣ Verify actionable timetables</b></summary>

```powershell
python -m src.scrapers.verify_actionable_trains --category "Passenger/Local"
python -m src.scrapers.verify_actionable_trains --category "Superfast"
python -m src.scrapers.verify_actionable_trains --category "Express/Mail"
```

Verification creates `*_actionable_verification.json` and `*_actionable_verification.md` reports.

</details>

<details>
<summary><b>4️⃣ Preview with a dry-run</b></summary>

```powershell
python -m src.scrapers.apply_category_updates --category "Passenger/Local" --dry-run
python -m src.scrapers.apply_category_updates --category "Superfast" --dry-run
python -m src.scrapers.apply_category_updates --category "Express/Mail" --dry-run
```

Dry-runs fetch and validate schedules but do not modify files.

</details>

<details>
<summary><b>5️⃣ Apply one category</b></summary>

```powershell
python -m src.scrapers.apply_category_updates --category "Passenger/Local" --apply
python -m src.scrapers.apply_category_updates --category "Superfast" --apply
python -m src.scrapers.apply_category_updates --category "Express/Mail" --apply
```

Apply operations update valid schedules, category mappings, and create timestamped backups. Removed trains are retained.

</details>

<details>
<summary><b>6️⃣ Validate and publish</b></summary>

```powershell
python main.py fare 02545 DJ GHUM 2S
python main.py status 04163
python -m unittest discover -s tests

git status --short
git diff --stat
git push origin feature/train-data-updater-v2
```

Review apply reports and backups before committing large dataset changes.

</details>

## Tests

```powershell
python -m unittest discover -s tests
```

## Architecture

See `ARCHITECTURE.md` for project structure, service layers, static datasets, and CLI flow.
