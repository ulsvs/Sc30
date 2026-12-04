"""SQLite persistence: normalised schema, idempotent imports, immutable snapshots,
checkpointed (resumable) section-calculation jobs.

SQLite is the single-user/offline store (stdlib, no server, no admin rights).  All
SQL is plain SQL-92 + UPSERT so that a PostgreSQL port is mechanical (see docs).
"""

from __future__ import annotations

import datetime as dt
import getpass
import json
import sqlite3
from pathlib import Path

import numpy as np

from . import CALC_VERSION
from .geometry.elements import GeometryModel
from .massprops import MassProps
from .model import Allowance, Configuration, IntrinsicProps, Occurrence, Override, ProductModel

SCHEMA_VERSION = 1

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created TEXT NOT NULL,
        ship_frame_json TEXT NOT NULL DEFAULT '{}', precedence_json TEXT NOT NULL DEFAULT '[]',
        target_mass_kg REAL)""",
    """CREATE TABLE IF NOT EXISTS configuration (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id) ON DELETE CASCADE,
        name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'design', settings_json TEXT NOT NULL DEFAULT '{}',
        UNIQUE(project_id, name))""",
    """CREATE TABLE IF NOT EXISTS import_batch (
        id INTEGER PRIMARY KEY, configuration_id INTEGER REFERENCES configuration(id) ON DELETE CASCADE,
        project_id INTEGER NOT NULL REFERENCES project(id), kind TEXT NOT NULL, file_name TEXT NOT NULL,
        file_hash TEXT NOT NULL, options_json TEXT NOT NULL DEFAULT '{}', rows INTEGER, imported_at TEXT NOT NULL,
        UNIQUE(project_id, configuration_id, kind, file_hash, options_json))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS ux_batch ON import_batch(project_id, COALESCE(configuration_id, 0), kind,
        file_hash, options_json)""",
    """CREATE TABLE IF NOT EXISTS item (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), item_id TEXT NOT NULL,
        name TEXT, UNIQUE(project_id, item_id))""",
    """CREATE TABLE IF NOT EXISTS item_revision (
        id INTEGER PRIMARY KEY, item_pk INTEGER NOT NULL REFERENCES item(id), revision TEXT NOT NULL,
        UNIQUE(item_pk, revision))""",
    """CREATE TABLE IF NOT EXISTS cad_dataset (
        id INTEGER PRIMARY KEY, revision_pk INTEGER NOT NULL REFERENCES item_revision(id), dataset_id TEXT NOT NULL,
        UNIQUE(revision_pk, dataset_id))""",
    """CREATE TABLE IF NOT EXISTS occurrence (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id) ON DELETE CASCADE,
        uid TEXT NOT NULL, parent_uid TEXT, revision_pk INTEGER REFERENCES item_revision(id),
        item_id TEXT NOT NULL, revision TEXT NOT NULL, dataset_id TEXT NOT NULL DEFAULT '', name TEXT,
        node_type TEXT NOT NULL, quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 0),
        transform_json TEXT, transform_error TEXT, install_status TEXT NOT NULL, install_fraction REAL,
        suppressed INTEGER NOT NULL DEFAULT 0, effectivity TEXT NOT NULL DEFAULT '', find_no TEXT,
        material TEXT, attributes_json TEXT NOT NULL DEFAULT '{}', source_ref TEXT, batch_id INTEGER,
        UNIQUE(configuration_id, uid))""",
    """CREATE INDEX IF NOT EXISTS ix_occ_parent ON occurrence(configuration_id, parent_uid)""",
    """CREATE INDEX IF NOT EXISTS ix_occ_item ON occurrence(configuration_id, item_id)""",
    """CREATE TABLE IF NOT EXISTS material (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), name TEXT NOT NULL,
        density REAL, UNIQUE(project_id, name))""",
    """CREATE TABLE IF NOT EXISTS geometry (
        hash TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), json TEXT NOT NULL,
        source TEXT, fidelity TEXT)""",
    """CREATE TABLE IF NOT EXISTS intrinsic_props (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), def_key TEXT NOT NULL,
        source TEXT NOT NULL, content_hash TEXT NOT NULL, mass REAL, cg_json TEXT, inertia_json TEXT,
        mass_source TEXT, cg_source TEXT, inertia_source TEXT, maturity TEXT, material TEXT, density REAL,
        volume REAL, area REAL, body_type TEXT, mass_lower REAL, mass_upper REAL,
        geometry_hash TEXT REFERENCES geometry(hash), record_ref TEXT, accuracy TEXT, timestamp TEXT,
        batch_id INTEGER, UNIQUE(project_id, def_key, source, content_hash))""",
    """CREATE INDEX IF NOT EXISTS ix_props_key ON intrinsic_props(project_id, def_key)""",
    """CREATE TABLE IF NOT EXISTS mass_override (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id) ON DELETE CASCADE,
        override_id TEXT NOT NULL, occurrence_uid TEXT NOT NULL, kind TEXT NOT NULL
        CHECK (kind IN ('atomic','scale','add','mass_only')), mass REAL NOT NULL, cg_json TEXT, inertia_json TEXT,
        frame TEXT NOT NULL DEFAULT 'ship', source TEXT, reason TEXT, approved_by TEXT,
        confirmed_uniform INTEGER NOT NULL DEFAULT 0, UNIQUE(configuration_id, override_id))""",
    """CREATE TABLE IF NOT EXISTS allowance (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id) ON DELETE CASCADE,
        allowance_id TEXT NOT NULL, json TEXT NOT NULL, UNIQUE(configuration_id, allowance_id))""",
    """CREATE TABLE IF NOT EXISTS classification_perspective (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), name TEXT NOT NULL,
        json TEXT NOT NULL, UNIQUE(project_id, name))""",
    """CREATE TABLE IF NOT EXISTS section_scheme (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project(id), scheme_id TEXT NOT NULL,
        definition_hash TEXT NOT NULL, json TEXT NOT NULL, created TEXT NOT NULL,
        UNIQUE(project_id, scheme_id, definition_hash))""",
    """CREATE TABLE IF NOT EXISTS calc_job (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, scheme_hash TEXT, calc_version TEXT NOT NULL, input_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running','paused','completed','failed','cancelled')),
        total INTEGER, done INTEGER NOT NULL DEFAULT 0, started TEXT, finished TEXT, metrics_json TEXT, error TEXT)""",
    """CREATE TABLE IF NOT EXISTS section_fragment (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id) ON DELETE CASCADE,
        contribution_id TEXT NOT NULL, region_id TEXT NOT NULL, scheme_hash TEXT NOT NULL,
        calc_version TEXT NOT NULL, input_key TEXT NOT NULL, job_id INTEGER REFERENCES calc_job(id),
        mass REAL NOT NULL, cg_json TEXT NOT NULL, inertia_json TEXT NOT NULL, method TEXT, exact INTEGER,
        boundary_mass REAL, discretization_error REAL, outside INTEGER NOT NULL DEFAULT 0,
        UNIQUE(configuration_id, contribution_id, region_id, scheme_hash, calc_version, input_key))""",
    """CREATE TABLE IF NOT EXISTS partition_done (
        configuration_id INTEGER NOT NULL, contribution_id TEXT NOT NULL, scheme_hash TEXT NOT NULL,
        calc_version TEXT NOT NULL, input_key TEXT NOT NULL, method TEXT, source_json TEXT, char_length REAL,
        PRIMARY KEY(configuration_id, contribution_id, scheme_hash, calc_version, input_key))""",
    """CREATE TABLE IF NOT EXISTS validation_result (
        id INTEGER PRIMARY KEY, job_id INTEGER REFERENCES calc_job(id), snapshot_id INTEGER,
        severity TEXT, code TEXT, message TEXT, object_type TEXT, object_id TEXT, value REAL)""",
    """CREATE TABLE IF NOT EXISTS snapshot (
        id INTEGER PRIMARY KEY, configuration_id INTEGER NOT NULL REFERENCES configuration(id),
        label TEXT NOT NULL, created TEXT NOT NULL, content_hash TEXT NOT NULL, json TEXT NOT NULL,
        UNIQUE(configuration_id, content_hash))""",
    """CREATE TRIGGER IF NOT EXISTS snapshot_immutable_u BEFORE UPDATE ON snapshot
        BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS snapshot_immutable_d BEFORE DELETE ON snapshot
        BEGIN SELECT RAISE(ABORT, 'snapshots are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS error_log (
        id INTEGER PRIMARY KEY, job_id INTEGER, object_id TEXT, message TEXT NOT NULL, created TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS audit (
        id INTEGER PRIMARY KEY, ts TEXT NOT NULL, user TEXT, action TEXT NOT NULL, detail TEXT)""",
]

MIGRATIONS: dict[int, list[str]] = {
    # version -> statements upgrading from version-1 (add here; never edit released ones)
}


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _j(a) -> str | None:
    if a is None:
        return None
    return json.dumps(np.asarray(a, float).tolist())


def _a(s):
    return None if s is None else np.asarray(json.loads(s), float)


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)  # one job thread at a time (GUI)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.migrate()

    def close(self):
        self.conn.close()

    def migrate(self):
        with self.conn:
            for s in SCHEMA:
                self.conn.execute(s)
            row = self.conn.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                self.conn.execute("INSERT INTO schema_version VALUES (?)", (SCHEMA_VERSION,))
                v = SCHEMA_VERSION
            else:
                v = row[0]
            while v < max(MIGRATIONS, default=v):
                v += 1
                for s in MIGRATIONS.get(v, []):
                    self.conn.execute(s)
                self.conn.execute("UPDATE schema_version SET version=?", (v,))

    def audit(self, action: str, detail: str = ""):
        try:
            user = getpass.getuser()
        except Exception:  # pragma: no cover
            user = ""
        self.conn.execute("INSERT INTO audit(ts,user,action,detail) VALUES (?,?,?,?)", (now(), user, action, detail))

    def backup(self, dest: str | Path):
        """Online consistent backup (sqlite3 backup API)."""
        with sqlite3.connect(str(dest)) as out:
            self.conn.backup(out)

    # ---- project / configuration -----------------------------------------
    def project(self, name: str) -> int:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO project(name, created) VALUES (?,?)", (name, now()))
        return self.conn.execute("SELECT id FROM project WHERE name=?", (name,)).fetchone()[0]

    def configuration(self, project_id: int, name: str, kind: str = "design", settings: dict | None = None) -> int:
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO configuration(project_id,name,kind,settings_json) VALUES (?,?,?,?)",
                              (project_id, name, kind, json.dumps(settings or {})))
            if settings is not None:
                self.conn.execute("UPDATE configuration SET settings_json=? WHERE project_id=? AND name=?",
                                  (json.dumps(settings), project_id, name))
        return self.conn.execute("SELECT id FROM configuration WHERE project_id=? AND name=?",
                                 (project_id, name)).fetchone()[0]

    def config_settings(self, config_id: int) -> Configuration:
        r = self.conn.execute("SELECT name, settings_json FROM configuration WHERE id=?", (config_id,)).fetchone()
        s = json.loads(r["settings_json"])
        return Configuration(r["name"], tuple(s.get("tags", [])), s.get("install_status", {}),
                             s.get("include_temporary", True), s.get("root_is_ship_frame", True))

    def project_of(self, config_id: int) -> int:
        return self.conn.execute("SELECT project_id FROM configuration WHERE id=?", (config_id,)).fetchone()[0]

    # ---- idempotent import bookkeeping -------------------------------------
    def begin_batch(self, project_id: int, config_id: int | None, kind: str, file_name: str, file_hash: str,
                    options: dict) -> int | None:
        """Return a new batch id, or None if this exact file+options was already imported."""
        opts = json.dumps(options, sort_keys=True)
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO import_batch(project_id,configuration_id,kind,file_name,file_hash,options_json,"
            "imported_at) VALUES (?,?,?,?,?,?,?)", (project_id, config_id, kind, file_name, file_hash, opts, now()))
        return cur.lastrowid if cur.rowcount else None

    # ---- writers (UPSERT = idempotent) -------------------------------------
    def upsert_occurrences(self, config_id: int, occs: list[Occurrence], batch_id: int | None) -> dict:
        project_id = self.project_of(config_id)
        stats = {"inserted": 0, "updated": 0, "unchanged": 0, "mixed_revision": []}
        for o in occs:
            self.conn.execute("INSERT OR IGNORE INTO item(project_id,item_id,name) VALUES (?,?,?)",
                              (project_id, o.item_id, o.name))
            item_pk = self.conn.execute("SELECT id FROM item WHERE project_id=? AND item_id=?",
                                        (project_id, o.item_id)).fetchone()[0]
            self.conn.execute("INSERT OR IGNORE INTO item_revision(item_pk,revision) VALUES (?,?)", (item_pk, o.revision))
            rev_pk = self.conn.execute("SELECT id FROM item_revision WHERE item_pk=? AND revision=?",
                                       (item_pk, o.revision)).fetchone()[0]
            if o.dataset_id:
                self.conn.execute("INSERT OR IGNORE INTO cad_dataset(revision_pk,dataset_id) VALUES (?,?)",
                                  (rev_pk, o.dataset_id))
            vals = (config_id, o.uid, o.parent_uid, rev_pk, o.item_id, o.revision, o.dataset_id, o.name, o.node_type,
                    o.quantity, _j(o.transform), o.transform_error, o.install_status, o.install_fraction,
                    int(o.suppressed), ";".join(o.effectivity), o.find_no, o.material,
                    json.dumps(o.attributes, sort_keys=True, default=str), o.source_ref, batch_id)
            old = self.conn.execute("SELECT * FROM occurrence WHERE configuration_id=? AND uid=?",
                                    (config_id, o.uid)).fetchone()
            if old is None:
                stats["inserted"] += 1
            else:
                if old["revision"] != o.revision or old["item_id"] != o.item_id:
                    stats["mixed_revision"].append((o.uid, f"{old['item_id']}/{old['revision']}",
                                                    f"{o.item_id}/{o.revision}"))
                same = (old["parent_uid"], old["transform_json"], old["quantity"], old["revision"],
                        old["install_status"]) == (o.parent_uid, _j(o.transform), o.quantity, o.revision,
                                                   o.install_status)
                stats["unchanged" if same else "updated"] += 1
            self.conn.execute(
                """INSERT INTO occurrence(configuration_id,uid,parent_uid,revision_pk,item_id,revision,dataset_id,name,
                node_type,quantity,transform_json,transform_error,install_status,install_fraction,suppressed,effectivity,
                find_no,material,attributes_json,source_ref,batch_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(configuration_id, uid) DO UPDATE SET parent_uid=excluded.parent_uid,
                revision_pk=excluded.revision_pk, item_id=excluded.item_id, revision=excluded.revision,
                dataset_id=excluded.dataset_id, name=excluded.name, node_type=excluded.node_type,
                quantity=excluded.quantity, transform_json=excluded.transform_json,
                transform_error=excluded.transform_error, install_status=excluded.install_status,
                install_fraction=excluded.install_fraction, suppressed=excluded.suppressed,
                effectivity=excluded.effectivity, find_no=excluded.find_no, material=excluded.material,
                attributes_json=excluded.attributes_json, source_ref=excluded.source_ref,
                batch_id=excluded.batch_id""", vals)
        return stats

    def put_geometry(self, project_id: int, g: GeometryModel) -> str:
        h = g.content_hash()
        self.conn.execute("INSERT OR IGNORE INTO geometry(hash,project_id,json,source,fidelity) VALUES (?,?,?,?,?)",
                          (h, project_id, json.dumps(g.to_json()), g.source, g.fidelity))
        return h

    def upsert_props(self, project_id: int, recs: list[IntrinsicProps], batch_id: int | None) -> int:
        n = 0
        for r in recs:
            gh = self.put_geometry(project_id, r.geometry) if r.geometry is not None else None
            cur = self.conn.execute(
                """INSERT OR IGNORE INTO intrinsic_props(project_id,def_key,source,content_hash,mass,cg_json,inertia_json,
                mass_source,cg_source,inertia_source,maturity,material,density,volume,area,body_type,mass_lower,
                mass_upper,geometry_hash,record_ref,accuracy,timestamp,batch_id)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (project_id, r.def_key, r.source, r.content_hash(), r.mass, _j(r.cg), _j(r.inertia), r.mass_source,
                 r.cg_source, r.inertia_source, r.maturity, r.material, r.density, r.volume, r.area, r.body_type,
                 r.mass_lower, r.mass_upper, gh, r.record_ref, r.accuracy, r.timestamp, batch_id))
            n += cur.rowcount
        return n

    def upsert_override(self, config_id: int, o: Override):
        self.conn.execute(
            """INSERT INTO mass_override(configuration_id,override_id,occurrence_uid,kind,mass,cg_json,inertia_json,frame,
            source,reason,approved_by,confirmed_uniform) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(configuration_id, override_id) DO UPDATE SET occurrence_uid=excluded.occurrence_uid,
            kind=excluded.kind, mass=excluded.mass, cg_json=excluded.cg_json, inertia_json=excluded.inertia_json,
            frame=excluded.frame, source=excluded.source, reason=excluded.reason, approved_by=excluded.approved_by,
            confirmed_uniform=excluded.confirmed_uniform""",
            (config_id, o.id, o.occurrence_uid, o.kind, o.mass, _j(o.cg), _j(o.inertia), o.frame, o.source, o.reason,
             o.approved_by, int(o.confirmed_uniform)))

    def upsert_allowance(self, config_id: int, a: Allowance):
        d = dict(a.__dict__)
        self.conn.execute("""INSERT INTO allowance(configuration_id,allowance_id,json) VALUES (?,?,?)
            ON CONFLICT(configuration_id, allowance_id) DO UPDATE SET json=excluded.json""",
                          (config_id, a.id, json.dumps(d, default=list)))

    def save_scheme(self, project_id: int, scheme) -> str:
        h = scheme.definition_hash()
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO section_scheme(project_id,scheme_id,definition_hash,json,created) "
                              "VALUES (?,?,?,?,?)", (project_id, scheme.id, h, json.dumps(scheme.to_json()), now()))
        return h

    def load_schemes(self, project_id: int) -> list:
        from .sections import SectionScheme
        rows = self.conn.execute("SELECT json FROM section_scheme WHERE project_id=? ORDER BY id", (project_id,))
        return [SectionScheme.from_json(json.loads(r[0])) for r in rows]

    # ---- loading ---------------------------------------------------------
    def load_model(self, config_id: int) -> ProductModel:
        project_id = self.project_of(config_id)
        m = ProductModel()
        prec = json.loads(self.conn.execute("SELECT precedence_json FROM project WHERE id=?",
                                            (project_id,)).fetchone()[0])
        if prec:
            m.precedence = prec
        rows = self.conn.execute("SELECT * FROM occurrence WHERE configuration_id=? ORDER BY id", (config_id,))
        for r in rows:
            m.add(Occurrence(r["uid"], r["parent_uid"], r["item_id"], r["revision"], r["name"] or "", r["node_type"],
                             r["quantity"], _a(r["transform_json"]), r["dataset_id"], r["install_status"],
                             r["install_fraction"], bool(r["suppressed"]),
                             tuple(t for t in r["effectivity"].split(";") if t), r["find_no"] or "",
                             r["material"] or "", json.loads(r["attributes_json"]), r["source_ref"] or "",
                             r["transform_error"] or ""))
        # orphans: parent not present -> report, keep as roots? (they stay attached to a missing parent)
        from .issues import ERROR, Issue
        for uid, o in m.occurrences.items():
            if o.parent_uid is not None and o.parent_uid not in m.occurrences:
                m.issues.append(Issue(ERROR, "ORPHAN", f"parent {o.parent_uid} of {uid} not imported", "occurrence", uid))
        geos = {r["hash"]: GeometryModel.from_json(json.loads(r["json"]))
                for r in self.conn.execute("SELECT hash,json FROM geometry WHERE project_id=?", (project_id,))}
        for r in self.conn.execute("SELECT * FROM intrinsic_props WHERE project_id=? ORDER BY id", (project_id,)):
            m.props.setdefault(r["def_key"], []).append(IntrinsicProps(
                r["def_key"], r["source"], r["mass"], _a(r["cg_json"]), _a(r["inertia_json"]), r["mass_source"],
                r["cg_source"], r["inertia_source"], r["maturity"] or "", r["material"] or "", r["density"],
                r["volume"], r["area"], r["body_type"] or "", r["mass_lower"], r["mass_upper"],
                geos.get(r["geometry_hash"]), r["record_ref"] or "", r["accuracy"] or "", r["timestamp"] or ""))
        for r in self.conn.execute("SELECT * FROM mass_override WHERE configuration_id=?", (config_id,)):
            m.overrides.setdefault(r["occurrence_uid"], []).append(Override(
                r["override_id"], r["occurrence_uid"], r["kind"], r["mass"], _a(r["cg_json"]), _a(r["inertia_json"]),
                r["frame"], r["source"], r["reason"] or "", r["approved_by"] or "", bool(r["confirmed_uniform"])))
        for r in self.conn.execute("SELECT json FROM allowance WHERE configuration_id=? ORDER BY id", (config_id,)):
            d = json.loads(r[0])
            for k in ("supersede_items", "supersede_occurrences", "effectivity"):
                d[k] = tuple(d.get(k) or ())
            m.allowances.append(Allowance(**d))
        return m

    # ---- snapshots ----------------------------------------------------------
    def save_snapshot(self, config_id: int, label: str, snap: dict) -> tuple[int, bool]:
        from .revision import snapshot_hash
        h = snapshot_hash(snap)
        with self.conn:
            cur = self.conn.execute("INSERT OR IGNORE INTO snapshot(configuration_id,label,created,content_hash,json) "
                                    "VALUES (?,?,?,?,?)", (config_id, label, now(), h, json.dumps(snap, default=str)))
            created = bool(cur.rowcount)
            self.audit("snapshot", f"{label} {h[:12]} {'new' if created else 'existing'}")
        sid = self.conn.execute("SELECT id FROM snapshot WHERE configuration_id=? AND content_hash=?",
                                (config_id, h)).fetchone()[0]
        return sid, created

    def snapshots(self, config_id: int | None = None) -> list[dict]:
        q = "SELECT s.id, s.label, s.created, s.content_hash, c.name AS config FROM snapshot s JOIN configuration c " \
            "ON c.id=s.configuration_id" + (" WHERE s.configuration_id=?" if config_id else "") + " ORDER BY s.id"
        return [dict(r) for r in self.conn.execute(q, (config_id,) if config_id else ())]

    def load_snapshot(self, sid: int) -> dict:
        return json.loads(self.conn.execute("SELECT json FROM snapshot WHERE id=?", (sid,)).fetchone()[0])

    # ---- checkpointed section job -------------------------------------------
    def run_section_job(self, config_id: int, result, scheme, batch_size: int = 200, stop_after: int | None = None,
                        policy=None, tol=None, classify=None, progress=None, should_stop=None):
        """Resumable partition job. Each batch commits atomically; completed contributions are
        recorded in partition_done so a re-run after interruption never duplicates fragments.
        Returns (SectionAnalysis | None, job_id).  None if stopped before completion."""
        from .analysis import FragmentCache, analyse_sections
        from .partition import Fragment, PartitionResult
        sh = scheme.definition_hash()
        self.save_scheme(self.project_of(config_id), scheme)
        contribs = [c for c in result.included() if c.mass is not None and c.props is not None]
        keys = {c.id: FragmentCache.key(c, scheme, "G" if c.geometry is not None else "A") for c in contribs}
        input_hash = FragmentCache.key.__qualname__ + str(len(keys))
        done_rows = {r["contribution_id"]: r for r in self.conn.execute(
            "SELECT * FROM partition_done WHERE configuration_id=? AND scheme_hash=? AND calc_version=?",
            (config_id, sh, CALC_VERSION)) if keys.get(r["contribution_id"]) == r["input_key"]}
        with self.conn:
            cur = self.conn.execute("INSERT INTO calc_job(configuration_id,kind,scheme_hash,calc_version,input_hash,"
                                    "status,total,done,started) VALUES (?,?,?,?,?,?,?,?,?)",
                                    (config_id, "sections", sh, CALC_VERSION, input_hash, "running", len(contribs),
                                     len(done_rows), now()))
            job = cur.lastrowid
        todo = [c for c in contribs if c.id not in done_rows]
        processed = 0
        cache = FragmentCache()
        for i in range(0, len(todo), batch_size):
            batch = todo[i:i + batch_size]
            sub = _SubResult(result, batch)
            part = analyse_sections(sub, scheme, policy, tol, cache=cache, classify=classify)
            with self.conn:     # one transaction per batch
                for cid, pr in part.partitions.items():
                    for f in pr.fragments:
                        self.conn.execute(
                            """INSERT OR IGNORE INTO section_fragment(configuration_id,contribution_id,region_id,
                            scheme_hash,calc_version,input_key,job_id,mass,cg_json,inertia_json,method,exact,
                            boundary_mass,discretization_error,outside) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (config_id, cid, f.region_id, sh, CALC_VERSION, keys[cid], job, f.props.mass,
                             _j(f.props.cg), _j(f.props.inertia), f.method, int(f.exact), f.boundary_mass,
                             f.discretization_error, int(f.outside)))
                    src = pr.source
                    self.conn.execute("INSERT OR REPLACE INTO partition_done VALUES (?,?,?,?,?,?,?,?)",
                                      (config_id, cid, sh, CALC_VERSION, keys[cid], pr.method,
                                       json.dumps([src.mass, src.cg.tolist(), src.inertia.tolist()]), pr.char_length))
                self.conn.execute("UPDATE calc_job SET done=done+? WHERE id=?", (len(batch), job))
            processed += len(batch)
            if progress is not None:
                progress(len(done_rows) + processed, len(contribs))
            if (stop_after is not None and processed >= stop_after) or (should_stop is not None and should_stop()):
                with self.conn:
                    self.conn.execute("UPDATE calc_job SET status='paused' WHERE id=?", (job,))
                return None, job
        # assemble from stored fragments (single source of truth)
        cache = FragmentCache()
        stored = {}
        for r in self.conn.execute("SELECT * FROM partition_done WHERE configuration_id=? AND scheme_hash=? AND "
                                   "calc_version=?", (config_id, sh, CALC_VERSION)):
            if keys.get(r["contribution_id"]) != r["input_key"]:
                continue
            m, cg, I = json.loads(r["source_json"])
            stored[r["contribution_id"]] = PartitionResult(r["contribution_id"], MassProps(m, cg, I), [], r["method"],
                                                           r["char_length"])
        for r in self.conn.execute("SELECT * FROM section_fragment WHERE configuration_id=? AND scheme_hash=? AND "
                                   "calc_version=?", (config_id, sh, CALC_VERSION)):
            pr = stored.get(r["contribution_id"])
            if pr is None or keys.get(r["contribution_id"]) != r["input_key"]:
                continue
            pr.fragments.append(Fragment(r["contribution_id"], r["region_id"],
                                         MassProps(r["mass"], _a(r["cg_json"]), _a(r["inertia_json"])), r["method"],
                                         bool(r["exact"]), r["boundary_mass"] or 0.0,
                                         r["discretization_error"] or 0.0, bool(r["outside"])))
        for c in contribs:
            if c.id in stored:
                cache.put(FragmentCache.key(c, scheme, "G" if c.geometry is not None else "A"), stored[c.id])
        analysis = analyse_sections(result, scheme, policy, tol, cache=cache, classify=classify)
        with self.conn:
            self.conn.execute("UPDATE calc_job SET status='completed', finished=?, metrics_json=? WHERE id=?",
                              (now(), json.dumps(analysis.stats), job))
            for i in analysis.issues:
                self.conn.execute("INSERT INTO validation_result(job_id,severity,code,message,object_type,object_id,"
                                  "value) VALUES (?,?,?,?,?,?,?)", (job, i.severity, i.code, i.message, i.object_type,
                                                                    i.object_id, i.value))
        return analysis, job

    def fragment_count(self, config_id: int) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM section_fragment WHERE configuration_id=?",
                                 (config_id,)).fetchone()[0]


class _SubResult:
    """Minimal RollupResult view over a subset of contributions (for batched jobs)."""

    def __init__(self, result, contribs):
        self._c = contribs
        self.ledger = contribs

    def included(self):
        return self._c

    def by_id(self):
        return {c.id: c for c in self._c}
