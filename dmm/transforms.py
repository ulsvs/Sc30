"""Rigid transformations (column-vector convention) and their validation.

Internal convention: 4x4 homogeneous matrix T, p_parent = T @ [p_local, 1].
Rotation block R = T[:3,:3], translation t = T[:3,3] in metres.

For a deeply nested occurrence:  T_global = T_root @ T_parent @ ... @ T_occurrence.

PLMXML / Teamcenter `bl_plmxml_occ_xform` values are 16 numbers in *row-vector*
layout (translation at indices 12,13,14); they must be transposed.  The input
layout is never guessed: it is an explicit import option.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np

IDENTITY = np.eye(4)


class Layout(str, Enum):
    COLUMN_MAJOR_ROW_VECTOR = "row_vector"     # PLMXML: m[12..14] = translation
    ROW_MAJOR_COLUMN_VECTOR = "column_vector"  # m[3], m[7], m[11] = translation


class TransformKind(str, Enum):
    RIGID = "rigid"            # proper rotation + translation
    REFLECTION = "reflection"  # orthogonal with det -1 (mirrored occurrence)
    INVALID = "invalid"        # scaling, shear, NaN, non-affine last row


@dataclass(frozen=True)
class TransformCheck:
    kind: TransformKind
    orthogonality_error: float
    determinant: float
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.kind != TransformKind.INVALID


def from_16(values, layout: Layout | str, length_factor: float = 1.0) -> np.ndarray:
    """Build an internal 4x4 matrix from 16 numbers; translation scaled to metres."""
    v = np.asarray([float(x) for x in values], dtype=float)
    if v.size != 16:
        raise ValueError(f"transform needs 16 values, got {v.size}")
    m = v.reshape(4, 4)
    if Layout(layout) == Layout.COLUMN_MAJOR_ROW_VECTOR:
        m = m.T
    m = m.copy()
    m[:3, 3] *= length_factor
    return m


def from_rt(R=None, t=None) -> np.ndarray:
    T = np.eye(4)
    if R is not None:
        T[:3, :3] = np.asarray(R, float)
    if t is not None:
        T[:3, 3] = np.asarray(t, float)
    return T


def rot_x(a: float) -> np.ndarray:
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], float)


def rot_y(a: float) -> np.ndarray:
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], float)


def rot_z(a: float) -> np.ndarray:
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], float)


def mirror(axis: int) -> np.ndarray:
    R = np.eye(3)
    R[axis, axis] = -1.0
    return R


def check(T: np.ndarray | None, tol: float = 1e-6) -> TransformCheck:
    """Classify a 4x4 matrix. Never silently treats a bad matrix as identity."""
    if T is None:
        return TransformCheck(TransformKind.INVALID, np.inf, np.nan, "missing transformation")
    T = np.asarray(T, float)
    if T.shape != (4, 4) or not np.all(np.isfinite(T)):
        return TransformCheck(TransformKind.INVALID, np.inf, np.nan, "non-finite or wrong shape")
    if not np.allclose(T[3], [0, 0, 0, 1], atol=tol):
        return TransformCheck(TransformKind.INVALID, np.inf, np.nan, "last row is not [0 0 0 1] (projective)")
    R = T[:3, :3]
    err = float(np.max(np.abs(R.T @ R - np.eye(3))))
    det = float(np.linalg.det(R))
    if err > tol:
        return TransformCheck(TransformKind.INVALID, err, det,
                              f"rotation block not orthonormal (max |RtR-I|={err:.3g}): scaling/shear unsupported")
    if det < 0:
        return TransformCheck(TransformKind.REFLECTION, err, det, "reflection (mirrored occurrence)")
    return TransformCheck(TransformKind.RIGID, err, det)


def compose(chain) -> np.ndarray:
    """T_root @ ... @ T_leaf for an iterable ordered root -> leaf."""
    T = np.eye(4)
    for m in chain:
        T = T @ m
    return T


def apply_point(T: np.ndarray, p) -> np.ndarray:
    return T[:3, :3] @ np.asarray(p, float) + T[:3, 3]


def transform_aabb(T: np.ndarray, lo, hi) -> tuple[np.ndarray, np.ndarray]:
    """Correct AABB of a rotated box: transform all 8 corners (not just min/max)."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
    g = corners @ T[:3, :3].T + T[:3, 3]
    return g.min(axis=0), g.max(axis=0)


def fingerprint(T: np.ndarray | None, decimals: int = 9) -> str:
    if T is None:
        return "none"
    return ",".join(f"{v:.{decimals}g}" for v in np.round(np.asarray(T, float).ravel(), decimals))
