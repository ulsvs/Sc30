# 9. Requirements traceability matrix

Status: **T** implemented and tested · **I** implemented, not (fully) tested · **E** needs industrial access · **F** proposed future work.

| Req. § | Requirement | Module / location | Verification | Status | Known limitation |
|---|---|---|---|---|---|
| 2 | Eight-level diagnosis | `io/export_diagnostics.py` | `test_indented_export_any_depth_and_diagnostics` | T | evidence-based; cannot prove completeness |
| 2,7 | Unlimited depth import (relational / indented) | `io/bom.py` | TC10, `test_indented_and_relational_give_same_mass` | T | – |
| 3 | Benchmarking | `docs/01` | review | T(doc) | several vendor facts [L]/[N] |
| 5 | Modular layers | `docs/02`, package structure | engine imports numpy only | T | – |
| 6 | Level 1 integration | `adapters/files.py`, `service.py` | TC8 & io tests | T | – |
| 6 | Level 2 macros | `adapters/cad_macro.py` | `test_macro_output_normalisation_requires_declared_convention` | I/E | command templates site-specific |
| 6 | Level 3 Teamcenter | `adapters/teamcenter_soa.py` | `test_teamcenter_bomnode_conversion_mock` | E | not run against a server |
| 7 | Occurrence identity, node types, circular/invalid links | `model.py`, `io/bom.py`, `rollup.py` | `test_circular_and_orphan`, `test_reference_suppressed_pattern…` | T | path ids if no persistent id |
| 7 | Qty>1 without placements | `rollup._occurrence_contribution` | `test_missing_mass_inertia_and_quantity…` | T | – |
| 8 | Duplicate prevention (11 causes) | §4.5 table | TC7, TC8, assembly/pattern/allowance/interrupt tests | T | causes 2/10 rely on consistent uids |
| 9 | CAD extraction adapters | `adapters/cad_macro.py`, `io/massprops_io.py` | conversion tests | I/E | no direct NX/CATIA API |
| 9 | Geometry kinds (solid, multi-body, shell, beam, lightweight, supplier) | `geometry/elements.py`, `massprops_io` | primitive tests | T | non-planar shells via mesh only |
| 10 | Sources, precedence, field-level maturity | `model.resolve_props` | `test_missing_mass_inertia…` | T | – |
| 10 | Overrides (atomic/scale/add/mass_only) | `rollup.py` | `test_overrides_atomic_scale_add_mass_only` | T | – |
| 11 | Units, transforms, validation, mirrored, AABB | `units.py`, `transforms.py` | `test_invalid_and_missing_transforms…`, `test_mirrored_component`, `test_row_vector_plmxml_layout`, kg·mm² test | T | – |
| 12 | Full tensor, conventions, reference metadata | `massprops.py`, `massprops_io.py` | TC11, conventions test | T | – |
| 13 | Roll-up, parallel axis, principal, radii, near-degenerate | `massprops.combine/principal` | TC1, TC6, TC11, `test_nearly_repeated_principal_moments` | T | – |
| 14 | Additive M,S,Q; stable accumulation; incremental cache | `geometry.elements.Moments`, `rollup.IncrementalRollup` | TC12, large offset test | T | – |
| 15 | Spatial partitioning C∩Sⱼ, traceable fragments | `partition.py`, `analysis.py`, `db.section_fragment` | TC1–TC5 | T | – |
| 16 | Section definitions, partition vs selection, validation | `sections.py` | TC4 cells, TC9, selection test | T | user-defined regions must be convex (union of convex regions otherwise) |
| 17 | Boundary ownership, tolerances, boundary mass tracking | `geometry/halfspace.py`, elements | TC5 | T | – |
| 18 | Modes A/B/C/D, hybrid | `analysis.FidelityPolicy`, `geometry/*`, `adapters/base.GeometryKernel` | Mode A test, cylinder convergence test | T (A,B,D) / E (C) | no CAD kernel offline |
| 19 | Failure recovery, error log, overlap report | `analysis.py` fallback; `SAME_LOCATION` | `test_geometry_failure_recovers_with_flag` | T | CAD solid interference check needs kernel (E) |
| 20 | Reusable spatial representation, index, whole-element reuse | `GeometryModel`, `_candidate_regions`, `quick` | benchmark cache hit rate | T | arbitrary-region index is linear |
| 21 | Section results about own/ship CG/origin/user point; direct vs summed | `analysis.SectionResult.row`, reconciliation | TC1 | T | – |
| 22 | Reconciliation engine & dashboard | `analysis.reconcile`, GUI Validation | TC1, TC9, mismatch test | T | – |
| 23 | WBS, multiple perspectives, exclusive mode | `classification.py` | GUI stacked plot; breakdown in snapshot | I | rule sets need yard input |
| 24 | Allowances, bounds, distributions, replacement | `model.Allowance`, `rollup.allowance_contribution` | allowance tests | T | – |
| 25 | Configurations, installation status, temporary loads, tanks | `model.Configuration`, `fluids.py` | partial-installation & tank tests | T | free-surface only for convex/mesh interiors |
| 26 | Change detection, cache keys, revision comparison, immutable snapshots | `revision.py`, `db.py` | TC12, snapshot immutability test, GUI test | T | – |
| 27 | Event-driven automation | `docs/03 §3.4` | – | F/E | requires TC admin |
| 28 | Database schema, constraints, transactions, migration, backup | `db.py`, `docs/05` | TC8, interrupted job | T | migrations list empty (v1) |
| 29 | Performance (100k occurrences), background jobs, pause/resume | `bench.py`, GUI worker, `run_section_job` | `docs/results/benchmark_100k.json` | T | pure-Python clipping; see benchmark |
| 30 | Desktop UI workspaces A–H | `gui/app.py` | `test_gui_workspaces`, screenshots `docs/img` | T (smoke) | 3-D view not implemented (2-D lightweight views) |
| 31 | Exports JSON/CSV/TXT/XLSX/PDF, row-limit split, explicit hierarchy | `reports.py` | `test_xlsx_export_has_explicit_hierarchy_and_splits` | T | – |
| 32 | Downstream scope statements | `docs/04 §4.13` | review | T(doc) | – |
| 33 | Automated physical checks 1–20 | see tests list in `docs/results/test_report.txt` | pytest | T | – |
| 34 | Mandatory analytical tests 1–12 + additional | `tests_dmm/*` | pytest | T | CAD-specific tests need CAD (E) |
