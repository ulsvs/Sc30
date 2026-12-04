"""Mass elements with exact moment integration and exact half-space clipping.

Element kinds
    ConvexSolid  convex polyhedron (boxes, prisms, plates with thickness), density ρ
    MeshSolid    closed, consistently oriented triangle mesh (non-convex allowed);
                 integrated and clipped exactly via signed tetrahedra from a pole
    Shell        planar convex polygon mid-surface, thickness t, density ρ
                 (idealised shell; includes the through-thickness term ρ t³/12 A n nᵀ)
    Segment      line/beam element, linear density λ, optional section radii of gyration
    PointMass    concentrated mass with optional intrinsic centroidal inertia
    Cylinder     solid or hollow cylinder (pipes, tanks, shafts); exact for whole body and
                 for cuts normal to its axis; other cuts use a converged polygonal prism

Moment integrals (about a local anchor, exact for linear geometry):
    tetrahedron with one vertex at the anchor:  V, S = V·Σv/4, Q = V/20·(Σ v vᵀ + s sᵀ)
    triangle:  A, S = A·Σv/3,  Q = A/12·(Σ v vᵀ + s sᵀ)
    segment:   L, S = L·(a+b)/2, Q = L/6·(a aᵀ + b bᵀ + s sᵀ)
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field

import numpy as np

from ..massprops import MassProps, inertia_from_q, q_from_inertia, symmetrize
from .halfspace import HalfSpace, Region

E3 = np.eye(3)


# ---------------------------------------------------------------------------
class Moments:
    """Additive (M, S, Q) accumulator about a fixed anchor point (stable for large offsets)."""

    __slots__ = ("anchor", "M", "S", "Q")

    def __init__(self, anchor=(0.0, 0.0, 0.0)):
        self.anchor = np.asarray(anchor, float).copy()
        self.M = 0.0
        self.S = np.zeros(3)
        self.Q = np.zeros((3, 3))

    def add_raw(self, M, S, Q, origin):
        """Add moments (M,S,Q) taken about `origin`, re-expressed about self.anchor."""
        t = np.asarray(origin, float) - self.anchor
        S = np.asarray(S, float)
        self.M += M
        self.S += S + M * t
        self.Q += Q + np.outer(S, t) + np.outer(t, S) + M * np.outer(t, t)

    def add_props(self, p: MassProps, sign: float = 1.0):
        M, S, Q = p.moments(self.anchor)
        self.M += sign * M
        self.S += sign * S
        self.Q += sign * Q

    def add(self, other: "Moments", sign: float = 1.0):
        self.add_raw(sign * other.M, sign * other.S, sign * other.Q, other.anchor)

    def scaled(self, k: float) -> "Moments":
        m = Moments(self.anchor)
        m.M, m.S, m.Q = self.M * k, self.S * k, self.Q * k
        return m

    def to_props(self) -> MassProps:
        if self.M == 0.0:
            return MassProps(0.0, self.anchor, np.zeros((3, 3)))
        return MassProps.from_moments(self.M, self.S, symmetrize(self.Q), self.anchor)


@dataclass
class ClipResult:
    props: MassProps
    method: str
    exact: bool = True
    boundary_mass: float = 0.0       # mass whose ownership was decided by a boundary rule
    notes: list[str] = field(default_factory=list)
    discretization_error: float = 0.0  # relative, where applicable


# ---------------------------------------------------------------------------
# polygon / polyhedron helpers
# ---------------------------------------------------------------------------
def _poly_normal_area(P: np.ndarray) -> tuple[np.ndarray, float]:
    c = P.mean(axis=0)
    D = P - c
    v = np.cross(D, np.roll(D, -1, axis=0)).sum(axis=0)
    a = 0.5 * float(math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]))
    return (v / (2 * a) if a > 0 else np.zeros(3)), a


def _clip_polygon(P: np.ndarray, s: np.ndarray) -> np.ndarray:
    """Sutherland–Hodgman keeping s <= 0 (s already snapped: |s|<=eps -> 0)."""
    out = []
    n = len(P)
    for i in range(n):
        j = i + 1 if i + 1 < n else 0
        sa, sb = s[i], s[j]
        if sa <= 0:
            out.append(P[i])
        if (sa < 0 < sb) or (sb < 0 < sa):
            t = sa / (sa - sb)
            out.append(P[i] + t * (P[j] - P[i]))
    return np.array(out) if out else np.zeros((0, 3))


def _dedupe(points, eps: float) -> np.ndarray:
    if len(points) == 0:
        return np.zeros((0, 3))
    P = np.asarray(points, float)
    D = np.sqrt(((P[:, None, :] - P[None, :, :]) ** 2).sum(axis=2))
    keep = []
    for i in range(len(P)):
        if all(D[i, j] > eps for j in keep):
            keep.append(i)
    return P[keep]


def _order_on_plane(pts: np.ndarray, n: np.ndarray) -> np.ndarray:
    """Convex hull of coplanar points, counter-clockwise seen from +n (monotone chain in 2D)."""
    c = pts.mean(axis=0)
    u = pts[int(np.argmax(np.linalg.norm(pts - c, axis=1)))] - c
    u = u - n * (u @ n)
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    D = pts - c
    xy = sorted(zip((D @ u).tolist(), (D @ v).tolist(), range(len(pts))))

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in xy:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(xy):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    return pts[[h[2] for h in hull]]


def clip_faces(faces: list[np.ndarray], h: HalfSpace, eps: float) -> list[np.ndarray] | None:
    """Clip a closed convex polyhedron (outward CCW faces) to n·x <= d. None = empty."""
    n = h.normal
    allv = np.vstack(faces)
    s_all = allv @ n - h.d
    if np.all(s_all <= eps):
        return faces
    if np.all(s_all >= -eps):
        return None
    out = []
    cut: list[np.ndarray] = []
    for F in faces:
        s = F @ n - h.d
        s = np.where(np.abs(s) <= eps, 0.0, s)
        if np.all(s <= 0):
            G = F
        elif np.all(s >= 0):
            G = F[s == 0]
            cut.extend(G)
            continue
        else:
            G = _clip_polygon(F, s)
        sg = G @ n - h.d
        cut.extend(G[np.abs(sg) <= eps * 2])
        if len(G) >= 3:            # degenerate faces add zero volume; no area test needed
            out.append(G)
    capv = _dedupe(cut, eps * 2)
    if len(capv) >= 3:
        cap = _order_on_plane(capv, n)
        if len(cap) >= 3:
            out.append(cap)
    if len(out) < 4:
        return None
    return out


def faces_moments(faces: list[np.ndarray], density: float) -> Moments:
    """Exact (M,S,Q) of a closed outward-oriented polyhedron: vectorised signed tetrahedra."""
    pole = np.vstack(faces).mean(axis=0)
    A, B, C = [], [], []
    for F in faces:
        k = len(F)
        if k < 3:
            continue
        A.append(np.repeat(F[:1], k - 2, axis=0))
        B.append(F[1:-1])
        C.append(F[2:])
    m = Moments(pole)
    if not A:
        return m
    a = np.concatenate(A) - pole
    b = np.concatenate(B) - pole
    c = np.concatenate(C) - pole
    vol = np.einsum("ij,ij->i", a, np.cross(b, c)) / 6.0
    s = a + b + c
    V = vol.sum()
    S = (vol[:, None] * s).sum(axis=0) / 4.0
    Q = (np.einsum("i,ij,ik->jk", vol, a, a) + np.einsum("i,ij,ik->jk", vol, b, b)
         + np.einsum("i,ij,ik->jk", vol, c, c) + np.einsum("i,ij,ik->jk", vol, s, s)) / 20.0
    m.M, m.S, m.Q = density * V, density * S, density * Q
    return m


def box_faces(lo, hi) -> list[np.ndarray]:
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                  [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)
    idx = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 4, 7, 3)]
    return [v[list(f)] for f in idx]


def prism_faces(polygon2d, z0: float, z1: float) -> list[np.ndarray]:
    """Extrude a convex CCW (x,y) polygon from z0 to z1."""
    P = np.asarray(polygon2d, float)
    if _poly_normal_area(np.c_[P, np.zeros(len(P))])[0][2] < 0:
        P = P[::-1]
    bot = np.c_[P, np.full(len(P), z0)][::-1]
    top = np.c_[P, np.full(len(P), z1)]
    faces = [bot, top]
    for i in range(len(P)):
        j = (i + 1) % len(P)
        faces.append(np.array([[*P[i], z0], [*P[j], z0], [*P[j], z1], [*P[i], z1]]))
    return faces


def _tf_points(T, P):
    return P @ T[:3, :3].T + T[:3, 3]


def _eps_for(scale: float, abs_tol: float) -> float:
    return max(abs_tol, 1e-12 * max(scale, 1e-9))


# ---------------------------------------------------------------------------
class Element:
    kind = "element"
    material: str = ""

    def vertices(self) -> np.ndarray:
        raise NotImplementedError

    def bbox(self) -> tuple[np.ndarray, np.ndarray]:
        v = self.vertices()
        return v.min(axis=0), v.max(axis=0)

    def scale(self) -> float:
        lo, hi = self.bbox()
        return float(np.linalg.norm(hi - lo))

    def moments(self) -> Moments:
        raise NotImplementedError

    def props(self) -> MassProps:
        return self.moments().to_props()

    def transformed(self, T: np.ndarray) -> "Element":
        raise NotImplementedError

    def clip(self, region: Region, abs_tol: float = 1e-9) -> ClipResult:
        raise NotImplementedError

    def partition(self, regions: list[Region], abs_tol: float = 1e-9) -> list[ClipResult]:
        return [self.clip(r, abs_tol) for r in regions]

    def quick(self, region: Region, abs_tol: float) -> str:
        return region.classify_points(self.vertices(), _eps_for(self.scale(), abs_tol))

    def to_json(self) -> dict:
        raise NotImplementedError


class ConvexSolid(Element):
    kind = "convex"

    def __init__(self, faces: list[np.ndarray], density: float, material: str = ""):
        self.faces = [np.asarray(f, float) for f in faces]
        self.density = float(density)
        self.material = material

    @staticmethod
    def box(lo, hi, density: float, material: str = "") -> "ConvexSolid":
        return ConvexSolid(box_faces(lo, hi), density, material)

    @staticmethod
    def prism(polygon2d, z0, z1, density, material="") -> "ConvexSolid":
        return ConvexSolid(prism_faces(polygon2d, z0, z1), density, material)

    def vertices(self):
        return np.vstack(self.faces)

    def moments(self):
        return faces_moments(self.faces, self.density)

    def volume(self) -> float:
        return faces_moments(self.faces, 1.0).M

    def transformed(self, T):
        faces = [_tf_points(T, F) for F in self.faces]
        if np.linalg.det(T[:3, :3]) < 0:
            faces = [F[::-1] for F in faces]   # reflection flips orientation
        return type(self)(faces, self.density, self.material)

    def clip_faces_region(self, region: Region, abs_tol: float):
        eps = _eps_for(self.scale(), abs_tol)
        faces = self.faces
        for h in region.halfspaces:
            faces = clip_faces(faces, h, eps)
            if faces is None:
                return None
        return faces

    def clip(self, region, abs_tol=1e-9):
        q = self.quick(region, abs_tol)
        if q == "inside":
            return ClipResult(self.props(), "exact-polyhedron(whole)")
        if q == "outside":
            return ClipResult(MassProps.zero(), "exact-polyhedron(none)")
        faces = self.clip_faces_region(region, abs_tol)
        if faces is None:
            return ClipResult(MassProps.zero(), "exact-polyhedron(clipped-empty)")
        return ClipResult(faces_moments(faces, self.density).to_props(), "exact-polyhedron(clipped)")

    def split_parallel(self, n, ds, abs_tol: float = 1e-9) -> list["MassProps"]:
        """Sweep through ordered parallel planes n·x = d_k: returns props of the len(ds)+1 slabs
        (below d_0, [d_0,d_1), ..., above d_last).  Each plane is clipped once on the remainder."""
        eps = _eps_for(self.scale(), abs_tol)
        n = np.asarray(n, float)
        out = []
        rest = self.faces
        for d in ds:
            if rest is None:
                out.append(MassProps.zero())
                continue
            below = clip_faces(rest, HalfSpace(tuple(n), d, False), eps)
            rest = clip_faces(rest, HalfSpace(tuple(-n), -d, True), eps)
            out.append(MassProps.zero() if below is None else faces_moments(below, self.density).to_props())
        out.append(MassProps.zero() if rest is None else faces_moments(rest, self.density).to_props())
        return out

    def to_json(self):
        return {"kind": self.kind, "density": self.density, "material": self.material,
                "faces": [F.tolist() for F in self.faces]}


class MeshSolid(Element):
    """Closed oriented triangle mesh; non-convex allowed. Exact via signed tetrahedra."""
    kind = "mesh"

    def __init__(self, vertices, triangles, density: float, material: str = ""):
        self.V = np.asarray(vertices, float)
        self.T = np.asarray(triangles, int)
        self.density = float(density)
        self.material = material

    def check_watertight(self) -> list[str]:
        edges: dict[tuple[int, int], int] = {}
        for a, b, c in self.T:
            for e in ((a, b), (b, c), (c, a)):
                edges[e] = edges.get(e, 0) + 1
        problems = []
        for (a, b), k in edges.items():
            if k != 1 or edges.get((b, a), 0) != 1:
                problems.append(f"edge {a}-{b} used {k}x, reverse {edges.get((b, a), 0)}x")
        if problems:
            return ["mesh not watertight/consistently oriented: " + "; ".join(problems[:5])]
        if faces_moments([self.V[t] for t in self.T], 1.0).M <= 0:
            return ["mesh has non-positive volume (inverted orientation?)"]
        return []

    def vertices(self):
        return self.V

    def moments(self):
        return faces_moments([self.V[t] for t in self.T], self.density)

    def transformed(self, T):
        V = _tf_points(T, self.V)
        tri = self.T[:, ::-1] if np.linalg.det(T[:3, :3]) < 0 else self.T
        return MeshSolid(V, tri, self.density, self.material)

    def clip(self, region, abs_tol=1e-9):
        q = self.quick(region, abs_tol)
        if q == "inside":
            return ClipResult(self.props(), "exact-signed-tets(whole)")
        if q == "outside":
            return ClipResult(MassProps.zero(), "exact-signed-tets(none)")
        eps = _eps_for(self.scale(), abs_tol)
        pole = self.V.mean(axis=0)
        acc = Moments(pole)
        for t in self.T:
            a, b, c = self.V[t]
            vol = float((a - pole) @ np.cross(b - pole, c - pole))
            if abs(vol) <= eps ** 3:
                continue
            tet = [pole, a, b, c] if vol > 0 else [pole, a, c, b]
            sign = 1.0 if vol > 0 else -1.0
            faces = _tet_faces(*tet)
            for h in region.halfspaces:
                faces = clip_faces(faces, h, eps)
                if faces is None:
                    break
            if faces is not None:
                acc.add(faces_moments(faces, self.density), sign)
        return ClipResult(acc.to_props(), "exact-signed-tets(clipped)")

    def to_json(self):
        return {"kind": self.kind, "density": self.density, "material": self.material,
                "vertices": self.V.tolist(), "triangles": self.T.tolist()}


def _tet_faces(p0, p1, p2, p3):
    # positive orientation: (p1-p0)·((p2-p0)x(p3-p0)) > 0
    return [np.array([p0, p2, p1]), np.array([p0, p1, p3]), np.array([p0, p3, p2]), np.array([p1, p2, p3])]


class Shell(Element):
    """Idealised planar convex shell: mid-surface polygon, thickness t, density ρ."""
    kind = "shell"

    def __init__(self, polygon, thickness: float, density: float, material: str = "",
                 through_thickness: bool = True):
        self.P = np.asarray(polygon, float)
        self.t = float(thickness)
        self.density = float(density)
        self.material = material
        self.through_thickness = through_thickness

    def vertices(self):
        return self.P

    def _moments_of(self, P) -> Moments:
        nrm, area = _poly_normal_area(P)
        pole = P.mean(axis=0)
        m = Moments(pole)
        if area == 0:
            return m
        sig = self.density * self.t
        G = P - pole
        a = G[0]
        A = 0.0
        S = np.zeros(3)
        Q = np.zeros((3, 3))
        for i in range(1, len(G) - 1):
            b, c = G[i], G[i + 1]
            ar = 0.5 * float(np.linalg.norm(np.cross(b - a, c - a)))
            s = a + b + c
            A += ar
            S += ar * s / 3.0
            Q += ar / 12.0 * (np.outer(a, a) + np.outer(b, b) + np.outer(c, c) + np.outer(s, s))
        m.M, m.S, m.Q = sig * A, sig * S, sig * Q
        if self.through_thickness:
            m.Q += sig * A * self.t ** 2 / 12.0 * np.outer(nrm, nrm)
        return m

    def moments(self):
        return self._moments_of(self.P)

    def transformed(self, T):
        return Shell(_tf_points(T, self.P), self.t, self.density, self.material, self.through_thickness)

    def clip(self, region, abs_tol=1e-9):
        eps = _eps_for(self.scale(), abs_tol)
        P = self.P
        boundary = 0.0
        notes = []
        for h in region.halfspaces:
            s = h.signed(P)
            if np.all(np.abs(s) <= eps):          # shell lies in the cutting plane
                bm = self._moments_of(P).M
                boundary += bm
                if not h.closed:
                    return ClipResult(MassProps.zero(), "shell(on-boundary:excluded)", True, bm,
                                      ["coplanar shell assigned to neighbouring region by ownership rule"])
                notes.append("coplanar shell owned by this region (closed boundary)")
                continue
            s = np.where(np.abs(s) <= eps, 0.0, s)
            if np.all(s <= 0):
                continue
            if np.all(s >= 0):
                return ClipResult(MassProps.zero(), "shell(none)")
            P = _clip_polygon(P, s)
            if len(P) < 3:
                return ClipResult(MassProps.zero(), "shell(clipped-empty)")
        return ClipResult(self._moments_of(P).to_props(), "exact-shell-midsurface", True, boundary, notes)

    def to_json(self):
        return {"kind": self.kind, "polygon": self.P.tolist(), "thickness": self.t,
                "density": self.density, "material": self.material,
                "through_thickness": self.through_thickness}


class Segment(Element):
    """Line/beam element a→b with linear density λ [kg/m].

    Optional section radii of gyration squared (k_uu, k_vv) about the centroidal
    section axes u (given, ⟂ axis) and v = ê×u add λ·L·(k_uu u uᵀ + k_vv v vᵀ) to Q.
    For a cut normal to the axis this is exact for a prismatic beam; for an
    inclined cut it is the usual beam idealisation (documented limitation).
    """
    kind = "segment"

    def __init__(self, a, b, linear_density: float, material: str = "",
                 k_uu: float = 0.0, k_vv: float = 0.0, u=None):
        self.a = np.asarray(a, float)
        self.b = np.asarray(b, float)
        self.lam = float(linear_density)
        self.material = material
        self.k_uu, self.k_vv = float(k_uu), float(k_vv)
        e = self.b - self.a
        L = float(np.linalg.norm(e))
        if L == 0:
            raise ValueError("zero-length segment")
        e /= L
        if u is None:
            trial = np.array([0.0, 0.0, 1.0]) if abs(e[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
            u = trial - e * (trial @ e)
        u = np.asarray(u, float)
        u = u - e * (u @ e)
        self.u = u / np.linalg.norm(u)

    def vertices(self):
        return np.array([self.a, self.b])

    def _moments_of(self, a, b) -> Moments:
        m = Moments(a)
        L = float(np.linalg.norm(b - a))
        if L == 0:
            return m
        bb = b - a
        m.M = self.lam * L
        m.S = self.lam * L * bb / 2.0
        m.Q = self.lam * L / 6.0 * (2 * np.outer(bb, bb))  # a'=0: (0 + b bᵀ + b bᵀ)/6
        e = bb / L
        v = np.cross(e, self.u)
        m.Q += self.lam * L * (self.k_uu * np.outer(self.u, self.u) + self.k_vv * np.outer(v, v))
        return m

    def moments(self):
        return self._moments_of(self.a, self.b)

    def transformed(self, T):
        return Segment(_tf_points(T, self.a[None])[0], _tf_points(T, self.b[None])[0], self.lam,
                       self.material, self.k_uu, self.k_vv, T[:3, :3] @ self.u)

    def clip(self, region, abs_tol=1e-9):
        eps = _eps_for(self.scale(), abs_tol)
        t0, t1 = 0.0, 1.0
        boundary = 0.0
        d = self.b - self.a
        for h in region.halfspaces:
            sa, sb = float(h.signed(self.a[None])[0]), float(h.signed(self.b[None])[0])
            if abs(sa) <= eps and abs(sb) <= eps:
                bm = self._moments_of(self.a + t0 * d, self.a + t1 * d).M
                boundary += bm
                if not h.closed:
                    return ClipResult(MassProps.zero(), "segment(on-boundary:excluded)", True, bm)
                continue
            sa = 0.0 if abs(sa) <= eps else sa
            sb = 0.0 if abs(sb) <= eps else sb
            if sa <= 0 and sb <= 0:
                continue
            if sa >= 0 and sb >= 0:
                return ClipResult(MassProps.zero(), "segment(none)")
            t = sa / (sa - sb)
            if sa > 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
            if t1 <= t0:
                return ClipResult(MassProps.zero(), "segment(clipped-empty)")
        return ClipResult(self._moments_of(self.a + t0 * d, self.a + t1 * d).to_props(),
                          "exact-line-integral", True, boundary)

    def to_json(self):
        return {"kind": self.kind, "a": self.a.tolist(), "b": self.b.tolist(), "linear_density": self.lam,
                "material": self.material, "k_uu": self.k_uu, "k_vv": self.k_vv, "u": self.u.tolist()}


class PointMass(Element):
    kind = "point"

    def __init__(self, mass: float, position, inertia=None, material: str = ""):
        self.m = float(mass)
        self.p = np.asarray(position, float)
        self.I = np.zeros((3, 3)) if inertia is None else np.asarray(inertia, float)
        self.material = material

    def vertices(self):
        return self.p[None]

    def scale(self):
        return 1.0

    def moments(self):
        m = Moments(self.p)
        m.M = self.m
        m.Q = q_from_inertia(self.I) if self.m else np.zeros((3, 3))
        return m

    def transformed(self, T):
        R = T[:3, :3]
        return PointMass(self.m, _tf_points(T, self.p[None])[0], R @ self.I @ R.T, self.material)

    def clip(self, region, abs_tol=1e-9):
        inside, on = region.contains_point(self.p, max(abs_tol, 1e-12))
        bm = self.m if on else 0.0
        if inside:
            return ClipResult(self.props(), "point(owned)" if on else "point", True, bm)
        return ClipResult(MassProps.zero(), "point(not-owned)" if on else "point(none)", True, bm)

    def to_json(self):
        return {"kind": self.kind, "mass": self.m, "position": self.p.tolist(), "inertia": self.I.tolist(),
                "material": self.material}


class Cylinder(Element):
    """Solid/hollow cylinder: base centre c0, top centre c1, radii r_out, r_in, density ρ."""
    kind = "cylinder"

    def __init__(self, c0, c1, r_out: float, density: float, r_in: float = 0.0, material: str = ""):
        self.c0, self.c1 = np.asarray(c0, float), np.asarray(c1, float)
        self.ro, self.ri = float(r_out), float(r_in)
        self.density = float(density)
        self.material = material
        if not (self.ro > self.ri >= 0):
            raise ValueError("cylinder radii must satisfy r_out > r_in >= 0")
        self.L = float(np.linalg.norm(self.c1 - self.c0))
        self.e = (self.c1 - self.c0) / self.L

    def _frame(self):
        e = self.e
        trial = np.array([1.0, 0.0, 0.0]) if abs(e[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        u = trial - e * (trial @ e)
        u /= np.linalg.norm(u)
        return u, np.cross(e, u), e

    def vertices(self):
        u, v, _ = self._frame()
        pts = []
        for c in (self.c0, self.c1):
            for su in (-1, 1):
                for sv in (-1, 1):
                    pts.append(c + self.ro * (su * u + sv * v))
        return np.array(pts)   # circumscribing square prism corners (conservative)

    def _exact_slice(self, z0: float, z1: float) -> MassProps:
        L = z1 - z0
        if L <= 0:
            return MassProps.zero()
        m = self.density * math.pi * (self.ro ** 2 - self.ri ** 2) * L
        rr = self.ro ** 2 + self.ri ** 2
        it = m * (3 * rr + L * L) / 12
        I_local = np.diag([it, it, m * rr / 2])
        u, v, e = self._frame()
        R = np.column_stack([u, v, e])
        cg = self.c0 + e * (z0 + z1) / 2
        return MassProps(m, cg, R @ I_local @ R.T)

    def moments(self):
        p = self._exact_slice(0.0, self.L)
        m = Moments(p.cg)
        m.add_props(p)
        return m

    def transformed(self, T):
        return Cylinder(_tf_points(T, self.c0[None])[0], _tf_points(T, self.c1[None])[0], self.ro,
                        self.density, self.ri, self.material)

    def _axial_interval(self, region: Region, eps: float):
        """Return (z0,z1) if every half-space is axis-normal or non-intersecting, else None."""
        z0, z1 = 0.0, self.L
        for h in region.halfspaces:
            n = h.normal
            ne = float(n @ self.e)
            radial = math.sqrt(max(0.0, 1.0 - ne * ne))
            s0 = float(n @ self.c0) - h.d
            # extreme values of n·x - d over the body
            lo = min(s0, s0 + ne * self.L) - self.ro * radial
            hi = max(s0, s0 + ne * self.L) + self.ro * radial
            if hi <= eps:
                continue
            if lo >= -eps:
                return (0.0, 0.0)
            if radial > 1e-12:
                return None
            # plane normal to axis: n·(c0 + z e) - d <= 0
            zc = -s0 / ne
            if ne > 0:
                z1 = min(z1, zc)
            else:
                z0 = max(z0, zc)
        return (z0, max(z0, z1))

    def _prism(self, nseg: int) -> list[ConvexSolid]:
        """Equal-area polygonal prism(s); hollow -> ring of convex trapezoid prisms."""
        u, v, e = self._frame()
        R = np.column_stack([u, v, e])
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = self.c0
        k = math.sqrt(2 * math.pi / (nseg * math.sin(2 * math.pi / nseg)))   # equal-area factor
        ang = np.linspace(0, 2 * math.pi, nseg, endpoint=False)
        ro = self.ro * k
        if self.ri == 0:
            poly = np.c_[ro * np.cos(ang), ro * np.sin(ang)]
            parts = [ConvexSolid.prism(poly, 0.0, self.L, self.density, self.material)]
        else:
            ri = self.ri * k
            parts = []
            for i in range(nseg):
                a0, a1 = ang[i], ang[(i + 1) % nseg] if i + 1 < nseg else 2 * math.pi
                quad = [[ri * math.cos(a0), ri * math.sin(a0)], [ro * math.cos(a0), ro * math.sin(a0)],
                        [ro * math.cos(a1), ro * math.sin(a1)], [ri * math.cos(a1), ri * math.sin(a1)]]
                parts.append(ConvexSolid.prism(quad, 0.0, self.L, self.density, self.material))
        return [p.transformed(T) for p in parts]

    def partition(self, regions, abs_tol=1e-9, rel_tol: float = 1e-5, max_seg: int = 512):
        eps = _eps_for(self.L + self.ro, abs_tol)
        intervals = [self._axial_interval(r, eps) for r in regions]
        if all(iv is not None for iv in intervals):
            return [ClipResult(self._exact_slice(*iv), "exact-cylinder-axial") for iv in intervals]
        exact_whole = self.props()
        prev = None
        nseg = 32
        while True:
            parts = self._prism(nseg)
            res = []
            for r in regions:
                acc = Moments(self.c0)
                for p in parts:
                    acc.add_props(p.clip(r, abs_tol).props)
                res.append(acc.to_props())
            if prev is not None:
                change = max(abs(a.mass - b.mass) for a, b in zip(res, prev)) / max(exact_whole.mass, 1e-300)
                if change <= rel_tol or nseg >= max_seg:
                    break
            prev = res
            nseg *= 2
        whole_poly = Moments(self.c0)
        for p in parts:
            whole_poly.add_props(p.props())
        wp = whole_poly.to_props()
        disc_err = float(np.max(np.abs(wp.inertia - exact_whole.inertia))) / max(
            float(np.max(np.abs(exact_whole.inertia))), 1e-300)
        return [ClipResult(p, f"discretized-polygonal-prism(n={nseg})", False, 0.0,
                           [f"converged to {change:.2e} relative fragment-mass change"], disc_err)
                for p in res]

    def clip(self, region, abs_tol=1e-9):
        return self.partition([region], abs_tol)[0]

    def to_json(self):
        return {"kind": self.kind, "c0": self.c0.tolist(), "c1": self.c1.tolist(), "r_out": self.ro,
                "r_in": self.ri, "density": self.density, "material": self.material}


def element_from_json(d: dict) -> Element:
    k = d["kind"]
    if k == "box":
        return ConvexSolid.box(d["lo"], d["hi"], d["density"], d.get("material", ""))
    if k == "prism":
        return ConvexSolid.prism(d["polygon"], d["z0"], d["z1"], d["density"], d.get("material", ""))
    if k == "convex":
        return ConvexSolid([np.asarray(f) for f in d["faces"]], d["density"], d.get("material", ""))
    if k == "mesh":
        return MeshSolid(d["vertices"], d["triangles"], d["density"], d.get("material", ""))
    if k == "shell":
        return Shell(d["polygon"], d["thickness"], d["density"], d.get("material", ""),
                     d.get("through_thickness", True))
    if k == "segment":
        return Segment(d["a"], d["b"], d["linear_density"], d.get("material", ""), d.get("k_uu", 0.0),
                       d.get("k_vv", 0.0), d.get("u"))
    if k == "point":
        return PointMass(d["mass"], d["position"], d.get("inertia"), d.get("material", ""))
    if k == "cylinder":
        return Cylinder(d["c0"], d["c1"], d["r_out"], d["density"], d.get("r_in", 0.0), d.get("material", ""))
    raise ValueError(f"unknown geometry element kind '{k}'")


class GeometryModel:
    """Spatial mass representation of one component definition (local coordinates)."""

    def __init__(self, elements: list[Element], name: str = "", source: str = "analytical",
                 fidelity: str = "B"):
        self.elements = list(elements)
        self.name = name
        self.source = source      # analytical | cad-tessellation | proxy | ...
        self.fidelity = fidelity  # B analytical/parametric, C CAD-kernel, D discretised

    def props(self) -> MassProps:
        acc = None
        for el in self.elements:
            m = el.moments()
            if acc is None:
                acc = Moments(m.anchor)
            acc.add(m)
        return acc.to_props() if acc is not None else MassProps.zero()

    def transformed(self, T: np.ndarray) -> "GeometryModel":
        return GeometryModel([e.transformed(T) for e in self.elements], self.name, self.source, self.fidelity)

    def bbox(self):
        lo = np.min([e.bbox()[0] for e in self.elements], axis=0)
        hi = np.max([e.bbox()[1] for e in self.elements], axis=0)
        return lo, hi

    def to_json(self) -> dict:
        return {"name": self.name, "source": self.source, "fidelity": self.fidelity,
                "elements": [e.to_json() for e in self.elements]}

    @staticmethod
    def from_json(d: dict) -> "GeometryModel":
        return GeometryModel([element_from_json(e) for e in d["elements"]], d.get("name", ""),
                             d.get("source", "analytical"), d.get("fidelity", "B"))

    def content_hash(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True).encode()).hexdigest()[:20]

    def validate(self) -> list[str]:
        out = []
        for i, e in enumerate(self.elements):
            dens = getattr(e, "density", None)
            if dens is not None and not (dens > 0 and math.isfinite(dens)):
                out.append(f"element {i} ({e.kind}): missing/invalid density")
            if isinstance(e, Shell) and not e.t > 0:
                out.append(f"element {i}: missing/invalid shell thickness")
            if isinstance(e, Segment) and not e.lam > 0:
                out.append(f"element {i}: missing/invalid linear density")
            if isinstance(e, MeshSolid):
                out.extend(f"element {i}: {p}" for p in e.check_watertight())
            if isinstance(e, ConvexSolid) and e.volume() <= 0:
                out.append(f"element {i}: convex solid has non-positive volume (bad orientation)")
        return out
