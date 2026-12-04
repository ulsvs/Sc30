"""Synthetic ship dataset (no real engineering data) for development, demos and tests.

Ship axes: X forward from aft perpendicular, Y to port, Z up from baseline; metres.
Produces: relational BOM CSV (mm, column-vector transforms), CAD-macro-like mass
properties CSV (kg, mm, kg*mm^2, mixed sign conventions declared per row), analytical
geometry JSON (m), allowances JSON, an indented Structure-Manager-like XLSX export with
outline levels capped at 7, and a truncated export for the diagnostics demo.
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path

import numpy as np

from .geometry.elements import ConvexSolid, Cylinder, GeometryModel, PointMass, Segment, Shell
from .massprops import box_inertia
from .transforms import mirror, rot_z

STEEL = 7850.0


def _row_transform(R=np.eye(3), t=(0, 0, 0)) -> str:
    T = np.eye(4)
    T[:3, :3] = R
    T[:3, 3] = np.asarray(t, float) * 1000.0     # mm
    return " ".join(f"{v:.9g}" for v in T.ravel())


class Builder:
    def __init__(self):
        self.bom: list[dict] = []
        self.geoms: dict[str, GeometryModel] = {}
        self.props: list[dict] = []
        self.defs: set[str] = set()

    def occ(self, uid, parent, item, rev="A", name="", node_type="part", R=np.eye(3), t=(0, 0, 0), qty=1,
            system="", status="installed", transform=True, **extra):
        d = {"occurrence_id": uid, "parent_occurrence_id": parent or "", "item_id": item, "revision": rev,
             "name": name or item, "node_type": node_type, "quantity": qty,
             "transform": _row_transform(R, t) if transform else "", "length_unit": "mm",
             "install_status": status, "system": system}
        d.update(extra)
        self.bom.append(d)

    def define(self, item, rev, geom: GeometryModel | None = None, *, mass=None, cg=None, inertia=None,
               source="cad", convention="tensor", drop_inertia=False, extra=None):
        key = f"{item}/{rev}"
        if key in self.defs:
            return
        self.defs.add(key)
        if geom is not None:
            self.geoms[key] = geom
            p = geom.props()
            mass, cg, inertia = p.mass, p.cg, p.inertia
        row = {"item_id": item, "revision": rev, "source": source, "mass_unit": "kg", "length_unit": "mm",
               "inertia_unit": "kg*mm^2", "inertia_reference": "centroid", "inertia_convention": convention,
               "geometry_ref": key if geom is not None else ""}
        if mass is not None:
            row["mass"] = f"{mass:.12g}"
        if cg is not None:
            row.update({"cg_x": f"{cg[0] * 1000:.12g}", "cg_y": f"{cg[1] * 1000:.12g}", "cg_z": f"{cg[2] * 1000:.12g}"})
        if inertia is not None and not drop_inertia:
            I = np.asarray(inertia) * 1e6
            s = 1.0 if convention == "tensor" else -1.0
            row.update({"ixx": f"{I[0, 0]:.12g}", "iyy": f"{I[1, 1]:.12g}", "izz": f"{I[2, 2]:.12g}",
                        "ixy": f"{s * I[0, 1]:.12g}", "ixz": f"{s * I[0, 2]:.12g}", "iyz": f"{s * I[1, 2]:.12g}"})
        row.update(extra or {})
        self.props.append(row)


def build_ship(n_blocks: int = 8, block_len: float = 12.0, breadth: float = 16.0, depth: float = 10.0,
               frame_spacing: float = 2.4, n_longs: int = 10, deep_levels: int = 25) -> Builder:
    b = Builder()
    L = n_blocks * block_len
    b.occ("SHIP", None, "SHIP-0001", name="SYNTHETIC SHIP", node_type="assembly", t=(0, 0, 0), transform=False)
    b.occ("HULL", "SHIP", "HULL-1000", name="HULL STRUCTURE", node_type="assembly", system="hull")
    # continuous main deck: one part crossing every section
    t_deck = 0.012
    b.define("MAINDECK-1001", "B", GeometryModel([ConvexSolid.box((0, -breadth / 2, -t_deck / 2),
                                                                  (L, breadth / 2, t_deck / 2), STEEL)],
                                                 "main deck"))
    b.occ("HULL/MAINDECK", "HULL", "MAINDECK-1001", "B", "MAIN DECK (continuous)", t=(0, 0, depth), system="hull deck")
    # parts reused in every block
    shell_t = 0.014
    b.define("BOTTOM-1100", "A", GeometryModel([Shell([(0, -breadth / 2, 0), (block_len, -breadth / 2, 0),
                                                       (block_len, breadth / 2, 0), (0, breadth / 2, 0)], shell_t,
                                                      STEEL)], "bottom shell (idealised)"))
    b.define("SIDE-1200", "A", GeometryModel([Shell([(0, 0, 0), (block_len, 0, 0), (block_len, 0, depth),
                                                     (0, 0, depth)], shell_t, STEEL)], "side shell (idealised)"))
    b.define("BHD-1300", "A", GeometryModel([Shell([(0, -breadth / 2, 0), (0, breadth / 2, 0),
                                                    (0, breadth / 2, depth), (0, -breadth / 2, depth)], 0.010, STEEL)],
                                            "transverse bulkhead"))
    # longitudinal stiffener: bulb flat idealised as beam, 30 kg/m, section radius of gyration
    b.define("LONG-1400", "A", GeometryModel([Segment((0, 0, 0), (block_len, 0, 0), 30.0, "steel",
                                                      k_uu=0.004, k_vv=0.0006, u=(0, 0, 1))], "longitudinal (beam)"))
    # web frame: rectangular plate solid in YZ plane, 0.012 thick, 0.6 m web on side+bottom
    fr = GeometryModel([ConvexSolid.box((-0.006, -breadth / 2, 0), (0.006, breadth / 2, 0.6), STEEL),
                        ConvexSolid.box((-0.006, breadth / 2 - 0.6, 0.6), (0.006, breadth / 2, depth - 0.3), STEEL),
                        ConvexSolid.box((-0.006, -breadth / 2, 0.6), (0.006, -breadth / 2 + 0.6, depth - 0.3), STEEL)],
                       "web frame")
    b.define("FRAME-1500", "A", fr)
    nfr = int(round(block_len / frame_spacing))
    for k in range(n_blocks):
        x0 = k * block_len
        blk = f"HULL/B{k + 1:02d}"
        b.occ(blk, "HULL", f"BLOCK-{k + 1:02d}", name=f"BLOCK {k + 1}", node_type="assembly", t=(x0, 0, 0),
              system="hull")
        b.occ(f"{blk}/BOTTOM", blk, "BOTTOM-1100", system="hull shell")
        b.occ(f"{blk}/SIDE-P", blk, "SIDE-1200", t=(0, breadth / 2, 0), system="hull shell")
        b.occ(f"{blk}/SIDE-S", blk, "SIDE-1200", R=mirror(1), t=(0, -breadth / 2, 0), system="hull shell")  # mirrored
        b.occ(f"{blk}/BHD", blk, "BHD-1300", t=(0, 0, 0), system="hull bulkhead")
        for j in range(n_longs):
            y = -breadth / 2 + (j + 0.5) * breadth / n_longs
            b.occ(f"{blk}/L{j:02d}", blk, "LONG-1400", t=(0, y, 0.3), system="hull structure")
        for f in range(nfr):
            b.occ(f"{blk}/FR{f:02d}", blk, "FRAME-1500", t=(f * frame_spacing + frame_spacing / 2, 0, 0),
                  system="hull structure")
    # aft bulkhead at x=L
    b.occ("HULL/BHD-AFT", "HULL", "BHD-1300", t=(L, 0, 0), system="hull bulkhead")

    # ---- machinery -----------------------------------------------------------
    b.occ("MACH", "SHIP", "MACH-2000", name="MACHINERY", node_type="assembly", system="propulsion")
    b.define("ENGINE-2001", "C", None, mass=42000.0, cg=(0, 0, 1.1),
             inertia=box_inertia(42000, 6.0, 2.5, 2.8) + np.array([[0, 150, 0], [150, 0, -80], [0, -80, 0]]),
             source="supplier", convention="product")
    b.occ("MACH/ENGINE", "MACH", "ENGINE-2001", "C", "MAIN ENGINE", t=(18.0, 0, 1.0), system="propulsion")
    b.define("GEN-2100", "A", None, mass=6500.0, cg=(0, 0, 0.7), inertia=box_inertia(6500, 3.0, 1.4, 1.6),
             source="supplier")
    b.occ("MACH/GEN1", "MACH", "GEN-2100", t=(26.0, 3.0, 1.0), system="electric generator")
    b.occ("MACH/GEN2", "MACH", "GEN-2100", R=rot_z(math.pi), t=(26.0, -3.0, 1.0), system="electric generator")
    b.define("SHAFT-2200", "A", GeometryModel([Cylinder((0, 0, 0), (14.0, 0, 0), 0.25, STEEL)], "propeller shaft"))
    b.occ("MACH/SHAFT", "MACH", "SHAFT-2200", t=(1.0, 0, 1.6), system="propulsion shaft")
    b.define("PROP-2300", "A", None, mass=3800.0, cg=(0, 0, 0), inertia=np.diag([2900.0, 1600.0, 1600.0]),
             source="measured")
    b.occ("MACH/PROP", "MACH", "PROP-2300", t=(0.5, 0, 1.6), system="propulsion")

    # ---- piping ---------------------------------------------------------------
    b.occ("PIPE", "SHIP", "PIPE-3000", name="PIPING", node_type="assembly", system="piping")
    b.define("PIPE-3100", "A", GeometryModel([Cylinder((0, 0, 0), (36.0, 0, 0), 0.0845, STEEL, 0.0765)],
                                             "fuel main DN150"))
    for i, (x, y) in enumerate([(20.0, 4.0), (20.0, -4.0)]):
        b.occ(f"PIPE/MAIN{i}", "PIPE", "PIPE-3100", t=(x, y, 2.0), system="piping fuel")
    b.define("PIPE-3200", "A", GeometryModel([Cylinder((0, 0, 0), (10.0, 0, 6.0), 0.06, STEEL, 0.054)],
                                             "inclined vent pipe"))
    b.occ("PIPE/VENT", "PIPE", "PIPE-3200", t=(46.0, 6.0, 2.0), system="piping vent")

    # ---- tank contents (fluid as its own object) --------------------------------
    from .fluids import fluid_props
    tank_interior = GeometryModel([ConvexSolid.box((0, -3, 0.0), (8, 3, 2.0), 1.0)])
    fp, level, vol = fluid_props(tank_interior, 850.0, fill_volume=0.6 * 96.0)
    fluid_geom = GeometryModel([ConvexSolid.box((0, -3, 0.0), (8, 3, level), 850.0)], "fuel content 60%")
    b.define("FO-CONTENT", "A", fluid_geom, source="analytical")
    b.occ("TANKS", "SHIP", "TANKS-4000", name="TANK CONTENTS", node_type="assembly", system="fluid")
    b.occ("TANKS/FO1", "TANKS", "FO-CONTENT", name="FUEL OIL TANK 1 (60%)", t=(40.0, 0, 0.6), system="fluid fuel")

    # ---- outfitting with data-quality cases ----------------------------------------
    b.occ("OUT", "SHIP", "OUT-5000", name="OUTFITTING", node_type="assembly", system="outfit")
    b.define("CRANE-5100", "B", None, mass=5200.0, cg=(0, 0, 2.5), source="approved", drop_inertia=True)
    b.occ("OUT/CRANE", "OUT", "CRANE-5100", "B", "DECK CRANE (no inertia)", t=(70.0, 4.0, depth), system="outfit")
    b.define("LADDER-5200", "A", None, mass=85.0, cg=(0, 0, 1.5), inertia=box_inertia(85.0, 0.6, 0.2, 3.0))
    b.occ("OUT/LADDERS", "OUT", "LADDER-5200", name="LADDERS (qty, no placements)", qty=6, transform=False,
          system="outfit")
    b.occ("OUT/UNKNOWNPUMP", "OUT", "PUMP-5300", name="SPARE PUMP (no mass data)", t=(30.0, 2.0, 1.0),
          system="auxiliary")
    b.occ("OUT/TEMPFIX", "OUT", "LADDER-5200", name="TEMP. ACCESS LADDER", t=(50.0, 0.0, depth), status="temporary",
          system="outfit")
    b.occ("OUT/NOTINST", "OUT", "LADDER-5200", name="LADDER installed after launch", t=(52.0, 0.0, depth),
          status="not_installed", system="outfit")
    b.occ("OUT/REF", "OUT", "LADDER-5200", name="reference envelope", node_type="reference", t=(53.0, 0, depth),
          system="outfit")
    # deep chain (exceeds Excel outline depth)
    parent = "OUT"
    for d in range(deep_levels):
        uid = f"{parent}/D{d:02d}"
        b.occ(uid, parent, f"DEEP-{d:02d}", name=f"NESTED ASSY L{d}", node_type="assembly", t=(0.1, 0, 0),
              system="outfit")
        parent = uid
    b.define("NAMEPLATE-5900", "A", None, mass=2.5, cg=(0, 0, 0), inertia=box_inertia(2.5, 0.3, 0.2, 0.01))
    b.occ(f"{parent}/PLATE", parent, "NAMEPLATE-5900", name="NAMEPLATE (deepest level)", t=(60.0, 0.0, 8.0),
          system="outfit")
    return b


def allowances(L: float, breadth: float, depth: float) -> list[dict]:
    return [
        {"id": "ALW-PAINT-DECK", "name": "Main deck paint", "category": "paint", "method": "area",
         "params": {"area": L * breadth, "dft": 250e-6, "density": 1400.0},
         "distribution": "surfaces", "dist_params": {"polygons": [[[0, -breadth / 2, depth + 0.006],
                                                                   [L, -breadth / 2, depth + 0.006],
                                                                   [L, breadth / 2, depth + 0.006],
                                                                   [0, breadth / 2, depth + 0.006]]]},
         "mass_lower": None, "mass_upper": None},
        {"id": "ALW-HARNESS-MAIN", "name": "Main cable route", "category": "harness", "method": "linear",
         "params": {"length": 62.0, "linear_density": 9.5},
         "distribution": "path", "dist_params": {"path": [[10, 5, 8], [60, 5, 8], [60, 2, 8], [70, 2, 8], [70, 2, 9]]}},
        {"id": "ALW-FASTENERS", "name": "Fasteners 0.8 % of counted mass", "category": "fasteners",
         "method": "percent", "params": {"percent": 0.8}, "distribution": "none",
         "mass_lower": None, "mass_upper": None},
        {"id": "ALW-PUMP", "name": "Spare pump estimate (until supplier data)", "category": "equipment",
         "method": "manual", "params": {"mass": 450.0}, "distribution": "point",
         "dist_params": {"cg": [30.0, 2.0, 1.4]}, "supersede_items": ["PUMP-5300"],
         "mass_lower": 380.0, "mass_upper": 520.0},
        {"id": "ALW-WELD", "name": "Weld metal (superseded when WELD-MODEL counted)", "category": "weld",
         "method": "manual", "params": {"mass": 1200.0}, "distribution": "box",
         "dist_params": {"lo": [0, -breadth / 2, 0], "hi": [L, breadth / 2, depth]},
         "supersede_items": ["WELD-MODEL-9000"]},
    ]


def write_dataset(outdir, n_blocks: int = 8, **kw) -> dict:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    b = build_ship(n_blocks=n_blocks, **kw)
    bom_keys = ["occurrence_id", "parent_occurrence_id", "item_id", "revision", "name", "node_type", "quantity",
                "transform", "length_unit", "install_status", "system"]
    with open(out / "ship_bom.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, bom_keys)
        w.writeheader()
        w.writerows(b.bom)
    pk = ["item_id", "revision", "source", "mass", "mass_unit", "cg_x", "cg_y", "cg_z", "length_unit", "ixx", "iyy",
          "izz", "ixy", "ixz", "iyz", "inertia_unit", "inertia_convention", "inertia_reference", "geometry_ref"]
    with open(out / "ship_massprops.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, pk, extrasaction="ignore")
        w.writeheader()
        w.writerows(b.props)
    from .io.geometry_io import save_geometry
    save_geometry(out / "ship_geometry.json", b.geoms)
    L = n_blocks * kw.get("block_len", 12.0)
    (out / "ship_allowances.json").write_text(json.dumps(allowances(L, kw.get("breadth", 16.0),
                                                                    kw.get("depth", 10.0)), indent=1))
    _indented_exports(out, b)
    return {"occurrences": len(b.bom), "definitions": len(b.props), "length_m": L, "dir": str(out)}


def _indented_exports(out: Path, b: Builder):
    """Structure-Manager-like indented exports: full (level column + capped outline) and truncated."""
    from openpyxl import Workbook
    parent = {r["occurrence_id"]: r["parent_occurrence_id"] for r in b.bom}
    level = {}
    for r in b.bom:
        u, d = r["occurrence_id"], 0
        while parent.get(u):
            u, d = parent[u], d + 1
        level[r["occurrence_id"]] = d
    kids: dict[str, list] = {}
    for r in b.bom:
        kids.setdefault(r["parent_occurrence_id"], []).append(r)
    order = []
    stack = list(reversed(kids.get("", [])))
    while stack:
        r = stack.pop()
        order.append(r)
        stack.extend(reversed(kids.get(r["occurrence_id"], [])))
    for name, cut in (("sm_export_full.xlsx", None), ("sm_export_truncated.xlsx", 8)):
        wb = Workbook()
        ws = wb.active
        ws.append(["Level", "Item ID", "Revision", "Name", "Type", "Quantity", "Transform", "Length unit",
                   "Install status"])
        for r in order:
            lv = level[r["occurrence_id"]]
            if cut is not None and lv > cut:
                continue
            ws.append([lv, r["item_id"], r["revision"], r["name"], r["node_type"], r["quantity"], r["transform"], "mm",
                       r["install_status"]])
            ws.row_dimensions[ws.max_row].outlineLevel = min(lv, 7)
        wb.save(out / name)


# ---------------------------------------------------------------------------
def large_model(n_occurrences: int, seed: int = 1, depth: int = 6):
    """In-memory model with ~n physical occurrences of 50 shared definitions (benchmarks)."""
    from .model import IntrinsicProps, Occurrence, ProductModel
    from .transforms import from_rt
    rng = np.random.default_rng(seed)
    m = ProductModel()
    m.add(Occurrence("R", None, "ROOT", "A", node_type="assembly", transform=None))
    defs = []
    for k in range(50):
        a, bb, c = rng.uniform(0.2, 3.0, 3)
        g = GeometryModel([ConvexSolid.box((-a / 2, -bb / 2, -c / 2), (a / 2, bb / 2, c / 2), STEEL)])
        p = g.props()
        key = f"P{k:03d}/A"
        m.add_props(IntrinsicProps(key, "cad", p.mass, p.cg, p.inertia, geometry=g))
        defs.append(f"P{k:03d}")
    fan = max(2, int(round(n_occurrences ** (1.0 / depth))))
    parents = ["R"]
    count = 0
    lvl = 0
    while count < n_occurrences and lvl < depth - 1:
        new = []
        for p in parents:
            for j in range(fan):
                uid = f"{p}.{j}"
                m.add(Occurrence(uid, p, f"A{lvl}", "A", node_type="assembly", transform=np.eye(4)))
                new.append(uid)
        parents = new
        lvl += 1
    i = 0
    while count < n_occurrences:
        p = parents[i % len(parents)]
        R = rot_z(rng.uniform(0, 2 * math.pi))
        t = (rng.uniform(0, 120), rng.uniform(-8, 8), rng.uniform(0, 10))
        m.add(Occurrence(f"{p}#{i}", p, defs[i % 50], "A", node_type="part", transform=from_rt(R, t)))
        count += 1
        i += 1
    return m
