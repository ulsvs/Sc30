"""Command-line interface (also the batch/automation entry point).

    python -m dmm synth  OUTDIR [--blocks N]
    python -m dmm import DB --bom F [--massprops F --geometry F --allowances F --overrides F] [--config NAME]
    python -m dmm calc   DB [--config NAME] [--select UID ...] [--stations 0,12,24 | --step 5 --range 0 96]
                            [--axis x] [--mode partition|selection] [--snapshot LABEL] [--out DIR]
    python -m dmm diagnose-export FILE.xlsx
    python -m dmm compare DB SNAP_ID_A SNAP_ID_B [--out FILE.json]
    python -m dmm snapshots DB
    python -m dmm bench [--n 100000]
    python -m dmm gui [DB]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def _print_issues(issues, limit=15):
    by = {}
    for i in issues:
        by.setdefault((i.severity, i.code), []).append(i)
    for (s, c), lst in sorted(by.items()):
        print(f"  {s:<7} {c:<24} x{len(lst):<5} e.g. {lst[0].message[:110]}")


def cmd_synth(a):
    from .synthetic import write_dataset
    print(json.dumps(write_dataset(a.outdir, n_blocks=a.blocks), indent=1))


def cmd_import(a):
    from .service import import_allowances, import_bom, import_massprops, import_overrides, open_session
    s = open_session(a.db, a.project, a.config)
    pid = s.store.project_of(s.config_id)
    reps = []
    if a.bom:
        reps.append(import_bom(s.store, s.config_id, a.bom, default_layout=a.layout, default_unit=a.unit,
                               attach_to=a.attach_to, uid_prefix=a.uid_prefix))
    if a.massprops:
        reps.append(import_massprops(s.store, pid, a.massprops, a.geometry))
    if a.allowances:
        reps.append(import_allowances(s.store, s.config_id, a.allowances))
    if a.overrides:
        reps.append(import_overrides(s.store, s.config_id, a.overrides))
    for r in reps:
        print(f"{r.kind:<10} {Path(r.file).name:<28} {'SKIPPED (identical file already imported)' if r.skipped_duplicate else r.stats}")
        _print_issues(r.issues)


def _scheme_from_args(a, result):
    from .sections import stations
    if a.stations:
        pos = [float(v) for v in a.stations.split(",")]
    elif a.step:
        lo, hi = a.range
        n = int(round((hi - lo) / a.step))
        pos = [lo + i * a.step for i in range(n + 1)]
        if pos[-1] < hi - 1e-12:
            pos.append(hi)
    else:
        return None
    return stations("CLI", pos, a.axis, mode=a.mode)


def cmd_calc(a):
    from .reports import export_all, summary_lines
    from .service import open_session
    s = open_session(a.db, a.project, a.config)
    t0 = time.perf_counter()
    s.load()
    r = s.calculate(a.select or None)
    scheme = _scheme_from_args(a, r)
    if scheme is not None:
        s.sections(scheme)
    snap = s.snapshot(a.snapshot or "calc")
    print("\n".join(summary_lines(snap)))
    if a.snapshot:
        sid, new = s.store.save_snapshot(s.config_id, a.snapshot, snap)
        print(f"\nsnapshot #{sid} {'saved' if new else 'identical to an existing snapshot'}")
    if a.out:
        files = export_all(a.out, s.model, r, snap)
        print("\nexported:", *files, sep="\n  ")
    print(f"\ntimings: {json.dumps({k: round(v, 4) for k, v in s.timings.items()})}, total {time.perf_counter() - t0:.3f}s")


def cmd_diag(a):
    from .io.export_diagnostics import diagnose
    print(json.dumps(diagnose(a.file), indent=1, default=str))


def cmd_compare(a):
    from .db import Store
    from .revision import compare_snapshots
    st = Store(a.db)
    c = compare_snapshots(st.load_snapshot(a.a), st.load_snapshot(a.b))
    print(json.dumps({k: c[k] for k in ("from", "to", "mass_kg", "cg", "n_changes") if k in c}, indent=1))
    for r in c["top"][:20]:
        print(f"  {r['change']:<8} {r['mass_diff']:+12.3f} kg  shift {r['cg_shift_m'] or 0:8.4f} m  {r['id']}  ({r['reason']})")
    if a.out:
        Path(a.out).write_text(json.dumps(c, indent=1, default=str))


def cmd_snapshots(a):
    from .db import Store
    for s in Store(a.db).snapshots():
        print(s)


def cmd_bench(a):
    from .bench import run
    print(json.dumps(run(a.n), indent=1, default=str))


def cmd_gui(a):
    from .gui.app import main
    main(a.db)


def main(argv=None):
    p = argparse.ArgumentParser(prog="dmm", description="Digital Mass Model / Mass Properties Management")
    sub = p.add_subparsers(required=True)
    x = sub.add_parser("synth", help="write the synthetic ship dataset")
    x.add_argument("outdir")
    x.add_argument("--blocks", type=int, default=8)
    x.set_defaults(f=cmd_synth)
    for name, f in (("import", cmd_import), ("calc", cmd_calc)):
        x = sub.add_parser(name)
        x.add_argument("db")
        x.add_argument("--project", default="default")
        x.add_argument("--config", default="design")
        x.set_defaults(f=f)
        if name == "import":
            x.add_argument("--bom")
            x.add_argument("--massprops")
            x.add_argument("--geometry")
            x.add_argument("--allowances")
            x.add_argument("--overrides")
            x.add_argument("--layout", default="column_vector", choices=["column_vector", "row_vector"])
            x.add_argument("--unit", default="mm")
            x.add_argument("--attach-to", default=None)
            x.add_argument("--uid-prefix", default="")
        else:
            x.add_argument("--select", nargs="*")
            x.add_argument("--stations")
            x.add_argument("--step", type=float)
            x.add_argument("--range", type=float, nargs=2, default=(0.0, 100.0))
            x.add_argument("--axis", default="x", choices=["x", "y", "z"])
            x.add_argument("--mode", default="partition", choices=["partition", "selection"])
            x.add_argument("--snapshot")
            x.add_argument("--out")
    x = sub.add_parser("diagnose-export")
    x.add_argument("file")
    x.set_defaults(f=cmd_diag)
    x = sub.add_parser("compare")
    x.add_argument("db")
    x.add_argument("a", type=int)
    x.add_argument("b", type=int)
    x.add_argument("--out")
    x.set_defaults(f=cmd_compare)
    x = sub.add_parser("snapshots")
    x.add_argument("db")
    x.set_defaults(f=cmd_snapshots)
    x = sub.add_parser("bench")
    x.add_argument("--n", type=int, default=100000)
    x.set_defaults(f=cmd_bench)
    x = sub.add_parser("gui")
    x.add_argument("db", nargs="?")
    x.set_defaults(f=cmd_gui)
    a = p.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    sys.exit(main())
