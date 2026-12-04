# 6. User manual

## 6.1 Start
```
python -m dmm gui  ship.db          # desktop application (creates the DB if missing)
python -m dmm --help                # command line
```
Example data: `examples/synthetic_ship/` (synthetic, no real engineering data).

## 6.2 Typical workflow (GUI)
1. **File → Open / create database.** Choose or type the configuration name
   (e.g. `design`, `pre-launch`) and press *Load configuration*.
2. **File → Import BOM…** (CSV/XLSX, relational or indented; any depth). You are asked for
   the 16-value transform layout (column-vector or PLM XML row-vector) and the length unit.
   Importing the same file again changes nothing.
3. **File → Import mass properties (+geometry)…** CAD macro / supplier / measured tables;
   optionally the analytical geometry JSON for spatial partitioning.
4. **File → Import allowances / overrides…** (JSON).
5. The roll-up runs automatically (*Calculate*). Tick nodes in **Product Structure** and press
   *Calculate checked selection* to calculate any combination of assemblies; overlapping
   selections are counted once.
6. **Sections**: choose uniform stations (any interval: 0.1 m, 0.5 m, 1 m, 5 m…), custom
   stations, or inclined planes (cells); *Validate definition* (overlaps, gaps,
   duplicates, reversed planes, empty regions); *Run section mass & inertia*. The job runs
   in the background; *Pause / cancel* stops after the current batch and a re-run resumes.
7. **Mass Distribution / Inertia Distribution / Ship View**: plots; the inertia view lets you
   switch between section-centroidal tensors (not additive) and contributions about a
   common point (additive, optionally cumulative). Ship View can underlay an approved
   side/top/front image calibrated with two reference points (pixel → ship coordinates).
8. **Validation**: reconciliation checks and all issues; double-click navigates to the
   occurrence in the structure tree.
9. **File → Save snapshot…** stores an immutable, reproducible result. **Revision
   Comparison** compares any two snapshots (mass, CG shift, tensor, added/removed/changed
   occurrences with reasons, section deltas).
10. **File → Export report…** JSON, TXT, CSV (ledger/structure/sections), XLSX (explicit
    level, parent id, full path; sheets split at the Excel row limit), PDF.

## 6.3 Reading the results
* **Known mass** = sum of all contributions with a known mass. If *Unknown-mass items* > 0
  the dashboard shows **INCOMPLETE**: the figure is not a verified ship mass.
* **Located mass** is the part with known CG; CG and inertia are computed from it.
  *Unlocated* (no placement/CG) and *without inertia* (point masses) are listed separately.
* All tensors are canonical (off-diagonal = −product of inertia), in ship axes, about the
  point stated in the column/heading (CG, ship CG, origin or user point).
* Section table rows OUTSIDE and UNLOCATED close the mass balance.
* Section allocation methods: exact geometry, converged discretisation (*Approx. geom.*
  column) or Mode A (*Mode A* column – CG allocation, approximate).

## 6.4 Command line
```
python -m dmm synth OUT [--blocks 8]
python -m dmm import DB --bom F [--layout row_vector] [--unit mm] [--attach-to UID]
                     [--massprops F --geometry F] [--allowances F] [--overrides F] [--config NAME]
python -m dmm calc DB [--select UID ...] [--step 1 --range 0 96 | --stations 0,12,24] [--axis x]
                   [--mode partition|selection] [--snapshot LABEL] [--out DIR]
python -m dmm snapshots DB
python -m dmm compare DB ID_A ID_B [--out diff.json]
python -m dmm diagnose-export export.xlsx
python -m dmm bench --n 100000
```
