Railways processed data - organization (2027-01-01)
=====================================================
Canonical layout after reorganization. Old->new mapping for every moved file:
see MANIFEST_old_to_new_paths.txt in this folder.

Stations/   CANONICAL station data
  stations_master.json          canonical station master (11,116 stations; code_lookup + all_stations_list)
  stations_with_zone.json       derived view (by zone) - regenerate from master, do not hand-edit
  stations_enriched.json        derived view by zone (legacy source file)
  station_data_master.csv       derived flat table (lags master unless regenerated)
  iri_ids.json                  IRI station ids (station code -> IRI id/url)
  iri_station_enrichment.json   IRI station enrichment snapshot
  stations_letter-wise_data/    derived letter-wise split (subset snapshot)
  incomplete_stations.json/.csv incomplete-field snapshot (stale; regenerate for current gaps)
  incomplete_classified/        classification of incomplete snapshot
  incomplete_stations_current_2027-01-01.txt    passenger incomplete at generation (superseded)
  incomplete_stations_remaining_2027-01-01.txt  remaining passenger incomplete (0 after 71 fills)
  missing_divisions_remaining_2027-01-01.txt    stations still missing division
  osm_only_stations_2027-01-01.txt              OSM codes not in master (candidates)
  osm_platform_outliers_review_2027-01-01.txt   OSM coords >10km from master (review)

Trains/     train indexes + scraper artifacts
  categorized_trains.json       canonical train->category index (9,349 trains)
  railgrid_trains.json          RailGrid/eRail snapshot (17,551 trains, 2026-11-25) - external source
  Reports/                      scraper run artifacts (discovery/verification/apply reports)
    2026-12-10/                 historic Dec-2026 scrape runs (superseded)
    2026-12-21/                 rescrape report
    (new runs)                  flat: discovered_*.json, *_discovery_report.*, *_apply_report.*, *_verification.*

Routes/     timetable/route files per category (13 files, moved from data/Trains/)
  Express_Mail.json, Superfast.json, Passenger_Local.json, Rajdhani.json, Duronto.json,
  Shatabdi.json, Jan_Shatabdi.json, Humsafar.json, Garib_Rath.json, Suvidha.json,
  Vande_Bharat.json, Amrit_Bharat.json, Namo_Bharat.json
  Path constant: src.paths.TIMETABLE_DIR

Backups/    every *.bak-* snapshot, mirroring original relative path
  Backups/processed/...         backups of processed files (some Jun-2026 snapshots are obsolete)
  Backups/Trains/...            backups of former data/Trains files

Notes
- Canonical sources: Stations/stations_master.json (stations), Trains/categorized_trains.json
  (train index), Routes/*.json (timetables). Everything else here is derived or historic.
- Path constants live in src/paths.py (STATIONS_DIR, TRAINS_DIR, TIMETABLE_DIR).
- data/reference/ (fare_rates, surcharges, tatkal_rules) is unchanged by this reorganization.
