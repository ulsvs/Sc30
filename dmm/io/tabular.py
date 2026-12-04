"""Read CSV / TSV / XLSX tables into (header, rows) with tolerant encodings and delimiters."""

from __future__ import annotations

import csv
import hashlib
from pathlib import Path


def file_hash(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_table(path: str | Path, sheet: str | None = None) -> tuple[list[str], list[list]]:
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows = [["" if v is None else v for v in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
    else:
        raw = path.read_bytes()
        text = None
        for enc in ("utf-8-sig", "cp1254", "latin-1"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        try:
            dialect = csv.Sniffer().sniff("\n".join(lines[:20]), delimiters=";,\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(lines, dialect))
    rows = [r for r in rows if any(str(v).strip() for v in r)]
    if not rows:
        raise ValueError(f"{path}: empty table")
    return [str(h).strip() for h in rows[0]], rows[1:]


def norm(s) -> str:
    return str(s).strip().casefold().replace("ı", "i").replace("i̇", "i").replace(" ", "_").replace("-", "_")


class Columns:
    """Case/locale-insensitive column lookup with aliases."""

    def __init__(self, header: list[str], aliases: dict[str, tuple[str, ...]]):
        self.header = header
        h = [norm(x) for x in header]
        self.idx: dict[str, int] = {}
        for key, names in aliases.items():
            for n in (key,) + tuple(names):
                if norm(n) in h:
                    self.idx[key] = h.index(norm(n))
                    break
        known = set(self.idx.values())
        self.extra = {header[i]: i for i in range(len(header)) if i not in known}

    def has(self, key) -> bool:
        return key in self.idx

    def get(self, row, key, default=""):
        i = self.idx.get(key)
        if i is None or i >= len(row):
            return default
        v = row[i]
        return default if v is None or str(v).strip() == "" else v
