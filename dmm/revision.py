"""Change detection (fingerprints), incremental recalculation scope and revision comparison."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np

from . import transforms as tfm
from .model import ProductModel


def occurrence_fingerprints(model: ProductModel) -> dict[str, dict]:
    """Per-occurrence fingerprint split by aspect, so the *reason* for a change is known.

    Revision id alone is not trusted: the intrinsic-properties content hash (mass, CG,
    inertia, density, geometry) is part of the key.
    """
    fp = {}
    for uid, o in model.occurrences.items():
        recs = model.props.get(o.def_key, [])
        fp[uid] = {
            "definition": o.def_key,
            "intrinsic": "|".join(sorted(r.content_hash() for r in recs)) or "none",
            "placement": tfm.fingerprint(o.transform),
            "quantity": str(o.quantity),
            "install": f"{o.install_status}:{o.install_fraction}",
            "config": ",".join(o.effectivity),
            "override": json.dumps([[v.kind, v.mass] for v in model.overrides.get(uid, [])]),
            "classification": json.dumps(o.attributes, sort_keys=True, default=str),
            "parent": str(o.parent_uid),
            "material": o.material,
        }
    return fp


@dataclass
class ChangeSet:
    added: list[str]
    removed: list[str]
    changed: dict[str, list[str]]       # uid -> aspects

    def needs_intrinsic(self) -> list[str]:
        return [u for u, a in self.changed.items() if "intrinsic" in a or "definition" in a or "material" in a]

    def placement_only(self) -> list[str]:
        return [u for u, a in self.changed.items() if set(a) <= {"placement"}]

    def summary(self) -> dict:
        reasons: dict[str, int] = {}
        for a in self.changed.values():
            for k in a:
                reasons[k] = reasons.get(k, 0) + 1
        return {"added": len(self.added), "removed": len(self.removed), "changed": len(self.changed),
                "by_aspect": reasons}


def detect_changes(old: dict[str, dict], new: dict[str, dict]) -> ChangeSet:
    added = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = {}
    for u in set(old) & set(new):
        diff = [k for k in new[u] if old[u].get(k) != new[u][k]]
        if diff:
            changed[u] = diff
    return ChangeSet(added, removed, changed)


def compare_snapshots(a: dict, b: dict, top: int = 50) -> dict:
    """Compare two result snapshots (see reports.snapshot): totals, per-occurrence, sections."""
    out: dict = {"from": a.get("label"), "to": b.get("label")}
    ta, tb = a["total"], b["total"]
    out["mass_kg"] = {"previous": ta["mass_known_kg"], "current": tb["mass_known_kg"],
                      "difference": tb["mass_known_kg"] - ta["mass_known_kg"]}
    la, lb = ta.get("located"), tb.get("located")
    if la and lb:
        ca, cb = np.array(la["cg_m"]), np.array(lb["cg_m"])
        out["cg"] = {"previous": ca.tolist(), "current": cb.tolist(), "shift": (cb - ca).tolist(),
                     "shift_norm": float(np.linalg.norm(cb - ca))}
        out["inertia_about_cg"] = {k: {"previous": la[k], "current": lb[k], "difference": lb[k] - la[k]}
                                   for k in ("Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz")}
    ca = {c["id"]: c for c in a["ledger"] if c["status"] == "included"}
    cb = {c["id"]: c for c in b["ledger"] if c["status"] == "included"}
    rows = []
    for k in sorted(set(ca) | set(cb)):
        x, y = ca.get(k), cb.get(k)
        mx = (x or {}).get("mass") or 0.0
        my = (y or {}).get("mass") or 0.0
        kind = "added" if x is None else "removed" if y is None else None
        reason = []
        if kind is None:
            if x.get("def_key") != y.get("def_key"):
                reason.append(f"revision {x.get('def_key')} -> {y.get('def_key')}")
            if abs(my - mx) > 1e-9 * max(1.0, abs(mx)):
                reason.append("mass")
            if x.get("cg") != y.get("cg"):
                reason.append("position/CG")
            if not reason:
                continue
            kind = "changed"
        cgx, cgy = (x or {}).get("cg"), (y or {}).get("cg")
        shift = float(np.linalg.norm(np.subtract(cgy, cgx))) if cgx and cgy else None
        rows.append({"id": k, "change": kind, "def_key": (y or x).get("def_key"), "path": (y or x).get("path"),
                     "mass_prev": mx, "mass_curr": my, "mass_diff": my - mx, "cg_prev": cgx, "cg_curr": cgy,
                     "cg_shift_m": shift, "reason": ", ".join(reason) if reason else kind})
    rows.sort(key=lambda r: -abs(r["mass_diff"]) - (r["cg_shift_m"] or 0) * 1e-6)
    out["changes"] = rows
    out["n_changes"] = {"added": sum(r["change"] == "added" for r in rows),
                        "removed": sum(r["change"] == "removed" for r in rows),
                        "changed": sum(r["change"] == "changed" for r in rows)}
    out["top"] = rows[:top]
    affected = set()
    for r in rows:
        p = r.get("path") or ""
        parts = p.split(" / ")
        for i in range(1, len(parts)):
            affected.add(" / ".join(parts[:i]))
    out["affected_assemblies"] = sorted(affected)[:500]
    sa = {s["section"]: s for s in a.get("sections", [])}
    sb = {s["section"]: s for s in b.get("sections", [])}
    out["sections"] = [{"section": k, "mass_prev": sa.get(k, {}).get("mass_kg", 0.0),
                        "mass_curr": sb.get(k, {}).get("mass_kg", 0.0),
                        "mass_diff": sb.get(k, {}).get("mass_kg", 0.0) - sa.get(k, {}).get("mass_kg", 0.0)}
                       for k in sorted(set(sa) | set(sb))]
    return out


def snapshot_hash(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, default=str).encode()).hexdigest()
