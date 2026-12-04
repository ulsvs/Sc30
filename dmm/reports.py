"""Snapshots and exports (JSON, CSV, TXT, XLSX, PDF).

Hierarchy is exported relationally (level, parent id, full path) - never via outline
grouping only.  Sheets exceeding Excel's 1,048,576-row limit are split, not truncated.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from . import CALC_VERSION, __version__
from .analysis import SectionAnalysis
from .model import ProductModel
from .rollup import RollupResult

EXCEL_MAX_ROWS = 1_048_576


def _tensor(p):
    I = p.inertia
    return {"Ixx": I[0, 0], "Iyy": I[1, 1], "Izz": I[2, 2], "Ixy": I[0, 1], "Ixz": I[0, 2], "Iyz": I[1, 2]}


def ledger_rows(model: ProductModel, result: RollupResult) -> list[dict]:
    rows = []
    for c in result.ledger:
        o = model.occurrences.get(c.node_uid)
        d = {"id": c.id, "kind": c.kind, "status": c.status, "reason": c.reason, "def_key": c.def_key,
             "path": model.path(c.node_uid) if o else "", "level": model.depth(c.node_uid) if o else None,
             "parent_id": o.parent_uid if o else None, "quantity": c.quantity,
             "mass": c.mass, "estimated": c.estimated, "inertia_known": c.inertia_known,
             "mass_source": c.sources.get("mass"), "cg_source": c.sources.get("cg"),
             "inertia_source": c.sources.get("inertia"), "category": c.category,
             "has_geometry": c.geometry is not None,
             "cg": None if c.props is None else [round(v, 12) for v in c.props.cg.tolist()]}
        if c.props is not None:
            d.update({k: float(v) for k, v in _tensor(c.props).items()})
        rows.append(d)
    return rows


def structure_rows(model: ProductModel, result: RollupResult) -> list[dict]:
    rows = []
    for r in result.roots:
        for u in model.iter_subtree(r):
            o = model.occurrences[u]
            a = result.node_agg.get(u)
            d = {"uid": u, "parent_uid": o.parent_uid, "level": model.depth(u), "path": model.path(u),
                 "item_id": o.item_id, "revision": o.revision, "name": o.name, "node_type": o.node_type,
                 "quantity": o.quantity, "install_status": o.install_status}
            if a is not None:
                d.update({"rollup_mass_kg": a.mass_known, "located_mass_kg": a.located.mass,
                          "unknown_mass_count": a.n_unknown_mass, "complete": a.complete})
                if a.located.mass > 0:
                    d.update({"cg_x": a.located.cg[0], "cg_y": a.located.cg[1], "cg_z": a.located.cg[2],
                              **_tensor(a.located)})
            rows.append(d)
    return rows


def snapshot(model: ProductModel, result: RollupResult, analysis: SectionAnalysis | None, label: str,
             breakdowns: dict | None = None) -> dict:
    tot = result.total
    snap = {"label": label, "software": __version__, "calc_version": CALC_VERSION,
            "configuration": result.config.name, "roots": result.roots,
            "conventions": {"units": "SI (kg, m, kg*m^2)",
                            "inertia": "canonical tensor, off-diagonal = -P_ij, P_xy = ∫xy dm",
                            "reference": "inertia about CG in ship axes unless stated"},
            "total": tot.as_dict(), "ledger": ledger_rows(model, result),
            "issues": [i.as_dict() for i in result.issues], "breakdowns": breakdowns or {}}
    if tot.located.mass > 0:
        snap["total"]["inertia_about_origin"] = _tensor_about(tot.located, (0, 0, 0))
        snap["total"]["radii_of_gyration_about_cg_ship_axes"] = tot.located.radii_of_gyration().tolist()
    if analysis is not None:
        cg = tot.located.cg
        snap["scheme"] = analysis.scheme.to_json()
        snap["sections"] = [s.row(cg) for s in analysis.sections]
        snap["outside_mass_kg"] = analysis.outside.mass
        snap["unlocated_mass_kg"] = analysis.unlocated_mass
        snap["reconciliation"] = {"passed": analysis.reconciliation.passed, "ship": analysis.reconciliation.ship,
                                  "checks": analysis.reconciliation.checks,
                                  "failed_contributions": [r for r in analysis.reconciliation.per_contribution
                                                           if not r["passed"]][:1000]}
        snap["section_issues"] = [i.as_dict() for i in analysis.issues]
    return json.loads(json.dumps(snap, default=_np))


def _tensor_about(p, point):
    I = p.inertia_about(point)
    return {"Ixx": I[0, 0], "Iyy": I[1, 1], "Izz": I[2, 2], "Ixy": I[0, 1], "Ixz": I[0, 2], "Iyz": I[1, 2]}


def _np(o):
    if isinstance(o, (np.floating, np.integer, np.bool_)):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, (set, tuple)):
        return list(o)
    raise TypeError(type(o))


def write_json(path, snap: dict):
    Path(path).write_text(json.dumps(snap, indent=1, default=_np), encoding="utf-8")


def write_csv(path, rows: list[dict]):
    keys: list[str] = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, keys)
        w.writeheader()
        for r in rows:
            w.writerow({k: json.dumps(v) if isinstance(v, (list, dict)) else v for k, v in r.items()})


def summary_lines(snap: dict) -> list[str]:
    t = snap["total"]
    L = [f"Digital Mass Model report: {snap['label']}  (configuration {snap['configuration']}, {snap['calc_version']})",
         f"Conventions: {snap['conventions']}", "",
         f"Known mass            : {t['mass_known_kg']:.3f} kg",
         f"  located (with CG)   : {t['mass_located_kg']:.3f} kg",
         f"  unlocated           : {t['mass_unlocated_kg']:.3f} kg",
         f"  without inertia     : {t['mass_without_inertia_kg']:.3f} kg (treated as point masses)",
         f"  estimated           : {t['mass_estimated_kg']:.3f} kg",
         f"Unknown-mass items    : {t['n_unknown_mass']}",
         "Completeness          : " + ("COMPLETE" if t["complete"] else "INCOMPLETE (" + ", ".join(
             r for r, c in (("unknown-mass items", t["n_unknown_mass"]), ("unlocated mass", t["mass_unlocated_kg"]),
                            ("mass without inertia", t["mass_without_inertia_kg"])) if c) + ")")]
    if t["mass_upper_kg"] is not None:
        L.append(f"Mass bounds           : {t['mass_lower_kg']:.3f} .. {t['mass_upper_kg']:.3f} kg")
    if "located" in t:
        lo = t["located"]
        L += [f"CG (m)                : X={lo['cg_m'][0]:.4f}  Y={lo['cg_m'][1]:.4f}  Z={lo['cg_m'][2]:.4f}",
              "Inertia about CG, ship axes (kg*m^2):",
              f"  Ixx={lo['Ixx']:.6g}  Iyy={lo['Iyy']:.6g}  Izz={lo['Izz']:.6g}",
              f"  Ixy={lo['Ixy']:.6g}  Ixz={lo['Ixz']:.6g}  Iyz={lo['Iyz']:.6g}",
              f"Principal moments     : {', '.join(f'{v:.6g}' for v in lo['principal_moments'])}",
              f"Radii of gyration (about CG, ship axes): {', '.join(f'{v:.4f}' for v in t['radii_of_gyration_about_cg_ship_axes'])} m"]
    if "sections" in snap:
        L += ["", f"Sections ({snap['scheme']['mode']} mode): {len(snap['sections'])}; outside {snap['outside_mass_kg']:.3f} kg; "
              f"unlocated {snap['unlocated_mass_kg']:.3f} kg",
              f"{'section':<8} {'name':<24} {'mass kg':>14} {'cg_x':>10} {'cg_y':>9} {'cg_z':>9}"]
        for s in snap["sections"]:
            L.append(f"{s['section']:<8} {s['name'][:24]:<24} {s['mass_kg']:>14.3f} {s.get('cg_x', float('nan')):>10.3f} "
                     f"{s.get('cg_y', float('nan')):>9.3f} {s.get('cg_z', float('nan')):>9.3f}")
        r = snap["reconciliation"]
        L.append(f"Reconciliation: {'PASSED' if r['passed'] else 'NOT PASSED'}")
        for c in r["checks"]:
            L.append(f"  {c['check']}: {c['value']} (limit {c['limit']}) {'ok' if c['passed'] else 'FAIL'}")
    sev = {}
    for i in snap["issues"] + snap.get("section_issues", []):
        sev[(i["severity"], i["code"])] = sev.get((i["severity"], i["code"]), 0) + 1
    L += ["", "Issues:"] + [f"  {s:<8} {c:<24} {n}" for (s, c), n in sorted(sev.items())]
    return L


def write_txt(path, snap: dict):
    Path(path).write_text("\n".join(summary_lines(snap)) + "\n", encoding="utf-8")


def write_xlsx(path, model: ProductModel, result: RollupResult, snap: dict):
    from openpyxl import Workbook
    wb = Workbook(write_only=True)

    def sheet(name, rows):
        if not rows:
            ws = wb.create_sheet(name)
            ws.append(["(no rows)"])
            return
        keys: list[str] = []
        for r in rows:
            for k in r:
                if k not in keys:
                    keys.append(k)
        per = EXCEL_MAX_ROWS - 1
        for part in range(0, len(rows), per):
            ws = wb.create_sheet(name if part == 0 else f"{name}_{part // per + 1}")
            ws.append(keys)
            for r in rows[part:part + per]:
                ws.append([json.dumps(r.get(k)) if isinstance(r.get(k), (list, dict)) else r.get(k) for k in keys])

    sheet("Summary", [{"line": ln} for ln in summary_lines(snap)])
    sheet("Structure", structure_rows(model, result))
    sheet("Ledger", snap["ledger"])
    if "sections" in snap:
        sheet("Sections", snap["sections"])
        sheet("Reconciliation", snap["reconciliation"]["checks"] + snap["reconciliation"]["failed_contributions"])
    for name, b in snap.get("breakdowns", {}).items():
        sheet(f"WBS_{name}"[:31], [{"category": k, **v} for k, v in b.items() if not k.startswith("_")])
    sheet("Issues", snap["issues"] + snap.get("section_issues", []))
    sheet("Conventions", [{"key": k, "value": v} for k, v in snap["conventions"].items()])
    wb.save(path)


def write_pdf(path, snap: dict):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.backends.backend_pdf import PdfPages
    with PdfPages(path) as pdf:
        lines = summary_lines(snap)
        for i in range(0, len(lines), 60):
            fig = plt.figure(figsize=(8.27, 11.69))
            fig.text(0.05, 0.97, "\n".join(lines[i:i + 60]), va="top", family="monospace", fontsize=7)
            pdf.savefig(fig)
            plt.close(fig)
        if snap.get("sections"):
            secs = [s for s in snap["sections"]]
            fig, axs = plt.subplots(3, 1, figsize=(8.27, 11.69))
            x = range(len(secs))
            axs[0].bar(x, [s["mass_kg"] for s in secs], color="#4C72B0")
            axs[0].set_ylabel("mass [kg]")
            axs[0].set_title("Section mass")
            axs[1].plot(x, np.cumsum([s["mass_kg"] for s in secs]), color="#4C72B0")
            axs[1].set_ylabel("cumulative mass [kg]")
            for k, c in (("Ixx_shipcg", "#4C72B0"), ("Iyy_shipcg", "#DD8452"), ("Izz_shipcg", "#55A868")):
                axs[2].plot(x, [s.get(k, 0.0) for s in secs], label=k, color=c)
            axs[2].set_ylabel("kg·m² about ship CG")
            axs[2].legend()
            for a in axs:
                a.set_xticks(list(x))
                a.set_xticklabels([s["section"] for s in secs], rotation=90, fontsize=5)
            fig.tight_layout()
            pdf.savefig(fig)
            plt.close(fig)


def export_all(outdir, model, result, snap, stem="dmm"):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / f"{stem}.json", snap)
    write_txt(out / f"{stem}.txt", snap)
    write_csv(out / f"{stem}_ledger.csv", snap["ledger"])
    write_csv(out / f"{stem}_structure.csv", structure_rows(model, result))
    if snap.get("sections"):
        write_csv(out / f"{stem}_sections.csv", snap["sections"])
    write_xlsx(out / f"{stem}.xlsx", model, result, snap)
    try:
        write_pdf(out / f"{stem}.pdf", snap)
    except ImportError:
        pass
    return sorted(str(p) for p in out.glob(f"{stem}*"))
