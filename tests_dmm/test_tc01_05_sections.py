"""Mandatory test cases 1-5 and 9: spatial partitioning (expected values derived by hand)."""
import numpy as np
import pytest

from dmm.analysis import analyse_sections
from dmm.geometry.elements import ConvexSolid, GeometryModel, MeshSolid, PointMass, Segment, Shell
from dmm.geometry.halfspace import HalfSpace, Region
from dmm.model import Configuration
from dmm.rollup import rollup
from dmm.sections import Plane, boxes, cells_from_planes, stations, validate_scheme

from conftest import deck_geometry, single_part_model


def deck_analysis(positions, geom=None):
    m = single_part_model(geom or deck_geometry())
    r = rollup(m)
    return r, analyse_sections(r, stations("T", positions))


# ---------------------------------------------------------------- TC1
def test_tc1_deck_four_planes():
    r, a = deck_analysis([0, 4, 8, 12, 16, 20])
    masses = [s.props.mass for s in a.sections]
    assert len(a.sections) == 5
    assert masses == pytest.approx([2000.0] * 5, rel=1e-12)
    assert [s.props.cg[0] for s in a.sections] == pytest.approx([2, 6, 10, 14, 18], abs=1e-12)
    assert sum(masses) == pytest.approx(10000.0, rel=1e-12)          # not 50,000 and not < 10,000
    tot = r.total.located
    assert tot.mass == pytest.approx(10000.0)
    assert tot.cg == pytest.approx([10, 0, 0], abs=1e-12)
    # analytical centroidal inertia, full deck (hand formulas)
    M, L, W, H = 10000.0, 20.0, 2.0, 0.1
    Ixx, Iyy, Izz = M * (W**2 + H**2) / 12, M * (L**2 + H**2) / 12, M * (L**2 + W**2) / 12
    assert np.diag(tot.inertia) == pytest.approx([Ixx, Iyy, Izz], rel=1e-12)
    # each 4 m section: m=2000, l=4
    m, l = 2000.0, 4.0
    sec_I = [m * (W**2 + H**2) / 12, m * (l**2 + H**2) / 12, m * (l**2 + W**2) / 12]
    for s in a.sections:
        assert np.diag(s.props.inertia) == pytest.approx(sec_I, rel=1e-11)
        assert s.props.inertia[0, 1] == pytest.approx(0, abs=1e-9)
    # parallel-axis translation to deck CG and summation (hand-written, not engine code)
    Iyy_sum = sum(sec_I[1] + m * (xc - 10.0) ** 2 for xc in (2, 6, 10, 14, 18))
    Izz_sum = sum(sec_I[2] + m * (xc - 10.0) ** 2 for xc in (2, 6, 10, 14, 18))
    assert Iyy_sum == pytest.approx(Iyy, rel=1e-12) and Izz_sum == pytest.approx(Izz, rel=1e-12)
    # engine: sum of section tensors about ship CG == direct tensor
    I_eng = sum(s.props.inertia_about(tot.cg) for s in a.sections)
    assert I_eng == pytest.approx(tot.inertia, rel=1e-12)
    assert a.reconciliation.passed


# ---------------------------------------------------------------- TC2
def test_tc2_unequal_sections():
    r, a = deck_analysis([0, 3, 4, 11, 20])
    assert [s.props.mass for s in a.sections] == pytest.approx([1500, 500, 3500, 4500], rel=1e-12)
    assert [s.props.cg[0] for s in a.sections] == pytest.approx([1.5, 3.5, 7.5, 15.5], abs=1e-12)


# ---------------------------------------------------------------- TC3
def test_tc3_nonuniform_density():
    # x 0..10 steel-like rho1, x 10..20 rho2 ; cross-section 2 x 0.1 = 0.2 m2
    rho1, rho2 = 7850.0, 2700.0
    g = GeometryModel([ConvexSolid.box((0, -1, -0.05), (10, 1, 0.05), rho1),
                       ConvexSolid.box((10, -1, -0.05), (20, 1, 0.05), rho2)])
    r, a = deck_analysis([0, 5, 15, 20], g)
    A = 0.2
    exp = [rho1 * A * 5, rho1 * A * 5 + rho2 * A * 5, rho2 * A * 5]
    assert [s.props.mass for s in a.sections] == pytest.approx(exp, rel=1e-12)
    m1, m2 = rho1 * A * 5, rho2 * A * 5
    assert a.sections[1].props.cg[0] == pytest.approx((m1 * 7.5 + m2 * 12.5) / (m1 + m2), rel=1e-12)


# ---------------------------------------------------------------- TC4
def test_tc4_inclined_plane_box_hand_integral():
    # unit-density box [0,2]x[0,1]x[0,1], keep x + z <= 1.5
    box = ConvexSolid.box((0, 0, 0), (2, 1, 1), 1.0)
    res = box.clip(Region("i", (HalfSpace.make([1, 0, 1], 1.5),)))
    p = res.props
    # hand integrals: V = ∫0^1 (1.5-z) dz = 1 ; ∫x = ∫(1.5-z)^2/2 = 13/24 ; ∫z = 0.75-1/3 = 5/12
    assert p.mass == pytest.approx(1.0, rel=1e-12)
    assert p.cg == pytest.approx([13 / 24, 0.5, 5 / 12], rel=1e-12)
    # second moment ∫x^2 dV = ∫ (1.5-z)^3/3 dz = (1.5^4-0.5^4)/12 = 5/12
    M, S, Q = p.moments((0, 0, 0))
    assert Q[0, 0] == pytest.approx(5 / 12, rel=1e-12)
    # ∫xz dV = ∫ z (1.5-z)^2/2 dz = 1/2 * (2.25/2 - 3/3 + 1/4) = 0.1875
    assert Q[0, 2] == pytest.approx(0.1875, rel=1e-12)


def test_tc4_inclined_planes_nonconvex_mesh_vs_monte_carlo():
    # asymmetric L-shaped prism (non-convex) as a closed triangle mesh, cut by two inclined planes
    P = np.array([[0, 0], [3, 0], [3, 1], [1, 1], [1, 2.5], [0, 2.5]], float)
    V, T = _extrude_mesh(P, 0.0, 1.2)
    mesh = MeshSolid(V, T, 1.0)
    assert mesh.check_watertight() == []
    region = Region("r", (HalfSpace.make([1, 0.5, 0.3], 2.2), HalfSpace.make([-0.2, 1, -1], 1.0)))
    p = mesh.clip(region).props
    rng = np.random.default_rng(7)
    n = 2_000_000
    pts = rng.uniform([0, 0, 0], [3, 2.5, 1.2], size=(n, 3))
    inL = ~((pts[:, 0] > 1) & (pts[:, 1] > 1))
    inR = (pts @ np.array([1, 0.5, 0.3]) <= 2.2) & (pts @ np.array([-0.2, 1, -1]) <= 1.0)   # independent MC
    sel = pts[inL & inR]
    vbox = 3 * 2.5 * 1.2
    vol = vbox * len(sel) / n
    cg = sel.mean(axis=0)
    assert p.mass == pytest.approx(vol, rel=5e-3)
    assert p.cg == pytest.approx(cg, abs=5e-3)
    Qmc = vbox * (sel[:, :, None] * sel[:, None, :]).sum(axis=0) / n
    _, _, Q = p.moments((0, 0, 0))
    assert Q == pytest.approx(Qmc, rel=1e-2, abs=1e-2)


def _extrude_mesh(P, z0, z1):
    n = len(P)
    V = np.vstack([np.c_[P, np.full(n, z0)], np.c_[P, np.full(n, z1)]])
    T = []
    # bottom/top caps by ear clipping of this simple polygon (hand triangulation)
    tris = [(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 5)]
    for a, b, c in tris:
        T.append((a, c, b))          # bottom faces down
        T.append((a + n, b + n, c + n))
    for i in range(n):
        j = (i + 1) % n
        T.append((i, j, j + n))
        T.append((i, j + n, i + n))
    return V, np.array(T)


def test_tc4_cells_from_nonparallel_planes():
    planes = [Plane("p1", (10, 0, 0), (1, 0, 0)), Plane("p2", (0, 0, 0), (0, 1, 0.2))]
    s = cells_from_planes("C", planes, (0, -1, -0.05), (20, 1, 0.05))
    assert len(s.regions) == 4       # two non-parallel cuts -> 4 cells (not N+1 = 3)
    assert [i for i in validate_scheme(s) if i.severity == "error"] == []
    m = single_part_model(deck_geometry())
    a = analyse_sections(rollup(m), s)
    assert sum(x.props.mass for x in a.sections) == pytest.approx(10000.0, rel=1e-12)
    assert a.reconciliation.passed


# ---------------------------------------------------------------- TC5
def test_tc5_boundary_ownership():
    sch = stations("T", [0, 4, 8, 12, 16, 20])
    cases = {
        "point_on_plane": GeometryModel([PointMass(10.0, (4.0, 0, 0))]),
        "beam_in_plane": GeometryModel([Segment((4.0, -1, 0), (4.0, 1, 0), 5.0)]),
        "shell_in_plane": GeometryModel([Shell([(4, -1, -1), (4, 1, -1), (4, 1, 1), (4, -1, 1)], 0.01, 1000.0)]),
        "point_last_boundary": GeometryModel([PointMass(3.0, (20.0, 0, 0))]),
    }
    owner = {"point_on_plane": "S002", "beam_in_plane": "S002", "shell_in_plane": "S002",
             "point_last_boundary": "S005"}
    for name, g in cases.items():
        m = single_part_model(g)
        a = analyse_sections(rollup(m), sch)
        got = [(s.region_id, s.props.mass) for s in a.sections if s.props.mass > 0]
        assert len(got) == 1, name                    # never duplicated
        assert got[0][0] == owner[name], name
        assert got[0][1] == pytest.approx(g.props().mass, rel=1e-12), name
        assert a.outside.mass == 0
    # finite thickness plate straddling x=4: 3.99..4.01 -> 50/50
    g = GeometryModel([ConvexSolid.box((3.99, -1, -1), (4.01, 1, 1), 7850.0)])
    a = analyse_sections(rollup(single_part_model(g)), sch)
    mm = {s.region_id: s.props.mass for s in a.sections if s.props.mass > 0}
    total = 7850.0 * 0.02 * 2 * 2
    assert mm == pytest.approx({"S001": total / 2, "S002": total / 2}, rel=1e-9)


# ---------------------------------------------------------------- TC9
def test_tc9_overlaps_and_gaps():
    s = boxes("B", [("A", (0, -1, -1), (12, 1, 1)), ("B", (10, -1, -1), (20, 1, 1))], mode="partition")
    codes = [i.code for i in validate_scheme(s)]
    assert "SEC_OVERLAP" in codes
    s2 = boxes("B2", [("A", (0, -1, -1), (8, 1, 1)), ("B", (10, -1, -1), (20, 1, 1))], mode="partition")
    assert "SEC_GAP" in [i.code for i in validate_scheme(s2)]
    # station partition not covering the deck: unallocated mass reported, not dropped
    r = rollup(single_part_model(deck_geometry()))
    a = analyse_sections(r, stations("T", [4, 8, 12]))
    assert sum(x.props.mass for x in a.sections) == pytest.approx(4000)
    assert a.outside.mass == pytest.approx(6000)
    assert "UNALLOCATED" in [i.code for i in a.issues]
    assert a.reconciliation.passed                  # conservation incl. outside part
    # duplicate & reversed stations
    codes = [i.code for i in validate_scheme(stations("D", [0, 4, 4, 2]))]
    assert "SEC_DUP_PLANE" in codes and "SEC_REVERSED" in codes


def test_selection_mode_is_not_summed():
    s = boxes("Q", [("A", (0, -1, -1), (12, 1, 1)), ("B", (10, -1, -1), (20, 1, 1))], mode="selection")
    a = analyse_sections(rollup(single_part_model(deck_geometry())), s)
    assert a.sum_sections() is None
    assert [x.props.mass for x in a.sections] == pytest.approx([6000, 5000])
