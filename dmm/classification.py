"""Weight Breakdown Structure: rule-based, multi-perspective classification.

A perspective (e.g. 'SWBS', 'system', 'deck') maps each contribution to categories.
* exclusive perspectives: first matching rule wins -> additive breakdown is valid
* multi perspectives: all matching rules -> membership only, never summed across categories
Classification never creates or removes physical contributions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .issues import WARNING, Issue
from .model import ProductModel
from .rollup import Contribution, RollupResult


@dataclass
class Rule:
    category: str
    field: str             # item_id | name | path | material | node_type | attr:<name> | kind | category
    pattern: str           # regular expression (case-insensitive)


@dataclass
class Perspective:
    name: str
    rules: list[Rule]
    exclusive: bool = True
    default: str = "unclassified"
    _compiled: list = field(default_factory=list, repr=False)

    def compile(self):
        self._compiled = [(r, re.compile(r.pattern, re.I)) for r in self.rules]
        return self

    def classify(self, model: ProductModel, c: Contribution) -> list[str]:
        if not self._compiled:
            self.compile()
        out = []
        for r, rx in self._compiled:
            v = field_value(model, c, r.field)
            if v is not None and rx.search(str(v)):
                if r.category not in out:
                    out.append(r.category)
                if self.exclusive:
                    break
        return out or [self.default]


def field_value(model: ProductModel, c: Contribution, f: str):
    if f == "kind":
        return c.kind
    if f == "category":
        return c.category
    o = model.occurrences.get(c.node_uid)
    if o is None:
        return None
    if f == "path":
        return model.path(o.uid)
    if f.startswith("attr:"):
        return o.attributes.get(f[5:])
    if f == "material":
        if o.material:
            return o.material
        ip = model.resolved_props(o.def_key)
        return ip.material if ip else None
    return getattr(o, f, None)


def breakdown(model: ProductModel, result: RollupResult, p: Perspective) -> tuple[dict, list[Issue]]:
    """Additive breakdown (exclusive perspectives) or membership totals (multi)."""
    from .massprops import combine
    groups: dict[str, list[Contribution]] = {}
    issues = []
    for c in result.included():
        cats = p.classify(model, c)
        if p.exclusive and len(cats) != 1:
            issues.append(Issue(WARNING, "CLASSIFICATION", f"{c.id}: {len(cats)} categories in exclusive perspective",
                                "occurrence", c.id))
        for k in cats:
            groups.setdefault(k, []).append(c)
    out = {}
    for k, cs in sorted(groups.items()):
        located = combine([c.props for c in cs if c.props is not None])
        out[k] = {"mass_known_kg": sum(c.mass for c in cs if c.mass is not None),
                  "n": len(cs), "n_unknown_mass": sum(1 for c in cs if c.mass is None),
                  "mass_estimated_kg": sum(c.mass for c in cs if c.mass is not None and c.estimated),
                  "located_mass_kg": located.mass,
                  "cg": located.cg.tolist() if located.mass > 0 else None}
    out["_additive"] = p.exclusive
    return out, issues


def default_perspectives() -> list[Perspective]:
    """Example SWBS-like groups (SWBS 100..700 group naming per US Navy practice; adapt per yard)."""
    swbs = Perspective("SWBS", [
        Rule("100 Hull structure", "attr:system", r"^hull|^structure|deck|bulkhead|shell"),
        Rule("200 Propulsion", "attr:system", r"propul|engine|shaft"),
        Rule("300 Electric plant", "attr:system", r"electr|harness|cable"),
        Rule("400 Command & surveillance", "attr:system", r"nav|comm|c4i"),
        Rule("500 Auxiliary systems", "attr:system", r"pip|hvac|aux|fluid|tank"),
        Rule("600 Outfit & furnishings", "attr:system", r"outfit|accommod|paint|insul"),
        Rule("700 Armament", "attr:system", r"arm"),
        Rule("Allowances (estimated)", "kind", r"^allowance$"),
    ], exclusive=True)
    system = Perspective("system", [Rule("by-system", "attr:system", r".")], exclusive=True)
    return [swbs.compile(), system.compile()]


def classifier_for(model: ProductModel, p: Perspective):
    def f(c: Contribution) -> str:
        cats = p.classify(model, c)
        return cats[0]
    return f
