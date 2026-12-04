"""Import/export, diagnostics and adapter tests."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest

from dmm.adapters.base import UnavailableKernel
from dmm.adapters.cad_macro import MacroMapping, normalise_macro_output
from dmm.adapters.teamcenter_soa import bomnode_to_occurrences
from dmm.io.bom import load_bom
from dmm.io.export_diagnostics import diagnose
from dmm.io.massprops_io import load_massprops
from dmm.service import import_allowances, import_bom, import_massprops, open_session
from dmm.synthetic import write_dataset

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(scope="module")
def ds(tmp_path_factory):
    d = tmp_path_factory.mktemp("ds")
    write_dataset(d, n_blocks=4)
    return d


def test_indented_export_any_depth_and_diagnostics(ds):
    full = diagnose(ds / "sm_export_full.xlsx")
    assert full["max_level"] >= 20 and full["max_outline_level"] == 7
    assert any("Excel outline display only" in f for f in full["findings"])
    assert full["leaf_assemblies"] == 0
    tr = diagnose(ds / "sm_export_truncated.xlsx")
    assert tr["max_level"] == 8 and tr["leaf_assemblies"] >= 1
    assert any("cut-off" in f for f in tr["findings"])
    res = load_bom(ds / "sm_export_full.xlsx")
    assert res.layout == "indented" and res.max_depth >= 20
    rel = load_bom(ds / "ship_bom.csv")
    assert len(res.occurrences) == len(rel.occurrences)


def test_indented_and_relational_give_same_mass(ds, tmp_path):
    out = []
    for name in ("ship_bom.csv", "sm_export_full.xlsx"):
        s = open_session(tmp_path / f"{name}.db")
        import_bom(s.store, s.config_id, ds / name)
        import_massprops(s.store, s.store.project_of(s.config_id), ds / "ship_massprops.csv", ds / "ship_geometry.json")
        s.load()
        out.append(s.calculate().total)
    assert out[0].mass_known == pytest.approx(out[1].mass_known, rel=1e-12)
    assert out[0].located.cg == pytest.approx(out[1].located.cg, abs=1e-9)


def test_circular_and_orphan(tmp_path):
    f = tmp_path / "c.csv"
    f.write_text("occurrence_id,parent_occurrence_id,item_id\nA,,ROOT\nB,C,X\nC,B,Y\nD,ZZ,Q\n")
    res = load_bom(f)
    assert "CIRCULAR" in [i.code for i in res.issues]


def test_xlsx_export_has_explicit_hierarchy_and_splits(ds, tmp_path, monkeypatch):
    from openpyxl import load_workbook
    import dmm.reports as rep
    s = open_session(tmp_path / "e.db")
    import_bom(s.store, s.config_id, ds / "ship_bom.csv")
    import_massprops(s.store, s.store.project_of(s.config_id), ds / "ship_massprops.csv", ds / "ship_geometry.json")
    import_allowances(s.store, s.config_id, ds / "ship_allowances.json")
    s.load()
    s.calculate()
    from dmm.sections import uniform_stations
    s.sections(uniform_stations("U", 0, 48, 6))
    snap = s.snapshot("t")
    monkeypatch.setattr(rep, "EXCEL_MAX_ROWS", 101)
    rep.write_xlsx(tmp_path / "o.xlsx", s.model, s.result, snap)
    wb = load_workbook(tmp_path / "o.xlsx")
    names = wb.sheetnames
    assert "Structure" in names and "Structure_2" in names                 # split, not truncated
    rows = sum(wb[n].max_row - 1 for n in names if n.startswith("Structure"))
    assert rows == len(s.model.occurrences)
    hdr = [c.value for c in next(wb["Structure"].iter_rows(max_row=1))]
    assert {"level", "parent_uid", "path"} <= set(hdr)
    files = rep.export_all(tmp_path / "out", s.model, s.result, snap)
    assert any(f.endswith(".pdf") for f in files) and any(f.endswith(".json") for f in files)
    j = json.loads((tmp_path / "out" / "dmm.json").read_text())
    assert j["reconciliation"]["passed"]


def test_macro_output_normalisation_requires_declared_convention(tmp_path):
    raw = tmp_path / "raw.csv"
    raw.write_text("PartNo,Rev,Mass,Xcg,Ycg,Zcg,Ixx,Iyy,Izz,Ixy,Ixz,Iyz\nP1,A,2.0,10,0,0,5,6,7,1,0,0\n")
    cols = {"item_id": "PartNo", "revision": "Rev", "mass": "Mass", "cg_x": "Xcg", "cg_y": "Ycg", "cg_z": "Zcg",
            "ixx": "Ixx", "iyy": "Iyy", "izz": "Izz", "ixy": "Ixy", "ixz": "Ixz", "iyz": "Iyz"}
    with pytest.raises(ValueError):
        normalise_macro_output(raw, MacroMapping(cols, "kg", "mm", "kg*mm^2", "", "centroid"), tmp_path / "o.csv")
    out = normalise_macro_output(raw, MacroMapping(cols, "kg", "mm", "kg*mm^2", "product", "centroid"),
                                 tmp_path / "o.csv")
    recs, _, _ = load_massprops(out)
    assert recs[0].inertia[0, 1] == pytest.approx(-1e-6) and recs[0].cg[0] == pytest.approx(0.01)


def test_teamcenter_bomnode_conversion_mock():
    from tc_rev_compare.model import BomNode
    root = BomNode("100000", "A", "ROOT")
    a = root.add(BomNode("100100", "B", "ASSY", find_no="10",
                         transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 1000, 0, 0, 1]))
    for k in range(2):
        a.add(BomNode("100110", "A", "BRKT", find_no="10", transform=[1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]))
    occ = bomnode_to_occurrences(root)
    uids = [o.uid for o in occ]
    assert len(set(uids)) == 4 and "100000/100100[10]/100110[10]#2" in uids
    assert occ[1].transform[:3, 3] == pytest.approx([1.0, 0, 0])


def test_mode_c_kernel_unavailable_is_explicit():
    k = UnavailableKernel()
    assert not k.available()
    with pytest.raises(RuntimeError):
        k.partition("x", [])
