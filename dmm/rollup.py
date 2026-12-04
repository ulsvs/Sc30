"""Mass and inertia roll-up with a traceable contribution ledger.

Rules (duplicate prevention):
  * Every physical occurrence contributes at most once (keyed by occurrence uid).
  * Overlapping selections are reduced to their top-most selected nodes.
  * Assembly / pattern nodes with physically counted children: their own properties are
    NOT added (children are used).  If no child carries mass, the assembly's own
    properties are used as an atomic mass object.
  * An 'atomic' override replaces the subtree; children are recorded as superseded.
  * Reference / suppressed / not-installed nodes are excluded with a reason.
  * Allowances are excluded when their superseding physical data are counted.
Contributions with unknown mass are counted separately and never as zero.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np

from . import transforms as tfm
from .geometry.elements import ConvexSolid, GeometryModel, PointMass, Segment, Shell
from .issues import ERROR, INFO, WARNING, Issue
from .massprops import MassProps, check_tensor, combine
from .model import (ASSEMBLY, COUNTED_STATUSES, ESTIMATED_SOURCES, GROUP, INSTALLED, PARTIAL, PATTERN, PHANTOM,
                    REFERENCE, TEMPORARY, UNKNOWN, Allowance, Configuration, IntrinsicProps, Override,
                    ProductModel)


@dataclass
class Contribution:
    id: str
    kind: str                         # occurrence | allowance | override-atomic | override-add | override-residual
    node_uid: str                     # occurrence the contribution belongs to (for tree roll-up)
    status: str = "included"          # included | excluded | superseded | unknown
    reason: str = ""
    mass: float | None = None         # total known mass (incl. quantity)
    props: MassProps | None = None    # located properties (ship frame), None if CG unknown
    inertia_known: bool = False
    estimated: bool = False
    sources: dict = field(default_factory=dict)
    def_key: str = ""
    geometry: GeometryModel | None = None   # ship-frame spatial representation, if any
    mass_lower: float | None = None
    mass_upper: float | None = None
    quantity: int = 1
    category: str = ""
    transform: np.ndarray | None = None

    @property
    def located(self) -> bool:
        return self.props is not None


@dataclass
class Agg:
    """Aggregate with explicit completeness accounting."""
    located: MassProps = field(default_factory=MassProps.zero)
    mass_known: float = 0.0
    mass_unlocated: float = 0.0
    mass_no_inertia: float = 0.0
    mass_estimated: float = 0.0
    mass_lower: float = 0.0
    mass_upper: float = 0.0
    n_contrib: int = 0
    n_unknown_mass: int = 0
    bounds_complete: bool = True

    @staticmethod
    def of(c: Contribution) -> "Agg":
        if c.status != "included":
            return Agg()
        if c.mass is None:
            return Agg(n_unknown_mass=1, bounds_complete=False)
        located = c.props if c.props is not None else MassProps.zero()
        lo = c.mass_lower if c.mass_lower is not None else c.mass
        hi = c.mass_upper if c.mass_upper is not None else c.mass
        return Agg(located, c.mass, 0.0 if c.props is not None else c.mass,
                   c.mass if (c.props is not None and not c.inertia_known) else 0.0,
                   c.mass if c.estimated else 0.0, lo, hi, 1, 0, True)

    @staticmethod
    def combine(items) -> "Agg":
        items = list(items)
        a = Agg()
        a.located = combine([i.located for i in items])
        for i in items:
            a.mass_known += i.mass_known
            a.mass_unlocated += i.mass_unlocated
            a.mass_no_inertia += i.mass_no_inertia
            a.mass_estimated += i.mass_estimated
            a.mass_lower += i.mass_lower
            a.mass_upper += i.mass_upper
            a.n_contrib += i.n_contrib
            a.n_unknown_mass += i.n_unknown_mass
            a.bounds_complete &= i.bounds_complete
        return a

    @property
    def complete(self) -> bool:
        return self.n_unknown_mass == 0 and self.mass_unlocated == 0 and self.mass_no_inertia == 0

    def as_dict(self) -> dict:
        d = {"mass_known_kg": self.mass_known, "mass_located_kg": self.located.mass,
             "mass_unlocated_kg": self.mass_unlocated, "mass_without_inertia_kg": self.mass_no_inertia,
             "mass_estimated_kg": self.mass_estimated, "mass_lower_kg": self.mass_lower,
             "mass_upper_kg": self.mass_upper if self.bounds_complete else None,
             "n_contributions": self.n_contrib, "n_unknown_mass": self.n_unknown_mass,
             "complete": self.complete}
        if self.located.mass > 0:
            d["located"] = self.located.as_dict()
        return d


@dataclass
class RollupResult:
    ledger: list[Contribution]
    node_agg: dict[str, Agg]
    total: Agg
    issues: list[Issue]
    roots: list[str]
    config: Configuration

    def included(self) -> list[Contribution]:
        return [c for c in self.ledger if c.status == "included"]

    def by_id(self) -> dict[str, Contribution]:
        return {c.id: c for c in self.ledger}


# ---------------------------------------------------------------------------
def _effective(model: ProductModel, uid: str, cfg: Configuration) -> bool:
    eff = model.occurrences[uid].effectivity
    return not eff or bool(set(eff) & set(cfg.tags))


def resolve_selection(model: ProductModel, selection: list[str] | None, issues: list[Issue]) -> list[str]:
    if not selection:
        return model.roots()
    sel = []
    seen = set()
    for u in selection:
        if u not in model.occurrences:
            issues.append(Issue(ERROR, "ORPHAN", f"selected node {u} not found", "occurrence", u))
        elif u not in seen:
            seen.add(u)
            sel.append(u)
    selset = set(sel)
    out = []
    for u in sel:
        anc = set(model.ancestors(u))
        if anc & selset:
            issues.append(Issue(WARNING, "SELECTION_OVERLAP",
                                f"{u} is inside another selected assembly; counted once", "occurrence", u))
        else:
            out.append(u)
    return out


def global_transforms(model: ProductModel, roots: list[str], cfg: Configuration,
                      issues: list[Issue]) -> dict[str, np.ndarray | None]:
    """Iterative T_global = T_root @ ... @ T_occ; None where any link is missing/invalid."""
    G: dict[str, np.ndarray | None] = {}
    for r in roots:
        chain = list(reversed([r] + model.ancestors(r)))
        T = np.eye(4)
        ok = True
        for i, u in enumerate(chain):
            o = model.occurrences[u]
            if o.transform is None:
                if i == 0 and cfg.root_is_ship_frame:
                    continue
                ok = False
                break
            T = T @ o.transform
        G[r] = T if ok else None
        stack = list(model.kids(r))
        while stack:
            u = stack.pop()
            o = model.occurrences[u]
            parent = G.get(o.parent_uid)
            if parent is None or o.transform is None:
                G[u] = None
            else:
                chk = tfm.check(o.transform)
                if not chk.ok:
                    G[u] = None
                    issues.append(Issue(ERROR, "INVALID_TRANSFORM", chk.message, "occurrence", u))
                else:
                    G[u] = parent @ o.transform
            stack.extend(model.kids(u))
    return G


def _occurrence_contribution(model: ProductModel, uid: str, T: np.ndarray | None, ip: IntrinsicProps | None,
                             qty_factor: float, issues: list[Issue]) -> Contribution:
    o = model.occurrences[uid]
    c = Contribution(uid, "occurrence", uid, def_key=o.def_key, quantity=o.quantity, transform=T)
    if ip is None or ip.mass is None:
        c.status, c.reason = "included", "mass unknown"
        issues.append(Issue(ERROR, "MISSING_MASS", f"{o.item_id}/{o.revision}: no mass data", "occurrence", uid))
        return c
    q = o.quantity * qty_factor
    c.mass = ip.mass * q
    c.mass_lower = None if ip.mass_lower is None else ip.mass_lower * q
    c.mass_upper = None if ip.mass_upper is None else ip.mass_upper * q
    c.sources = {"mass": ip.mass_source, "cg": ip.cg_source if ip.cg is not None else "unknown",
                 "inertia": ip.inertia_source if ip.inertia is not None else "unknown"}
    c.estimated = ip.mass_source in ESTIMATED_SOURCES
    if o.quantity != 1:
        issues.append(Issue(WARNING, "QTY_NO_INSTANCES",
                            f"{o.item_id}: quantity {o.quantity} without instance placements; mass counted, "
                            "CG/inertia/section allocation unresolved", "occurrence", uid, c.mass))
        return c
    if T is None:
        issues.append(Issue(WARNING, "MISSING_TRANSFORM", f"{o.item_id}: location unknown", "occurrence", uid,
                            c.mass))
        return c
    if ip.cg is None:
        issues.append(Issue(WARNING, "MISSING_CG", f"{o.item_id}: CG unknown", "occurrence", uid, c.mass))
        return c
    I_local = ip.inertia if ip.inertia is not None else np.zeros((3, 3))
    c.inertia_known = ip.inertia is not None
    if ip.inertia is None:
        issues.append(Issue(WARNING, "MISSING_INERTIA", f"{o.item_id}: intrinsic inertia unknown (point mass used)",
                            "occurrence", uid, c.mass))
    else:
        chk = check_tensor(ip.inertia)
        if not chk.ok:
            issues.append(Issue(ERROR, "TENSOR", f"{o.def_key}: {chk.message}", "definition", o.def_key))
    local = MassProps(ip.mass * qty_factor, ip.cg, I_local)
    c.props = local.transformed(T)
    if tfm.check(T).kind == tfm.TransformKind.REFLECTION:
        issues.append(Issue(INFO, "MIRRORED", f"{o.item_id}: mirrored occurrence", "occurrence", uid))
    if ip.geometry is not None:
        g = ip.geometry
        c.geometry = g.transformed(T)
        if qty_factor != 1.0:
            c.geometry = _scale_geometry(c.geometry, qty_factor)
    return c


def _scale_geometry(g: GeometryModel, k: float) -> GeometryModel:
    import copy
    g2 = copy.deepcopy(g)
    for e in g2.elements:
        if hasattr(e, "density"):
            e.density *= k
        elif isinstance(e, Segment):
            e.lam *= k
        elif isinstance(e, PointMass):
            e.m *= k
            e.I = e.I * k
    return g2


def _override_contribution(ov: Override, T: np.ndarray | None, uid: str) -> Contribution:
    c = Contribution(ov.id, f"override-{ov.kind}", uid, mass=ov.mass, sources={"mass": ov.source},
                     estimated=ov.source in ESTIMATED_SOURCES)
    if ov.cg is not None:
        if ov.frame == "local":
            if T is None:
                return c
            c.props = MassProps(ov.mass, ov.cg, ov.inertia if ov.inertia is not None else np.zeros((3, 3))
                                ).transformed(T)
        else:
            c.props = MassProps(ov.mass, ov.cg, ov.inertia if ov.inertia is not None else np.zeros((3, 3)))
        c.inertia_known = ov.inertia is not None
        c.sources.update({"cg": ov.source, "inertia": ov.source if ov.inertia is not None else "unknown"})
    return c


def rollup(model: ProductModel, selection: list[str] | None = None, cfg: Configuration | None = None) -> RollupResult:
    cfg = cfg or Configuration()
    issues: list[Issue] = list(model.issues)
    roots = resolve_selection(model, selection, issues)
    G = global_transforms(model, roots, cfg, issues)
    ledger: list[Contribution] = []
    counted_items: set[str] = set()
    counted_uids: set[str] = set()

    def status_of(uid):
        return cfg.install_status.get(uid, model.occurrences[uid].install_status)

    def has_physical_children(uid) -> bool:
        for k in model.kids(uid):
            ko = model.occurrences[k]
            if ko.node_type == REFERENCE or ko.suppressed:
                continue
            if model.kids(k) or model.resolved_props(ko.def_key) is not None:
                return True
        return False

    for r in roots:
        # (uid, quantity factor from partial installation)
        stack: list[tuple[str, float]] = [(r, 1.0)]
        while stack:
            uid, qf = stack.pop()
            o = model.occurrences[uid]
            # ---- exclusions --------------------------------------------------
            excl = None
            if o.node_type == REFERENCE:
                excl = "reference occurrence (non-physical)"
            elif o.suppressed:
                excl = "suppressed"
            elif not _effective(model, uid, cfg):
                excl = f"not effective in configuration {cfg.name}"
            st = status_of(uid)
            if excl is None:
                if st == UNKNOWN:
                    issues.append(Issue(WARNING, "INSTALL_UNKNOWN", f"{o.item_id}: installation status unknown",
                                        "occurrence", uid))
                    ledger.append(Contribution(uid, "occurrence", uid, "unknown", "installation status unknown",
                                               def_key=o.def_key))
                    continue
                if st == TEMPORARY and not cfg.include_temporary:
                    excl = "temporary installation excluded in this configuration"
                elif st not in COUNTED_STATUSES:
                    excl = f"installation status '{st}'"
            if excl:
                for d in model.iter_subtree(uid):
                    ledger.append(Contribution(d, "occurrence", d, "excluded", excl if d == uid else f"ancestor {excl}",
                                               def_key=model.occurrences[d].def_key))
                continue
            if st == PARTIAL:
                if o.install_fraction is None:
                    issues.append(Issue(WARNING, "PARTIAL_NO_FRACTION",
                                        f"{o.item_id}: partially installed, fraction unknown -> mass unknown",
                                        "occurrence", uid))
                    ledger.append(Contribution(uid, "occurrence", uid, "unknown", "partial installation fraction unknown",
                                               def_key=o.def_key))
                    continue
                qf = qf * o.install_fraction
            T = G.get(uid)
            ovs = model.overrides.get(uid, [])
            atomic = [v for v in ovs if v.kind == "atomic"]
            if atomic:
                ov = atomic[-1]
                c = _override_contribution(ov, T, uid)
                c.reason = f"atomic override: {ov.reason}"
                ledger.append(c)
                counted_items.add(o.item_id)
                counted_uids.add(uid)
                issues.append(Issue(INFO, "OVERRIDE_ATOMIC", f"{o.item_id}: approved atomic values used; "
                                    f"{len(list(model.iter_subtree(uid))) - 1} descendants superseded", "occurrence", uid))
                for d in list(model.iter_subtree(uid))[1:]:
                    ledger.append(Contribution(d, "occurrence", d, "superseded", f"superseded by override {ov.id}",
                                               def_key=model.occurrences[d].def_key))
                if c.props is None:
                    issues.append(Issue(WARNING, "MISSING_CG", f"{ov.id}: override without CG", "occurrence", uid,
                                        ov.mass))
                continue
            kids = model.kids(uid)
            ip = model.resolved_props(o.def_key)
            if kids:
                if has_physical_children(uid) or ip is None or ip.mass is None:
                    if ip is not None and ip.mass is not None:
                        issues.append(Issue(INFO, "ASSEMBLY_PROPS_IGNORED",
                                            f"{o.item_id}: assembly/pattern own mass {ip.mass:g} kg not summed "
                                            "(children used)", "occurrence", uid))
                    for k in reversed(kids):
                        stack.append((k, qf))
                    continue
                # assembly carries values but none of its children do: use it as an atomic object
                issues.append(Issue(WARNING, "ASSEMBLY_PROPS_IGNORED",
                                    f"{o.item_id}: children have no mass data; assembly-level values used "
                                    "as atomic object", "occurrence", uid))
                for d in list(model.iter_subtree(uid))[1:]:
                    ledger.append(Contribution(d, "occurrence", d, "superseded",
                                               "represented by parent assembly-level values",
                                               def_key=model.occurrences[d].def_key))
            elif o.node_type in (GROUP, PHANTOM) and ip is None:
                ledger.append(Contribution(uid, "occurrence", uid, "excluded", "non-physical grouping node",
                                           def_key=o.def_key))
                continue
            c = _occurrence_contribution(model, uid, T, ip, qf, issues)
            ledger.append(c)
            if c.mass is not None:
                counted_items.add(o.item_id)
                counted_uids.add(uid)
            for ov in ovs:
                if ov.kind == "scale":
                    if not ov.confirmed_uniform:
                        issues.append(Issue(ERROR, "OVERRIDE_UNRESOLVED",
                                            f"{ov.id}: uniform scaling not confirmed by engineer; not applied",
                                            "occurrence", uid))
                        continue
                    if c.mass:
                        k = ov.mass / c.mass
                        c.mass = ov.mass
                        c.sources["mass"] = ov.source
                        if c.props is not None:
                            c.props = c.props.scaled(k)
                        if c.geometry is not None:
                            c.geometry = _scale_geometry(c.geometry, k)
                        c.reason = f"uniform density scaling x{k:.6g} ({ov.reason})"
                elif ov.kind == "add":
                    ledger.append(_override_contribution(ov, T, uid))
                elif ov.kind == "mass_only":
                    if c.mass is not None:
                        diff = ov.mass - c.mass
                        r = Contribution(ov.id, "override-residual", uid, mass=diff, sources={"mass": ov.source},
                                         reason="mass override residual with unknown distribution")
                        ledger.append(r)
                        issues.append(Issue(WARNING, "OVERRIDE_UNRESOLVED",
                                            f"{ov.id}: {diff:+.6g} kg with unknown CG/inertia", "occurrence", uid, diff))

    # ---- allowances ----------------------------------------------------------
    pre_total = sum(c.mass for c in ledger if c.status == "included" and c.mass is not None)
    for a in model.allowances:
        uid = a.parent_uid if a.parent_uid in model.occurrences else (roots[0] if roots else "")
        if a.parent_uid is not None and a.parent_uid in model.occurrences and roots:
            under = any(a.parent_uid == r or r in model.ancestors(a.parent_uid) for r in roots)
            if not under:
                continue
        if a.effectivity and not (set(a.effectivity) & set(cfg.tags)):
            continue
        sup = [i for i in a.supersede_items if i in counted_items] + [u for u in a.supersede_occurrences
                                                                      if u in counted_uids]
        c = allowance_contribution(a, uid, pre_total)
        if sup:
            c.status, c.reason = "superseded", f"replaced by counted physical data: {', '.join(sup[:5])}"
            issues.append(Issue(INFO, "ALLOWANCE_SUPERSEDED", f"{a.id}: {c.reason}", "allowance", a.id))
        ledger.append(c)

    # ---- duplicate-placement review ------------------------------------------
    groups = defaultdict(list)
    for c in ledger:
        if c.status == "included" and c.kind == "occurrence" and c.transform is not None and c.props is not None:
            groups[(c.def_key, tfm.fingerprint(c.transform, 6))].append(c.id)
    for (k, _), ids in groups.items():
        if len(ids) > 1:
            issues.append(Issue(WARNING, "SAME_LOCATION",
                                f"{k}: {len(ids)} occurrences at identical placement ({', '.join(ids[:4])}) - "
                                "engineering review (not removed automatically)", "occurrence", ids[0]))

    node_agg = aggregate_tree(model, roots, ledger)
    total = Agg.combine([node_agg[r] for r in roots if r in node_agg] +
                        [Agg.of(c) for c in ledger if c.kind == "allowance" and c.node_uid not in model.occurrences])
    return RollupResult(ledger, node_agg, total, issues, roots, cfg)


def allowance_contribution(a: Allowance, node_uid: str, percent_base: float) -> Contribution:
    m = a.nominal_mass(percent_base)
    c = Contribution(a.id, "allowance", node_uid, mass=m, estimated=True, category=a.category,
                     mass_lower=a.mass_lower, mass_upper=a.mass_upper,
                     sources={"mass": a.source, "cg": "unknown", "inertia": "unknown"}, reason=a.name)
    if m is None:
        return c
    dp = a.dist_params
    if a.distribution == "point" and "cg" in dp:
        c.props = MassProps(m, dp["cg"], np.asarray(dp.get("inertia", np.zeros((3, 3))), float))
        c.inertia_known = "inertia" in dp
        c.sources.update(cg=a.source)
        c.geometry = GeometryModel([PointMass(m, dp["cg"], dp.get("inertia"))], a.id, "allowance")
    elif a.distribution == "path" and len(dp.get("path", [])) >= 2:
        P = np.asarray(dp["path"], float)
        Ls = np.linalg.norm(np.diff(P, axis=0), axis=1)
        lam = m / Ls.sum()
        els = [Segment(P[i], P[i + 1], lam, a.category) for i in range(len(P) - 1) if Ls[i] > 0]
        c.geometry = GeometryModel(els, a.id, "allowance-path")
        c.props = c.geometry.props()
        c.inertia_known = True
        c.sources.update(cg=a.source, inertia=a.source)
    elif a.distribution == "box" and "lo" in dp:
        lo, hi = np.asarray(dp["lo"], float), np.asarray(dp["hi"], float)
        rho = m / float(np.prod(hi - lo))
        c.geometry = GeometryModel([ConvexSolid.box(lo, hi, rho, a.category)], a.id, "allowance-box")
        c.props = c.geometry.props()
        c.inertia_known = True
        c.sources.update(cg=a.source, inertia=a.source)
    elif a.distribution == "surfaces" and dp.get("polygons"):
        polys = [np.asarray(p, float) for p in dp["polygons"]]
        shells = [Shell(p, 1.0, 1.0, a.category, through_thickness=False) for p in polys]
        area = sum(s.moments().M for s in shells)
        for s in shells:
            s.density = m / area
        c.geometry = GeometryModel(shells, a.id, "allowance-surfaces")
        c.props = c.geometry.props()
        c.inertia_known = True
        c.sources.update(cg=a.source, inertia=a.source)
    return c


def aggregate_tree(model: ProductModel, roots: list[str], ledger: list[Contribution]) -> dict[str, Agg]:
    """Bottom-up subtree aggregates (iterative post-order)."""
    own: dict[str, list[Agg]] = defaultdict(list)
    for c in ledger:
        own[c.node_uid].append(Agg.of(c))
    agg: dict[str, Agg] = {}
    for r in roots:
        order = list(model.iter_subtree(r))
        for u in reversed(order):
            parts = own.get(u, []) + [agg[k] for k in model.kids(u) if k in agg]
            agg[u] = Agg.combine(parts)
    return agg


class IncrementalRollup:
    """Hierarchical cache: replace one node's contributions and update only its ancestors."""

    def __init__(self, model: ProductModel, result: RollupResult):
        self.model = model
        self.result = result
        self.own: dict[str, list[Contribution]] = defaultdict(list)
        for c in result.ledger:
            self.own[c.node_uid].append(c)
        self.agg = dict(result.node_agg)
        self.recomputed = 0

    def replace(self, uid: str, new_contribs: list[Contribution]) -> Agg:
        self.own[uid] = new_contribs
        chain = [uid] + self.model.ancestors(uid)
        for u in chain:
            if u not in self.agg:
                break
            parts = [Agg.of(c) for c in self.own.get(u, [])] + [self.agg[k] for k in self.model.kids(u)
                                                                if k in self.agg]
            self.agg[u] = Agg.combine(parts)
            self.recomputed += 1
        return Agg.combine([self.agg[r] for r in self.result.roots])
