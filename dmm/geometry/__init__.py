"""Computational geometry engine: exact moment integration and half-space clipping.

All clipping is performed on *temporary* in-memory calculation geometry; source
CAD models are never modified.
"""
from .halfspace import HalfSpace, Region  # noqa: F401
from .elements import (  # noqa: F401
    Moments, ClipResult, Element, ConvexSolid, MeshSolid, Shell, Segment, PointMass,
    Cylinder, GeometryModel, element_from_json,
)
