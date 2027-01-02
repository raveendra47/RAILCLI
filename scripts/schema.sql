-- RailCLI relational schema v1.3 (SQLite) - v1.3 adds railgrid snapshot tables (Phase 2d)
-- Conventions:
--  * train/station codes are TEXT (leading zeros significant)
--  * route_stops keeps arr/dep day separately (midnight halts differ)
--  * train_run_days.weekday = ORIGIN-departure weekday (Mon=0..Sun=6);
--    weekday at a later stop = run weekday + (stop_day - origin_day)
--  * return_train_raw preserves source value when FK target is absent

CREATE TABLE stations (
  code TEXT PRIMARY KEY,
  name TEXT,
  station_type TEXT,
  operational_category TEXT,
  zone TEXT, division TEXT, district TEXT, state TEXT,
  lat REAL, lon REAL, platforms INTEGER,
  coords_source TEXT, zone_source TEXT, division_source TEXT, state_source TEXT,
  source TEXT NOT NULL DEFAULT 'master',
  raw_extra TEXT
);
CREATE INDEX idx_stations_zone_division ON stations(zone, division);
CREATE INDEX idx_stations_district ON stations(district);
CREATE INDEX idx_stations_type ON stations(station_type);

CREATE TABLE station_names (
  code TEXT NOT NULL REFERENCES stations(code),
  lang TEXT NOT NULL,
  name_script TEXT,
  PRIMARY KEY(code, lang)
);

CREATE TABLE station_aliases (
  dup_code TEXT PRIMARY KEY,
  canonical_code TEXT REFERENCES stations(code),
  canonical_text TEXT,
  note TEXT
);

CREATE TABLE trains (
  train_number TEXT PRIMARY KEY,
  train_name TEXT,
  category TEXT,
  origin_code TEXT REFERENCES stations(code),
  destination_code TEXT REFERENCES stations(code),
  origin_name TEXT, destination_name TEXT,
  zone_code TEXT,
  return_train TEXT REFERENCES trains(train_number),
  return_train_raw TEXT,
  train_status TEXT,
  raw_extra TEXT
);
CREATE INDEX idx_trains_od ON trains(origin_code, destination_code);
CREATE INDEX idx_trains_category ON trains(category);
CREATE INDEX idx_trains_return ON trains(return_train);

CREATE TABLE train_run_days (
  train_number TEXT NOT NULL REFERENCES trains(train_number),
  weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
  PRIMARY KEY(train_number, weekday)
);

CREATE TABLE train_classes (
  train_number TEXT NOT NULL REFERENCES trains(train_number),
  class_code TEXT NOT NULL,
  seq INTEGER NOT NULL,
  PRIMARY KEY(train_number, class_code)
);

CREATE TABLE route_stops (
  train_number TEXT NOT NULL REFERENCES trains(train_number),
  seq INTEGER NOT NULL,
  station_code TEXT REFERENCES stations(code),
  arr_time TEXT, dep_time TEXT,
  arr_day INTEGER, dep_day INTEGER,
  arr_abs INTEGER, dep_abs INTEGER,
  distance_km INTEGER, station_name TEXT,
  PRIMARY KEY(train_number, seq)
);
CREATE INDEX idx_stops_station ON route_stops(station_code, train_number);

CREATE TABLE integrity_log (
  id INTEGER PRIMARY KEY,
  kind TEXT, subject TEXT, detail TEXT
);

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);

CREATE VIRTUAL TABLE stations_fts USING fts5(name, content='stations', content_rowid='rowid', tokenize='trigram');
CREATE VIRTUAL TABLE trains_fts USING fts5(train_name, content='trains', content_rowid='rowid', tokenize='trigram');

-- Phase 2d: RailGrid snapshot (external summary + stops, verbatim; NOT merged into live tables)
CREATE TABLE railgrid_trains (
  train_number TEXT PRIMARY KEY,
  train_name TEXT, train_type TEXT, service_type TEXT, train_status TEXT,
  origin_code TEXT, destination_code TEXT, zone_code TEXT,
  departure_time TEXT, arrival_time TEXT, total_distance_km INTEGER,
  archived INTEGER NOT NULL DEFAULT 0,
  raw_json TEXT
);
CREATE INDEX idx_rg_trains_status ON railgrid_trains(train_status);
CREATE INDEX idx_rg_trains_od ON railgrid_trains(origin_code, destination_code);
CREATE TABLE railgrid_stops (
  train_number TEXT NOT NULL,
  seq INTEGER NOT NULL,
  corridor_seq INTEGER, station_code TEXT, station_name TEXT,
  arr TEXT, dep TEXT, day INTEGER, dep_day INTEGER, halt INTEGER,
  stop_type TEXT, day_status TEXT,
  PRIMARY KEY(train_number, seq)
);
CREATE INDEX idx_rg_stops_station ON railgrid_stops(station_code, train_number);

-- Phase 2a: ingest staging (scraper batches land here first, never directly in live tables)
CREATE TABLE ingest_batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  source TEXT, started_at TEXT, finished_at TEXT,
  status TEXT NOT NULL DEFAULT 'staging',   -- staging | staged | applied | rejected | rolled_back
  note TEXT
);
CREATE TABLE stg_trains (
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  train_number TEXT NOT NULL, train_name TEXT, category TEXT,
  origin_code TEXT, destination_code TEXT, origin_name TEXT, destination_name TEXT,
  zone_code TEXT, return_train_raw TEXT, train_status TEXT, raw_extra TEXT,
  PRIMARY KEY(batch_id, train_number)
);
CREATE TABLE stg_train_classes (
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  train_number TEXT NOT NULL, class_code TEXT NOT NULL, seq INTEGER NOT NULL,
  PRIMARY KEY(batch_id, train_number, class_code)
);
CREATE TABLE stg_train_run_days (
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  train_number TEXT NOT NULL, weekday INTEGER NOT NULL CHECK(weekday BETWEEN 0 AND 6),
  PRIMARY KEY(batch_id, train_number, weekday)
);
CREATE TABLE stg_route_stops (
  batch_id INTEGER NOT NULL REFERENCES ingest_batches(id),
  train_number TEXT NOT NULL, seq INTEGER NOT NULL,
  station_code TEXT, station_name TEXT,
  arr_time TEXT, dep_time TEXT, arr_day INTEGER, dep_day INTEGER,
  arr_abs INTEGER, dep_abs INTEGER, distance_km INTEGER,
  PRIMARY KEY(batch_id, train_number, seq)
);
CREATE INDEX idx_stg_stops_station ON stg_route_stops(batch_id, station_code);

-- Append-only mirror of reports/AUDIT_LOG.md + reports/audit_log.jsonl
-- (written by src.scrapers.audit_log.record_operation; see sync_file_to_db).
CREATE TABLE IF NOT EXISTS audit_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  title TEXT NOT NULL,
  status TEXT NOT NULL,
  summary TEXT,
  artifacts TEXT,
  details TEXT,
  UNIQUE(ts, title)
);
CREATE INDEX IF NOT EXISTS idx_audit_ledger_kind_ts ON audit_ledger(kind, ts);
