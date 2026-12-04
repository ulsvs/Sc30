"""Product-structure and mass-data model (independent of Teamcenter/Excel formats).

Distinguishes item definition, item revision, CAD dataset (=> definition key),
physical occurrence (uid), and non-physical nodes.  Occurrence uids are persistent
identifiers or configuration-scoped occurrence paths, never part numbers alone.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

import numpy as np

from .geometry.elements import GeometryModel
from .massprops import MassProps

# node types
ASSEMBLY, PART, PATTERN, REFERENCE, PHANTOM, GROUP = "assembly", "part", "pattern", "reference", "phantom", "group"
NODE_TYPES = (ASSEMBLY, PART, PATTERN, REFERENCE, PHANTOM, GROUP)
NONPHYSICAL = (REFERENCE,)

# installation status
INSTALLED, NOT_INSTALLED, PARTIAL, TEMPORARY, PLANNED, REMOVED, UNKNOWN = (
    "installed", "not_installed", "partially_installed", "temporary", "planned", "removed", "unknown")
INSTALL_STATUSES = (INSTALLED, NOT_INSTALLED, PARTIAL, TEMPORARY, PLANNED, REMOVED, UNKNOWN)
COUNTED_STATUSES = (INSTALLED, TEMPORARY, PARTIAL)

# data sources, default precedence (highest first) - configurable per project
SOURCES = ("measured", "approved", "cad", "supplier", "analytical", "estimate", "manual", "unknown")
DEFAULT_PRECEDENCE = list(SOURCES)
ESTIMATED_SOURCES = ("estimate", "manual", "unknown")


def def_key(item_id: str, revision: str, dataset_id: str = "") -> str:
    return f"{item_id}/{revision}" + (f"/{dataset_id}" if dataset_id else "")


@dataclass
class Occurrence:
    uid: str
    parent_uid: str | None
    item_id: str
    revision: str = ""
    name: str = ""
    node_type: str = PART
    quantity: int = 1
    transform: np.ndarray | None = None   # relative to parent, internal convention, metres
    dataset_id: str = ""
    install_status: str = INSTALLED
    install_fraction: float | None = None
    suppressed: bool = False
    effectivity: tuple[str, ...] = ()     # configuration tags; empty = all
    find_no: str = ""
    material: str = ""
    attributes: dict = field(default_factory=dict)
    source_ref: str = ""                   # import batch / file line for traceability
    transform_error: str = ""              # parse/validation message, if any

    @property
    def def_key(self) -> str:
        return def_key(self.item_id, self.revision, self.dataset_id)


@dataclass
class IntrinsicProps:
    """Mass properties of one component definition in its local coordinates.

    mass, cg and inertia carry independent source/maturity; any may be None (unknown).
    inertia is the canonical centroidal tensor in local axes (after convention conversion).
    """
    def_key: str
    source: str = "unknown"
    mass: float | None = None
    cg: np.ndarray | None = None
    inertia: np.ndarray | None = None
    mass_source: str = ""
    cg_source: str = ""
    inertia_source: str = ""
    maturity: str = ""
    material: str = ""
    density: float | None = None
    volume: float | None = None
    area: float | None = None
    body_type: str = ""
    mass_lower: float | None = None
    mass_upper: float | None = None
    geometry: GeometryModel | None = None
    record_ref: str = ""
    accuracy: str = ""
    timestamp: str = ""

    def __post_init__(self):
        self.mass_source = self.mass_source or self.source
        self.cg_source = self.cg_source or self.source
        self.inertia_source = self.inertia_source or self.source

    def content_hash(self) -> str:
        payload = {
            "m": self.mass, "cg": None if self.cg is None else np.round(self.cg, 12).tolist(),
            "I": None if self.inertia is None else np.round(self.inertia, 9).tolist(),
            "src": [self.mass_source, self.cg_source, self.inertia_source], "dens": self.density,
            "geo": None if self.geometry is None else self.geometry.content_hash(),
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:20]


def resolve_props(records: list[IntrinsicProps], precedence: list[str]) -> IntrinsicProps | None:
    """Field-wise precedence: mass, CG and inertia may come from different sources."""
    if not records:
        return None
    rank = {s: i for i, s in enumerate(precedence)}

    def best(field_name, src_name):
        cands = [r for r in records if getattr(r, field_name) is not None]
        if not cands:
            return None, ""
        r = min(cands, key=lambda r: rank.get(getattr(r, src_name), len(rank)))
        return getattr(r, field_name), getattr(r, src_name)

    m, ms = best("mass", "mass_source")
    c, cs = best("cg", "cg_source")
    i, is_ = best("inertia", "inertia_source")
    geo_recs = [r for r in records if r.geometry is not None]
    base = min(records, key=lambda r: rank.get(r.mass_source, len(rank)))
    out = IntrinsicProps(base.def_key, base.source, m, c, i, ms, cs, is_, base.maturity, base.material,
                         base.density, base.volume, base.area, base.body_type, base.mass_lower, base.mass_upper,
                         geo_recs[0].geometry if geo_recs else None, base.record_ref, base.accuracy, base.timestamp)
    # Inertia is only consistent with the CG it was computed about: if CG and inertia come
    # from different sources the inertia stays (it is centroidal), but we note it.
    return out


@dataclass
class Override:
    """Engineering override on an occurrence.

    kind:
      atomic     approved assembly/part values replace the whole subtree (children not summed)
      scale      uniform density scaling of the existing distribution (engineer-confirmed)
      add        additional concentrated/separately modelled mass (props must be located)
      mass_only  new total mass, distribution of the difference unknown (reported unresolved)
    frame: 'ship' (global) or 'local' (occurrence coordinates) for supplied CG/inertia.
    """
    id: str
    occurrence_uid: str
    kind: str
    mass: float
    cg: np.ndarray | None = None
    inertia: np.ndarray | None = None
    frame: str = "ship"
    source: str = "approved"
    reason: str = ""
    approved_by: str = ""
    confirmed_uniform: bool = False


@dataclass
class Allowance:
    """Estimated contribution (fasteners, paint, harnesses, weld, fluids, ...).

    method: manual | linear | area | volume | count | percent
    params: e.g. {'length': .., 'linear_density': ..} / {'area':.., 'dft':.., 'density':..}
            / {'volume':.., 'density':..} / {'count':.., 'unit_mass':..}
            / {'percent':.., 'of_category': 'perspective:category' or '*'}
    distribution: none | point | path | box | surfaces  (with geometry params)
    supersede_items / supersede_occurrences: when any of these is physically counted,
            the allowance is excluded (replacement without double counting).
    """
    id: str
    name: str
    category: str
    method: str
    params: dict = field(default_factory=dict)
    mass_lower: float | None = None
    mass_upper: float | None = None
    distribution: str = "none"
    dist_params: dict = field(default_factory=dict)
    supersede_items: tuple[str, ...] = ()
    supersede_occurrences: tuple[str, ...] = ()
    parent_uid: str | None = None
    effectivity: tuple[str, ...] = ()
    source: str = "estimate"

    def nominal_mass(self, percent_base: float | None = None) -> float | None:
        p = self.params
        if self.method == "manual":
            return p.get("mass")
        if self.method == "linear":
            return p["length"] * p["linear_density"]
        if self.method == "area":
            return p["area"] * p["dft"] * p["density"]
        if self.method == "volume":
            return p["volume"] * p["density"]
        if self.method == "count":
            return p["count"] * p["unit_mass"]
        if self.method == "percent":
            return None if percent_base is None else percent_base * p["percent"] / 100.0
        raise ValueError(f"unknown allowance method {self.method}")


@dataclass
class Configuration:
    name: str = "design"
    tags: tuple[str, ...] = ()                  # effectivity tags active in this configuration
    install_status: dict = field(default_factory=dict)    # uid -> status override (as-built / pre-launch)
    include_temporary: bool = True
    root_is_ship_frame: bool = True             # root occurrence transform None => ship frame (assumption A-03)


@dataclass
class ProductModel:
    occurrences: dict[str, Occurrence] = field(default_factory=dict)
    children: dict[str | None, list[str]] = field(default_factory=dict)
    props: dict[str, list[IntrinsicProps]] = field(default_factory=dict)    # def_key -> records
    overrides: dict[str, list[Override]] = field(default_factory=dict)      # uid -> overrides
    allowances: list[Allowance] = field(default_factory=list)
    precedence: list[str] = field(default_factory=lambda: list(DEFAULT_PRECEDENCE))
    issues: list = field(default_factory=list)                              # import-time issues

    def add(self, occ: Occurrence) -> None:
        if occ.uid in self.occurrences:
            raise KeyError(f"duplicate occurrence uid {occ.uid}")
        self.occurrences[occ.uid] = occ
        self.children.setdefault(occ.parent_uid, []).append(occ.uid)

    def add_props(self, p: IntrinsicProps) -> None:
        recs = self.props.setdefault(p.def_key, [])
        h = p.content_hash()
        if any(r.content_hash() == h and r.source == p.source for r in recs):
            return   # idempotent: identical record already present
        recs.append(p)

    def roots(self) -> list[str]:
        return list(self.children.get(None, []))

    def kids(self, uid: str) -> list[str]:
        return self.children.get(uid, [])

    def ancestors(self, uid: str) -> list[str]:
        out = []
        p = self.occurrences[uid].parent_uid
        seen = set()
        while p is not None:
            if p in seen:
                raise ValueError(f"circular parent chain at {p}")
            seen.add(p)
            out.append(p)
            p = self.occurrences[p].parent_uid if p in self.occurrences else None
        return out

    def path(self, uid: str) -> str:
        chain = [uid] + self.ancestors(uid)
        return " / ".join(self.occurrences[u].item_id for u in reversed(chain) if u in self.occurrences)

    def depth(self, uid: str) -> int:
        return len(self.ancestors(uid))

    def iter_subtree(self, uid: str):
        """Iterative pre-order traversal (no recursion limit)."""
        stack = [uid]
        while stack:
            u = stack.pop()
            yield u
            stack.extend(reversed(self.kids(u)))

    def resolved_props(self, key: str) -> IntrinsicProps | None:
        return resolve_props(self.props.get(key, []), self.precedence)

    def find(self, text: str, limit: int = 200) -> list[str]:
        t = text.lower()
        out = []
        for u, o in self.occurrences.items():
            if t in o.item_id.lower() or t in o.name.lower() or t in o.revision.lower() or t in u.lower():
                out.append(u)
                if len(out) >= limit:
                    break
        return out
