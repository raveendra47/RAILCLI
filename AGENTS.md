# RAILCLI — agent instructions

Local-first Indian Railways CLI/TUI/web app. Entry point `main.py`; services in
`src/services/`; live data in SQLite `data/railways.db` (default, `RAILCLI_DATA=db`)
with JSON exports in `data/processed/Routes/` + `Trains/categorized_trains.json`.
See `ARCHITECTURE.md` for the full layout. Run tests with
`Scripts\python.exe -m pytest tests/ -q` and
`node --test tests/railtools_web_static.test.cjs`.

## Ledger rule (mandatory — every audit and every updation)

Every audit and every updation in this project MUST leave a record in the
ledger. The ledger is dual-store, written only via
`src.scrapers.audit_log.record_operation(kind, title, summary, artifacts=..., details=...)`:

- `reports/AUDIT_LOG.md` — human-readable, chronological sections
- `reports/audit_log.jsonl` — one JSON object per operation
- `audit_ledger` table in `data/railways.db` — mirror of the file ledger

Rules:

1. **Session start:** before any audit/updation work, run
   `Scripts\python.exe -m src.scrapers.audit_log --check`
   (compares file vs DB ledger, auto-syncs if the DB is behind, prints the
   last entry). If it reports a mismatch you cannot sync, stop and surface it.
2. **Audits** (read-only checks, DB builds, comparisons): the audit script
   must call `record_operation(kind="audit", ...)` on completion — e.g.
   `src/scrapers/audit_iri_pdfs.py` already does. Include the source inputs
   and the summary counts in `details`.
3. **Updations** (any write to `railways.db` or the JSON masters): record
   `kind="updation"` after the write succeeds.
   - Batch pipeline (`Scripts/stage_batch.py` → `Scripts/apply_batch.py`):
     automatic — `apply_batch` records apply/rollback/failure itself.
   - Direct writers (`apply_category_updates`, `apply_express_mail_updates`,
     `apply_batch_correction`, `update_train_data` JSON mode, DB rebuild,
     JSON export): wired to call `record_operation` on success — keep those
     calls; add the same guarded call to any new writer you add.
   - Dry-runs/previews that change no data are **not** updations; do not record them.
4. **Never hand-edit** `AUDIT_LOG.md`, `audit_log.jsonl`, or `audit_ledger`
   rows. Append only via `record_operation()` / `sync_file_to_db()`.
   (Historical entries marked `backfilled` predate this rule.)
5. Keep dated per-operation artifacts in `reports/` (e.g.
   `reports/iri_audit_fix_apply_2027-01-02.txt`) and list them in the
   record's `artifacts`.
6. Before applying data changes, stage → preview → apply with backup
   (`stage_batch`/`apply_batch`); never write live tables directly from a
   one-off script without a backup and a ledger record.

If you add a new audit or updation script and it does not go through
`record_operation()`, the work is incomplete — wire it (guarded try/except so
logging can never break the operation), then verify with `--check` that both
ledgers gained the entry.
