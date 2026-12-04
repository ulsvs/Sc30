"""Structured BOM import without depth limits.

Two layouts are accepted:
  relational  explicit occurrence_id / parent_occurrence_id columns (preferred)
  indented    a Level column (Teamcenter Structure Manager export); any depth is accepted,
              parent links are reconstructed with a stack, and configuration-scoped
              path identifiers are generated unless an occurrence-id column is present.

Excel outline grouping is never read for structure (it is limited to 8 levels).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .. import transforms as tfm
from ..issues import ERROR, INFO, WARNING, Issue
from ..model import NODE_TYPES, PART, Occurrence
from ..units import length_factor, parse_number
from .tabular import Columns, read_table

ALIASES = {
    "occurrence_id": ("occurrence_uid", "occ_id", "abs_occurrence_id", "bl_occurrence_uid"),
    "parent_occurrence_id": ("parent_id", "parent_uid", "parent_occurrence_uid"),
    "level": ("seviye", "bl_level_starting_0", "lvl"),
    "item_id": ("item", "part_number", "bl_item_item_id", "item id"),
    "revision": ("rev", "revizyon", "bl_rev_item_revision_id", "item_revision_id"),
    "name": ("isim", "description", "bl_rev_object_name", "object_name"),
    "node_type": ("type", "occurrence_type"),
    "quantity": ("qty", "adet", "bl_quantity", "pack_count"),
    "transform": ("donusum", "dönüşüm", "bl_plmxml_occ_xform", "matrix"),
    "transform_layout": ("layout",),
    "length_unit": ("unit", "position_unit"),
    "x": ("pos_x", "tx"), "y": ("pos_y", "ty"), "z": ("pos_z", "tz"),
    "dataset_id": ("dataset", "cad_dataset"),
    "install_status": ("installation_status", "status"),
    "install_fraction": ("installed_fraction",),
    "suppressed": (),
    "effectivity": ("configuration", "config_tags"),
    "find_no": ("bl_sequence_no", "sequence"),
    "material": (),
    "system": ("sistem",),
}
ROT = [f"r{i}{j}" for i in (1, 2, 3) for j in (1, 2, 3)]


@dataclass
class BomImport:
    occurrences: list[Occurrence]
    issues: list[Issue] = field(default_factory=list)
    layout: str = ""
    max_depth: int = 0


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y", "x", "evet")


def _transform(cols: Columns, row, default_layout: str, default_unit: str, line: str, issues) -> tuple:
    unit = str(cols.get(row, "length_unit", default_unit)).strip() or default_unit
    lf = length_factor(unit)
    raw = str(cols.get(row, "transform", "")).strip()
    if raw:
        vals = [parse_number(v) for v in raw.replace(";", " ").replace(",", " ").split()]
        if len(vals) != 16 or any(v is None for v in vals):
            return None, f"{line}: transform must have 16 numbers"
        layout = str(cols.get(row, "transform_layout", default_layout)).strip() or default_layout
        try:
            return tfm.from_16(vals, layout, lf), ""
        except ValueError as e:
            return None, f"{line}: {e}"
    xyz = [parse_number(cols.get(row, k, "")) for k in ("x", "y", "z")]
    if all(v is not None for v in xyz):
        R = np.eye(3)
        if all(cols.has(k) for k in ROT):
            rv = [parse_number(cols.get(row, k, "")) for k in ROT]
            if any(v is None for v in rv):
                return None, f"{line}: incomplete rotation r11..r33"
            R = np.array(rv, float).reshape(3, 3)
        return tfm.from_rt(R, np.array(xyz) * lf), ""
    return None, ""


def load_bom(path: str | Path, *, default_layout: str = "column_vector", default_unit: str = "mm",
             uid_prefix: str = "", attach_to: str | None = None, sheet: str | None = None) -> BomImport:
    header, rows = read_table(path, sheet)
    cols = Columns(header, ALIASES)
    issues: list[Issue] = []
    if not cols.has("item_id"):
        raise ValueError(f"{path}: no item_id column; header={header}")
    relational = cols.has("occurrence_id") and cols.has("parent_occurrence_id")
    if not relational and not cols.has("level"):
        raise ValueError(f"{path}: needs either occurrence_id+parent_occurrence_id or a level column")
    src = Path(path).name
    occs: list[Occurrence] = []
    stack: list[tuple[int, str]] = []
    sibling_count: dict[tuple[str | None, str], int] = {}
    max_depth = 0
    for ln, row in enumerate(rows, start=2):
        line = f"{src}:{ln}"
        item = str(cols.get(row, "item_id")).strip()
        if not item:
            issues.append(Issue(ERROR, "IMPORT", f"{line}: empty item id", "import", line))
            continue
        rev = str(cols.get(row, "revision")).strip()
        find = str(cols.get(row, "find_no")).strip()
        if relational:
            uid = uid_prefix + str(cols.get(row, "occurrence_id")).strip()
            p = str(cols.get(row, "parent_occurrence_id")).strip()
            parent = (uid_prefix + p) if p else attach_to
        else:
            lv = parse_number(cols.get(row, "level"))
            if lv is None:
                issues.append(Issue(ERROR, "IMPORT", f"{line}: unreadable level", "import", line))
                continue
            lv = int(lv)
            while stack and stack[-1][0] >= lv:
                stack.pop()
            if stack and lv != stack[-1][0] + 1:
                issues.append(Issue(ERROR, "IMPORT", f"{line}: level jumps from {stack[-1][0]} to {lv} "
                                    "(missing intermediate rows?)", "import", line))
            if not stack and occs and lv != 0 and attach_to is None:
                issues.append(Issue(ERROR, "IMPORT", f"{line}: level {lv} row without parent", "import", line))
            parent = stack[-1][1] if stack else attach_to
            given = str(cols.get(row, "occurrence_id")).strip() if cols.has("occurrence_id") else ""
            if given:
                uid = uid_prefix + given
            else:
                base = f"{item}[{find}]" if find else item
                k = (parent, base)
                sibling_count[k] = sibling_count.get(k, 0) + 1
                seg = base if sibling_count[k] == 1 else f"{base}#{sibling_count[k]}"
                uid = (parent + "/" + seg) if parent else (uid_prefix + seg)
            stack.append((lv, uid))
            max_depth = max(max_depth, lv)
        T, err = _transform(cols, row, default_layout, default_unit, line, issues)
        nt = str(cols.get(row, "node_type", PART)).strip().lower() or PART
        if nt not in NODE_TYPES:
            issues.append(Issue(WARNING, "IMPORT", f"{line}: unknown node type '{nt}', treated as part", "import", line))
            nt = PART
        q = parse_number(cols.get(row, "quantity", 1))
        qty = 1 if q is None else q
        if qty != int(qty) or qty < 0:
            issues.append(Issue(ERROR, "IMPORT", f"{line}: non-integer quantity {qty} (use mass/length based "
                                "allowance for bulk materials)", "import", line))
            qty = 1
        attrs = {h: row[i] for h, i in cols.extra.items() if i < len(row) and str(row[i]).strip() != ""}
        if cols.has("system"):
            attrs["system"] = str(cols.get(row, "system"))
        eff = str(cols.get(row, "effectivity", "")).strip()
        frac = parse_number(cols.get(row, "install_fraction", ""))
        o = Occurrence(uid, parent, item, rev, str(cols.get(row, "name")).strip(), nt, int(qty), T,
                       str(cols.get(row, "dataset_id")).strip(),
                       str(cols.get(row, "install_status", "installed")).strip().lower() or "installed",
                       frac, _bool(cols.get(row, "suppressed", "")),
                       tuple(t.strip() for t in eff.replace(",", ";").split(";") if t.strip()), find,
                       str(cols.get(row, "material")).strip(), attrs, line, err)
        if err:
            issues.append(Issue(ERROR, "INVALID_TRANSFORM", err, "occurrence", uid))
        elif T is not None:
            chk = tfm.check(T)
            if not chk.ok:
                issues.append(Issue(ERROR, "INVALID_TRANSFORM", f"{line}: {chk.message}", "occurrence", uid))
                o.transform_error = chk.message
                o.transform = None
        occs.append(o)
    if relational:
        depth = _depths(occs, issues)
        max_depth = max(depth.values(), default=0)
    issues.append(Issue(INFO, "IMPORT", f"{src}: {len(occs)} rows, layout {'relational' if relational else 'indented'}, "
                        f"max depth {max_depth}", "import", src))
    return BomImport(occs, issues, "relational" if relational else "indented", max_depth)


def _depths(occs: list[Occurrence], issues: list[Issue]) -> dict[str, int]:
    parent = {o.uid: o.parent_uid for o in occs}
    depth: dict[str, int] = {}
    for u in parent:
        chain = []
        x = u
        seen = set()
        while x is not None and x not in depth:
            if x in seen:
                issues.append(Issue(ERROR, "CIRCULAR", f"circular reference involving {x}", "occurrence", x))
                for y in chain:
                    depth[y] = -1
                break
            seen.add(x)
            chain.append(x)
            x = parent.get(x)
        base = depth.get(x, -1) if x is not None else -1
        for y in reversed(chain):
            if y in depth:
                continue
            base += 1
            depth[y] = base
    return depth
