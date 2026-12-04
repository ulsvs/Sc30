"""Level 2: reuse of the company's EXISTING mass-property macros.

This module does not call NX Open or CATIA Automation directly (those APIs cannot be
verified here).  It (1) runs an engineer-configured command template per dataset in
authorised batch mode, strictly sequentially (no concurrent CAD sessions), and (2)
parses the macro's output file through an explicit column/unit/convention mapping.

Example mapping (TOML/JSON), to be filled in after inspecting real macro output:
  {"format": "csv", "columns": {"item_id": "PartNo", "mass": "Mass", ...},
   "mass_unit": "kg", "length_unit": "mm", "inertia_unit": "kg*mm^2",
   "inertia_convention": "<must be verified per CAD system>", "inertia_reference": "centroid"}
The convention has no default: NX and CATIA reports must each be checked against a
known asymmetric test body (see docs/06_integration.md, procedure P-3).
"""

from __future__ import annotations

import csv
import shlex
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..io.massprops_io import load_massprops
from ..massprops import CONVENTIONS


@dataclass
class MacroMapping:
    columns: dict
    mass_unit: str
    length_unit: str
    inertia_unit: str
    inertia_convention: str
    inertia_reference: str
    source: str = "cad"
    delimiter: str = ","

    def validate(self) -> list[str]:
        errs = []
        if self.inertia_convention not in CONVENTIONS:
            errs.append(f"inertia_convention must be verified and set to one of {CONVENTIONS}")
        if self.inertia_reference not in ("centroid", "origin"):
            errs.append("inertia_reference must be 'centroid' or 'origin'")
        return errs


def normalise_macro_output(raw_csv: Path, mapping: MacroMapping, out_csv: Path) -> Path:
    """Rename macro columns to the DMM mass-properties format and add declared units."""
    errs = mapping.validate()
    if errs:
        raise ValueError("; ".join(errs))
    inv = {v: k for k, v in mapping.columns.items()}
    with open(raw_csv, newline="", encoding="utf-8-sig") as f, open(out_csv, "w", newline="", encoding="utf-8") as g:
        r = csv.DictReader(f, delimiter=mapping.delimiter)
        fields = [inv.get(h, h) for h in r.fieldnames] + ["mass_unit", "length_unit", "inertia_unit",
                                                          "inertia_convention", "inertia_reference", "source"]
        w = csv.DictWriter(g, fields)
        w.writeheader()
        for row in r:
            d = {inv.get(k, k): v for k, v in row.items()}
            d.update(mass_unit=mapping.mass_unit, length_unit=mapping.length_unit, inertia_unit=mapping.inertia_unit,
                     inertia_convention=mapping.inertia_convention, inertia_reference=mapping.inertia_reference,
                     source=mapping.source)
            w.writerow(d)
    return out_csv


@dataclass
class BatchRunner:
    """Run an existing macro per dataset: command template uses {dataset} and {output}."""
    command_template: str
    timeout_s: float = 1800.0
    log: list = field(default_factory=list)

    def run(self, datasets: list[str], workdir: Path) -> list[Path]:
        outs = []
        for ds in datasets:                       # sequential: CAD sessions are not assumed thread-safe
            out = Path(workdir) / f"{abs(hash(ds))}.csv"
            cmd = shlex.split(self.command_template.format(dataset=ds, output=str(out)))
            t = time.perf_counter()
            try:
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout_s)
                ok = p.returncode == 0 and out.exists()
                self.log.append({"dataset": ds, "ok": ok, "rc": p.returncode, "s": time.perf_counter() - t,
                                 "stderr": p.stderr[-2000:]})
                if ok:
                    outs.append(out)
            except (OSError, subprocess.TimeoutExpired) as e:   # failed component never stops the batch
                self.log.append({"dataset": ds, "ok": False, "error": repr(e)})
        return outs


class MacroMassPropsSource:
    name = "cad-macro"

    def __init__(self, runner: BatchRunner, mapping: MacroMapping):
        self.runner, self.mapping = runner, mapping
        self.issues = []

    def fetch(self, datasets):
        recs = []
        with tempfile.TemporaryDirectory() as td:
            for raw in self.runner.run(list(datasets), Path(td)):
                norm = normalise_macro_output(raw, self.mapping, raw.with_suffix(".dmm.csv"))
                r, iss, _ = load_massprops(norm, self.mapping.source)
                recs += r
                self.issues += iss
        return recs
