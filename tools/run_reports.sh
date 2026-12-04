#!/usr/bin/env bash
# Runs the test suites and (optionally) the benchmark; writes ACTUAL outputs to docs/results.
# Usage: bash tools/run_reports.sh [N_BENCH]   (omit N_BENCH to skip the benchmark)
set -u
cd "$(dirname "$0")/.."
mkdir -p docs/results
export QT_QPA_PLATFORM=offscreen
{
  echo "# test run $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  python3 --version
  python3 -c "import numpy, openpyxl, matplotlib, PySide6; print('numpy', numpy.__version__, 'openpyxl', openpyxl.__version__, 'matplotlib', matplotlib.__version__, 'PySide6', PySide6.__version__)"
  echo
  python3 -m pytest -v -p no:cacheprovider tests_dmm tests 2>&1
  echo "exit code: $?"
} > docs/results/test_report.txt
tail -3 docs/results/test_report.txt
if [ "${1:-}" != "" ]; then
  ( time python3 -m dmm bench --n "$1" ) > "docs/results/benchmark_$1.json" 2> "docs/results/benchmark_$1.time"
  cat "docs/results/benchmark_$1.time"
fi
