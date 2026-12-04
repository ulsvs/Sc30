# Measured results (not estimates)

## Tests – `test_report.txt`
Actual `pytest -v` output of `tests_dmm` (DMM, 50 tests) and `tests` (existing tool, 16 tests):
**66 passed**. Re-generate with `bash tools/run_reports.sh`.

## Benchmark – `benchmark_100k.json`, `benchmark_100k.time`
Command: `python3 -m dmm bench --n 100000` (synthetic model, 1.0 m stations, single process,
Python 3.13, x86_64 cloud container; wall time 5 m 50 s).

| measure | value |
|---|---|
| occurrences (incl. assemblies) / included part contributions | 119 608 / 100 000 |
| unique definitions / CAD models opened | 50 / 0 |
| model build | 1.8 s |
| roll-up (mass, CG, tensor) | 24.8 s |
| section partition, first run (120 sections) | 250.1 s |
| fragments / boundary-crossing contributions | 298 983 / 96 366 |
| reconciliation | passed |
| section partition, second run (every fragment from cache) | 72.9 s |
| `cache_hit_rate` field | 0.5 = cumulative over both runs (run 1 all misses, run 2 all hits) |
| incremental update after one change (7 nodes recomputed) | 0.0012 s |
| peak RSS | 1 099 MB |
| failed calculations | 0 |

Interpretation: the dominant cost is pure-Python clipping of the 96 % of contributions that cross a
station (the synthetic generator deliberately places long members across stations). The cached run
is still 73 s because fragment-key hashing, aggregation and the reconciliation are done in Python per
contribution; this is the main optimisation target (docs/11 §11.4). No other hardware was measured.
