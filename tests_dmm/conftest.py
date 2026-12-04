import numpy as np
import pytest

from dmm.geometry.elements import ConvexSolid, GeometryModel
from dmm.model import IntrinsicProps, Occurrence, ProductModel
from dmm.transforms import from_rt


def deck_geometry(L=20.0, W=2.0, H=0.1, M=10000.0, x0=0.0):
    rho = M / (L * W * H)
    return GeometryModel([ConvexSolid.box((x0, -W / 2, -H / 2), (x0 + L, W / 2, H / 2), rho)], "deck")


def single_part_model(geom, item="P", T=None, extra_occ=()):
    m = ProductModel()
    m.add(Occurrence("ROOT", None, "ROOT", "A", node_type="assembly"))
    p = geom.props()
    m.add_props(IntrinsicProps(f"{item}/A", "cad", p.mass, p.cg, p.inertia, geometry=geom))
    m.add(Occurrence("ROOT/1", "ROOT", item, "A", transform=np.eye(4) if T is None else T))
    for o in extra_occ:
        m.add(o)
    return m


@pytest.fixture
def tmpdb(tmp_path):
    return tmp_path / "t.db"
