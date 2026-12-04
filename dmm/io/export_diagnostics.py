"""Diagnose a Teamcenter/Structure-Manager Excel or CSV export for the '8-level problem'.

Separates the possible causes:
  * Excel outline limitation: row outline levels saturate at 7 (Excel supports 8 outline
    levels, numbered 0..7) while the explicit Level column goes deeper -> structure data
    is complete, only the grouping display is limited.
  * Truncated export: rows of assembly type (or with child-count > 0) at the deepest level
    with no following child rows; a hard depth cut-off at a constant level;
    -> descendants were not exported (Structure Manager expansion / export settings).
  * No level column at all: hierarchy only in outline grouping -> depth > 8 is lost.
The report states evidence; it cannot recover data that was not exported.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from ..units import parse_number
from .tabular import Columns, norm

LEVEL_ALIASES = ("level", "seviye", "bl_level_starting_0", "lvl")
TYPE_ALIASES = ("node_type", "type", "object_type", "bl_item_object_type", "item_type")
CHILDREN_ALIASES = ("child_count", "bl_child_count", "children", "has_children", "bl_has_children")


def diagnose(path: str | Path) -> dict:
    path = Path(path)
    outline: list[int] = []
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path)          # not read-only: needs row_dimensions
        ws = wb.worksheets[0]
        rows = [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]
        outline = [int(ws.row_dimensions[i + 1].outlineLevel or 0) for i in range(len(rows))]
    else:
        from .tabular import read_table
        h, rr = read_table(path)
        rows = [h] + rr
        outline = [0] * len(rows)
    header = [str(x) for x in rows[0]]
    body = rows[1:]
    ol = outline[1:]
    cols = Columns(header, {"level": LEVEL_ALIASES, "type": TYPE_ALIASES, "children": CHILDREN_ALIASES})
    rep: dict = {"file": path.name, "rows": len(body), "findings": [], "conclusion": []}
    max_outline = max(ol) if ol else 0
    rep["max_outline_level"] = max_outline
    if not cols.has("level"):
        rep["has_level_column"] = False
        rep["findings"].append("No explicit level column: hierarchy exists only as Excel outline grouping, "
                               "which cannot exceed 8 levels (0..7). Deeper structure cannot be represented.")
        rep["conclusion"].append("Re-export with an explicit level / parent column (or PLM XML).")
        return rep
    rep["has_level_column"] = True
    levels = [parse_number(cols.get(r, "level")) for r in body]
    lv = [int(v) if v is not None else -1 for v in levels]
    rep["max_level"] = max(lv) if lv else 0
    rep["level_histogram"] = dict(sorted(Counter(lv).items()))
    if max_outline and rep["max_level"] > max_outline:
        deeper = sum(1 for a, b in zip(lv, ol) if a > b and a >= 7)
        rep["findings"].append(f"Explicit level column reaches {rep['max_level']} while outline grouping stops at "
                               f"{max_outline}: {deeper} rows are deeper than the outline can show. Structure data "
                               "is present; the limitation is Excel outline display only.")
    # leaf rows that look like assemblies (possible truncation)
    suspects = []
    for i, l in enumerate(lv):
        nxt = lv[i + 1] if i + 1 < len(lv) else -1
        is_leaf = nxt <= l
        t = norm(cols.get(body[i], "type", "")) if cols.has("type") else ""
        ch = cols.get(body[i], "children", "") if cols.has("children") else ""
        has_kids_flag = (str(ch).strip().lower() in ("true", "yes", "1") or (parse_number(ch) or 0) > 0)
        if is_leaf and ("assembly" in t or "assy" in t or has_kids_flag):
            suspects.append((i + 2, l))
    rep["leaf_assemblies"] = len(suspects)
    if suspects:
        at = Counter(l for _, l in suspects)
        rep["leaf_assembly_levels"] = dict(sorted(at.items()))
        rep["findings"].append(f"{len(suspects)} assembly rows have no child rows (first at row {suspects[0][0]}). "
                               "Descendants are missing from the export.")
        if len(at) == 1 and list(at)[0] == rep["max_level"]:
            rep["findings"].append(f"All childless assemblies sit at the deepest exported level {rep['max_level']}: "
                                   "consistent with an expansion/export depth cut-off (Structure Manager "
                                   "expansion level or export template), not with the Excel outline limit.")
    jumps = sum(1 for a, b in zip(lv, lv[1:]) if b > a + 1)
    if jumps:
        rep["findings"].append(f"{jumps} level jumps > 1 found: rows missing between parents and children.")
    if not rep["findings"]:
        rep["findings"].append("No truncation evidence found. (Absence of evidence is not proof of completeness: "
                               "compare occurrence counts with the PLM system where possible.)")
    rep["conclusion"].append("Import with an explicit level or parent column; the DMM importer has no depth limit.")
    if suspects or jumps:
        rep["conclusion"].append("Coverage is INCOMPLETE: re-export with all levels expanded, or attach the "
                                 "missing sub-exports under their parent occurrence (--attach-to).")
    return rep
