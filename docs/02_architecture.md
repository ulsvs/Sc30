# 2. Architecture

## 2.1 Layers and modules

| # | Layer (requirement §5) | Module(s) | Replaceable without touching the engine? |
|---|---|---|---|
| 1 | Teamcenter integration | `dmm/adapters/teamcenter_soa.py` (reuses `tc_rev_compare/teamcenter.py`) | yes – implements `ProductStructureSource` |
| 2 | Product structure management | `dmm/model.py`, `dmm/io/bom.py`, `dmm/adapters/files.py` | yes |
| 3 | CAD mass properties extraction | `dmm/adapters/cad_macro.py`, `dmm/io/massprops_io.py` | yes – `MassPropertiesSource` |
| 4 | Component mass properties DB | `dmm/db.py` (`intrinsic_props`, `geometry`) | yes – `Store` |
| 5 | Coordinate transformation engine | `dmm/transforms.py` | – (core) |
| 6 | Mass & inertia roll-up engine | `dmm/massprops.py`, `dmm/rollup.py` | – (core) |
| 7 | Computational geometry engine | `dmm/geometry/*` ; Mode C kernel via `adapters/base.GeometryKernel` | kernel replaceable |
| 8 | Spatial partitioning engine | `dmm/sections.py`, `dmm/partition.py` | – (core) |
| 9 | Revision & configuration management | `dmm/revision.py`, `model.Configuration`, snapshots in `db.py` | – |
| 10 | Data quality & validation | `dmm/issues.py`, `dmm/analysis.py` (reconciliation), checks in `massprops`, `transforms`, `sections` | – |
| 11 | Visualisation & reporting | `dmm/reports.py` (JSON/CSV/TXT/XLSX/PDF) | yes |
| 12 | Desktop UI | `dmm/gui/app.py` (PySide6 + Matplotlib) | yes – uses only `dmm.service` |

The engine (layers 5–10) imports **numpy only**. GUI, Excel and PDF libraries are imported by the presentation/IO layers.

## 2.2 Architecture diagram
```mermaid
flowchart TB
  subgraph Sources
    TC[Teamcenter SOA<br/>read-only]:::ext
    EXP[Structured BOM / PLM XML / XLSX exports]:::ext
    MAC[Existing NX / CATIA macros]:::ext
    SUP[Supplier / measured data]:::ext
  end
  subgraph Adapters
    A1[ProductStructureSource]
    A2[MassPropertiesSource]
    A3[GeometryKernel - Mode C]
  end
  subgraph Engine["Engine (numpy only)"]
    T[transforms]
    MP[massprops: tensor, moments, principal]
    G[geometry: exact clipping & integration]
    R[rollup + ledger]
    S[sections + partition]
    REC[reconciliation]
    REV[revision / change detection]
  end
  DB[(SQLite store<br/>snapshots, fragments, jobs, audit)]
  SVC[service layer]
  GUI[PySide6 desktop UI]
  CLI[CLI / batch]
  REP[Reports JSON/CSV/TXT/XLSX/PDF]
  TC --> A1
  EXP --> A1
  MAC --> A2
  SUP --> A2
  A1 --> DB
  A2 --> DB
  DB --> SVC
  SVC --> R --> S --> REC
  R --> MP
  S --> G
  R --> T
  SVC --> REV
  A3 -.-> S
  SVC --> GUI
  SVC --> CLI
  SVC --> REP
  classDef ext fill:#eee,stroke:#999
```

## 2.3 Data flow
```mermaid
flowchart LR
  BOM[BOM rows<br/>level or parent id] -->|idempotent UPSERT on occurrence uid| OCC[(occurrence)]
  MPF[mass-property rows<br/>declared units & sign convention] -->|convert to SI, canonical tensor, centroidal| IP[(intrinsic_props)]
  GEO[geometry JSON] --> GM[(geometry)]
  OCC --> L[load ProductModel]
  IP --> L
  GM --> L
  L --> RU[roll-up: selection reduction, exclusions,<br/>T_global = T_root..T_occ, ledger]
  RU --> AGG[subtree aggregates M, CG, I + completeness]
  RU --> PART[partition each located contribution<br/>C ∩ S_j exact / Mode A]
  SCH[section scheme<br/>validated] --> PART
  PART --> FR[(section_fragment, partition_done)]
  FR --> SEC[section M, CG, I about own CG / ship CG / origin / user point]
  SEC --> RECN[reconciliation: per component & ship]
  AGG --> SNAP[(immutable snapshot)]
  SEC --> SNAP
  SNAP --> CMP[revision comparison]
  SNAP --> OUT[reports]
```

## 2.4 Module dependency diagram
```mermaid
flowchart BT
  units --> io
  transforms --> rollup
  massprops --> geometry
  massprops --> rollup
  geometry --> sections
  geometry --> partition
  sections --> partition
  partition --> analysis
  rollup --> analysis
  model --> rollup
  issues --> rollup
  issues --> analysis
  model --> db
  geometry --> db
  analysis --> db
  io --> service
  db --> service
  analysis --> service
  classification --> service
  revision --> service
  service --> reports
  service --> cli
  service --> gui
  adapters --> io
```
No module of the engine imports `db`, `io`, `service`, `gui` or any CAD/PLM package.

## 2.5 Database entity-relationship diagram
```mermaid
erDiagram
  project ||--o{ configuration : has
  project ||--o{ item : owns
  item ||--o{ item_revision : has
  item_revision ||--o{ cad_dataset : has
  configuration ||--o{ occurrence : contains
  item_revision ||--o{ occurrence : "instantiated by"
  occurrence ||--o{ occurrence : "parent_uid (config-scoped)"
  project ||--o{ intrinsic_props : "per def_key+source+content_hash"
  geometry ||--o{ intrinsic_props : "geometry_hash"
  configuration ||--o{ mass_override : has
  configuration ||--o{ allowance : has
  project ||--o{ section_scheme : "per definition_hash"
  configuration ||--o{ calc_job : runs
  calc_job ||--o{ section_fragment : produces
  configuration ||--o{ partition_done : checkpoints
  calc_job ||--o{ validation_result : reports
  configuration ||--o{ snapshot : "immutable"
  configuration ||--o{ import_batch : "file hash"
  project ||--o{ classification_perspective : has
  project ||--o{ material : has
```
Full column list, keys and constraints: `docs/05_database.md`.

## 2.6 Technology selection (requirement §35)

| Option | Decision | Reason |
|---|---|---|
| Python 3.11+ | **selected** | offline wheels, user-level install (no admin), existing tool in this repo is Python, numpy double precision, fast iteration; NX Open also offers Python bindings [L] |
| C#/.NET | not now | natural for NX Open/.NET or Teamcenter .NET SOA clients; an adapter process can be added later behind the same contracts |
| C++ | not now | only needed for an OCCT/ITK kernel adapter |
| NumPy | **selected** (engine's only dependency) | vectorised tensor algebra, `eigh` symmetric eigensolver |
| SciPy | optional, not required | nothing in the engine depends on it |
| SQLite | **selected** for desktop | stdlib, single file, transactions, UPSERT, triggers; no server |
| PostgreSQL | future multi-user | schema written in portable SQL (§05) |
| PySide6 (LGPL) | **selected** UI | Qt widgets, offline wheels; PyQt is GPL/commercial |
| Matplotlib | **selected** plots | mature, embeds in Qt, also PDF reports |
| Plotly | rejected | browser-oriented |
| PyVista/VTK | future (3-D view) | heavy; 2-D lightweight views are sufficient now |
| Open CASCADE | future Mode C kernel candidate | can read STEP/IGES/BREP but **cannot open native NX `.prt` or CATIA V5 files**; Boolean robustness on industrial models must be proven [L] |
| NX Open / CATIA Automation | via existing macros (Level 2) | APIs not verifiable here; isolated behind `GeometryKernel` / `MassPropertiesSource` |
| openpyxl | **selected** | Excel import/export without Excel installed |
