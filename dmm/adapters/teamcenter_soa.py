"""Level 3 (read-only): product structure via Teamcenter SOA JSON-REST.

Reuses the client already in this repository (tc_rev_compare.teamcenter), which uses
Core-2011-06-Session/login, Core-2006-03-DataManagement/getProperties,
Cad-2007-01-StructureManagement/createBOMWindows, Cad-2008-06-StructureManagement/
expandPSAllLevels and closeBOMWindows.  expandPSAllLevels expands all levels, so no
depth limit applies on this path.  Requires authorised access; NOT tested against a
live server from this development environment.

Transforms: tc_rev_compare stores PLMXML row-vector matrices with translation in mm
(after its own position_factor); they are converted here to the DMM convention.
Occurrence uids are configuration-scoped paths (item[find_no]#n) because BOM-line uids
are session objects; if a persistent occurrence property is available (e.g. an absolute
occurrence id exposed by the site's BMIDE), map it via `uid_property`.
"""

from __future__ import annotations

import numpy as np

from ..model import ASSEMBLY, PART, Occurrence
from ..transforms import from_16


def bomnode_to_occurrences(root, uid_property: str | None = None, position_unit_factor: float = 1e-3):
    """Convert a tc_rev_compare BomNode tree (iterative) into DMM occurrences."""
    out: list[Occurrence] = []
    stack = [(root, None)]
    counts: dict = {}
    while stack:
        node, parent_uid = stack.pop()
        base = f"{node.item_id}[{node.find_no}]" if node.find_no else node.item_id
        k = (parent_uid, base)
        counts[k] = counts.get(k, 0) + 1
        seg = base if counts[k] == 1 else f"{base}#{counts[k]}"
        uid = (node.extra or {}).get(uid_property) if uid_property else None
        uid = uid or (f"{parent_uid}/{seg}" if parent_uid else seg)
        T = None
        if node.transform is not None:
            T = from_16(node.transform, "row_vector", position_unit_factor)
        q = node.count if node.count and node.count == int(node.count) else 1
        attrs = dict(node.extra or {})
        if node.weight is not None:
            attrs["tc_weight_kg"] = node.weight
        out.append(Occurrence(uid, parent_uid, node.item_id, node.revision, node.name,
                              ASSEMBLY if node.children else PART, int(q), T, find_no=node.find_no,
                              attributes=attrs, source_ref="teamcenter-soa"))
        for c in reversed(node.children):
            stack.append((c, uid))
    return out


class TeamcenterStructureSource:
    name = "teamcenter-soa"
    integration_level = 3

    def __init__(self, cfg, user: str, password: str, rule_name: str = "", uid_property: str | None = None):
        from tc_rev_compare.teamcenter import TeamcenterClient   # existing, read-only client
        self.client = TeamcenterClient(cfg)
        self.cfg, self.user, self.password = cfg, user, password
        self.rule_name, self.uid_property = rule_name, uid_property

    def fetch(self, selector: str):
        """selector = 'ITEM_ID/REV'."""
        item_id, rev_id = selector.split("/", 1)
        self.client.login(self.user, self.password, self.cfg.tc_group, self.cfg.tc_role)
        try:
            item = self.client.find_item(item_id)
            rev = next(r for r in self.client.revisions(item) if r.rev_id == rev_id)
            rule = self.client.revision_rule(self.rule_name)
            extra = [self.uid_property] if self.uid_property else None
            root = self.client.load_bom(item, rev.ref, rule, extra_props=extra)
        finally:
            self.client.logout()
        return bomnode_to_occurrences(root, self.uid_property)


def tc_weight_as_props(occs):
    """Teamcenter-stored weights (if a site maps NX mass data to a BOM property) as mass-only records:
    CG/inertia remain unknown unless also mapped."""
    from ..model import IntrinsicProps
    seen = {}
    for o in occs:
        w = o.attributes.get("tc_weight_kg")
        if w is not None and not o.attributes.get("_children"):
            seen.setdefault(o.def_key, IntrinsicProps(o.def_key, "cad", float(w), None, None,
                                                      record_ref="teamcenter-property"))
    return list(seen.values())
