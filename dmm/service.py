"""Application service layer: orchestrates import -> roll-up -> sections -> snapshot.

GUI and CLI call only this module (no engineering logic in presentation code).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .analysis import FidelityPolicy, FragmentCache, SectionAnalysis, Tolerances, analyse_sections
from .classification import Perspective, breakdown, classifier_for, default_perspectives
from .db import Store
from .io.bom import load_bom
from .io.geometry_io import load_geometry
from .io.massprops_io import load_massprops
from .io.tabular import file_hash
from .issues import ERROR, INFO, Issue
from .model import Configuration, ProductModel
from .rollup import RollupResult, rollup
from .sections import SectionScheme


@dataclass
class ImportReport:
    file: str
    kind: str
    skipped_duplicate: bool
    stats: dict = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)


def import_bom(store: Store, config_id: int, path, **opts) -> ImportReport:
    pid = store.project_of(config_id)
    with store.conn:
        b = store.begin_batch(pid, config_id, "bom", Path(path).name, file_hash(path), opts)
        if b is None:
            return ImportReport(str(path), "bom", True, {}, [Issue(INFO, "IMPORT", f"{Path(path).name}: identical file "
                                                                "already imported - no change", "import", str(path))])
        res = load_bom(path, **opts)
        uids = [o.uid for o in res.occurrences]
        dup = {u for u in uids if uids.count(u) > 1} if len(uids) < 5000 else _dups(uids)
        if dup:
            res.issues.append(Issue(ERROR, "IMPORT", f"{len(dup)} occurrence ids repeated within the file; "
                                    "later rows replace earlier ones", "import", str(path)))
        stats = store.upsert_occurrences(config_id, res.occurrences, b)
        for uid, a, bb in stats.pop("mixed_revision"):
            res.issues.append(Issue(ERROR, "MIXED_REVISION", f"{uid}: was {a}, now {bb} (latest import kept)",
                                    "occurrence", uid))
        stats["max_depth"] = res.max_depth
        store.conn.execute("UPDATE import_batch SET rows=? WHERE id=?", (len(res.occurrences), b))
        store.audit("import_bom", f"{path} {stats}")
    return ImportReport(str(path), "bom", False, stats, res.issues)


def _dups(uids):
    seen, dup = set(), set()
    for u in uids:
        (dup if u in seen else seen).add(u)
    return dup


def import_massprops(store: Store, project_id: int, path, geometry_file=None, default_source="cad") -> ImportReport:
    with store.conn:
        opts = {"geometry": str(geometry_file or ""), "default_source": default_source}
        key = file_hash(path) + (file_hash(geometry_file) if geometry_file else "")
        b = store.begin_batch(project_id, None, "massprops", Path(path).name, key, opts)
        if b is None:
            return ImportReport(str(path), "massprops", True)
        recs, issues, georefs = load_massprops(path, default_source)
        if geometry_file:
            geoms = load_geometry(geometry_file)
            for r in recs:
                g = georefs.get(r.def_key)
                if g:
                    if g in geoms:
                        r.geometry = geoms[g]
                        issues.extend(Issue(ERROR, "GEOMETRY", f"{r.def_key}: {m}", "definition", r.def_key)
                                      for m in r.geometry.validate())
                    else:
                        issues.append(Issue(ERROR, "GEOMETRY", f"{r.def_key}: geometry '{g}' not found",
                                            "definition", r.def_key))
        n = store.upsert_props(project_id, recs, b)
        store.audit("import_massprops", f"{path} new={n}")
    return ImportReport(str(path), "massprops", False, {"records": len(recs), "new": n}, issues)


@dataclass
class Session:
    """In-memory working set for one configuration (used by GUI and CLI)."""
    store: Store
    config_id: int
    model: ProductModel = None
    result: RollupResult = None
    analysis: SectionAnalysis | None = None
    perspectives: list[Perspective] = field(default_factory=default_perspectives)
    cache: FragmentCache = field(default_factory=FragmentCache)
    timings: dict = field(default_factory=dict)

    def load(self):
        t = time.perf_counter()
        self.model = self.store.load_model(self.config_id)
        self.timings["load_s"] = time.perf_counter() - t
        return self.model

    def calculate(self, selection=None, cfg: Configuration | None = None) -> RollupResult:
        if self.model is None:
            self.load()
        cfg = cfg or self.store.config_settings(self.config_id)
        t = time.perf_counter()
        self.result = rollup(self.model, selection, cfg)
        self.timings["rollup_s"] = time.perf_counter() - t
        return self.result

    def classify(self):
        return classifier_for(self.model, self.perspectives[0]) if self.perspectives else None

    def sections(self, scheme: SectionScheme, policy: FidelityPolicy | None = None, tol: Tolerances | None = None,
                 ref_point=None) -> SectionAnalysis:
        if self.result is None:
            self.calculate()
        t = time.perf_counter()
        self.analysis = analyse_sections(self.result, scheme, policy, tol, self.cache, self.classify(), ref_point)
        self.timings["sections_s"] = time.perf_counter() - t
        self.store.save_scheme(self.store.project_of(self.config_id), scheme)
        return self.analysis

    def breakdowns(self) -> dict:
        out = {}
        for p in self.perspectives:
            out[p.name], _ = breakdown(self.model, self.result, p)
        return out

    def snapshot(self, label: str) -> dict:
        from .reports import snapshot
        return snapshot(self.model, self.result, self.analysis, label, self.breakdowns())

    def save_snapshot(self, label: str):
        return self.store.save_snapshot(self.config_id, label, self.snapshot(label))


def open_session(db_path, project: str = "default", configuration: str = "design") -> Session:
    store = Store(db_path)
    pid = store.project(project)
    cid = store.configuration(pid, configuration)
    return Session(store, cid)


def ship_cg(result: RollupResult) -> np.ndarray:
    return result.total.located.cg


def import_allowances(store: Store, config_id: int, path) -> ImportReport:
    import json as _json
    from .model import Allowance
    items = _json.loads(Path(path).read_text(encoding="utf-8"))
    with store.conn:
        for d in items:
            d = dict(d)
            for k in ("supersede_items", "supersede_occurrences", "effectivity"):
                d[k] = tuple(d.get(k) or ())
            store.upsert_allowance(config_id, Allowance(**d))
        store.audit("import_allowances", str(path))
    return ImportReport(str(path), "allowances", False, {"allowances": len(items)})


def import_overrides(store: Store, config_id: int, path) -> ImportReport:
    """JSON list: {id, occurrence_uid, kind, mass, cg?, inertia?, frame?, source?, reason?, approved_by?,
    confirmed_uniform?}  (SI units)."""
    import json as _json
    from .model import Override
    items = _json.loads(Path(path).read_text(encoding="utf-8"))
    with store.conn:
        for d in items:
            store.upsert_override(config_id, Override(
                d["id"], d["occurrence_uid"], d["kind"], float(d["mass"]),
                None if d.get("cg") is None else np.asarray(d["cg"], float),
                None if d.get("inertia") is None else np.asarray(d["inertia"], float), d.get("frame", "ship"),
                d.get("source", "approved"), d.get("reason", ""), d.get("approved_by", ""),
                bool(d.get("confirmed_uniform", False))))
        store.audit("import_overrides", str(path))
    return ImportReport(str(path), "overrides", False, {"overrides": len(items)})
