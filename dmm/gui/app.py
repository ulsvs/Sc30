"""Digital Mass Model desktop application.

Workspaces: Dashboard, Product Structure, Sections, Mass Distribution, Inertia
Distribution, Ship View, Revision Comparison, Validation.  Long operations run in a
QThread; section jobs are checkpointed in the database (pause/cancel/resume safe).
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QTableWidget, QTableWidgetItem, QTabWidget, QTreeView,
                               QVBoxLayout, QWidget)

import matplotlib
matplotlib.use("QtAgg")
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from .. import service  # noqa: E402
from ..analysis import FidelityPolicy  # noqa: E402
from ..revision import compare_snapshots  # noqa: E402
from ..sections import Plane, cells_from_planes, stations, validate_scheme  # noqa: E402

SEV_COLOR = {"error": QColor("#c0392b"), "warning": QColor("#b9770e"), "info": QColor("#566573")}


def fmt(v, d=3):
    if v is None:
        return "–"
    if isinstance(v, float):
        if v != v:
            return "–"
        return f"{v:,.{d}f}" if abs(v) < 1e7 else f"{v:.{d + 2}e}"
    return str(v)


class Worker(QObject):
    done = Signal(object)
    failed = Signal(str)
    progress = Signal(int, int)

    def __init__(self, fn, *a, **kw):
        super().__init__()
        self.fn, self.a, self.kw = fn, a, kw
        self.stop = False

    def run(self):
        try:
            self.done.emit(self.fn(self, *self.a, **self.kw))
        except Exception:
            self.failed.emit(traceback.format_exc())


class Canvas(QWidget):
    def __init__(self, rows=1, cols=1):
        super().__init__()
        self.fig = Figure(figsize=(8, 5), tight_layout=True)
        self.canvas = FigureCanvasQTAgg(self.fig)
        lay = QVBoxLayout(self)
        lay.addWidget(NavigationToolbar2QT(self.canvas, self))
        lay.addWidget(self.canvas)
        self.rows, self.cols = rows, cols

    def axes(self):
        self.fig.clear()
        return self.fig.subplots(self.rows, self.cols, squeeze=False).ravel()


def table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
    t.setAlternatingRowColors(True)
    return t


def fill(t: QTableWidget, rows):
    t.setRowCount(len(rows))
    for i, r in enumerate(rows):
        for j, v in enumerate(r):
            it = QTableWidgetItem(fmt(v) if not isinstance(v, str) else v)
            if not isinstance(v, str):
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            t.setItem(i, j, it)
    t.resizeColumnsToContents()


class MainWindow(QMainWindow):
    def __init__(self, db_path=None):
        super().__init__()
        self.setWindowTitle("Digital Mass Model — Mass Properties Management")
        self.resize(1500, 920)
        self.session: service.Session | None = None
        self.thread = None
        self.worker = None
        self.uid_items: dict[str, QStandardItem] = {}
        self.bg_image = None
        self._build()
        if db_path:
            self.open_db(db_path)

    # ------------------------------------------------------------------ layout
    def _build(self):
        m = self.menuBar().addMenu("&File")
        for text, fn in (("Open / create database…", self.ask_db), ("Import BOM…", self.import_bom),
                         ("Import mass properties (+geometry)…", self.import_mp),
                         ("Import allowances…", self.import_allow), ("Import overrides…", self.import_ovr),
                         ("Save snapshot…", self.save_snapshot), ("Export report…", self.export)):
            a = QAction(text, self)
            a.triggered.connect(fn)
            m.addAction(a)
        top = QWidget()
        h = QHBoxLayout(top)
        self.db_label = QLabel("no database")
        self.cfg_box = QComboBox()
        self.cfg_box.setEditable(True)
        self.cfg_box.addItem("design")
        b = QPushButton("Load configuration")
        b.clicked.connect(self.load_config)
        self.calc_btn = QPushButton("Calculate (roll-up)")
        self.calc_btn.clicked.connect(lambda: self.calculate())
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.cancel_btn = QPushButton("Pause / cancel")
        self.cancel_btn.clicked.connect(self.cancel)
        for w in (self.db_label, QLabel("Configuration:"), self.cfg_box, b, self.calc_btn, self.progress,
                  self.cancel_btn):
            h.addWidget(w)
        h.addStretch()
        self.tabs = QTabWidget()
        central = QWidget()
        v = QVBoxLayout(central)
        v.addWidget(top)
        v.addWidget(self.tabs)
        self.setCentralWidget(central)
        self._dashboard()
        self._tree()
        self._sections()
        self._distribution()
        self._inertia()
        self._shipview()
        self._revisions()
        self._validation()
        self.statusBar().showMessage("Open or create a database (File menu). All processing is local/offline.")

    def _dashboard(self):
        w = QWidget()
        g = QGridLayout(w)
        self.kpi = {}
        names = ["Known mass [kg]", "Target mass [kg]", "Remaining margin [kg]", "Located mass [kg]",
                 "Unlocated mass [kg]", "Estimated mass [kg]", "Mass without inertia [kg]", "Unknown-mass items",
                 "Completeness", "CG X [m]", "CG Y [m]", "CG Z [m]", "Configuration", "Reconciliation"]
        box = QGroupBox("Ship mass properties")
        f = QFormLayout(box)
        for n in names:
            lab = QLabel("–")
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lab.setStyleSheet("font-weight:600")
            self.kpi[n] = lab
            f.addRow(n, lab)
        g.addWidget(box, 0, 0, 2, 1)
        self.tensor_tbl = table(["", "X", "Y", "Z"])
        tb = QGroupBox("Inertia tensor about ship CG, ship axes [kg·m²] (canonical: off-diagonal = −P)")
        QVBoxLayout(tb).addWidget(self.tensor_tbl)
        g.addWidget(tb, 0, 1)
        self.principal_tbl = table(["Principal moment [kg·m²]", "axis x", "axis y", "axis z", "unique",
                                    "k about CG [m]"])
        pb = QGroupBox("Principal moments / axes and radii of gyration (about CG, ship axes)")
        QVBoxLayout(pb).addWidget(self.principal_tbl)
        g.addWidget(pb, 1, 1)
        self.source_tbl = table(["Mass source", "Mass [kg]", "Contributions"])
        sb = QGroupBox("Mass by data source")
        QVBoxLayout(sb).addWidget(self.source_tbl)
        g.addWidget(sb, 2, 0, 1, 2)
        self.tabs.addTab(w, "Dashboard")

    def _tree(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search item id / name / revision…")
        self.search.returnPressed.connect(self.do_search)
        bsel = QPushButton("Calculate checked selection")
        bsel.clicked.connect(self.calc_selection)
        ball = QPushButton("Whole product")
        ball.clicked.connect(lambda: self.calculate())
        h.addWidget(self.search)
        h.addWidget(bsel)
        h.addWidget(ball)
        v.addLayout(h)
        self.tree_model = QStandardItemModel()
        self.tree_cols = ["Item / occurrence", "Rev", "Name", "Type", "Qty", "Mass [kg]", "CG X", "CG Y", "CG Z",
                          "Ixx@CG", "Iyy@CG", "Izz@CG", "Status", "Warnings"]
        self.tree_model.setHorizontalHeaderLabels(self.tree_cols)
        self.tree = QTreeView()
        self.tree.setModel(self.tree_model)
        self.tree.setUniformRowHeights(True)
        self.tree.expanded.connect(self.lazy_expand)
        v.addWidget(self.tree)
        self.tabs.addTab(w, "Product Structure")

    def _sections(self):
        w = QWidget()
        h = QHBoxLayout(w)
        left = QWidget()
        f = QFormLayout(left)
        self.sec_kind = QComboBox()
        self.sec_kind.addItems(["Uniform stations", "Custom stations", "Plane cells (inclined planes)"])
        self.sec_axis = QComboBox()
        self.sec_axis.addItems(["x", "y", "z"])
        self.sec_mode = QComboBox()
        self.sec_mode.addItems(["partition", "selection"])
        self.sec_start, self.sec_stop, self.sec_step = (QDoubleSpinBox(), QDoubleSpinBox(), QDoubleSpinBox())
        for sp, val in ((self.sec_start, 0.0), (self.sec_stop, 96.0), (self.sec_step, 12.0)):
            sp.setRange(-1e6, 1e6)
            sp.setDecimals(4)
            sp.setValue(val)
        self.sec_custom = QLineEdit("0, 10, 22.5, 40, 60, 96")
        self.sec_planes = QPlainTextEdit("# id; point x,y,z; normal nx,ny,nz\nP1; 30,0,0; 1,0,0.3\nP2; 0,0,5; 0,0.2,1")
        self.sec_domain = QLineEdit("0,-10,-1, 100,10,15")
        self.sec_fid = QComboBox()
        self.sec_fid.addItems(["auto (geometry where available, else A)", "A (CG allocation only)"])
        self.sec_tol = QDoubleSpinBox()
        self.sec_tol.setDecimals(12)
        self.sec_tol.setValue(1e-9)
        f.addRow("Definition", self.sec_kind)
        f.addRow("Axis", self.sec_axis)
        f.addRow("Mode", self.sec_mode)
        f.addRow("Start [m]", self.sec_start)
        f.addRow("Stop [m]", self.sec_stop)
        f.addRow("Interval [m]", self.sec_step)
        f.addRow("Custom stations [m]", self.sec_custom)
        f.addRow("Planes", self.sec_planes)
        f.addRow("Cell domain lo,hi", self.sec_domain)
        f.addRow("Fidelity", self.sec_fid)
        f.addRow("Tolerance [m]", self.sec_tol)
        bv = QPushButton("Validate definition")
        bv.clicked.connect(self.validate_sections)
        br = QPushButton("Run section mass && inertia")
        br.clicked.connect(self.run_sections)
        f.addRow(bv)
        f.addRow(br)
        self.sec_msgs = QListWidget()
        f.addRow(self.sec_msgs)
        left.setMaximumWidth(430)
        h.addWidget(left)
        self.sec_tbl = table(["Section", "Name", "Mass [kg]", "kg/m", "CG X", "CG Y", "CG Z", "Ixx@CG", "Iyy@CG",
                              "Izz@CG", "Ixy@CG", "Ixz@CG", "Iyz@CG", "Iyy@shipCG", "Estimated", "Mode A",
                              "Approx. geom.", "Boundary-owned", "Fragments"])
        h.addWidget(self.sec_tbl)
        self.tabs.addTab(w, "Sections")

    def _distribution(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.dist_kind = QComboBox()
        self.dist_kind.addItems(["Mass per section + cumulative", "Mass per unit length", "Section CG (Y, Z)",
                                 "Stacked by category", "Estimated vs verified"])
        self.dist_kind.currentIndexChanged.connect(self.plot_distribution)
        h.addWidget(QLabel("Plot:"))
        h.addWidget(self.dist_kind)
        h.addStretch()
        v.addLayout(h)
        self.dist_canvas = Canvas(1, 1)
        v.addWidget(self.dist_canvas)
        self.tabs.addTab(w, "Mass Distribution")

    def _inertia(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.in_ref = QComboBox()
        self.in_ref.addItems(["section own CG (centroidal)", "ship CG (contribution about common point)",
                              "ship origin", "user point"])
        self.in_pt = QLineEdit("0,0,0")
        self.in_ref.currentIndexChanged.connect(self.plot_inertia)
        self.in_pt.returnPressed.connect(self.plot_inertia)
        self.in_cum = QCheckBox("cumulative (only about a common point)")
        self.in_cum.stateChanged.connect(self.plot_inertia)
        for x in (QLabel("Reference:"), self.in_ref, QLabel("user point x,y,z [m]:"), self.in_pt, self.in_cum):
            h.addWidget(x)
        h.addStretch()
        v.addLayout(h)
        self.in_canvas = Canvas(2, 1)
        v.addWidget(self.in_canvas)
        self.tabs.addTab(w, "Inertia Distribution")

    def _shipview(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.view_kind = QComboBox()
        self.view_kind.addItems(["Side view (X–Z)", "Top view (X–Y)", "Front view (Y–Z)"])
        self.view_kind.currentIndexChanged.connect(self.plot_ship)
        bimg = QPushButton("Background image + calibration…")
        bimg.clicked.connect(self.load_background)
        h.addWidget(self.view_kind)
        h.addWidget(bimg)
        h.addStretch()
        v.addLayout(h)
        self.ship_canvas = Canvas(1, 1)
        v.addWidget(self.ship_canvas)
        self.tabs.addTab(w, "Ship View")

    def _revisions(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.snap_a, self.snap_b = QComboBox(), QComboBox()
        bc = QPushButton("Compare")
        bc.clicked.connect(self.compare)
        br = QPushButton("Refresh list")
        br.clicked.connect(self.refresh_snapshots)
        for x in (QLabel("Previous:"), self.snap_a, QLabel("Current:"), self.snap_b, bc, br):
            h.addWidget(x)
        h.addStretch()
        v.addLayout(h)
        self.rev_summary = QLabel("–")
        v.addWidget(self.rev_summary)
        sp = QSplitter(Qt.Vertical)
        self.rev_tbl = table(["Change", "Occurrence", "Definition", "Mass prev", "Mass curr", "Δ mass", "CG shift [m]",
                              "Reason"])
        sp.addWidget(self.rev_tbl)
        self.rev_canvas = Canvas(1, 1)
        sp.addWidget(self.rev_canvas)
        v.addWidget(sp)
        self.tabs.addTab(w, "Revision Comparison")

    def _validation(self):
        w = QWidget()
        v = QVBoxLayout(w)
        h = QHBoxLayout()
        self.val_filter = QComboBox()
        self.val_filter.addItems(["all", "error", "warning", "info"])
        self.val_filter.currentIndexChanged.connect(self.fill_validation)
        h.addWidget(QLabel("Severity:"))
        h.addWidget(self.val_filter)
        h.addWidget(QLabel("Double-click a row to open the object in the Product Structure."))
        h.addStretch()
        v.addLayout(h)
        self.recon_tbl = table(["Reconciliation check", "Value", "Limit", "Result"])
        self.recon_tbl.setMaximumHeight(150)
        v.addWidget(self.recon_tbl)
        self.val_tbl = table(["Severity", "Code", "Object", "Value", "Message"])
        self.val_tbl.cellDoubleClicked.connect(self.goto_issue)
        v.addWidget(self.val_tbl)
        self.tabs.addTab(w, "Validation")

    # --------------------------------------------------------------- actions
    def ask_db(self):
        p, _ = QFileDialog.getSaveFileName(self, "Open or create DMM database", "", "DMM database (*.db)",
                                           options=QFileDialog.DontConfirmOverwrite)
        if p:
            self.open_db(p)

    def open_db(self, p):
        self.db_path = str(p)
        self.session = service.open_session(p, "default", self.cfg_box.currentText())
        names = [r[0] for r in self.session.store.conn.execute("SELECT name FROM configuration ORDER BY id")]
        self.cfg_box.clear()
        self.cfg_box.addItems(names or ["design"])
        self.db_label.setText(Path(p).name)
        self.load_config()

    def load_config(self):
        if not getattr(self, "db_path", None):
            return
        self.session = service.open_session(self.db_path, "default", self.cfg_box.currentText())
        self.session.load()
        self.populate_tree()
        self.refresh_snapshots()
        self.statusBar().showMessage(f"{len(self.session.model.occurrences)} occurrences loaded")
        if self.session.model.occurrences:
            self.calculate()

    def _need(self):
        if self.session is None:
            QMessageBox.information(self, "DMM", "Open a database first.")
            return False
        return True

    def import_bom(self):
        if not self._need():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Structured BOM", "", "BOM (*.csv *.txt *.xlsx)")
        if not p:
            return
        layout, ok = QInputDialog.getItem(self, "Transform layout", "16-value transform layout",
                                          ["column_vector", "row_vector (PLMXML)"], 0, False)
        if not ok:
            return
        unit, ok = QInputDialog.getItem(self, "Length unit", "Positions in", ["mm", "m", "cm", "in"], 0, False)
        if not ok:
            return
        r = service.import_bom(self.session.store, self.session.config_id, p, default_layout=layout.split()[0],
                               default_unit=unit)
        self._report_import(r)
        self.load_config()

    def import_mp(self):
        if not self._need():
            return
        p, _ = QFileDialog.getOpenFileName(self, "Mass properties", "", "Table (*.csv *.txt *.xlsx)")
        if not p:
            return
        g, _ = QFileDialog.getOpenFileName(self, "Geometry definitions (optional)", "", "JSON (*.json)")
        r = service.import_massprops(self.session.store, self.session.store.project_of(self.session.config_id), p,
                                     g or None)
        self._report_import(r)
        self.load_config()

    def import_allow(self):
        if self._need():
            p, _ = QFileDialog.getOpenFileName(self, "Allowances", "", "JSON (*.json)")
            if p:
                self._report_import(service.import_allowances(self.session.store, self.session.config_id, p))
                self.load_config()

    def import_ovr(self):
        if self._need():
            p, _ = QFileDialog.getOpenFileName(self, "Overrides", "", "JSON (*.json)")
            if p:
                self._report_import(service.import_overrides(self.session.store, self.session.config_id, p))
                self.load_config()

    def _report_import(self, r):
        msg = "identical file already imported – no change" if r.skipped_duplicate else json.dumps(r.stats)
        errs = [i for i in r.issues if i.severity == "error"]
        QMessageBox.information(self, "Import", f"{Path(r.file).name}: {msg}\n{len(errs)} errors, "
                                f"{len(r.issues)} messages (see Validation).")

    def save_snapshot(self):
        if not self._need() or self.session.result is None:
            return
        label, ok = QInputDialog.getText(self, "Snapshot", "Label (e.g. 'rev C pre-launch'):")
        if ok and label:
            sid, new = self.session.save_snapshot(label)
            self.refresh_snapshots()
            self.statusBar().showMessage(f"snapshot #{sid} {'saved (immutable)' if new else 'identical to existing'}")

    def export(self):
        if not self._need() or self.session.result is None:
            return
        d = QFileDialog.getExistingDirectory(self, "Export directory")
        if d:
            from ..reports import export_all
            files = export_all(d, self.session.model, self.session.result, self.session.snapshot("export"))
            QMessageBox.information(self, "Export", "\n".join(files))

    # --------------------------------------------------------- calculations
    def _run(self, fn, on_done, *a, **kw):
        if self.thread is not None:
            QMessageBox.information(self, "DMM", "A calculation is running.")
            return
        self.thread = QThread()
        self.worker = Worker(fn, *a, **kw)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self._on_done = on_done
        self.worker.progress.connect(self._progress, Qt.QueuedConnection)
        self.worker.done.connect(self._finished, Qt.QueuedConnection)
        self.worker.failed.connect(self._failed, Qt.QueuedConnection)
        self.progress.setRange(0, 0)
        self.thread.start()

    def _progress(self, d, t):
        self.progress.setRange(0, max(t, 1))
        self.progress.setValue(d)

    def _finished(self, res):
        self._cleanup()
        self._on_done(res)

    def _failed(self, tb):
        self._cleanup()
        self.last_error = tb
        QMessageBox.critical(self, "Calculation failed", tb[-3000:])

    def _cleanup(self):
        self.thread.quit()
        self.thread.wait()
        self.thread = self.worker = None
        self.progress.setRange(0, 1)
        self.progress.setValue(1)

    def cancel(self):
        if self.worker is not None:
            self.worker.stop = True
            self.statusBar().showMessage("stopping after current batch (results already committed are kept)…")

    def calculate(self, selection=None, sync=False):
        if not self._need():
            return

        def job(worker):
            return self.session.calculate(selection)
        if sync:
            self.after_calc(job(None))
        else:
            self._run(job, self.after_calc)

    def calc_selection(self):
        sel = [u for u, it in self.uid_items.items() if it.checkState() == Qt.Checked]
        if not sel:
            QMessageBox.information(self, "Selection", "Tick one or more nodes in the tree.")
            return
        self.calculate(sel)

    def after_calc(self, result):
        self.update_dashboard()
        self.update_tree_values()
        self.fill_validation()
        self.plot_ship()
        self.statusBar().showMessage(f"roll-up done: {len(result.included())} contributions "
                                     f"({json.dumps({k: round(v, 3) for k, v in self.session.timings.items()})} s)")

    def scheme_from_ui(self):
        tol = self.sec_tol.value()
        mode = self.sec_mode.currentText()
        k = self.sec_kind.currentIndex()
        if k == 0:
            a, b, s = self.sec_start.value(), self.sec_stop.value(), self.sec_step.value()
            n = int(round((b - a) / s))
            pos = [a + i * s for i in range(n + 1)]
            if pos[-1] < b - 1e-12:
                pos.append(b)
            return stations("UI", pos, self.sec_axis.currentText(), tolerance=tol, mode=mode)
        if k == 1:
            pos = [float(x) for x in self.sec_custom.text().replace(";", ",").split(",") if x.strip()]
            return stations("UI", pos, self.sec_axis.currentText(), tolerance=tol, mode=mode)
        planes = []
        for ln in self.sec_planes.toPlainText().splitlines():
            if ln.strip() and not ln.strip().startswith("#"):
                pid, p, n = [x.strip() for x in ln.split(";")]
                planes.append(Plane(pid, tuple(float(v) for v in p.split(",")), tuple(float(v) for v in n.split(","))))
        d = [float(v) for v in self.sec_domain.text().split(",")]
        return cells_from_planes("UI", planes, d[:3], d[3:], tol, mode=mode)

    def validate_sections(self):
        try:
            s = self.scheme_from_ui()
        except Exception as e:
            QMessageBox.warning(self, "Section definition", str(e))
            return None
        self.sec_msgs.clear()
        iss = validate_scheme(s)
        for i in iss:
            self.sec_msgs.addItem(f"{i.severity.upper()}: {i.message}")
        if not iss:
            self.sec_msgs.addItem(f"OK: {len(s.regions)} regions, mode {s.mode}")
        return s

    def run_sections(self):
        if not self._need() or self.session.result is None:
            return
        s = self.validate_sections()
        if s is None:
            return
        if s.mode == "partition" and any(i.severity == "error" for i in validate_scheme(s)):
            QMessageBox.warning(self, "Invalid partition", "Partition has errors (overlaps/duplicates). "
                                "Fix it or switch to selection mode.")
            return
        policy = FidelityPolicy(default="A" if self.sec_fid.currentIndex() == 1 else "auto")
        sess = self.session

        def job(worker):
            res, jid = sess.store.run_section_job(sess.config_id, sess.result, s, batch_size=500, policy=policy,
                                                  classify=sess.classify(),
                                                  progress=lambda d, t: worker.progress.emit(d, t),
                                                  should_stop=lambda: worker.stop)
            return res
        self._run(job, self.after_sections)

    def after_sections(self, analysis):
        if analysis is None:
            self.statusBar().showMessage("section job paused – run again to resume from the checkpoint")
            return
        self.session.analysis = analysis
        cg = self.session.result.total.located.cg
        rows = []
        for s in analysis.sections:
            p = s.props
            I = p.inertia
            Is = p.inertia_about(cg) if p.mass > 0 else I
            length = (s.meta.get("hi", 0) - s.meta.get("lo", 0)) if "hi" in s.meta else None
            rows.append([s.region_id, s.name, p.mass, (p.mass / length) if length else None,
                         p.cg[0] if p.mass else None, p.cg[1] if p.mass else None, p.cg[2] if p.mass else None,
                         I[0, 0], I[1, 1], I[2, 2], I[0, 1], I[0, 2], I[1, 2], Is[1, 1], s.mass_estimated,
                         s.mass_mode_a, s.mass_approx, s.boundary_mass, s.n_fragments])
        rows.append(["OUTSIDE", "outside all sections", analysis.outside.mass] + [None] * 16)
        rows.append(["UNLOCATED", "no known location", analysis.unlocated_mass] + [None] * 16)
        fill(self.sec_tbl, rows)
        self.update_dashboard()
        self.fill_validation()
        self.plot_distribution()
        self.plot_inertia()
        self.plot_ship()
        self.statusBar().showMessage(f"sections done: {json.dumps(analysis.stats)}")

    # ------------------------------------------------------------ dashboard
    def update_dashboard(self):
        r = self.session.result
        t = r.total
        target = self.session.store.conn.execute(
            "SELECT target_mass_kg FROM project WHERE id=?", (self.session.store.project_of(self.session.config_id),)
        ).fetchone()[0]
        lo = t.located
        vals = {"Known mass [kg]": t.mass_known, "Target mass [kg]": target,
                "Remaining margin [kg]": None if target is None else target - t.mass_known,
                "Located mass [kg]": lo.mass, "Unlocated mass [kg]": t.mass_unlocated,
                "Estimated mass [kg]": t.mass_estimated, "Mass without inertia [kg]": t.mass_no_inertia,
                "Unknown-mass items": t.n_unknown_mass,
                "Completeness": "COMPLETE" if t.complete else "INCOMPLETE (known mass only – not a verified total)",
                "CG X [m]": lo.cg[0] if lo.mass else None, "CG Y [m]": lo.cg[1] if lo.mass else None,
                "CG Z [m]": lo.cg[2] if lo.mass else None, "Configuration": r.config.name,
                "Reconciliation": "–" if self.session.analysis is None else
                ("PASSED" if self.session.analysis.reconciliation.passed else "NOT PASSED")}
        for k, v in vals.items():
            self.kpi[k].setText(fmt(v))
        self.kpi["Completeness"].setStyleSheet("font-weight:600;color:%s" % ("#1e8449" if t.complete else "#c0392b"))
        if lo.mass > 0:
            I = lo.inertia
            fill(self.tensor_tbl, [["X", *I[0]], ["Y", *I[1]], ["Z", *I[2]]])
            pr = lo.principal()
            k = np.sqrt(np.clip(pr.moments, 0, None) / lo.mass)
            fill(self.principal_tbl, [[pr.moments[i], *pr.axes[:, i], "yes" if pr.unique_axes[i] else "NO (repeated)",
                                       k[i]] for i in range(3)])
        src = {}
        for c in r.included():
            s = c.sources.get("mass", "unknown") if c.mass is not None else "unknown (no value)"
            a = src.setdefault(s, [0.0, 0])
            a[0] += c.mass or 0.0
            a[1] += 1
        fill(self.source_tbl, [[k, v[0], v[1]] for k, v in sorted(src.items())])

    # ---------------------------------------------------------------- tree
    def populate_tree(self):
        self.tree_model.removeRows(0, self.tree_model.rowCount())
        self.uid_items.clear()
        for r in self.session.model.roots():
            self.tree_model.appendRow(self._row(r))

    def _row(self, uid):
        o = self.session.model.occurrences[uid]
        items = [QStandardItem(f"{o.item_id}") for _ in range(1)] + [QStandardItem("") for _ in self.tree_cols[1:]]
        items[0].setData(uid, Qt.UserRole)
        items[0].setCheckable(True)
        items[0].setToolTip(uid)
        items[1].setText(o.revision)
        items[2].setText(o.name)
        items[3].setText(o.node_type)
        items[4].setText(str(o.quantity))
        items[12].setText(o.install_status)
        for it in items:
            it.setEditable(False)
        if self.session.model.kids(uid):
            items[0].appendRow([QStandardItem("…")])
        self.uid_items[uid] = items[0]
        self._set_values(uid, items)
        return items

    def lazy_expand(self, index):
        it = self.tree_model.itemFromIndex(index.siblingAtColumn(0))
        uid = it.data(Qt.UserRole)
        if it.rowCount() == 1 and it.child(0).text() == "…":
            it.removeRow(0)
            for k in self.session.model.kids(uid):
                it.appendRow(self._row(k))

    def _set_values(self, uid, items=None):
        r = self.session.result
        if r is None:
            return
        if items is None:
            it0 = self.uid_items[uid]
            parent = it0.parent() or self.tree_model.invisibleRootItem()
            items = [parent.child(it0.row(), c) for c in range(len(self.tree_cols))]
        a = r.node_agg.get(uid)
        if a is None:
            items[5].setText("excluded/not selected")
            return
        lo = a.located
        items[5].setText(fmt(a.mass_known))
        if lo.mass > 0:
            for j, v in enumerate([*lo.cg, lo.inertia[0, 0], lo.inertia[1, 1], lo.inertia[2, 2]]):
                items[6 + j].setText(fmt(v))
        warn = []
        if a.n_unknown_mass:
            warn.append(f"{a.n_unknown_mass} unknown mass")
        if a.mass_unlocated:
            warn.append(f"{fmt(a.mass_unlocated)} kg unlocated")
        if a.mass_no_inertia:
            warn.append("inertia incomplete")
        items[13].setText("; ".join(warn))
        if warn:
            items[13].setForeground(QBrush(SEV_COLOR["warning"]))

    def update_tree_values(self):
        for uid in list(self.uid_items):
            try:
                self._set_values(uid)
            except RuntimeError:
                pass

    def do_search(self):
        hits = self.session.model.find(self.search.text(), 50)
        if not hits:
            self.statusBar().showMessage("no match")
            return
        self.reveal(hits[0])
        self.statusBar().showMessage(f"{len(hits)} matches (first shown): " + ", ".join(hits[:5]))

    def reveal(self, uid):
        m = self.session.model
        if uid not in m.occurrences:
            return
        for a in reversed([uid] + m.ancestors(uid)):
            it = self.uid_items.get(a)
            if it is None:
                continue
            idx = it.index()
            self.tree.expand(idx)
            self.lazy_expand(idx)
        it = self.uid_items.get(uid)
        if it is not None:
            self.tree.setCurrentIndex(it.index())
            self.tree.scrollTo(it.index())
            self.tabs.setCurrentIndex(1)

    # ------------------------------------------------------------ validation
    def fill_validation(self):
        if self.session is None or self.session.result is None:
            return
        issues = list(self.session.result.issues) + (self.session.analysis.issues if self.session.analysis else [])
        sev = self.val_filter.currentText()
        issues = [i for i in issues if sev == "all" or i.severity == sev]
        self._issues = issues
        fill(self.val_tbl, [[i.severity, i.code, i.object_id, i.value, i.message] for i in issues])
        for r, i in enumerate(issues):
            self.val_tbl.item(r, 0).setForeground(QBrush(SEV_COLOR.get(i.severity, QColor("black"))))
        if self.session.analysis:
            rec = self.session.analysis.reconciliation
            fill(self.recon_tbl, [[c["check"], c["value"], c["limit"], "pass" if c["passed"] else "FAIL"]
                                  for c in rec.checks] +
                 [[f"per-component fragment reconciliation ({len(rec.per_contribution)} components)",
                   float(sum(not r["passed"] for r in rec.per_contribution)), 0.0,
                   "pass" if all(r["passed"] for r in rec.per_contribution) else "FAIL"]])

    def goto_issue(self, row, _col):
        i = self._issues[row]
        uid = i.object_id.split("@")[0]
        self.reveal(uid)

    # --------------------------------------------------------------- plots
    def _secs(self):
        a = self.session.analysis if self.session else None
        return [] if a is None else a.sections

    def plot_distribution(self):
        secs = self._secs()
        (ax,) = self.dist_canvas.axes()
        if not secs:
            self.dist_canvas.canvas.draw()
            return
        x = np.arange(len(secs))
        labels = [s.region_id for s in secs]
        m = np.array([s.props.mass for s in secs])
        k = self.dist_kind.currentIndex()
        if k == 0:
            ax.bar(x, m, color="#2E86C1", label="section mass")
            ax2 = ax.twinx()
            ax2.plot(x, np.cumsum(m), color="#CA6F1E", marker=".", label="cumulative")
            ax.set_ylabel("mass [kg]")
            ax2.set_ylabel("cumulative mass [kg]")
        elif k == 1:
            if all("hi" in s.meta for s in secs):
                xs = [s.meta["lo"] for s in secs] + [secs[-1].meta["hi"]]
                q = [s.props.mass / (s.meta["hi"] - s.meta["lo"]) for s in secs]
                ax.stairs(q, xs, fill=True, color="#2E86C1")
                ax.set_xlabel(f"{secs[0].meta.get('axis', 'x')} [m]")
                ax.set_ylabel("mass per unit length [kg/m]")
                self.dist_canvas.canvas.draw()
                return
            ax.text(0.5, 0.5, "mass per length needs station intervals", ha="center", transform=ax.transAxes)
        elif k == 2:
            ax.plot(x, [s.props.cg[1] if s.props.mass else np.nan for s in secs], marker="o", label="CG Y")
            ax.plot(x, [s.props.cg[2] if s.props.mass else np.nan for s in secs], marker="s", label="CG Z")
            ax.set_ylabel("m")
            ax.legend()
        elif k == 3:
            cats = sorted({c for s in secs for c in s.by_category})
            bottom = np.zeros(len(secs))
            for c in cats:
                vals = np.array([s.by_category.get(c, 0.0) for s in secs])
                ax.bar(x, vals, bottom=bottom, label=c)
                bottom += vals
            ax.legend(fontsize=7)
            ax.set_ylabel("mass [kg]")
        else:
            est = np.array([s.mass_estimated for s in secs])
            ax.bar(x, m - est, label="verified / calculated", color="#1E8449")
            ax.bar(x, est, bottom=m - est, label="estimated", color="#F39C12")
            ax.legend()
            ax.set_ylabel("mass [kg]")
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=90, fontsize=7)
        self.dist_canvas.canvas.draw()

    def plot_inertia(self):
        secs = self._secs()
        ax1, ax2 = self.in_canvas.axes()
        if not secs:
            self.in_canvas.canvas.draw()
            return
        ref = self.in_ref.currentIndex()
        ship_cg = self.session.result.total.located.cg
        pt = {1: ship_cg, 2: np.zeros(3)}.get(ref)
        if ref == 3:
            pt = np.array([float(v) for v in self.in_pt.text().split(",")])
        Is = [s.props.inertia if pt is None else s.props.inertia_about(pt) for s in secs]
        x = np.arange(len(secs))
        lab = ["Ixx", "Iyy", "Izz"]
        cum = self.in_cum.isChecked() and pt is not None
        for i, l in enumerate(lab):
            y = np.array([I[i, i] for I in Is])
            ax1.plot(x, np.cumsum(y) if cum else y, marker=".", label=l)
        for (i, j), l in zip(((0, 1), (0, 2), (1, 2)), ("Ixy", "Ixz", "Iyz")):
            y = np.array([I[i, j] for I in Is])
            ax2.plot(x, np.cumsum(y) if cum else y, marker=".", label=l)
        name = ["about each section's own CG (NOT additive)", "contribution about ship CG (additive)",
                "contribution about ship origin (additive)", "contribution about user point (additive)"][ref]
        ax1.set_title(("cumulative " if cum else "") + "moments of inertia " + name, fontsize=9)
        ax2.set_title("tensor off-diagonal elements (= −products of inertia)", fontsize=9)
        for a in (ax1, ax2):
            a.legend(fontsize=7)
            a.set_ylabel("kg·m²")
            a.set_xticks(x)
            a.set_xticklabels([s.region_id for s in secs], rotation=90, fontsize=6)
        self.in_canvas.canvas.draw()

    def load_background(self):
        p, _ = QFileDialog.getOpenFileName(self, "Approved ship view image", "", "Images (*.png *.jpg *.jpeg)")
        if not p:
            return
        txt, ok = QInputDialog.getText(
            self, "Calibration", "Two reference points: px1,py1,X1,Z1; px2,py2,X2,Z2  "
            "(pixel coords → ship coords of the current view)")
        if not ok:
            return
        import matplotlib.image as mpimg
        (a, b) = [[float(v) for v in s.split(",")] for s in txt.split(";")]
        img = mpimg.imread(p)
        sx = (b[2] - a[2]) / (b[0] - a[0])
        sy = (b[3] - a[3]) / (b[1] - a[1])
        h, w = img.shape[:2]
        x0 = a[2] - a[0] * sx
        y0 = a[3] - a[1] * sy
        self.bg_image = (img, [x0, x0 + w * sx, y0 + h * sy, y0], self.view_kind.currentIndex())
        self.plot_ship()

    def plot_ship(self):
        if self.session is None or self.session.result is None:
            return
        (ax,) = self.ship_canvas.axes()
        v = self.view_kind.currentIndex()
        i, j = [(0, 2), (0, 1), (1, 2)][v]
        if self.bg_image is not None and self.bg_image[2] == v:
            ax.imshow(self.bg_image[0], extent=self.bg_image[1], alpha=0.5)
        inc = [c for c in self.session.result.included() if c.props is not None and c.mass]
        if inc:
            P = np.array([c.props.cg for c in inc])
            m = np.array([c.mass for c in inc])
            est = np.array([c.estimated for c in inc])
            s = 4 + 300 * np.sqrt(m / m.max())
            ax.scatter(P[~est, i], P[~est, j], s=s[~est], alpha=0.35, color="#2471A3", label="component CG")
            if est.any():
                ax.scatter(P[est, i], P[est, j], s=s[est], alpha=0.6, color="#F39C12", marker="s",
                           label="estimated contribution")
        lo = self.session.result.total.located
        if lo.mass:
            ax.scatter([lo.cg[i]], [lo.cg[j]], s=180, marker="X", color="#C0392B", label="ship CG", zorder=5)
        a = self.session.analysis
        if a is not None:
            sch = a.scheme
            if sch.kind == "stations" and "xyz"[i] == sch.definition["axis"]:
                for p in sch.definition["positions"]:
                    ax.axvline(p, color="#7F8C8D", lw=0.7)
                mmax = max([s.props.mass for s in a.sections] + [1e-9])
                for s in a.sections:
                    if s.props.mass > 0:
                        ax.scatter([s.props.cg[i]], [s.props.cg[j]], marker="D", color="#117A65",
                                   s=20 + 120 * s.props.mass / mmax)
            elif sch.kind == "cells":
                for pl in sch.definition["planes"]:
                    p0, n = np.array(pl["point"]), np.array(pl["normal"], float)
                    # trace of plane in the view plane (third coordinate held at ship CG)
                    k = 3 - i - j
                    t = np.linspace(-200, 200, 2)
                    d = np.array([-n[j], n[i]])
                    if np.linalg.norm(d) > 1e-12:
                        base = p0.copy()
                        base[k] = lo.cg[k]
                        ax.plot(base[i] + t * d[0], base[j] + t * d[1], color="#7F8C8D", lw=0.8)
        ax.set_xlabel("XYZ"[i] + " [m]")
        ax.set_ylabel("XYZ"[j] + " [m]")
        ax.set_aspect("equal", adjustable="datalim")
        ax.legend(fontsize=7, loc="upper right")
        ax.set_title("Lightweight view (CG markers sized by mass) – no CAD geometry loaded", fontsize=9)
        self.ship_canvas.canvas.draw()

    # -------------------------------------------------------------- revisions
    def refresh_snapshots(self):
        if self.session is None:
            return
        snaps = self.session.store.snapshots()
        for box in (self.snap_a, self.snap_b):
            box.clear()
            for s in snaps:
                box.addItem(f"#{s['id']} {s['label']} [{s['config']}] {s['created']}", s["id"])
        if len(snaps) >= 2:
            self.snap_a.setCurrentIndex(len(snaps) - 2)
            self.snap_b.setCurrentIndex(len(snaps) - 1)

    def compare(self):
        if self.snap_a.count() == 0:
            return
        st = self.session.store
        c = compare_snapshots(st.load_snapshot(self.snap_a.currentData()), st.load_snapshot(self.snap_b.currentData()))
        cg = c.get("cg", {})
        self.rev_summary.setText(f"Mass {fmt(c['mass_kg']['previous'])} → {fmt(c['mass_kg']['current'])} kg "
                                 f"(Δ {c['mass_kg']['difference']:+,.3f} kg);  CG shift "
                                 f"{np.round(cg.get('shift', [np.nan] * 3), 4).tolist()} m;  "
                                 f"{c['n_changes']}")
        fill(self.rev_tbl, [[r["change"], r["id"], r["def_key"] or "", r["mass_prev"], r["mass_curr"], r["mass_diff"],
                             r["cg_shift_m"], r["reason"]] for r in c["changes"]])
        (ax,) = self.rev_canvas.axes()
        secs = c["sections"]
        if secs:
            x = np.arange(len(secs))
            ax.plot(x, [s["mass_prev"] for s in secs], marker=".", label="previous")
            ax.plot(x, [s["mass_curr"] for s in secs], marker=".", label="current")
            ax.bar(x, [s["mass_diff"] for s in secs], alpha=0.4, label="difference")
            ax.set_xticks(x)
            ax.set_xticklabels([s["section"] for s in secs], rotation=90, fontsize=7)
            ax.legend()
            ax.set_ylabel("section mass [kg]")
        self.rev_canvas.canvas.draw()


def main(db=None):
    app = QApplication.instance() or QApplication(sys.argv)
    w = MainWindow(db)
    w.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else None))
