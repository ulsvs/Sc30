"""Mandatory test cases 6-8, 10-12 (structure, duplicates, transforms, revisions)."""
import math

import numpy as np
import pytest

from dmm.analysis import FragmentCache, analyse_sections
from dmm.geometry.elements import ConvexSolid, GeometryModel
from dmm.massprops import MassProps
from dmm.model import Configuration, IntrinsicProps, Occurrence, ProductModel
from dmm.revision import detect_changes, occurrence_fingerprints
from dmm.rollup import IncrementalRollup, _occurrence_contribution, rollup
from dmm.sections import stations
from dmm.service import import_bom, import_massprops, open_session
from dmm.transforms import from_rt, rot_x, rot_y, rot_z


def box_part(m: ProductModel, key="BOX/A", a=1.0, b=2.0, c=3.0, mass=6.0):
    g = GeometryModel([ConvexSolid.box((-a / 2, -b / 2, -c / 2), (a / 2, b / 2, c / 2), mass / (a * b * c))])
    p = g.props()
    m.add_props(IntrinsicProps(key, "cad", p.mass, p.cg, p.inertia, geometry=g))


# ---------------------------------------------------------------- TC6
def test_tc6_repeated_components_independent_placements():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    box_part(m)
    places = [(rot_z(0.0), (0, 0, 0)), (rot_z(math.pi / 2), (10, 0, 0)), (rot_x(math.pi / 2), (0, 5, 0))]
    for i, (R, t) in enumerate(places):
        m.add(Occurrence(f"R/{i}", "R", "BOX", "A", transform=from_rt(R, t)))
    r = rollup(m)
    assert len(m.props["BOX/A"]) == 1                           # intrinsic stored once
    inc = [c for c in r.included()]
    assert len(inc) == 3                                        # counted per occurrence
    tot = r.total.located
    assert tot.mass == pytest.approx(18.0)
    assert tot.cg == pytest.approx([10 / 3, 5 / 3, 0], abs=1e-12)
    # hand: box 1x2x3, m=6: Ix=m(4+9)/12=6.5, Iy=m(1+9)/12=5, Iz=m(1+4)/12=2.5
    # occurrence 2 rotated 90° about z swaps Ix/Iy ; occurrence 3 rotated 90° about x swaps Iy/Iz
    Ixx = 6.5 + 5.0 + 6.5
    Iyy = 5.0 + 6.5 + 2.5
    Izz = 2.5 + 2.5 + 5.0
    c = tot.cg
    pts = [np.array(t, float) for _, t in places]
    Ixx += sum(6 * ((p[1] - c[1]) ** 2 + (p[2] - c[2]) ** 2) for p in pts)
    Iyy += sum(6 * ((p[0] - c[0]) ** 2 + (p[2] - c[2]) ** 2) for p in pts)
    Izz += sum(6 * ((p[0] - c[0]) ** 2 + (p[1] - c[1]) ** 2) for p in pts)
    Ixy = -sum(6 * (p[0] - c[0]) * (p[1] - c[1]) for p in pts)
    assert np.diag(tot.inertia) == pytest.approx([Ixx, Iyy, Izz], rel=1e-12)
    assert tot.inertia[0, 1] == pytest.approx(Ixy, rel=1e-12)


# ---------------------------------------------------------------- TC7
def test_tc7_overlapping_selection_counted_once():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    box_part(m)
    m.add(Occurrence("R/A", "R", "ASM", "A", node_type="assembly", transform=np.eye(4)))
    for i in range(4):
        m.add(Occurrence(f"R/A/{i}", "R/A", "BOX", "A", transform=from_rt(t=(i, 0, 0))))
    r = rollup(m, ["R/A", "R/A/1", "R/A/2", "R/A"])
    assert r.total.mass_known == pytest.approx(24.0)
    assert "SELECTION_OVERLAP" in [i.code for i in r.issues]
    r2 = rollup(m, ["R/A/1", "R/A/2"])                         # independent leaves: both counted
    assert r2.total.mass_known == pytest.approx(12.0)


# ---------------------------------------------------------------- TC8
def test_tc8_duplicate_import_is_idempotent(tmp_path):
    from dmm.synthetic import write_dataset
    ds = write_dataset(tmp_path / "ds", n_blocks=3)
    d = tmp_path / "ds"
    s = open_session(tmp_path / "x.db")
    pid = s.store.project_of(s.config_id)
    r1 = import_bom(s.store, s.config_id, d / "ship_bom.csv")
    import_massprops(s.store, pid, d / "ship_massprops.csv", d / "ship_geometry.json")
    s.load()
    a = s.calculate()
    snap1 = s.snapshot("x")
    r2 = import_bom(s.store, s.config_id, d / "ship_bom.csv")
    r3 = import_massprops(s.store, pid, d / "ship_massprops.csv", d / "ship_geometry.json")
    assert r2.skipped_duplicate and r3.skipped_duplicate
    # even forced re-import (different options => new batch) must not add mass (UPSERT on occurrence uid)
    r4 = import_bom(s.store, s.config_id, d / "ship_bom.csv", default_unit="mm", uid_prefix="")
    assert not r4.skipped_duplicate and r4.stats["inserted"] == 0
    s.load()
    b = s.calculate()
    assert b.total.mass_known == a.total.mass_known
    assert len(b.included()) == len(a.included())
    assert b.total.located.cg == pytest.approx(a.total.located.cg, abs=0)
    assert b.total.located.inertia == pytest.approx(a.total.located.inertia, rel=0, abs=0)
    assert s.snapshot("x") == snap1
    assert s.store.conn.execute("SELECT COUNT(*) FROM occurrence").fetchone()[0] == ds["occurrences"]


# ---------------------------------------------------------------- TC10
def test_tc10_deep_structure_30_levels():
    m = ProductModel()
    m.add(Occurrence("L0", None, "L0", "A", node_type="assembly"))
    parent = "L0"
    for d in range(1, 31):
        uid = f"{parent}/L{d}"
        m.add(Occurrence(uid, parent, f"L{d}", "A", node_type="assembly", transform=from_rt(t=(1.0, 0.0, 0.5))))
        parent = uid
    m.add_props(IntrinsicProps("LEAF/A", "measured", 7.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence(parent + "/leaf", parent, "LEAF", "A", transform=from_rt(t=(0, 2, 0))))
    r = rollup(m)
    assert m.depth(parent + "/leaf") == 31
    assert r.total.mass_known == 7.0
    assert r.total.located.cg == pytest.approx([30.0, 2.0, 15.0])
    for d in range(0, 31):                       # every ancestor carries the leaf in its roll-up
        u = "L0" + "".join(f"/L{k}" for k in range(1, d + 1))
        assert r.node_agg[u].mass_known == 7.0


def test_hierarchy_independence():
    flat, nested = ProductModel(), ProductModel()
    for mm in (flat, nested):
        mm.add(Occurrence("R", None, "R", "A", node_type="assembly"))
        box_part(mm)
    placements = [from_rt(rot_y(0.3 * i), (i, i * 0.5, -i)) for i in range(5)]
    for i, T in enumerate(placements):
        flat.add(Occurrence(f"R/{i}", "R", "BOX", "A", transform=T))
    nested.add(Occurrence("R/S", "R", "SUB", "A", node_type="assembly", transform=from_rt(rot_z(0.7), (3, 1, 2))))
    Sinv = np.linalg.inv(from_rt(rot_z(0.7), (3, 1, 2)))
    for i, T in enumerate(placements):
        nested.add(Occurrence(f"R/S/{i}", "R/S", "BOX", "A", transform=Sinv @ T))
    a, b = rollup(flat).total.located, rollup(nested).total.located
    assert b.mass == pytest.approx(a.mass)
    assert b.cg == pytest.approx(a.cg, abs=1e-12)
    assert b.inertia == pytest.approx(a.inertia, abs=1e-11)


# ---------------------------------------------------------------- TC11
def test_tc11_rotated_asymmetric_body_all_six_components():
    a_, b_, c_, M = 1.0, 2.0, 3.0, 6.0
    Ix, Iy, Iz = M * (b_**2 + c_**2) / 12, M * (a_**2 + c_**2) / 12, M * (a_**2 + b_**2) / 12
    # hand result for 45° about z: Ixx=Iyy=(Ix+Iy)/2, tensor Ixy=(Ix-Iy)/2
    p = MassProps(M, (0, 0, 0), np.diag([Ix, Iy, Iz])).transformed(from_rt(rot_z(math.pi / 4)))
    assert p.inertia[0, 0] == pytest.approx((Ix + Iy) / 2)
    assert p.inertia[0, 1] == pytest.approx((Ix - Iy) / 2)
    # multi-axis rotation: compare transformed tensor with direct integration of the rotated geometry
    R = rot_z(0.4) @ rot_y(-0.7) @ rot_x(1.1)
    T = from_rt(R, (3.0, -2.0, 7.0))
    g = GeometryModel([ConvexSolid.box((-a_ / 2, -b_ / 2, -c_ / 2), (a_ / 2, b_ / 2, c_ / 2), M / 6)])
    integrated = g.transformed(T).props()          # polyhedral integration of rotated vertices
    transformed = g.props().transformed(T)         # R I Rᵀ path
    assert integrated.cg == pytest.approx([3, -2, 7], abs=1e-12)
    assert integrated.inertia == pytest.approx(transformed.inertia, rel=1e-12, abs=1e-12)
    off = [integrated.inertia[0, 1], integrated.inertia[0, 2], integrated.inertia[1, 2]]
    assert all(abs(v) > 1e-3 for v in off)          # genuinely non-zero products
    # invariants: trace and eigenvalues preserved
    assert np.trace(integrated.inertia) == pytest.approx(Ix + Iy + Iz)
    assert np.linalg.eigvalsh(integrated.inertia) == pytest.approx(sorted([Ix, Iy, Iz]))


# ---------------------------------------------------------------- TC12
def test_tc12_position_change_reuses_intrinsic_and_updates_incrementally():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    box_part(m)
    for k in range(3):
        m.add(Occurrence(f"R/S{k}", "R", f"S{k}", "A", node_type="assembly", transform=np.eye(4)))
        for i in range(50):
            m.add(Occurrence(f"R/S{k}/{i}", f"R/S{k}", "BOX", "A", transform=from_rt(t=(i, k, 0))))
    fp0 = occurrence_fingerprints(m)
    r0 = rollup(m)
    sch = stations("T", list(range(0, 51, 5)))
    cache = FragmentCache()
    a0 = analyse_sections(r0, sch, cache=cache)
    # move one occurrence
    m.occurrences["R/S1/7"].transform = from_rt(t=(30.5, 1, 0))
    ch = detect_changes(fp0, occurrence_fingerprints(m))
    assert ch.changed == {"R/S1/7": ["placement"]} and ch.placement_only() == ["R/S1/7"]
    assert ch.needs_intrinsic() == []                       # no CAD re-extraction needed
    inc = IncrementalRollup(m, r0)
    c = _occurrence_contribution(m, "R/S1/7", m.occurrences["R/S1/7"].transform, m.resolved_props("BOX/A"), 1.0, [])
    new_total = inc.replace("R/S1/7", [c])
    assert inc.recomputed == 3                               # node, its sub-assembly, root
    full = rollup(m).total
    assert new_total.located.cg == pytest.approx(full.located.cg, abs=1e-12)
    assert new_total.located.inertia == pytest.approx(full.located.inertia, rel=1e-12)
    # sections: only the moved occurrence misses the fragment cache
    cache.hits = cache.misses = 0
    a1 = analyse_sections(rollup(m), sch, cache=cache)
    assert cache.misses == 1 and cache.hits == 149
    moved = {s.region_id: s.props.mass for s in a1.sections}
    before = {s.region_id: s.props.mass for s in a0.sections}
    assert moved["S002"] == pytest.approx(before["S002"] - 6.0)
    assert moved["S007"] == pytest.approx(before["S007"] + 6.0)
