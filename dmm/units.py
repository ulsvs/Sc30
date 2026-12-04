"""Explicit unit conversion to the internal SI system (kg, m, kg*m^2)."""

from __future__ import annotations

import re

LENGTH = {"m": 1.0, "mm": 1e-3, "cm": 1e-2, "dm": 1e-1, "km": 1e3,
          "in": 0.0254, "inch": 0.0254, "ft": 0.3048}
MASS = {"kg": 1.0, "g": 1e-3, "t": 1000.0, "tonne": 1000.0, "tonnes": 1000.0,
        "mt": 1000.0, "lb": 0.45359237, "lbm": 0.45359237}


class UnitError(ValueError):
    pass


def _clean(u: str) -> str:
    u = (u or "").strip().lower()
    u = u.replace("·", "*").replace("²", "^2").replace("³", "^3").replace(" ", "")
    u = u.replace("**", "^")
    return u


def length_factor(unit: str) -> float:
    u = _clean(unit)
    if u not in LENGTH:
        raise UnitError(f"unknown length unit '{unit}'")
    return LENGTH[u]


def mass_factor(unit: str) -> float:
    u = _clean(unit)
    if u not in MASS:
        raise UnitError(f"unknown mass unit '{unit}'")
    return MASS[u]


def _split_product(u: str) -> tuple[str, str, int]:
    """'kg*mm^2' -> ('kg','mm',2); 'kgmm2' / 'kg.mm2' also accepted."""
    m = re.fullmatch(r"([a-z]+)[*.]?([a-z]+)\^?(\d)", u)
    if not m:
        raise UnitError(f"cannot parse unit '{u}'")
    return m.group(1), m.group(2), int(m.group(3))


def inertia_factor(unit: str) -> float:
    """Factor converting a mass-moment-of-inertia value to kg*m^2."""
    u = _clean(unit)
    mu, lu, p = _split_product(u)
    if p != 2:
        raise UnitError(f"inertia unit must be mass*length^2, got '{unit}'")
    return mass_factor(mu) * length_factor(lu) ** 2


def density_factor(unit: str) -> float:
    """'kg/m^3', 'g/cm^3', 't/m^3', 'kg/mm^3' -> kg/m^3."""
    u = _clean(unit)
    m = re.fullmatch(r"([a-z]+)/([a-z]+)\^?3", u)
    if not m:
        raise UnitError(f"cannot parse density unit '{unit}'")
    return mass_factor(m.group(1)) / length_factor(m.group(2)) ** 3


def linear_density_factor(unit: str) -> float:
    """'kg/m', 'g/mm' -> kg/m."""
    u = _clean(unit)
    m = re.fullmatch(r"([a-z]+)/([a-z]+)", u)
    if not m:
        raise UnitError(f"cannot parse linear density unit '{unit}'")
    return mass_factor(m.group(1)) / length_factor(m.group(2))


def parse_number(text) -> float | None:
    """Locale-tolerant number parsing ('12,5', '1.234,5', '1,234.5'); None for blank."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    s = str(text).strip()
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None
