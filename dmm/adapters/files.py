"""Level 1: standalone file-based sources."""

from __future__ import annotations

from ..io.bom import load_bom
from ..io.geometry_io import load_geometry
from ..io.massprops_io import load_massprops


class BomFileSource:
    name = "bom-file"
    integration_level = 1

    def __init__(self, path, **opts):
        self.path, self.opts = path, opts
        self.issues = []

    def fetch(self, selector: str = ""):
        res = load_bom(self.path, **self.opts)
        self.issues = res.issues
        if not selector:
            return res.occurrences
        keep = {selector}
        out = []
        for o in res.occurrences:          # file order is parent-before-child for both layouts
            if o.uid in keep or o.parent_uid in keep:
                keep.add(o.uid)
                out.append(o)
        return out


class MassPropsFileSource:
    name = "massprops-file"

    def __init__(self, path, geometry_path=None, default_source="cad"):
        self.path, self.geometry_path, self.default_source = path, geometry_path, default_source
        self.issues = []

    def fetch(self, def_keys=None):
        recs, self.issues, georefs = load_massprops(self.path, self.default_source)
        if self.geometry_path:
            geoms = load_geometry(self.geometry_path)
            for r in recs:
                if georefs.get(r.def_key) in geoms:
                    r.geometry = geoms[georefs[r.def_key]]
        if def_keys is not None:
            ks = set(def_keys)
            recs = [r for r in recs if r.def_key in ks]
        return recs
