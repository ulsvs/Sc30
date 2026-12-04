"""Analytical geometry definitions (JSON): {"length_unit": "m"|"mm", "geometries": {id: model}}.

Each model: {"name":..,"fidelity":"B","elements":[{"kind":"box","lo":[..],"hi":[..],"density":7850}, ...]}
Densities are kg/m^3, linear densities kg/m, point masses kg, point inertia kg*m^2 (always SI).
"""

from __future__ import annotations

import json
from pathlib import Path

from ..geometry.elements import GeometryModel
from ..units import length_factor

POS_KEYS = ("lo", "hi", "polygon", "faces", "vertices", "a", "b", "position", "c0", "c1")
LEN_KEYS = ("z0", "z1", "r_out", "r_in", "thickness")


def _scale(obj, k):
    if isinstance(obj, list):
        return [_scale(v, k) for v in obj]
    return obj * k


def scale_element(e: dict, k: float) -> dict:
    e = dict(e)
    for key in POS_KEYS:
        if key in e:
            e[key] = _scale(e[key], k)
    for key in LEN_KEYS:
        if key in e:
            e[key] = e[key] * k
    for key in ("k_uu", "k_vv"):
        if key in e:
            e[key] = e[key] * k * k
    return e


def load_geometry(path: str | Path) -> dict[str, GeometryModel]:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    k = length_factor(d.get("length_unit", "m"))
    out = {}
    for gid, g in d["geometries"].items():
        g = dict(g)
        g["elements"] = [scale_element(e, k) for e in g["elements"]]
        out[gid] = GeometryModel.from_json(g)
    return out


def save_geometry(path: str | Path, geoms: dict[str, GeometryModel]) -> None:
    Path(path).write_text(json.dumps({"length_unit": "m",
                                      "geometries": {k: g.to_json() for k, g in geoms.items()}}, indent=1),
                          encoding="utf-8")
