# 7. Developer documentation

## 7.1 Project layout
```
dmm/
  units.py transforms.py massprops.py        numerical core
  geometry/halfspace.py geometry/elements.py exact integration & clipping
  sections.py partition.py analysis.py       spatial partitioning, reconciliation
  model.py rollup.py classification.py       product structure, ledger, WBS
  fluids.py revision.py issues.py            tanks, change detection, issue catalogue
  db.py service.py reports.py                persistence, orchestration, exports
  io/ (tabular, bom, massprops_io, geometry_io, export_diagnostics)
  adapters/ (base, files, cad_macro, teamcenter_soa)
  gui/app.py                                 PySide6 UI
  synthetic.py bench.py cli.py
tests_dmm/                                   engineering verification tests
tools/gui_screenshots.py, tools/run_reports.sh
examples/                                    synthetic dataset & example inputs
docs/                                        this documentation, results/
tc_rev_compare/, tests/                      pre-existing revision comparison tool (unchanged)
```

## 7.2 Rules for contributors
* Engine modules must not import db/io/service/gui or CAD/PLM packages.
* Every new physical quantity enters through `units.py`; every new inertia source declares its
  sign convention and reference point.
* New element types implement `moments`, `transformed`, `clip`/`partition`, `vertices`,
  `to_json`, and need an analytical test whose expected values are written by hand or come
  from an independent method (Monte Carlo, closed form), never from the same function.
* Change of any numerical method ⇒ bump `CALC_VERSION`.
* New double-counting risk ⇒ add a row to the §4.5 table and a test.

## 7.3 Extension points
* `ProductStructureSource`, `MassPropertiesSource`, `GeometryKernel` (adapters/base.py).
* `Perspective`/`Rule` for classification; `FidelityPolicy`, `Tolerances` for analysis.
* `MIGRATIONS` in db.py for schema changes.

## 7.4 Tests and reports
```
python -m pytest -q tests_dmm            # engineering tests (GUI test runs offscreen)
python -m pytest -q tests                # pre-existing tool
bash tools/run_reports.sh                # writes docs/results/test_report.txt + benchmark
```
