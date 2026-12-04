# 5. Database design (`dmm/db.py`)

SQLite 3 (Python stdlib), WAL journal, `PRAGMA foreign_keys=ON`. One file per project
database; no server and no administrator rights.

## 5.1 Tables, keys and constraints
| Table | Primary key | Unique / foreign keys | Notes |
|---|---|---|---|
| schema_version | – | – | migration level |
| project | id | UNIQUE(name) | ship frame json, precedence list, target mass |
| configuration | id | FK project; UNIQUE(project_id, name) | design / released / as-built / pre-launch …; settings json (tags, installation overrides) |
| import_batch | id | UNIQUE(project, COALESCE(configuration,0), kind, file_hash, options) | idempotent imports |
| item | id | UNIQUE(project_id, item_id) | item definition |
| item_revision | id | FK item; UNIQUE(item_pk, revision) | |
| cad_dataset | id | FK item_revision; UNIQUE(revision_pk, dataset_id) | |
| occurrence | id | FK configuration, item_revision; **UNIQUE(configuration_id, uid)**; index (configuration_id, parent_uid), (configuration_id, item_id) | parent link by config-scoped uid (supports any depth and imports in any order), transform json, install status, effectivity, attributes |
| material | id | UNIQUE(project_id, name) | |
| geometry | hash | FK project | content-addressed geometry definitions |
| intrinsic_props | id | **UNIQUE(project_id, def_key, source, content_hash)**; FK geometry | per-field sources, maturity, bounds |
| mass_override | id | UNIQUE(configuration_id, override_id); CHECK(kind) | |
| allowance | id | UNIQUE(configuration_id, allowance_id) | |
| classification_perspective | id | UNIQUE(project_id, name) | |
| section_scheme | id | UNIQUE(project_id, scheme_id, definition_hash) | full json kept for reproducibility |
| calc_job | id | FK configuration; CHECK(status) | running/paused/completed/failed/cancelled, metrics |
| section_fragment | id | **UNIQUE(configuration_id, contribution_id, region_id, scheme_hash, calc_version, input_key)** | traceable to occurrence, source geometry (input_key), section definition, configuration and calculation version |
| partition_done | (configuration_id, contribution_id, scheme_hash, calc_version, input_key) | – | checkpoint per contribution |
| validation_result | id | FK calc_job | |
| snapshot | id | UNIQUE(configuration_id, content_hash); triggers forbid UPDATE/DELETE | immutable results |
| error_log, audit | id | – | who/when/what |

## 5.2 Transactions
* Every import runs in one transaction (batch row + all UPSERTs).
* Section jobs commit **per batch**: fragments + `partition_done` + job progress together.
  An interrupted job leaves only complete batches; the job stays `paused`/`running` and its
  results are not presented as complete. A re-run skips finished contributions; the unique
  key makes duplicate fragments impossible (`test_interrupted_job_recovery`).
* Final section results are assembled from the stored fragments (single source of truth).

## 5.3 Cache invalidation
| Changed | Invalidates |
|---|---|
| occurrence placement | that contribution's fragments (input_key contains placement), ancestors' aggregates |
| intrinsic properties / geometry | content hash ⇒ all occurrences of that definition |
| section definition | scheme hash ⇒ fragments for the new scheme computed; intrinsic data reused |
| numerical method | `CALC_VERSION` (part of keys) |

## 5.4 Migration, backup, recovery
* `schema_version` + `MIGRATIONS` dict: forward-only scripted migrations, applied on open.
* `Store.backup(path)` uses the SQLite online backup API (consistent copy while open).
  Recommended: backup before every import campaign; keep snapshots exported as JSON.
* Recovery: restore the backup file; re-run imports (idempotent) and calculations
  (deterministic, snapshots content-addressed).

## 5.5 Multi-user future (PostgreSQL)
The DDL uses portable types and `ON CONFLICT … DO UPDATE`; differences to port: `INTEGER
PRIMARY KEY` → `bigserial`, expression unique index on `COALESCE` (supported), triggers in
PL/pgSQL, JSON columns → `jsonb`. Concurrency would move section jobs to a server worker
with row-level locking on `calc_job`.
