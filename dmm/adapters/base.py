"""Interface contracts. The engine depends only on these, never on a CAD/PLM API."""

from __future__ import annotations

from typing import Iterable, Protocol, runtime_checkable

from ..geometry.elements import ClipResult, GeometryModel
from ..geometry.halfspace import Region
from ..model import IntrinsicProps, Occurrence


@runtime_checkable
class ProductStructureSource(Protocol):
    """Returns physical/logical occurrences below a selected node, any depth."""
    name: str
    integration_level: int          # 1 file, 2 semi-automated, 3 direct PLM

    def fetch(self, selector: str) -> list[Occurrence]: ...


@runtime_checkable
class MassPropertiesSource(Protocol):
    name: str

    def fetch(self, def_keys: Iterable[str]) -> list[IntrinsicProps]: ...


@runtime_checkable
class GeometryKernel(Protocol):
    """Mode C: CAD-kernel clipping on temporary bodies (never saved to the source model)."""
    name: str

    def available(self) -> bool: ...

    def partition(self, geometry_ref: str, regions: list[Region]) -> list[ClipResult]: ...

    def lightweight(self, geometry_ref: str) -> GeometryModel | None: ...


class UnavailableKernel:
    """Default Mode C kernel outside the industrial environment: reports unavailability."""
    name = "unavailable"

    def available(self) -> bool:
        return False

    def partition(self, geometry_ref, regions):
        raise RuntimeError("no CAD geometry kernel available in this environment (Mode C requires NX/CATIA access)")

    def lightweight(self, geometry_ref):
        return None
