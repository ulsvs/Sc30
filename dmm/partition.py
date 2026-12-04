"""Spatial partitioning engine: C ∩ S_j for every physical contribution and region.

Methods
    A  concentrated mass: whole contribution to the region containing its CG (approximate)
    B  analytical/parametric geometry proxies, exact clipping (geometry/elements)
    C  CAD-kernel geometry: via a GeometryKernel adapter (not available offline: see adapters)
    D  discretised meshes (MeshSolid / polygonal prism fallback with convergence)

Every fragment remains linked to its source contribution; the source and its
fragments are alternative aggregation levels and are never summed together.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

import numpy as np

from .geometry.elements import ClipResult, ConvexSolid, GeometryModel, Moments
from .geometry.halfspace import Region
from .massprops import MassProps, combine
from .sections import SectionScheme


@dataclass
class Fragment:
    contribution_id: str
    region_id: str
    props: MassProps
    method: str
    exact: bool
    boundary_mass: float = 0.0
    discretization_error: float = 0.0
    outside: bool = False

    @property
    def fragment_id(self) -> str:
        return f"{self.contribution_id}@{self.region_id}"


@dataclass
class PartitionResult:
    contribution_id: str
    source: MassProps
    fragments: list[Fragment]
    method: str                    # A | B | D | ...
    char_length: float
    notes: list[str] = field(default_factory=list)

    def allocated(self) -> MassProps:
        return combine([f.props for f in self.fragments if not f.outside])

    def outside_props(self) -> MassProps:
        return combine([f.props for f in self.fragments if f.outside])

    def total(self) -> MassProps:
        return combine([f.props for f in self.fragments])


def _candidate_regions(scheme: SectionScheme, lo, hi) -> list[Region]:
    """Spatial index: for station schemes use bisection on the bbox extent."""
    if scheme.kind == "stations":
        ax = {"x": 0, "y": 1, "z": 2}[scheme.definition["axis"]]
        pos = scheme.definition["positions"]
        if all(pos[i] < pos[i + 1] for i in range(len(pos) - 1)):
            eps = scheme.tolerance
            i0 = max(bisect.bisect_right(pos, lo[ax] - eps) - 1, 0)
            i1 = min(bisect.bisect_left(pos, hi[ax] + eps), len(scheme.regions))
            return scheme.regions[i0:i1]
    return list(scheme.regions)


def partition_geometry(cid: str, geom_global: GeometryModel, scheme: SectionScheme,
                       expected: MassProps | None = None) -> PartitionResult:
    lo, hi = geom_global.bbox()
    L = float(np.linalg.norm(hi - lo))
    cand = _candidate_regions(scheme, lo, hi)
    regions = cand + list(scheme.outside)
    per_region: dict[str, Moments] = {}
    info: dict[str, dict] = {r.id: {"methods": set(), "exact": True, "bm": 0.0, "de": 0.0} for r in regions}
    anchor = (lo + hi) / 2
    sweep = _station_sweep(scheme, cand)
    for el in geom_global.elements:
        results: list[ClipResult]
        if sweep is not None and type(el) is ConvexSolid:
            results = _sweep_convex(el, sweep, regions, cand, scheme)
        else:
            results = el.partition(regions, scheme.tolerance)
        for r, res in zip(regions, results):
            if res.props.mass == 0.0 and res.boundary_mass == 0.0:
                continue
            acc = per_region.setdefault(r.id, Moments(anchor))
            acc.add_props(res.props)
            inf = info[r.id]
            inf["methods"].add(res.method.split("(")[0])
            inf["exact"] &= res.exact
            inf["bm"] += res.boundary_mass
            inf["de"] = max(inf["de"], res.discretization_error)
    outside_ids = {r.id for r in scheme.outside}
    frags = []
    for r in regions:
        if r.id in per_region:
            p = per_region[r.id].to_props()
            if p.mass == 0.0:
                continue
            inf = info[r.id]
            frags.append(Fragment(cid, r.id, p, "+".join(sorted(inf["methods"])), inf["exact"], inf["bm"],
                                  inf["de"], r.id in outside_ids))
    method = "B" if all(f.exact for f in frags) else "D"
    return PartitionResult(cid, expected if expected is not None else geom_global.props(), frags, method, L)


def _station_sweep(scheme: SectionScheme, cand: list[Region]):
    """(axis vector, interior plane positions) for contiguous candidate station intervals."""
    if scheme.kind != "stations" or not cand:
        return None
    pos = scheme.definition["positions"]
    if not all(pos[i] < pos[i + 1] for i in range(len(pos) - 1)):
        return None
    e = np.zeros(3)
    e[{"x": 0, "y": 1, "z": 2}[scheme.definition["axis"]]] = 1.0
    return e, pos


def _sweep_convex(el: ConvexSolid, sweep, regions, cand, scheme) -> list[ClipResult]:
    """Exact volumetric split by consecutive parallel planes (one clip per plane)."""
    e, pos = sweep
    lo, hi = el.bbox()
    k = int(np.argmax(e))
    i0 = bisect.bisect_right(pos, lo[k])
    i1 = bisect.bisect_left(pos, hi[k])
    planes = pos[i0:i1]
    if not planes:
        pieces = [el.props()]
        owners = [_owner_index(pos, (lo[k] + hi[k]) / 2)]
    else:
        pieces = el.split_parallel(e, planes, scheme.tolerance)
        owners = [i0 - 1 + j for j in range(len(pieces))]
    out = {r.id: ClipResult(MassProps.zero(), "exact-polyhedron(none)") for r in regions}
    n_int = len(pos) - 1
    for piece, idx in zip(pieces, owners):
        if piece.mass == 0.0:
            continue
        if idx < 0:
            rid = "OUT-"
        elif idx >= n_int:
            rid = "OUT+"
        else:
            rid = scheme.regions[idx].id
        if rid not in out:      # candidate filter disagreed with sweep: use the generic path
            return el.partition(regions, scheme.tolerance)
        out[rid] = ClipResult(piece, "exact-polyhedron(sweep)")
    return [out[r.id] for r in regions]


def _owner_index(pos, x):
    """Interval index for a coordinate; [x_k, x_k+1), last interval closed."""
    if x < pos[0]:
        return -1
    if x > pos[-1]:
        return len(pos) - 1
    if x == pos[-1]:
        return len(pos) - 2
    return bisect.bisect_right(pos, x) - 1


def partition_concentrated(cid: str, props: MassProps, scheme: SectionScheme, reason: str) -> PartitionResult:
    """Mode A: allocate the whole contribution to the region containing its CG."""
    owner = None
    on_boundary = False
    for r in list(scheme.regions) + list(scheme.outside):
        inside, on = r.contains_point(props.cg, scheme.tolerance)
        on_boundary |= on
        if inside:
            owner = r
            break
    frags = []
    if owner is not None:
        frags.append(Fragment(cid, owner.id, props, "concentrated-at-CG", False,
                              props.mass if on_boundary else 0.0, 0.0, owner in scheme.outside))
    notes = [f"Mode A: {reason}; section allocation approximate"]
    if owner is None:
        notes.append("CG not inside any region nor the outside complement (selection scheme)")
    return PartitionResult(cid, props, frags, "A", 0.0, notes)
