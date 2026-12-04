"""GUI smoke test (offscreen): every workspace is populated from the service layer."""
import os

import pytest

pytest.importorskip("PySide6")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_gui_workspaces(tmp_path):
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication

    from dmm import service
    from dmm.gui.app import MainWindow
    from dmm.synthetic import write_dataset
    d = tmp_path / "ds"
    write_dataset(d, n_blocks=4)
    s = service.open_session(tmp_path / "g.db")
    service.import_bom(s.store, s.config_id, d / "ship_bom.csv")
    service.import_massprops(s.store, s.store.project_of(s.config_id), d / "ship_massprops.csv", d / "ship_geometry.json")
    service.import_allowances(s.store, s.config_id, d / "ship_allowances.json")
    s.store.close()
    app = QApplication.instance() or QApplication([])
    w = MainWindow(str(tmp_path / "g.db"))

    def wait():
        loop = QEventLoop()
        t = QTimer()
        t.timeout.connect(lambda: loop.quit() if w.thread is None else None)
        t.start(50)
        QTimer.singleShot(60000, loop.quit)
        loop.exec()
    wait()
    assert w.session.result is not None
    assert w.kpi["Known mass [kg]"].text() != "–"
    w.sec_start.setValue(0)
    w.sec_stop.setValue(48)
    w.sec_step.setValue(6)
    w.run_sections()
    wait()
    assert w.session.analysis is not None and w.sec_tbl.rowCount() == 8 + 2
    assert w.kpi["Reconciliation"].text() == "PASSED"
    w.session.save_snapshot("a")
    w.refresh_snapshots()
    w.reveal(w.session.model.roots()[0] + "/OUT")
    for k in range(5):
        w.dist_kind.setCurrentIndex(k)
    for k in range(4):
        w.in_ref.setCurrentIndex(k)
    w.compare()
    assert w.val_tbl.rowCount() > 0
    w.goto_issue(0, 0)
    w.close()
