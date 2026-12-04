"""Digital Mass Model (DMM) / Mass Properties Management (MPM) engine.

Layering (see docs/02_architecture.md):
    units, transforms, massprops          -- pure numerical core (numpy only)
    geometry/*                            -- computational geometry engine
    sections, partition, reconcile        -- spatial partitioning + reconciliation
    model, rollup, classification, ...    -- product structure and roll-up
    db, io/*, adapters/*                  -- persistence, import/export, integration
    reports, cli, gui/*                   -- presentation (GUI is optional)

Internal units are SI: kg, m, m^3, kg/m^3, kg*m^2.
"""

__version__ = "0.1.0"
CALC_VERSION = "dmm-calc-1"   # bump when any numerical method changes (part of cache keys)
