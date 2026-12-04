# 11. Implementation status (honest separation)

Evidence: `docs/results/test_report.txt` (actual pytest output), `docs/results/benchmark_100k.json`
(actual measured benchmark), `docs/img/gui_*.png` (actual offscreen screenshots).

## 11.1 Implemented and tested (executed in this repository)
* Mass-property kernel: units, transforms (row/column layouts, validation, mirror), canonical tensor,
  conventions, parallel axis, stable combination, principal axes incl. near-degenerate, radii.
* Additive (M,S,Q) moments; exact partitioning of boxes/prisms (convex), watertight meshes (signed tets),
  planar shells (incl. through-thickness term), beams (segments), point masses; cylinders exact for
  axis-normal cuts and convergent otherwise.
* Section schemes: stations, uniform stations, boxes, plane cells; validation (gaps, overlaps, duplicates,
  reversed); partition and selection mode; boundary ownership; outside complement.
* Mode A fallback with flag, geometry-failure recovery, geometry vs authoritative mass mismatch errors.
* Product model: unlimited depth, occurrence vs definition, quantity without placements, reference /
  suppressed / pattern / temporary / not-installed, overrides (4 kinds), allowances incl. supersession,
  partial installation, tank contents.
* Roll-up, incremental roll-up, reconciliation (mass, first, second moment, inertia about ship CG).
* Imports: relational and indented BOM (CSV/XLSX, incl. Turkish headers), mass properties with mandatory
  convention, geometry JSON; idempotent batches; 8-level export diagnostics.
* SQLite store: schema, immutable snapshots (triggers), resumable section jobs, backup.
* Revision change detection and snapshot comparison.
* Reports: JSON, CSV, TXT, XLSX (explicit hierarchy, row-limit split), PDF.
* Desktop GUI (PySide6): all eight workspaces open and compute in the offscreen smoke test.
* 100 000-occurrence synthetic benchmark (measured, see results).

## 11.2 Implemented but not fully tested
* GUI interactions beyond the smoke test (manual clicking, pause/cancel under real load,
  background image calibration with real drawings) – exercised manually only in screenshots.
* Classification perspectives with real yard rule sets.
* `BatchRunner` (CAD macro execution) – logic covered with a mock, never run with a CAD system.
* Database migrations (list is empty in v1).

## 11.3 Requires industrial access / authorisation
* Teamcenter Level 3 adapter against a live server (read-only SOA via the existing client);
  BOM window settings, revision rules, persistent occurrence ids (procedures P-1, P-5).
* NX / CATIA macros that export mass properties; verification of their inertia sign convention and
  reference point (P-2, P-3).
* Exact CAD-kernel section cutting (Mode C) – needs a licensed kernel/CAD session.
* Validation against approved yard weight reports (P-6).
* Any write-back to PLM (not implemented; would require formal authorisation).

## 11.4 Future work
* Event-driven automation on PLM release events.
* 3-D viewer; non-convex user regions as first-class objects; curved shell elements.
* Compiled clipping kernel (C/Numba) or multiprocessing for boundary-heavy models.
* Multi-user server database.
