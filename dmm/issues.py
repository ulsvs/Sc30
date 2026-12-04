"""Data-quality / validation issue records (navigable to the source object)."""

from __future__ import annotations

from dataclasses import asdict, dataclass

ERROR, WARNING, INFO = "error", "warning", "info"


@dataclass
class Issue:
    severity: str
    code: str
    message: str
    object_type: str = ""      # occurrence | definition | fragment | section | allowance | import | scheme
    object_id: str = ""
    value: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


# Issue code catalogue (documented in docs/04_methodology.md)
CODES = {
    "MISSING_MASS": "physical component without any mass value (never assumed zero)",
    "MISSING_CG": "mass known but CG unknown: excluded from CG/inertia, reported unlocated",
    "MISSING_INERTIA": "intrinsic inertia unknown: treated as point mass (lower bound) and flagged",
    "MISSING_TRANSFORM": "occurrence transformation missing: location unknown",
    "INVALID_TRANSFORM": "scaling/shear/non-finite transformation: location unknown",
    "MIRRORED": "reflection transform used (mirrored occurrence)",
    "QTY_NO_INSTANCES": "quantity > 1 without individual instance placements",
    "SELECTION_OVERLAP": "selected node is a descendant of another selected node (counted once)",
    "ASSEMBLY_PROPS_IGNORED": "assembly-level properties not summed because children carry mass",
    "OVERRIDE_ATOMIC": "assembly treated as atomic mass object; children superseded",
    "OVERRIDE_UNRESOLVED": "mass override with unknown spatial distribution",
    "ALLOWANCE_SUPERSEDED": "estimated allowance replaced by counted physical data",
    "INSTALL_UNKNOWN": "installation status unknown: mass not counted as known",
    "PARTIAL_NO_FRACTION": "partially installed without an installed fraction",
    "SAME_LOCATION": "identical definition at identical placement: review for duplicate modelling",
    "CIRCULAR": "circular parent-child reference",
    "ORPHAN": "parent occurrence not found",
    "TENSOR": "inertia tensor fails physical checks",
    "GEOMETRY": "geometry invalid / missing density / thickness",
    "GEOMETRY_MASS_MISMATCH": "geometry-integrated mass differs from component mass",
    "GEOMETRY_FAILURE": "geometric clipping failed; Mode A fallback flagged approximate",
    "RECON": "fragment reconciliation outside tolerance",
    "UNALLOCATED": "mass outside all sections",
    "SEC": "invalid section scheme",
    "MIXED_REVISION": "same occurrence imported with different revisions",
    "MODE_A": "section allocation by CG (approximate)",
}
