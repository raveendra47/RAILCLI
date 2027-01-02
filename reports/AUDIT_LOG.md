# Audit / Updation Log

Append-only record of every audit and updation operation on this project.
New entries are added by `src.scrapers.audit_log.record_operation()` — audits
append automatically on completion; updations must call it too (the
`stage_batch -> apply_batch` pipeline does, in `Scripts/apply_batch.py`).
New sessions/models: run `python -m src.scrapers.audit_log --check` first
(see project `AGENTS.md`); entries are mirrored into the `audit_ledger`
table in `data/railways.db`.
Entries for 2027-01-01/02 below were backfilled from the dated reports in
`reports/` that predate this log.

## 2027-01-01 — updation: Root reorganization
- Status: ok (backfilled)
- Summary: 17 files moved out of project root (reference docs to data/reference/, one-off scripts to scripts/, state to data/state/, dry-run output to reports/); 5 stale graphify chunks deleted.
- Artifacts: `reports/root_reorg_manifest_2027-01-01.txt`

## 2027-01-01 — updation: Processed-data reorganization (Stations/Trains/Routes)
- Status: ok (backfilled)
- Summary: Canonical layout adopted — data/processed/Stations/ (station master, 11,116 stations), data/processed/Trains/ (categorized_trains.json, 9,349 trains), data/processed/Routes/ (13 timetable files moved from data/Trains/). Path constants STATIONS_DIR/TRAINS_DIR/TIMETABLE_DIR added in src/paths.py.
- Artifacts: `data/processed/README.txt`, `data/processed/MANIFEST_old_to_new_paths.txt`

## 2027-01-01 — audit: SQLite database Phase 0 build
- Status: ok (backfilled)
- Summary: Built data/railways.db from canonical JSON: 11,166 stations, 9,349 trains, 26,312 train_classes, 44,206 train_run_days, 638,511 route_stops. Integrity log: 149 rows (99 dangling_return, 50 route_stub).
- Artifacts: `reports/database_phase0_report_2027-01-01.txt`

## 2027-01-02 — audit: RailGrid overlap audit + km-adapter validation + promotion
- Status: ok (backfilled)
- Summary: Overlap vs master: 8,275 common trains, 6,279 exact station-code matches, 96.1% of times within 5 min. Promotion batches run for all-active scope (1,336 candidates) and suburban scope.
- Artifacts: `reports/railgrid_overlap_audit_2027-01-02.txt`, `reports/railgrid_promotion_all-active_20270102-110904.txt`, `reports/railgrid_promotion_suburban_20270102-110556.txt`, `reports/railgrid_km_adapter_validation_2027-01-02.txt`

## 2027-01-02 — updation: IndianRailInfo refresh apply
- Status: ok (backfilled)
- Summary: dayschanged applied (16087/16088 run-days; 68125/68126 held to railgrid step); srcdestchanged 53 entries — 22 applied/no-change, 31 held; train PDFs 20803/22185/26407/26408 halt-merge changed, 61627/61628/61635/61636 added as new Passenger/Local. Applied via stage_batch -> apply_batch with DB backup + JSON export.
- Artifacts: `reports/iri_refresh_apply_2027-01-02.txt`

## 2027-01-02 — updation: Train renumbering Tier-2 / Tier-2b (from numberchanged list)
- Status: ok (backfilled, 18 held)
- Summary: Tier-2 applied 6 renames (22129->11065, 22152->11438, 12501->15679, 20624->16124, 20676->16275, 22618->16628), 33 held. Tier-2b applied 9 renames, 18 held (occupied numbers and no dep-time match).
- Artifacts: `reports/renumber_tier2_apply_2027-01-02.txt`, `reports/renumber_tier2b_apply_2027-01-02.txt`, `reports/numberchange_mapping_2027-01-02.txt`

## 2027-01-02T12:58:02+05:30 — audit: IndianRailInfo PDF audit (103 train PDFs)
- Status: ok
- Summary: Audited 103 train PDFs vs railways.db (read-only): IDENTICAL=99, CHANGED_TIMES=0, CHANGED_HALTS=1, CHANGED_ENDPOINT=2, CATEGORY_MISMATCH=1, NEW_TRAIN=0, PARSE_FAIL=0
- Artifacts: `reports/iri_pdf_audit_2027-01-02.md`, `reports/iri_pdf_audit_2027-01-02.csv`
- source: D:\Downloads\Documents\IndianRailInfo
- counts: {"CATEGORY_MISMATCH": 1, "CHANGED_ENDPOINT": 2, "CHANGED_HALTS": 1, "IDENTICAL": 99}
- report_only: true

## 2027-01-02T13:00:58+05:30 — updation: apply_batch batch 10 applied
- Status: ok
- Summary: Batch 10 promoted to live DB + JSON exports: added=0 removed=0 changed=3 new_codes=0.
- Artifacts: `reports/apply_batch_10_preview.txt`
- batch: 10
- categories: ["Express/Mail", "Superfast"]
- added: 0
- removed: 0
- changed: 3
- new_station_codes: []

## 2027-01-02T13:01:08+05:30 — audit: IndianRailInfo PDF audit (103 train PDFs)
- Status: ok
- Summary: Audited 103 train PDFs vs railways.db (read-only): IDENTICAL=103, CHANGED_TIMES=0, CHANGED_HALTS=0, CHANGED_ENDPOINT=0, CATEGORY_MISMATCH=0, NEW_TRAIN=0, PARSE_FAIL=0
- Artifacts: `reports/iri_pdf_audit_2027-01-02.md`, `reports/iri_pdf_audit_2027-01-02.csv`
- source: D:\Downloads\Documents\IndianRailInfo
- counts: {"IDENTICAL": 103}
- report_only: true

