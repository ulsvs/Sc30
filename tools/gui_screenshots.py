"""Render GUI workspaces to PNG (offscreen) for documentation: python tools/gui_screenshots.py OUTDIR"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from dmm import service  # noqa: E402
from dmm.gui.app import MainWindow  # noqa: E402
from dmm.synthetic import write_dataset  # noqa: E402

out = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/img")
out.mkdir(parents=True, exist_ok=True)
tmp = Path(tempfile.mkdtemp())
write_dataset(tmp / "ds")
s = service.open_session(tmp / "g.db")
service.import_bom(s.store, s.config_id, tmp / "ds/ship_bom.csv")
service.import_massprops(s.store, s.store.project_of(s.config_id), tmp / "ds/ship_massprops.csv", tmp / "ds/ship_geometry.json")
service.import_allowances(s.store, s.config_id, tmp / "ds/ship_allowances.json")
s.store.conn.execute("UPDATE project SET target_mass_kg=900000")
s.store.conn.commit()
s.load(); s.calculate(); s.save_snapshot("rev A")
# revision B: move engine 1.5 m forward and change the crane mass
s.store.conn.execute("UPDATE occurrence SET transform_json=? WHERE uid='MACH/ENGINE'",
                     ("[[1,0,0,19.5],[0,1,0,0],[0,0,1,1.0],[0,0,0,1]]",))
s.store.conn.commit()
s.store.close()
app = QApplication.instance() or QApplication([])
w = MainWindow(str(tmp / "g.db"))
w.resize(1600, 950)


def wait():
    loop = QEventLoop()
    t = QTimer()
    t.timeout.connect(lambda: loop.quit() if w.thread is None else None)
    t.start(50)
    loop.exec()


wait()
w.run_sections()
wait()
w.session.save_snapshot("rev B")
w.refresh_snapshots()
w.compare()
w.reveal("OUT/D00/D01/D02/D03/D04/D05/D06/D07/D08/D09/D10")
names = ["dashboard", "structure", "sections", "distribution", "inertia", "shipview", "revision", "validation"]
for i, n in enumerate(names):
    w.tabs.setCurrentIndex(i)
    if n == "distribution":
        w.dist_kind.setCurrentIndex(3)
    if n == "inertia":
        w.in_ref.setCurrentIndex(1)
    app.processEvents()
    w.grab().save(str(out / f"gui_{i + 1}_{n}.png"))
print("written", out)
