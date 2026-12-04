"""Measured performance benchmark on synthetic structures (no estimates are reported)."""

from __future__ import annotations

import platform
import resource
import time

import numpy as np

from .analysis import FragmentCache, analyse_sections
from .rollup import IncrementalRollup, _occurrence_contribution, rollup
from .sections import stations
from .synthetic import large_model
from .transforms import from_rt


def run(n: int = 100_000, step: float = 1.0) -> dict:
    out = {"python": platform.python_version(), "machine": platform.machine(), "processor": platform.processor(),
           "occurrences_requested": n}
    t = time.perf_counter()
    m = large_model(n)
    out["build_model_s"] = time.perf_counter() - t
    out["occurrences_total"] = len(m.occurrences)
    out["unique_definitions"] = len(m.props)
    out["cad_models_opened"] = 0
    t = time.perf_counter()
    r = rollup(m)
    out["rollup_s"] = time.perf_counter() - t
    out["included_contributions"] = len(r.included())
    out["total_mass_kg"] = r.total.mass_known
    sch = stations("B", list(np.arange(0.0, 120.0 + step / 2, step)))
    cache = FragmentCache()
    t = time.perf_counter()
    a = analyse_sections(r, sch, cache=cache)
    out["sections_first_s"] = time.perf_counter() - t
    out["sections"] = len(sch.regions)
    out["fragments"] = sum(len(p.fragments) for p in a.partitions.values())
    out["boundary_crossing_contributions"] = sum(1 for p in a.partitions.values() if len(p.fragments) > 1)
    out["reconciliation_passed"] = bool(a.reconciliation.passed)
    t = time.perf_counter()
    analyse_sections(r, sch, cache=cache)
    out["sections_cached_s"] = time.perf_counter() - t
    out["cache_hit_rate"] = cache.hits / max(1, cache.hits + cache.misses)
    # incremental single-occurrence move
    uid = next(u for u, o in m.occurrences.items() if o.node_type == "part")
    inc = IncrementalRollup(m, r)
    m.occurrences[uid].transform = from_rt(t=(60.0, 0.0, 5.0))
    t = time.perf_counter()
    c = _occurrence_contribution(m, uid, _global(m, uid), m.resolved_props(m.occurrences[uid].def_key), 1.0, [])
    inc.replace(uid, [c])
    out["incremental_update_s"] = time.perf_counter() - t
    out["incremental_nodes_recomputed"] = inc.recomputed
    out["peak_rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    out["failed_calculations"] = sum(1 for i in a.issues if i.code in ("GEOMETRY_FAILURE",))
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in out.items()}


def _global(m, uid):
    T = np.eye(4)
    for u in reversed([uid] + m.ancestors(uid)):
        o = m.occurrences[u]
        if o.transform is not None:
            T = T @ o.transform
    return T
