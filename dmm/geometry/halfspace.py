"""Half-spaces and convex regions with deterministic boundary ownership.

HalfSpace(n, d, closed):  closed -> {r : n·r <= d};  open -> {r : n·r < d}.
Volumetric material on a boundary has zero measure, so `closed` only matters for
lower-dimensional idealisations (points, lines, shells) lying on the plane.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class HalfSpace:
    n: tuple[float, float, float]
    d: float
    closed: bool = True

    @staticmethod
    def make(n, d: float, closed: bool = True) -> "HalfSpace":
        n = np.asarray(n, float)
        L = float(np.linalg.norm(n))
        if not np.isfinite(L) or L == 0:
            raise ValueError("half-space normal must be a finite non-zero vector")
        return HalfSpace(tuple((n / L).tolist()), float(d) / L, closed)

    @property
    def normal(self) -> np.ndarray:
        return np.asarray(self.n, float)

    def signed(self, pts: np.ndarray) -> np.ndarray:
        return np.asarray(pts, float) @ self.normal - self.d

    def contains_point(self, p, eps: float) -> tuple[bool, bool]:
        """(inside, on_boundary)."""
        s = float(np.asarray(p, float) @ self.normal - self.d)
        if s < -eps:
            return True, False
        if s > eps:
            return False, False
        return self.closed, True

    def to_json(self) -> dict:
        return {"n": list(self.n), "d": self.d, "closed": self.closed}


@dataclass(frozen=True)
class Region:
    """Convex region = intersection of half-spaces (may be unbounded)."""
    id: str
    halfspaces: tuple[HalfSpace, ...]
    name: str = ""
    kind: str = "cell"
    meta: dict = field(default_factory=dict, compare=False, hash=False)

    def contains_point(self, p, eps: float) -> tuple[bool, bool]:
        on_any = False
        for h in self.halfspaces:
            inside, on = h.contains_point(p, eps)
            on_any |= on
            if not inside:
                return False, on_any
        return True, on_any

    def classify_points(self, pts: np.ndarray, eps: float) -> str:
        """'inside' (all strictly inside), 'outside' (all beyond one plane), or 'cross'."""
        pts = np.asarray(pts, float)
        all_in = True
        for h in self.halfspaces:
            s = h.signed(pts)
            if np.all(s >= -eps) and np.any(s > eps) or np.all(s > eps):
                return "outside"
            if np.any(s > -eps):
                all_in = False
        return "inside" if all_in else "cross"

    def definition_hash(self) -> str:
        payload = json.dumps([h.to_json() for h in self.halfspaces], sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "kind": self.kind,
                "halfspaces": [h.to_json() for h in self.halfspaces], "meta": self.meta}

    @staticmethod
    def from_json(d: dict) -> "Region":
        return Region(d["id"], tuple(HalfSpace(tuple(h["n"]), h["d"], h.get("closed", True))
                                     for h in d["halfspaces"]), d.get("name", ""), d.get("kind", "cell"),
                      d.get("meta", {}))
