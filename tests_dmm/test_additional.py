"""Additional mandatory tests (primitive bodies, data quality, overrides, tanks, numerics, recovery)."""
import json
import math
import sqlite3

import numpy as np
import pytest

from dmm.analysis import FidelityPolicy, FragmentCache, analyse_sections
from dmm.fluids import fluid_props
from dmm.geometry.elements import ConvexSolid, Cylinder, GeometryModel, MeshSolid, PointMass, Segment, Shell
from dmm.geometry.halfspace import HalfSpace, Region
from dmm.io.massprops_io import load_massprops
from dmm.massprops import MassProps, check_tensor, combine, principal
from dmm.model import Allowance, Configuration, IntrinsicProps, Occurrence, Override, ProductModel
from dmm.rollup import rollup
from dmm.sections import stations
from dmm.transforms import TransformKind, check, from_16, from_rt, mirror, rot_x, rot_z
from dmm.units import inertia_factor

from conftest import deck_geometry, single_part_model


def test_solid_and_hollow_cylinder_and_axial_slices():
    R, L, rho = 0.5, 2.0, 1000.0
    c = Cylinder((0, 0, 0), (0, 0, L), R, rho)
    m = rho * math.pi * R * R * L
    p = c.props()
    assert p.mass == pytest.approx(m)
    assert np.diag(p.inertia) == pytest.approx([m * (3 * R * R + L * L) / 12] * 2 + [m * R * R / 2])
    ri = 0.3
    h = Cylinder((0, 0, 0), (0, 0, L), R, rho, ri)
    mh = rho * math.pi * (R * R - ri * ri) * L
    assert h.props().mass == pytest.approx(mh)
    assert h.props().inertia[2, 2] == pytest.approx(mh * (R * R + ri * ri) / 2)
    # axial cut is exact
    res = h.partition([Region("a", (HalfSpace.make([0, 0, 1], 0.5),)), Region("b", (HalfSpace.make([0, 0, -1], -0.5, False),))])
    assert res[0].exact and res[0].props.mass == pytest.approx(mh / 4)
    assert res[0].props.cg[2] == pytest.approx(0.25)


def test_lightweight_geometry_convergence_inclined_cut_by_symmetry():
    c = Cylinder((0, 0, 0), (0, 0, 2.0), 0.5, 1000.0, 0.4)
    res = c.partition([Region("a", (HalfSpace.make([1, 0, 1], 1.0),)),
                       Region("b", (HalfSpace.make([-1, 0, -1], -1.0, False),))])
    m = c.props().mass
    assert not res[0].exact and res[0].method.startswith("discretized")
    assert res[0].props.mass == pytest.approx(m / 2, rel=1e-9)       # symmetric about centre
    assert res[0].discretization_error < 1e-3
    assert res[0].props.mass + res[1].props.mass == pytest.approx(m, rel=1e-12)


def test_thin_plate_and_slender_beam():
    # thin plate a x b, thickness t: Izz = m(a²+b²)/12, Ixx = m(b²+t²)/12 (through-thickness term)
    a, b, t, rho = 4.0, 2.0, 0.01, 7850.0
    s = Shell([(-a / 2, -b / 2, 0), (a / 2, -b / 2, 0), (a / 2, b / 2, 0), (-a / 2, b / 2, 0)], t, rho)
    m = rho * a * b * t
    p = s.props()
    assert p.mass == pytest.approx(m)
    assert np.diag(p.inertia) == pytest.approx([m * (b * b + t * t) / 12, m * (a * a + t * t) / 12,
                                                m * (a * a + b * b) / 12], rel=1e-12)
    # slender beam length L: I = m L² / 12 about transverse axes
    seg = Segment((0, 0, 0), (6, 0, 0), 20.0)
    q = seg.props()
    assert q.mass == 120.0 and q.cg == pytest.approx([3, 0, 0])
    assert q.inertia[1, 1] == pytest.approx(120 * 36 / 12) and q.inertia[0, 0] == pytest.approx(0)


def test_mirrored_component():
    g = GeometryModel([ConvexSolid.box((0, 1, 0), (1, 3, 1), 10.0)])
    m = single_part_model(g, T=from_rt(mirror(1), (0, 0, 0)))
    r = rollup(m)
    assert r.total.located.cg == pytest.approx([0.5, -2.0, 0.5])
    assert "MIRRORED" in [i.code for i in r.issues]
    gm = g.transformed(from_rt(mirror(1)))
    assert gm.props().mass == pytest.approx(20.0)                   # orientation fixed after reflection
    assert check(from_rt(mirror(1))).kind == TransformKind.REFLECTION


def test_invalid_and_missing_transforms_are_not_identity():
    S = np.diag([2.0, 1.0, 1.0, 1.0])
    assert check(S).kind == TransformKind.INVALID
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.add_props(IntrinsicProps("P/A", "cad", 5.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence("R/1", "R", "P", "A", transform=S))
    m.add(Occurrence("R/2", "R", "P", "A", transform=None))
    r = rollup(m)
    assert r.total.mass_known == 10.0 and r.total.located.mass == 0.0 and r.total.mass_unlocated == 10.0
    codes = [i.code for i in r.issues]
    assert "INVALID_TRANSFORM" in codes and "MISSING_TRANSFORM" in codes


def test_row_vector_plmxml_layout():
    vals = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1000, 2000, 3000, 1]
    T = from_16(vals, "row_vector", 1e-3)
    assert T[:3, 3] == pytest.approx([1, 2, 3])


def test_multi_body_disconnected_and_multi_material():
    g = GeometryModel([ConvexSolid.box((0, 0, 0), (1, 1, 1), 1000.0), ConvexSolid.box((5, 0, 0), (6, 1, 1), 3000.0)])
    p = g.props()
    assert p.mass == 4000.0 and p.cg[0] == pytest.approx((1000 * 0.5 + 3000 * 5.5) / 4000)


def test_missing_density_and_invalid_mesh_reported():
    g = GeometryModel([ConvexSolid.box((0, 0, 0), (1, 1, 1), float("nan"))])
    assert any("density" in x for x in g.validate())
    V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]], float)
    open_mesh = MeshSolid(V, [[0, 2, 1], [0, 1, 3]], 1.0)            # two faces only
    assert open_mesh.check_watertight()


def test_missing_mass_inertia_and_quantity_without_instances():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.add_props(IntrinsicProps("NOI/A", "approved", 100.0, np.zeros(3), None))
    m.add_props(IntrinsicProps("Q/A", "cad", 2.0, np.zeros(3), np.eye(3) * 0.01))
    m.add(Occurrence("R/1", "R", "NOI", "A", transform=from_rt(t=(1, 0, 0))))
    m.add(Occurrence("R/2", "R", "UNKNOWN", "A", transform=np.eye(4)))
    m.add(Occurrence("R/3", "R", "Q", "A", quantity=5, transform=None))
    r = rollup(m)
    t = r.total
    assert t.mass_known == 110.0                # 100 + 5*2 ; unknown item NOT counted as zero-mass known
    assert t.n_unknown_mass == 1 and not t.complete
    assert t.mass_no_inertia == 100.0 and t.mass_unlocated == 10.0
    assert t.located.mass == 100.0 and t.located.cg == pytest.approx([1, 0, 0])
    codes = {i.code for i in r.issues}
    assert {"MISSING_MASS", "MISSING_INERTIA", "QTY_NO_INSTANCES"} <= codes


def test_assembly_and_child_props_not_double_counted():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.add_props(IntrinsicProps("ASM/A", "cad", 50.0, np.zeros(3), np.eye(3)))       # assembly-level CAD props
    m.add_props(IntrinsicProps("C/A", "cad", 25.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence("R/A", "R", "ASM", "A", node_type="assembly", transform=np.eye(4)))
    m.add(Occurrence("R/A/1", "R/A", "C", "A", transform=np.eye(4)))
    m.add(Occurrence("R/A/2", "R/A", "C", "A", transform=from_rt(t=(1, 0, 0))))
    assert rollup(m).total.mass_known == 50.0        # children 25+25, not 100


def test_reference_suppressed_pattern_and_not_installed():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.add_props(IntrinsicProps("C/A", "cad", 1.0, np.zeros(3), np.eye(3)))
    m.add_props(IntrinsicProps("PAT/A", "cad", 99.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence("R/ref", "R", "C", "A", node_type="reference", transform=np.eye(4)))
    m.add(Occurrence("R/sup", "R", "C", "A", suppressed=True, transform=np.eye(4)))
    m.add(Occurrence("R/ni", "R", "C", "A", install_status="not_installed", transform=np.eye(4)))
    m.add(Occurrence("R/pat", "R", "PAT", "A", node_type="pattern", transform=np.eye(4)))
    for i in range(3):
        m.add(Occurrence(f"R/pat/{i}", "R/pat", "C", "A", transform=from_rt(t=(i, 0, 0))))
    r = rollup(m)
    assert r.total.mass_known == 3.0          # pattern parent not counted with its instances


def test_overrides_atomic_scale_add_mass_only():
    def base():
        m = ProductModel()
        m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
        m.add_props(IntrinsicProps("C/A", "cad", 10.0, np.zeros(3), np.eye(3)))
        m.add(Occurrence("R/A", "R", "ASM", "A", node_type="assembly", transform=np.eye(4)))
        for i in range(2):
            m.add(Occurrence(f"R/A/{i}", "R/A", "C", "A", transform=from_rt(t=(i, 0, 0))))
        return m
    m = base()
    m.overrides["R/A"] = [Override("OV1", "R/A", "atomic", 23.0, np.array([0.5, 0, 0]), np.eye(3) * 2)]
    r = rollup(m)
    assert r.total.mass_known == 23.0                                  # never 23 + 20
    assert sum(c.status == "superseded" for c in r.ledger) == 2
    m = base()
    m.overrides["R/A/0"] = [Override("OV2", "R/A/0", "scale", 12.0)]  # not confirmed -> not applied
    r = rollup(m)
    assert r.total.mass_known == 20.0 and "OVERRIDE_UNRESOLVED" in [i.code for i in r.issues]
    m.overrides["R/A/0"][0].confirmed_uniform = True
    r = rollup(m)
    p0 = [c for c in r.ledger if c.id == "R/A/0"][0].props
    assert p0.mass == 12.0 and p0.inertia == pytest.approx(np.eye(3) * 1.2)
    m = base()
    m.overrides["R/A/1"] = [Override("OV3", "R/A/1", "add", 3.0, np.array([5.0, 0, 0]))]
    assert rollup(m).total.located.mass == 23.0
    m = base()
    m.overrides["R/A/1"] = [Override("OV4", "R/A/1", "mass_only", 11.5)]
    r = rollup(m)
    assert r.total.mass_known == pytest.approx(21.5) and r.total.mass_unlocated == pytest.approx(1.5)


def test_estimated_allowance_replacement():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.allowances.append(Allowance("AL1", "pump estimate", "equip", "manual", {"mass": 450.0},
                                  distribution="point", dist_params={"cg": [1, 0, 0]}, supersede_items=("PUMP",)))
    r = rollup(m)
    assert r.total.mass_known == 450.0 and r.total.mass_estimated == 450.0
    m.add_props(IntrinsicProps("PUMP/A", "supplier", 430.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence("R/p", "R", "PUMP", "A", transform=np.eye(4)))
    r = rollup(m)
    assert r.total.mass_known == 430.0 and r.total.mass_estimated == 0.0


def test_allowance_estimates_formulas_and_path_distribution():
    a = Allowance("H", "harness", "harness", "linear", {"length": 50.0, "linear_density": 2.0},
                  distribution="path", dist_params={"path": [[0, 0, 0], [30, 0, 0], [30, 20, 0]]})
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.allowances.append(a)
    m.allowances.append(Allowance("P", "paint", "paint", "area", {"area": 100.0, "dft": 2e-4, "density": 1500.0}))
    r = rollup(m)
    assert r.total.mass_known == pytest.approx(100.0 + 30.0)
    a2 = analyse_sections(r, stations("T", [0, 15, 30, 45]))
    # harness 2 kg/m: 15 m in S1, 15 m in S2, 20 m at x=30 -> owned by S3 ([30,45])
    assert [s.props.mass for s in a2.sections] == pytest.approx([30, 30, 40])


def test_partial_installation():
    m = ProductModel()
    m.add(Occurrence("R", None, "R", "A", node_type="assembly"))
    m.add_props(IntrinsicProps("C/A", "cad", 10.0, np.zeros(3), np.eye(3)))
    m.add(Occurrence("R/1", "R", "C", "A", install_status="partially_installed", install_fraction=0.4,
                     transform=np.eye(4)))
    m.add(Occurrence("R/2", "R", "C", "A", install_status="partially_installed", transform=np.eye(4)))
    r = rollup(m)
    assert r.total.mass_known == pytest.approx(4.0)
    assert "PARTIAL_NO_FRACTION" in [i.code for i in r.issues]
    cfg = Configuration("prelaunch", install_status={"R/1": "planned"})
    assert rollup(m, cfg=cfg).total.mass_known == 0.0


def test_partially_filled_tank_upright_and_heeled():
    interior = GeometryModel([ConvexSolid.box((0, -3, 0), (8, 3, 2), 1.0)])   # 96 m3
    p, level, vol = fluid_props(interior, 1025.0, fill_volume=57.6)
    assert level == pytest.approx(1.2, abs=1e-8) and vol == pytest.approx(57.6, rel=1e-9)
    assert p.mass == pytest.approx(57.6 * 1025) and p.cg == pytest.approx([4, 0, 0.6], abs=1e-7)
    heel = math.radians(10)
    q, _, v2 = fluid_props(interior, 1025.0, fill_volume=57.6, g_up=(0, math.sin(heel), math.cos(heel)))
    assert v2 == pytest.approx(57.6, rel=1e-8)
    assert q.cg[1] < -0.1                           # fluid shifts to the low (negative-y) side
    dry_cg_z = 1.0
    assert p.cg[2] != pytest.approx(dry_cg_z)      # never the dry tank CG


def test_large_global_offsets_stable():
    off = 1.0e6
    r = rollup(single_part_model(deck_geometry(x0=off)))
    a = analyse_sections(r, stations("T", [off + 4 * i for i in range(6)]))
    M, L, W, H = 10000.0, 20.0, 2.0, 0.1
    assert r.total.located.inertia[1, 1] == pytest.approx(M * (L * L + H * H) / 12, rel=1e-9)
    I_sum = sum(s.props.inertia_about(r.total.located.cg) for s in a.sections)
    assert I_sum[1, 1] == pytest.approx(M * (L * L + H * H) / 12, rel=1e-9)
    assert a.reconciliation.passed
    # the naive origin-based formula loses most digits here; centroidal combination does not
    parts = [MassProps(1.0, (off + d, 0, 0)) for d in (0.0, 1e-3)]
    assert combine(parts).inertia[1, 1] == pytest.approx(2 * 0.0005 ** 2, rel=1e-6)


def test_unit_conversion_kgmm2_and_conventions(tmp_path):
    assert inertia_factor("kg*mm^2") == pytest.approx(1e-6)
    assert inertia_factor("t·m²") == pytest.approx(1000.0)
    f = tmp_path / "mp.csv"
    f.write_text("item_id,revision,mass,mass_unit,cg_x,cg_y,cg_z,length_unit,ixx,iyy,izz,ixy,ixz,iyz,"
                 "inertia_unit,inertia_convention,inertia_reference\n"
                 "A,1,2,t,1000,0,0,mm,5e9,6e9,7e9,1e8,0,0,kg*mm^2,product,centroid\n"
                 "B,1,2000,kg,1,0,0,m,5000,6000,7000,-100,0,0,kg*m^2,tensor,centroid\n"
                 "C,1,2000,kg,1,0,0,m,5000,6000,7000,100,0,0,kg*m^2,,centroid\n"
                 "D,1,2000,kg,1,0,0,m,7000,8000,7000,-100,0,0,kg*m^2,tensor,origin\n")
    recs, issues, _ = load_massprops(f)
    by = {r.def_key: r for r in recs}
    assert by["A/1"].mass == 2000.0 and by["A/1"].cg == pytest.approx([1, 0, 0])
    assert by["A/1"].inertia == pytest.approx(by["B/1"].inertia)         # product P=+100 == tensor -100
    assert by["A/1"].inertia[0, 1] == pytest.approx(-100.0)
    assert by["C/1"].inertia is None                                       # undeclared convention rejected
    assert any(i.code == "MISSING_INERTIA" and "C/1" in i.object_id for i in issues)
    # 'origin' reference: Iyy_cg = 8000 - m*1² = 6000 ; Izz = 7000 - 2000 = 5000
    assert by["D/1"].inertia[1, 1] == pytest.approx(6000.0) and by["D/1"].inertia[2, 2] == pytest.approx(5000.0)


def test_nearly_repeated_principal_moments():
    pr = principal(np.diag([10.0, 10.0 * (1 + 1e-12), 4.0]))
    assert pr.unique_axes == (True, False, False) or pr.unique_axes.count(False) == 2
    assert "not unique" in pr.note
    cube = principal(np.eye(3) * 5)
    assert cube.unique_axes == (False, False, False)
    chk = check_tensor(np.diag([1.0, 1.0, 3.0]))
    assert not chk.triangle


def test_tensor_checks_positive_and_symmetric():
    assert check_tensor(np.diag([2.0, 3.0, 4.0])).ok
    assert not check_tensor(np.diag([-1.0, 3.0, 4.0])).ok


def test_geometry_failure_recovers_with_flag():
    class Broken(ConvexSolid):
        def partition(self, regions, abs_tol=1e-9):
            raise RuntimeError("boolean intersection failed")
    from dmm.geometry.elements import box_faces
    m = single_part_model(GeometryModel([Broken(box_faces((0, 0, 0), (1, 1, 1)), 10.0)]))
    a = analyse_sections(rollup(m), stations("T", [0, 0.5, 1]))
    assert "GEOMETRY_FAILURE" in [i.code for i in a.issues]
    assert sum(s.props.mass for s in a.sections) == pytest.approx(10.0)   # nothing lost, flagged approximate
    assert a.sections[1].mass_mode_a == pytest.approx(10.0)


def test_geometry_mass_mismatch_not_normalised():
    g = deck_geometry()
    m = single_part_model(g)
    rec = m.props["P/A"][0]
    rec.mass = 11000.0                                 # measured differs from geometry (10,000)
    a = analyse_sections(rollup(m), stations("T", [0, 10, 20]))
    assert "GEOMETRY_MASS_MISMATCH" in [i.code for i in a.issues]
    assert sum(s.props.mass for s in a.sections) == pytest.approx(10000.0)   # not silently forced
    assert not a.reconciliation.passed
    a2 = analyse_sections(rollup(m), stations("T", [0, 10, 20]), FidelityPolicy(scale_geometry_to_mass=True))
    assert sum(s.props.mass for s in a2.sections) == pytest.approx(11000.0)  # documented adjustment
    assert any(i.code == "GEOMETRY_MASS_MISMATCH" and "scaled" in i.message for i in a2.issues)


def test_mode_a_concentrated_vs_geometry():
    m = single_part_model(deck_geometry())
    a = analyse_sections(rollup(m), stations("T", [0, 4, 8, 12, 16, 20]), FidelityPolicy(default="A"))
    assert [s.props.mass for s in a.sections] == pytest.approx([0, 0, 10000, 0, 0])
    assert a.sections[2].mass_mode_a == 10000.0 and "MODE_A" in [i.code for i in a.issues]


def test_changed_section_boundaries_reuse_intrinsic(tmp_path):
    m = single_part_model(deck_geometry())
    r = rollup(m)
    cache = FragmentCache()
    analyse_sections(r, stations("T", [0, 10, 20]), cache=cache)
    analyse_sections(r, stations("T", [0, 10, 20]), cache=cache)
    assert cache.hits == 1 and cache.misses == 1
    a = analyse_sections(r, stations("T2", [0, 5, 20]), cache=cache)          # new boundaries: recompute clip only
    assert cache.misses == 2 and len(m.props["P/A"]) == 1
    assert [s.props.mass for s in a.sections] == pytest.approx([2500, 7500])


def test_interrupted_job_recovery(tmp_path):
    from dmm.db import Store
    from dmm.synthetic import large_model
    st = Store(tmp_path / "j.db")
    cid = st.configuration(st.project("p"), "c")
    m = large_model(600, depth=3)
    r = rollup(m)
    sch = stations("T", list(range(0, 121, 10)))
    res, job = st.run_section_job(cid, r, sch, batch_size=100, stop_after=250)
    assert res is None
    assert st.conn.execute("SELECT status FROM calc_job WHERE id=?", (job,)).fetchone()[0] == "paused"
    n_partial = st.fragment_count(cid)
    res2, job2 = st.run_section_job(cid, r, sch, batch_size=100)
    res3, _ = st.run_section_job(cid, r, sch, batch_size=100)                # re-run: no duplicates
    direct = analyse_sections(r, sch)
    assert st.fragment_count(cid) > n_partial
    assert res2.reconciliation.passed and res3.reconciliation.passed
    for a, b in zip(res3.sections, direct.sections):
        assert a.props.mass == pytest.approx(b.props.mass, rel=1e-12)
        assert a.props.inertia == pytest.approx(b.props.inertia, rel=1e-10, abs=1e-6)


def test_snapshots_are_immutable(tmp_path):
    from dmm.db import Store
    st = Store(tmp_path / "s.db")
    cid = st.configuration(st.project("p"), "c")
    sid, new = st.save_snapshot(cid, "a", {"x": 1})
    sid2, new2 = st.save_snapshot(cid, "a", {"x": 1})
    assert new and not new2 and sid == sid2
    with pytest.raises(sqlite3.DatabaseError):
        st.conn.execute("UPDATE snapshot SET label='b' WHERE id=?", (sid,))
