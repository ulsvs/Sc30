"""Section definitions: station intervals, inclined planes, boxes, and plane-generated cells.

Modes
    partition  regions must be mutually exclusive; results may be summed
    selection  regions are independent queries; results are never summed automatically

Ownership convention for ordered stations along an axis:  [x0,x1), [x1,x2), ... , [x_{n-1}, x_n]
(the last interval is closed).  For plane-generated cells the positive side of each plane
(n·r >= d) owns the plane.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from .geometry.elements import ConvexSolid, box_faces, clip_faces, faces_moments
from .geometry.halfspace import HalfSpace, Region

AXES = {"x": 0, "y": 1, "z": 2}


@dataclass
class Plane:
    id: str
    point: tuple[float, float, float]
    normal: tuple[float, float, float]

    @property
    def d(self) -> float:
        n = np.asarray(self.normal, float)
        n = n / np.linalg.norm(n)
        return float(n @ np.asarray(self.point, float))

    @property
    def n(self) -> np.ndarray:
        n = np.asarray(self.normal, float)
        return n / np.linalg.norm(n)


@dataclass
class SectionScheme:
    id: str
    name: str
    mode: str                         # "partition" | "selection"
    regions: list[Region]
    tolerance: float = 1e-9           # absolute geometric tolerance [m]
    outside: list[Region] = field(default_factory=list)   # exact complement (when constructible)
    kind: str = "custom"
    definition: dict = field(default_factory=dict)

    def definition_hash(self) -> str:
        payload = json.dumps({"mode": self.mode, "tol": self.tolerance,
                              "regions": [r.to_json() for r in self.regions],
                              "outside": [r.to_json() for r in self.outside]}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "mode": self.mode, "tolerance": self.tolerance,
                "kind": self.kind, "definition": self.definition,
                "regions": [r.to_json() for r in self.regions],
                "outside": [r.to_json() for r in self.outside]}

    @staticmethod
    def from_json(d: dict) -> "SectionScheme":
        return SectionScheme(d["id"], d["name"], d["mode"], [Region.from_json(r) for r in d["regions"]],
                             d.get("tolerance", 1e-9), [Region.from_json(r) for r in d.get("outside", [])],
                             d.get("kind", "custom"), d.get("definition", {}))


# ---------------------------------------------------------------------------
def stations(scheme_id: str, positions, axis: str = "x", name: str = "", tolerance: float = 1e-9,
             mode: str = "partition") -> SectionScheme:
    """Ordered intervals between consecutive station positions (half-open, last closed).

    Positions are used as given (after sorting check); duplicates and non-increasing
    sequences are reported by validate_scheme, not silently fixed.
    """
    k = AXES[axis]
    pos = [float(p) for p in positions]
    e = np.zeros(3)
    e[k] = 1.0
    regions = []
    for i in range(len(pos) - 1):
        lo, hi = pos[i], pos[i + 1]
        last = i == len(pos) - 2
        regions.append(Region(f"S{i + 1:03d}", (HalfSpace.make(-e, -lo, True), HalfSpace.make(e, hi, last)),
                              f"{axis}=[{lo:g},{hi:g}{']' if last else ')'}", "interval",
                              {"axis": axis, "lo": lo, "hi": hi, "closed_hi": last}))
    outside = []
    if pos:
        outside = [Region("OUT-", (HalfSpace.make(e, pos[0], False),), f"{axis}<{pos[0]:g}", "outside"),
                   Region("OUT+", (HalfSpace.make(-e, -pos[-1], False),), f"{axis}>{pos[-1]:g}", "outside")]
    return SectionScheme(scheme_id, name or f"stations along {axis}", mode, regions, tolerance, outside,
                         "stations", {"axis": axis, "positions": pos})


def uniform_stations(scheme_id: str, start: float, stop: float, step: float, axis: str = "x",
                     **kw) -> SectionScheme:
    n = int(round((stop - start) / step))
    if n <= 0 or abs(start + n * step - stop) > 1e-9 * max(1.0, abs(stop)):
        raise ValueError("interval length must divide the range exactly; use stations() for custom spacing")
    return stations(scheme_id, [start + i * step for i in range(n + 1)], axis, **kw)


def boxes(scheme_id: str, boxes_: list[tuple[str, tuple, tuple]], mode: str = "selection",
          tolerance: float = 1e-9, name: str = "") -> SectionScheme:
    """Axis-aligned boxes (lo, hi). Upper faces open, lower closed (consistent tiling)."""
    regions = []
    for rid, lo, hi in boxes_:
        hs = []
        for k in range(3):
            e = np.zeros(3)
            e[k] = 1.0
            hs.append(HalfSpace.make(-e, -lo[k], True))
            hs.append(HalfSpace.make(e, hi[k], False))
        regions.append(Region(rid, tuple(hs), rid, "box", {"lo": list(lo), "hi": list(hi)}))
    return SectionScheme(scheme_id, name or "boxes", mode, regions, tolerance, [], "boxes",
                         {"boxes": [[r, list(lo), list(hi)] for r, lo, hi in boxes_]})


def cells_from_planes(scheme_id: str, planes: list[Plane], domain_lo, domain_hi, tolerance: float = 1e-9,
                      name: str = "", mode: str = "partition") -> SectionScheme:
    """Split a domain box by arbitrary (possibly non-parallel) planes into convex cells.

    The number of cells is whatever the geometry produces (not assumed N+1).  The
    complement of the domain box is represented exactly by six disjoint slabs.
    """
    lo, hi = np.asarray(domain_lo, float), np.asarray(domain_hi, float)
    dom = []
    for k in range(3):
        e = np.zeros(3)
        e[k] = 1.0
        dom.append(HalfSpace.make(-e, -lo[k], True))
        dom.append(HalfSpace.make(e, hi[k], True))
    scale = float(np.linalg.norm(hi - lo))
    eps = max(tolerance, 1e-12 * scale)
    vol_eps = (eps * scale) * scale  # minimum cell volume considered non-empty
    cells: list[tuple[list[HalfSpace], list]] = [(list(dom), box_faces(lo, hi))]
    for pl in planes:
        n, d = pl.n, pl.d
        new = []
        for hs, faces in cells:
            neg = clip_faces(faces, HalfSpace(tuple(n), d, False), eps)
            pos = clip_faces(faces, HalfSpace(tuple(-n), -d, True), eps)
            for side, f, h in ((neg, neg, HalfSpace(tuple(n), d, False)), (pos, pos, HalfSpace(tuple(-n), -d, True))):
                if f is not None and faces_moments(f, 1.0).M > vol_eps:
                    new.append((hs + [h], f))
        cells = new
    regions = []
    for i, (hs, faces) in enumerate(cells):
        c = np.vstack(faces).mean(axis=0)
        regions.append(Region(f"C{i + 1:03d}", tuple(hs), f"cell {i + 1} @({c[0]:.3g},{c[1]:.3g},{c[2]:.3g})",
                              "cell", {"centroid": c.tolist()}))
    # exact complement of the domain box: x<lo | x>hi&.. etc as six disjoint slabs
    outside = []
    ex = [np.eye(3)[k] for k in range(3)]
    prior: list[HalfSpace] = []
    for k in range(3):
        below = HalfSpace.make(ex[k], lo[k], False)          # x_k < lo_k
        above = HalfSpace.make(-ex[k], -hi[k], False)        # x_k > hi_k
        outside.append(Region(f"OUT{k}-", tuple(prior + [below]), f"outside {'xyz'[k]}<", "outside"))
        outside.append(Region(f"OUT{k}+", tuple(prior + [above]), f"outside {'xyz'[k]}>", "outside"))
        prior = prior + [HalfSpace.make(-ex[k], -lo[k], True), HalfSpace.make(ex[k], hi[k], True)]
    return SectionScheme(scheme_id, name or "plane cells", mode, regions, tolerance, outside, "cells",
                         {"planes": [{"id": p.id, "point": list(p.point), "normal": list(p.normal)} for p in planes],
                          "domain": [lo.tolist(), hi.tolist()]})


# ---------------------------------------------------------------------------
@dataclass
class SchemeIssue:
    severity: str     # error | warning | info
    code: str
    message: str
    regions: tuple[str, ...] = ()


def region_volume_in_box(region: Region, lo, hi, tol: float) -> float:
    solid = ConvexSolid.box(lo, hi, 1.0)
    faces = solid.clip_faces_region(region, tol)
    return 0.0 if faces is None else faces_moments(faces, 1.0).M


def validate_scheme(s: SectionScheme, domain_lo=None, domain_hi=None) -> list[SchemeIssue]:
    """Detect overlaps, gaps, duplicates, reversed/empty regions in partition mode."""
    issues: list[SchemeIssue] = []
    if s.mode not in ("partition", "selection"):
        issues.append(SchemeIssue("error", "SEC_MODE", f"unknown mode {s.mode}"))
        return issues
    if not s.regions:
        issues.append(SchemeIssue("error", "SEC_EMPTY_SCHEME", "scheme has no regions"))
        return issues
    ids = [r.id for r in s.regions]
    if len(set(ids)) != len(ids):
        issues.append(SchemeIssue("error", "SEC_DUP_ID", "duplicate region identifiers"))
    if s.kind == "stations":
        pos = s.definition["positions"]
        for i in range(len(pos) - 1):
            if abs(pos[i + 1] - pos[i]) <= s.tolerance:
                issues.append(SchemeIssue("error", "SEC_DUP_PLANE", f"duplicate station at {pos[i]:g}",
                                          (s.regions[i].id,)))
            elif pos[i + 1] < pos[i]:
                issues.append(SchemeIssue("error", "SEC_REVERSED",
                                          f"station {pos[i + 1]:g} after {pos[i]:g}: reversed/overlapping interval",
                                          (s.regions[i].id,)))
        return issues
    if domain_lo is None:
        if s.kind == "cells":
            domain_lo, domain_hi = s.definition["domain"]
        elif s.kind == "boxes":
            allb = s.definition["boxes"]
            domain_lo = np.min([b[1] for b in allb], axis=0)
            domain_hi = np.max([b[2] for b in allb], axis=0)
        else:
            issues.append(SchemeIssue("warning", "SEC_NO_DOMAIN", "no domain given: overlap/gap check skipped"))
            return issues
    lo, hi = np.asarray(domain_lo, float), np.asarray(domain_hi, float)
    dom_vol = float(np.prod(hi - lo))
    vtol = max(1e-12, 1e-9) * dom_vol
    vols = []
    for r in s.regions:
        v = region_volume_in_box(r, lo, hi, s.tolerance)
        vols.append(v)
        if v <= vtol:
            issues.append(SchemeIssue("warning", "SEC_EMPTY_REGION",
                                      f"region {r.id} has no volume inside the domain (empty or reversed normals)",
                                      (r.id,)))
    overlap_total = 0.0
    for i in range(len(s.regions)):
        for j in range(i + 1, len(s.regions)):
            both = Region("tmp", s.regions[i].halfspaces + s.regions[j].halfspaces)
            v = region_volume_in_box(both, lo, hi, s.tolerance)
            if v > vtol:
                overlap_total += v
                sev = "error" if s.mode == "partition" else "info"
                issues.append(SchemeIssue(sev, "SEC_OVERLAP",
                                          f"regions {s.regions[i].id} and {s.regions[j].id} overlap ({v:.6g} m3)",
                                          (s.regions[i].id, s.regions[j].id)))
    if s.mode == "partition" and overlap_total <= vtol:
        gap = dom_vol - sum(vols)
        if gap > vtol:
            issues.append(SchemeIssue("warning", "SEC_GAP",
                                      f"regions leave {gap:.6g} m3 of the domain uncovered: material there will "
                                      "be reported as unallocated"))
    return issues
