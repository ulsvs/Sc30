"""Section mass/inertia analysis and mass-conservation reconciliation."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import numpy as np

from . import CALC_VERSION
from . import transforms as tfm
from .issues import ERROR, INFO, WARNING, Issue
from .massprops import MassProps, combine, relative_errors
from .partition import Fragment, PartitionResult, partition_concentrated, partition_geometry
from .rollup import Contribution, RollupResult
from .sections import SectionScheme, validate_scheme


@dataclass
class Tolerances:
    mass_rel: float = 1e-9
    first_moment_rel: float = 1e-9
    second_moment_rel: float = 1e-8
    geometry_mass_rel: float = 1e-3     # geometry proxy vs component mass
    discretized_rel: float = 1e-4       # accepted for converged discretised fragments


@dataclass
class FidelityPolicy:
    default: str = "auto"               # auto (geometry if available, else A) | A
    force_a_for: tuple[str, ...] = ()   # def_keys or categories always in Mode A
    scale_geometry_to_mass: bool = False


@dataclass
class SectionResult:
    region_id: str
    name: str
    props: MassProps
    n_fragments: int
    mass_mode_a: float
    mass_estimated: float
    mass_approx: float
    boundary_mass: float
    by_category: dict
    meta: dict

    def row(self, ship_cg, origin=(0, 0, 0), ref=None) -> dict:
        p = self.props
        d = {"section": self.region_id, "name": self.name, "mass_kg": p.mass,
             "mass_estimated_kg": self.mass_estimated, "mass_mode_a_kg": self.mass_mode_a,
             "mass_approx_geometry_kg": self.mass_approx, "boundary_owned_mass_kg": self.boundary_mass,
             "n_fragments": self.n_fragments}
        if p.mass > 0:
            d.update({"cg_x": p.cg[0], "cg_y": p.cg[1], "cg_z": p.cg[2]})
            for label, I in (("cg", p.inertia), ("shipcg", p.inertia_about(ship_cg)),
                             ("origin", p.inertia_about(origin))) + ((("ref", p.inertia_about(ref)),) if ref is not None else ()):
                d.update({f"Ixx_{label}": I[0, 0], f"Iyy_{label}": I[1, 1], f"Izz_{label}": I[2, 2],
                          f"Ixy_{label}": I[0, 1], f"Ixz_{label}": I[0, 2], f"Iyz_{label}": I[1, 2]})
            pr = p.principal()
            d.update({"I1": pr.moments[0], "I2": pr.moments[1], "I3": pr.moments[2],
                      "principal_unique": all(pr.unique_axes)})
            k = p.radii_of_gyration()
            d.update({"kx_cg": k[0], "ky_cg": k[1], "kz_cg": k[2]})
        lo, hi = self.meta.get("lo"), self.meta.get("hi")
        if lo is not None and hi is not None:
            d["length_m"] = hi - lo
            d["mass_per_m"] = p.mass / (hi - lo) if hi > lo else None
        for k, v in sorted(self.by_category.items()):
            d[f"cat:{k}"] = v
        return d


@dataclass
class Reconciliation:
    per_contribution: list[dict]
    ship: dict
    passed: bool
    checks: list[dict]


@dataclass
class SectionAnalysis:
    scheme: SectionScheme
    sections: list[SectionResult]
    outside: MassProps
    unlocated_mass: float
    unknown_count: int
    partitions: dict[str, PartitionResult]
    reconciliation: Reconciliation
    issues: list[Issue]
    stats: dict = field(default_factory=dict)

    def sum_sections(self) -> MassProps | None:
        if self.scheme.mode != "partition":
            return None      # selection regions may overlap: never summed
        return combine([s.props for s in self.sections])


class FragmentCache:
    """Cache of partition results keyed by geometry, placement, region set and method version."""

    def __init__(self):
        self.store: dict[str, PartitionResult] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(c: Contribution, scheme: SectionScheme, mode: str) -> str:
        g = c.geometry.content_hash() if c.geometry is not None else "nogeo"
        p = c.props
        payload = "|".join([CALC_VERSION, mode, g, scheme.definition_hash(),
                            tfm.fingerprint(c.transform) if c.transform is not None else "",
                            "" if p is None else f"{p.mass:.12g},{np.round(p.cg, 12).tolist()}"])
        return hashlib.sha256(payload.encode()).hexdigest()[:24]

    def get(self, k):
        r = self.store.get(k)
        if r is None:
            self.misses += 1
        else:
            self.hits += 1
        return r

    def put(self, k, r):
        self.store[k] = r


def _category(c: Contribution, classify) -> str:
    if classify is not None:
        return classify(c) or "unclassified"
    return c.category or "unclassified"


def analyse_sections(result: RollupResult, scheme: SectionScheme, policy: FidelityPolicy | None = None,
                     tol: Tolerances | None = None, cache: FragmentCache | None = None,
                     classify=None, ref_point=None) -> SectionAnalysis:
    policy = policy or FidelityPolicy()
    tol = tol or Tolerances()
    issues: list[Issue] = []
    for si in validate_scheme(scheme):
        issues.append(Issue(si.severity, si.code, si.message, "scheme", ",".join(si.regions) or scheme.id))
    partitions: dict[str, PartitionResult] = {}
    unlocated = 0.0
    unknown = 0
    n_geo = n_a = 0
    for c in result.included():
        if c.mass is None:
            unknown += 1
            continue
        if c.props is None:
            unlocated += c.mass
            continue
        cat = _category(c, classify)
        use_a = policy.default == "A" or c.def_key in policy.force_a_for or cat in policy.force_a_for
        mode = "A" if (use_a or c.geometry is None) else "G"
        key = FragmentCache.key(c, scheme, mode) if cache is not None else None
        pr = cache.get(key) if cache is not None else None
        if pr is not None:
            pr = PartitionResult(c.id, pr.source, [Fragment(c.id, f.region_id, f.props, f.method, f.exact,
                                                            f.boundary_mass, f.discretization_error, f.outside)
                                                   for f in pr.fragments], pr.method, pr.char_length, pr.notes)
        elif mode == "A":
            pr = partition_concentrated(c.id, c.props, scheme,
                                        "geometry unavailable" if c.geometry is None else "policy")
        else:
            gp = c.geometry.props()
            rel = abs(gp.mass - c.props.mass) / max(c.props.mass, 1e-300)
            geom = c.geometry
            if rel > tol.geometry_mass_rel:
                if policy.scale_geometry_to_mass:
                    from .rollup import _scale_geometry
                    geom = _scale_geometry(geom, c.props.mass / gp.mass)
                    issues.append(Issue(WARNING, "GEOMETRY_MASS_MISMATCH",
                                        f"{c.id}: geometry mass {gp.mass:.6g} vs {c.props.mass:.6g} kg; geometry "
                                        f"density scaled x{c.props.mass / gp.mass:.6g} (documented adjustment)",
                                        "occurrence", c.id, gp.mass - c.props.mass))
                else:
                    issues.append(Issue(ERROR, "GEOMETRY_MASS_MISMATCH",
                                        f"{c.id}: geometry mass {gp.mass:.6g} vs component mass {c.props.mass:.6g} kg "
                                        f"({rel:.2%}); fragments use geometry, difference visible in reconciliation",
                                        "occurrence", c.id, gp.mass - c.props.mass))
            try:
                pr = partition_geometry(c.id, geom, scheme, expected=c.props)
            except Exception as exc:   # controlled recovery: never silent
                issues.append(Issue(ERROR, "GEOMETRY_FAILURE",
                                    f"{c.id}: geometric partition failed ({exc!r}); Mode A fallback used, "
                                    "result flagged approximate", "occurrence", c.id))
                pr = partition_concentrated(c.id, c.props, scheme, "geometry partition failed")
        if cache is not None and key is not None and cache.store.get(key) is None:
            cache.put(key, pr)
        if pr.method == "A":
            n_a += 1
        else:
            n_geo += 1
        partitions[c.id] = pr

    contrib = result.by_id()
    # ---- section aggregation ------------------------------------------------
    by_region: dict[str, list[tuple[Fragment, Contribution, str]]] = {r.id: [] for r in scheme.regions}
    outside_frags = []
    for cid, pr in partitions.items():
        for f in pr.fragments:
            if f.outside:
                outside_frags.append(f)
            else:
                by_region[f.region_id].append((f, contrib[cid], pr.method))
    sections = []
    for r in scheme.regions:
        items = by_region[r.id]
        props = combine([f.props for f, _, _ in items])
        cats: dict[str, float] = {}
        for f, c, _ in items:
            k = _category(c, classify)
            cats[k] = cats.get(k, 0.0) + f.props.mass
        sections.append(SectionResult(
            r.id, r.name, props, len(items),
            sum(f.props.mass for f, _, m in items if m == "A"),
            sum(f.props.mass for f, c, _ in items if c.estimated),
            sum(f.props.mass for f, _, m in items if m != "A" and not f.exact),
            sum(f.boundary_mass for f, _, _ in items), cats, dict(r.meta)))
    outside = combine([f.props for f in outside_frags])
    if outside.mass > 0:
        issues.append(Issue(WARNING, "UNALLOCATED", f"{outside.mass:.6g} kg lies outside all sections",
                            "scheme", scheme.id, outside.mass))
    if unlocated > 0:
        issues.append(Issue(WARNING, "UNALLOCATED", f"{unlocated:.6g} kg has no known location and cannot be "
                            "allocated to sections", "scheme", scheme.id, unlocated))
    if n_a:
        issues.append(Issue(INFO, "MODE_A", f"{n_a} contributions allocated by CG (approximate)", "scheme", scheme.id))
    rec = reconcile(result, scheme, partitions, sections, outside, tol)
    for row in rec.per_contribution:
        if not row["passed"]:
            issues.append(Issue(ERROR if row["exact"] else WARNING, "RECON",
                                f"{row['id']}: mass {row['mass_rel']:.3e}, S {row['first_moment_rel']:.3e}, "
                                f"Q {row['second_moment_rel']:.3e}", "occurrence", row["id"]))
    stats = {"contributions_partitioned": len(partitions), "geometry_based": n_geo, "mode_a": n_a,
             "cache_hits": cache.hits if cache else 0, "cache_misses": cache.misses if cache else 0}
    return SectionAnalysis(scheme, sections, outside, unlocated, unknown, partitions, rec, issues, stats)


def reconcile(result: RollupResult, scheme: SectionScheme, partitions: dict[str, PartitionResult],
              sections: list[SectionResult], outside: MassProps, tol: Tolerances) -> Reconciliation:
    rows = []
    all_ok = True
    for cid, pr in partitions.items():
        tot = pr.total()
        L = pr.char_length or 1.0
        e = relative_errors(pr.source, tot, L)
        exact = all(f.exact for f in pr.fragments)
        limit_m = tol.mass_rel if exact else tol.discretized_rel
        ok = (abs(e["mass_rel"]) <= limit_m and e["first_moment_rel"] <= max(tol.first_moment_rel, limit_m)
              and e["second_moment_rel"] <= max(tol.second_moment_rel, limit_m))
        all_ok &= ok
        rows.append({"id": cid, "method": pr.method, "exact": exact, "source_mass": pr.source.mass,
                     "fragments_mass": tot.mass, "outside_mass": pr.outside_props().mass,
                     "n_fragments": len(pr.fragments), "passed": ok, **e})
    checks = []
    located = combine([pr.source for pr in partitions.values()])
    ship = {"located_mass": located.mass}
    if scheme.mode == "partition" and located.mass > 0:
        sec_sum = combine([s.props for s in sections] + [outside])
        e = relative_errors(located, sec_sum, max(_extent(partitions), 1.0))
        I_direct = located.inertia
        I_sum = sum((s.props.inertia_about(located.cg) for s in sections if s.props.mass > 0), np.zeros((3, 3)))
        if outside.mass > 0:
            I_sum = I_sum + outside.inertia_about(located.cg)
        scale = max(float(np.max(np.abs(I_direct))), 1e-300)
        inertia_rel = float(np.max(np.abs(I_sum - I_direct))) / scale
        ship.update({"sections_plus_outside_mass": sec_sum.mass, **{f"ship_{k}": v for k, v in e.items()},
                     "inertia_about_ship_cg_rel": inertia_rel,
                     "allocated_mass": sum(s.props.mass for s in sections), "outside_mass": outside.mass})
        approx = any(not f.exact for pr in partitions.values() for f in pr.fragments)
        lim = tol.discretized_rel if approx else tol.mass_rel
        for name, val, limit in (("mass conservation", abs(e["mass_rel"]), lim),
                                 ("first moment conservation", e["first_moment_rel"], max(lim, tol.first_moment_rel)),
                                 ("second moment conservation", e["second_moment_rel"], max(lim, tol.second_moment_rel)),
                                 ("inertia about ship CG: direct vs sum of sections", inertia_rel,
                                  max(lim, tol.second_moment_rel) * 10)):
            ok = val <= limit
            all_ok &= ok
            checks.append({"check": name, "value": val, "limit": limit, "passed": ok})
    elif scheme.mode == "selection":
        checks.append({"check": "selection mode: sections not summed", "value": None, "limit": None, "passed": True})
    return Reconciliation(rows, ship, all_ok, checks)


def _extent(partitions) -> float:
    L = [pr.char_length for pr in partitions.values() if pr.char_length]
    return max(L) if L else 1.0
