"""Rigid-body mass properties: canonical inertia tensor, additive mass moments,
parallel-axis shifting, rotation, principal axes and physical checks.

Sign convention (canonical, used everywhere internally):
    P_xy = ∫ x y dm      (product of inertia, physical definition)
    I = [[Ixx, -Pxy, -Pxz],
         [-Pxy, Iyy, -Pyz],
         [-Pxz, -Pyz, Izz]]
Off-diagonal *tensor* elements are therefore -P.

Additive representation about an origin O:
    M = ∫dm,  S = ∫ r dm,  Q = ∫ r rᵀ dm,   I_O = tr(Q)·E − Q
Centroidal form (stored in MassProps) avoids the cancellation in
Q − M·c·cᵀ when the body is far from the origin: combination uses
two-pass / pairwise formulas relative to the combined CG.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

import numpy as np

E3 = np.eye(3)


def pa_matrix(d) -> np.ndarray:
    """Parallel-axis term (d·d)E − d dᵀ (multiply by mass)."""
    d = np.asarray(d, float)
    return float(d @ d) * E3 - np.outer(d, d)


def q_from_inertia(I: np.ndarray) -> np.ndarray:
    """Second moment matrix from inertia tensor about the same point: Q = tr(I)/2·E − I."""
    return 0.5 * np.trace(I) * E3 - I


def inertia_from_q(Q: np.ndarray) -> np.ndarray:
    return np.trace(Q) * E3 - Q


def symmetrize(A: np.ndarray) -> np.ndarray:
    return 0.5 * (A + A.T)


@dataclass(frozen=True)
class Principal:
    moments: np.ndarray        # ascending
    axes: np.ndarray           # columns = unit principal axes (right-handed)
    unique_axes: tuple[bool, bool, bool]   # False where moments are (nearly) repeated
    note: str = ""


@dataclass(frozen=True)
class MassProps:
    """Mass, CG and centroidal inertia tensor in one set of axes (normally ship axes)."""
    mass: float
    cg: np.ndarray = field(default_factory=lambda: np.zeros(3))
    inertia: np.ndarray = field(default_factory=lambda: np.zeros((3, 3)))   # about CG

    def __post_init__(self):
        object.__setattr__(self, "cg", np.asarray(self.cg, float).reshape(3))
        object.__setattr__(self, "inertia", symmetrize(np.asarray(self.inertia, float).reshape(3, 3)))

    # ---- constructors -------------------------------------------------
    @staticmethod
    def zero() -> "MassProps":
        return MassProps(0.0)

    @staticmethod
    def point(m: float, r) -> "MassProps":
        return MassProps(float(m), r, np.zeros((3, 3)))

    @staticmethod
    def from_moments(M: float, S, Q, origin=(0.0, 0.0, 0.0)) -> "MassProps":
        """From (M, S, Q) taken about `origin` (S, Q relative to origin)."""
        S, Q, o = np.asarray(S, float), np.asarray(Q, float), np.asarray(origin, float)
        if M == 0.0:
            return MassProps(0.0, o, np.zeros((3, 3)))
        c_rel = S / M
        Qc = Q - M * np.outer(c_rel, c_rel)
        return MassProps(M, o + c_rel, inertia_from_q(symmetrize(Qc)))

    # ---- moments ------------------------------------------------------
    def moments(self, origin=(0.0, 0.0, 0.0)) -> tuple[float, np.ndarray, np.ndarray]:
        """(M, S, Q) about `origin`."""
        d = self.cg - np.asarray(origin, float)
        Qc = q_from_inertia(self.inertia)
        return self.mass, self.mass * d, Qc + self.mass * np.outer(d, d)

    # ---- queries ------------------------------------------------------
    def inertia_about(self, point) -> np.ndarray:
        return self.inertia + self.mass * pa_matrix(self.cg - np.asarray(point, float))

    def inertia_in_axes(self, R_axes: np.ndarray, point=None) -> np.ndarray:
        """Inertia about `point` (default CG) expressed in axes whose columns are R_axes."""
        I = self.inertia if point is None else self.inertia_about(point)
        R = np.asarray(R_axes, float)
        return R.T @ I @ R

    def radii_of_gyration(self, point=None) -> np.ndarray:
        """k_x,k_y,k_z about axes through `point` (default CG) parallel to current axes."""
        if self.mass <= 0:
            return np.full(3, np.nan)
        I = self.inertia if point is None else self.inertia_about(point)
        return np.sqrt(np.clip(np.diag(I), 0.0, None) / self.mass)

    def principal(self, rel_tol: float = 1e-6) -> Principal:
        return principal(self.inertia, rel_tol)

    def products(self) -> tuple[float, float, float]:
        """Physical products (Pxy, Pxz, Pyz) = −off-diagonal tensor elements."""
        I = self.inertia
        return -I[0, 1], -I[0, 2], -I[1, 2]

    # ---- transformations ---------------------------------------------
    def transformed(self, T: np.ndarray) -> "MassProps":
        """Apply a rigid transform (rotation or reflection + translation)."""
        R, t = T[:3, :3], T[:3, 3]
        return MassProps(self.mass, R @ self.cg + t, R @ self.inertia @ R.T)

    def scaled(self, k: float) -> "MassProps":
        """Uniform density scaling: CG unchanged, inertia scales with mass."""
        return MassProps(self.mass * k, self.cg, self.inertia * k)

    def times(self, n: int) -> "MassProps":
        """n coincident copies (only valid when all copies share one placement)."""
        return self.scaled(float(n))

    def __add__(self, other: "MassProps") -> "MassProps":
        return combine([self, other])

    def as_dict(self) -> dict:
        I = self.inertia
        pr = self.principal() if self.mass > 0 else None
        return {
            "mass_kg": self.mass, "cg_m": self.cg.tolist(),
            "Ixx": I[0, 0], "Iyy": I[1, 1], "Izz": I[2, 2],
            "Ixy": I[0, 1], "Ixz": I[0, 2], "Iyz": I[1, 2],
            "principal_moments": None if pr is None else pr.moments.tolist(),
            "principal_axes": None if pr is None else pr.axes.T.tolist(),
            "principal_axes_unique": None if pr is None else list(pr.unique_axes),
            "tensor_convention": "I_ij = -P_ij (canonical), about CG, ship axes",
        }


def combine(items: Iterable[MassProps]) -> MassProps:
    """Numerically stable combination (two-pass, relative to a local anchor then the CG)."""
    items = [p for p in items if p.mass != 0.0]
    if not items:
        return MassProps.zero()
    m = np.array([p.mass for p in items])
    C = np.array([p.cg for p in items])
    anchor = C[int(np.argmax(np.abs(m)))]
    M = math.fsum(m)
    if M == 0.0:
        raise ValueError("cannot combine contributions whose masses sum to zero")
    rel = C - anchor
    cg_rel = np.array([math.fsum(m * rel[:, k]) for k in range(3)]) / M
    cg = anchor + cg_rel
    D = rel - cg_rel                 # offsets from combined CG (small numbers, no cancellation)
    I = np.zeros((3, 3))
    for p in items:
        I += p.inertia
    dd = np.einsum("ij,ij->i", D, D)
    I += np.einsum("i,i->", m, dd) * E3 - np.einsum("i,ij,ik->jk", m, D, D)
    return MassProps(M, cg, I)


def principal(I: np.ndarray, rel_tol: float = 1e-6) -> Principal:
    """Symmetric eigen-decomposition; flags non-unique axes for (nearly) repeated moments."""
    I = symmetrize(np.asarray(I, float))
    w, V = np.linalg.eigh(I)
    if np.linalg.det(V) < 0:
        V[:, 2] *= -1.0
    scale = max(float(np.max(np.abs(w))), 1e-300)
    unique = [True, True, True]
    notes = []
    for i in range(3):
        for j in range(i + 1, 3):
            if abs(w[i] - w[j]) <= rel_tol * scale:
                unique[i] = unique[j] = False
                notes.append(f"moments {i + 1} and {j + 1} nearly equal: axes in their plane are not unique")
    if not any(unique):
        notes = ["all principal moments nearly equal: any orthonormal triad is principal"]
    return Principal(w, V, tuple(unique), "; ".join(notes))


@dataclass(frozen=True)
class TensorCheck:
    symmetric: bool
    positive: bool
    triangle: bool
    min_eig: float
    message: str

    @property
    def ok(self) -> bool:
        return self.symmetric and self.positive and self.triangle


def check_tensor(I: np.ndarray, rel_tol: float = 1e-9) -> TensorCheck:
    """Symmetry, non-negative principal moments and triangle inequalities (I1 ≤ I2 + I3)."""
    I = np.asarray(I, float)
    scale = max(float(np.max(np.abs(I))), 1e-300)
    sym = bool(np.max(np.abs(I - I.T)) <= rel_tol * scale * 1e3)
    w = np.linalg.eigvalsh(symmetrize(I))
    pos = bool(w[0] >= -rel_tol * scale * 1e3)
    tri = bool(w[2] <= w[0] + w[1] + rel_tol * scale * 1e3)
    msgs = []
    if not sym:
        msgs.append("tensor not symmetric")
    if not pos:
        msgs.append(f"negative principal moment {w[0]:.6g}")
    if not tri:
        msgs.append(f"triangle inequality violated: {w[2]:.6g} > {w[0]:.6g} + {w[1]:.6g}")
    return TensorCheck(sym, pos, tri, float(w[0]), "; ".join(msgs))


# ---------------------------------------------------------------------------
# Inertia input sign conventions (declared by each adapter, never assumed)
# ---------------------------------------------------------------------------
TENSOR = "tensor"        # off-diagonals supplied are tensor elements (= −P)
PRODUCT = "product"      # off-diagonals supplied are products P = ∫xy dm
CONVENTIONS = (TENSOR, PRODUCT)


def tensor_from_components(Ixx, Iyy, Izz, Ixy, Ixz, Iyz, convention: str) -> np.ndarray:
    if convention not in CONVENTIONS:
        raise ValueError(f"inertia sign convention must be one of {CONVENTIONS}, got '{convention}'")
    s = 1.0 if convention == TENSOR else -1.0
    return np.array([[Ixx, s * Ixy, s * Ixz],
                     [s * Ixy, Iyy, s * Iyz],
                     [s * Ixz, s * Iyz, Izz]], float)


def centroidal_from_reference(I_ref: np.ndarray, mass: float, cg, ref_point) -> np.ndarray:
    """Convert inertia given about `ref_point` to centroidal (same axes)."""
    return np.asarray(I_ref, float) - mass * pa_matrix(np.asarray(cg, float) - np.asarray(ref_point, float))


# ---------------------------------------------------------------------------
# Analytical reference bodies (used for geometry proxies, NOT as test oracles)
# ---------------------------------------------------------------------------
def box_inertia(m: float, a: float, b: float, c: float) -> np.ndarray:
    """Centroidal inertia of a homogeneous box with edges a,b,c along x,y,z."""
    return np.diag([m * (b * b + c * c) / 12, m * (a * a + c * c) / 12, m * (a * a + b * b) / 12])


def cylinder_inertia(m: float, r_out: float, length: float, r_in: float = 0.0) -> np.ndarray:
    """Centroidal inertia of a (hollow) cylinder with its axis along local z."""
    rr = r_out ** 2 + r_in ** 2
    t = m * (3 * rr + length ** 2) / 12
    return np.diag([t, t, m * rr / 2])


def relative_errors(a: MassProps, b: MassProps, char_length: float, about=None) -> dict:
    """Normalised differences of (M, S, Q) between a and b about a common point.

    S errors are normalised by M·L, Q errors by M·L² so that components that are
    legitimately ~0 (e.g. products of inertia of symmetric bodies) do not explode.
    """
    about = a.cg if about is None else np.asarray(about, float)
    Ma, Sa, Qa = a.moments(about)
    Mb, Sb, Qb = b.moments(about)
    Mref = max(abs(Ma), abs(Mb), 1e-300)
    L = max(char_length, 1e-12)
    return {
        "mass_abs": Mb - Ma,
        "mass_rel": (Mb - Ma) / Mref,
        "first_moment_rel": float(np.max(np.abs(Sb - Sa))) / (Mref * L),
        "second_moment_rel": float(np.max(np.abs(Qb - Qa))) / (Mref * L * L),
        "cg_shift_m": float(np.linalg.norm(b.cg - a.cg)) if Ma and Mb else float("nan"),
    }


def as_array_list(props: Sequence[MassProps]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return (np.array([p.mass for p in props]), np.array([p.cg for p in props]),
            np.array([p.inertia for p in props]))
