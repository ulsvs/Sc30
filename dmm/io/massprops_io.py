"""CAD / supplier / measured mass-properties tables -> IntrinsicProps.

Every value is converted with explicitly declared units. Inertia requires a declared
sign convention ('tensor' or 'product') whenever products of inertia are non-zero,
and a declared reference ('centroid', 'origin' = part origin, or 'point' with ref_x..z).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ..issues import ERROR, INFO, WARNING, Issue
from ..massprops import CONVENTIONS, centroidal_from_reference, check_tensor, tensor_from_components
from ..model import SOURCES, IntrinsicProps, def_key
from ..units import UnitError, density_factor, inertia_factor, length_factor, mass_factor, parse_number
from .tabular import Columns, read_table

ALIASES = {
    "item_id": ("item", "part_number"), "revision": ("rev",), "dataset_id": ("dataset",),
    "source": ("data_source",), "mass": ("weight", "agirlik", "ağırlık"), "mass_unit": (),
    "cg_x": ("cogx", "xcg"), "cg_y": ("cogy", "ycg"), "cg_z": ("cogz", "zcg"), "length_unit": (),
    "ixx": (), "iyy": (), "izz": (), "ixy": (), "ixz": (), "iyz": (), "inertia_unit": (),
    "inertia_convention": ("sign_convention",), "inertia_reference": ("inertia_ref",),
    "ref_x": (), "ref_y": (), "ref_z": (),
    "mass_source": (), "cg_source": (), "inertia_source": (), "maturity": (),
    "density": (), "density_unit": (), "volume": (), "volume_unit": (), "area": (), "material": (),
    "body_type": (), "mass_lower": (), "mass_upper": (), "geometry_ref": (), "accuracy": (), "timestamp": (),
}


def load_massprops(path: str | Path, default_source: str = "cad", sheet: str | None = None
                   ) -> tuple[list[IntrinsicProps], list[Issue], dict[str, str]]:
    """Return (records, issues, {def_key: geometry_ref})."""
    header, rows = read_table(path, sheet)
    cols = Columns(header, ALIASES)
    src = Path(path).name
    out, issues, georefs = [], [], {}
    for ln, row in enumerate(rows, start=2):
        line = f"{src}:{ln}"
        item = str(cols.get(row, "item_id")).strip()
        if not item:
            continue
        key = def_key(item, str(cols.get(row, "revision")).strip(), str(cols.get(row, "dataset_id")).strip())
        source = str(cols.get(row, "source", default_source)).strip().lower()
        if source not in SOURCES:
            issues.append(Issue(WARNING, "IMPORT", f"{line}: unknown source '{source}' -> 'unknown'", "definition", key))
            source = "unknown"
        try:
            mf = mass_factor(str(cols.get(row, "mass_unit", "kg")))
            lf = length_factor(str(cols.get(row, "length_unit", "mm")))
            ifac = inertia_factor(str(cols.get(row, "inertia_unit", "kg*mm^2")))
        except UnitError as e:
            issues.append(Issue(ERROR, "IMPORT", f"{line}: {e}", "definition", key))
            continue
        m = parse_number(cols.get(row, "mass"))
        mass = None if m is None else m * mf
        if mass is not None and mass < 0:
            issues.append(Issue(ERROR, "IMPORT", f"{line}: negative mass", "definition", key))
            mass = None
        cgv = [parse_number(cols.get(row, k)) for k in ("cg_x", "cg_y", "cg_z")]
        cg = np.array(cgv) * lf if all(v is not None for v in cgv) else None
        comps = [parse_number(cols.get(row, k)) for k in ("ixx", "iyy", "izz", "ixy", "ixz", "iyz")]
        inertia = None
        if all(v is not None for v in comps[:3]):
            prods = [v or 0.0 for v in comps[3:]]
            conv = str(cols.get(row, "inertia_convention", "")).strip().lower()
            if any(prods) and conv not in CONVENTIONS:
                issues.append(Issue(ERROR, "MISSING_INERTIA", f"{line}: products of inertia present but sign "
                                    f"convention '{conv}' not declared (tensor|product); inertia rejected",
                                    "definition", key))
            else:
                I = tensor_from_components(*[v * ifac for v in comps[:3]], *[v * ifac for v in prods],
                                           conv or "tensor")
                ref = str(cols.get(row, "inertia_reference", "")).strip().lower()
                if ref in ("centroid", "cg", "centroidal"):
                    inertia = I
                elif ref in ("origin", "part_origin") and mass is not None and cg is not None:
                    inertia = centroidal_from_reference(I, mass, cg, np.zeros(3))
                elif ref == "point" and mass is not None and cg is not None:
                    rp = [parse_number(cols.get(row, k)) for k in ("ref_x", "ref_y", "ref_z")]
                    if any(v is None for v in rp):
                        issues.append(Issue(ERROR, "MISSING_INERTIA", f"{line}: reference point incomplete",
                                            "definition", key))
                    else:
                        inertia = centroidal_from_reference(I, mass, cg, np.array(rp) * lf)
                else:
                    issues.append(Issue(ERROR, "MISSING_INERTIA", f"{line}: inertia reference point unknown "
                                        f"('{ref}'); inertia flagged incomplete", "definition", key))
                if inertia is not None:
                    chk = check_tensor(inertia)
                    if not chk.ok:
                        issues.append(Issue(ERROR, "TENSOR", f"{line}: {chk.message}", "definition", key))
        dens = parse_number(cols.get(row, "density"))
        if dens is not None:
            try:
                dens *= density_factor(str(cols.get(row, "density_unit", "kg/m^3")))
            except UnitError as e:
                issues.append(Issue(ERROR, "IMPORT", f"{line}: {e}", "definition", key))
                dens = None
        vol = parse_number(cols.get(row, "volume"))
        if vol is not None:
            vol *= length_factor(str(cols.get(row, "volume_unit", "m")).rstrip("^3").rstrip("3")) ** 3
        lo, hi = parse_number(cols.get(row, "mass_lower")), parse_number(cols.get(row, "mass_upper"))
        rec = IntrinsicProps(
            key, source, mass, cg, inertia,
            str(cols.get(row, "mass_source", "")).strip().lower(),
            str(cols.get(row, "cg_source", "")).strip().lower(),
            str(cols.get(row, "inertia_source", "")).strip().lower(),
            str(cols.get(row, "maturity", "")).strip(), str(cols.get(row, "material", "")).strip(), dens, vol,
            parse_number(cols.get(row, "area")), str(cols.get(row, "body_type", "")).strip(),
            None if lo is None else lo * mf, None if hi is None else hi * mf, None, line,
            str(cols.get(row, "accuracy", "")), str(cols.get(row, "timestamp", "")))
        if mass is None:
            issues.append(Issue(WARNING, "MISSING_MASS", f"{line}: no mass value (kept as unknown)", "definition", key))
        if (rec.body_type in ("solid", "") and dens is None and mass is None):
            issues.append(Issue(WARNING, "GEOMETRY", f"{line}: neither mass nor density", "definition", key))
        g = str(cols.get(row, "geometry_ref", "")).strip()
        if g:
            georefs[key] = g
        out.append(rec)
    issues.append(Issue(INFO, "IMPORT", f"{src}: {len(out)} mass-property records", "import", src))
    return out, issues, georefs
