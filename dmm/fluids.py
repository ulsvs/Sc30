"""Tank contents as separate mass objects (never the dry-tank CG).

The fluid occupies tank_interior ∩ {r : g_up·r <= h}.  The level h is either given or
found by bisection for a requested fill volume.  Vessel heel/trim are represented by
the free-surface normal g_up (unit vector opposite to gravity in ship axes).
Only convex-solid / mesh interiors are supported (exact clipping).
"""

from __future__ import annotations

import numpy as np

from .geometry.elements import GeometryModel, Moments
from .geometry.halfspace import HalfSpace, Region
from .massprops import MassProps


def fluid_props(interior: GeometryModel, density: float, level: float | None = None,
                fill_volume: float | None = None, g_up=(0.0, 0.0, 1.0), tol: float = 1e-10):
    """Return (MassProps of fluid, level, volume). Interior elements must have density 1 (volume)."""
    n = np.asarray(g_up, float)
    n = n / np.linalg.norm(n)
    V = np.vstack([e.vertices() for e in interior.elements])
    proj = V @ n
    lo, hi = float(proj.min()), float(proj.max())

    def clipped(h):
        reg = Region("fluid", (HalfSpace(tuple(n), h, True),))
        acc = None
        for e in interior.elements:
            r = e.clip(reg)
            if acc is None:
                acc = Moments(r.props.cg)
            acc.add_props(r.props)
        return acc.to_props()

    total_v = interior.props().mass
    if level is None:
        if fill_volume is None:
            raise ValueError("give level or fill_volume")
        if not 0 <= fill_volume <= total_v * (1 + 1e-12):
            raise ValueError(f"fill volume {fill_volume} outside 0..{total_v}")
        a, b = lo, hi
        for _ in range(200):
            m = 0.5 * (a + b)
            if clipped(m).mass < fill_volume:
                a = m
            else:
                b = m
            if b - a <= tol * max(1.0, hi - lo):
                break
        level = 0.5 * (a + b)
    vp = clipped(level)
    return vp.scaled(density), level, vp.mass
