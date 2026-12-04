# 4. Engineering calculation methodology

All internal quantities are SI: kg, m, m³, kg/m³, kg·m². Inputs carry explicit units
(`dmm/units.py`): length mm/cm/m/in/ft; mass g/kg/t/lb; inertia any mass×length²
(e.g. `kg*mm^2`, `t·m²`); density mass/length³. Unknown units are rejected, never guessed.

## 4.1 Coordinate system and transformations (`transforms.py`)
* Ship reference: X longitudinal, Y transverse, Z vertical, right-handed, origin and
  baseline as defined by the project (the synthetic data use X forward from the aft
  perpendicular, Y to port, Z up from baseline). Any other definition is expressed by the
  root transform of the product structure.
* Matrices are 4×4 homogeneous, column-vector convention: `p_parent = T · [p_local, 1]`.
* Nested occurrences: **T_global = T_root · T_parent · … · T_occurrence** (computed iteratively).
* Point: `r_global = R_global · r_local + t_global`.
* Input layout is an import option, never guessed: `column_vector` or `row_vector`
  (PLM XML, translation in elements 12–14 — the layout used by `bl_plmxml_occ_xform`
  in `tc_rev_compare`).
* Validation (`transforms.check`): finite values, last row `[0 0 0 1]`,
  `max|RᵀR − I| ≤ 1e-6`, `det R = +1` (rigid) or `−1` (reflection = mirrored occurrence,
  supported and reported). Scaling, shear or projective matrices are **invalid**; the
  occurrence keeps its mass but becomes *unlocated* (`INVALID_TRANSFORM`). A missing
  transform is *unknown location*, never identity. Assumption A-03: a root without a
  transform is in ship coordinates (configurable).
* Bounding boxes after rotation are recomputed from all 8 corners (`transform_aabb`).

## 4.2 Inertia definition and sign convention (`massprops.py`)
Products of inertia: `Pxy = ∫xy dm`, `Pxz = ∫xz dm`, `Pyz = ∫yz dm`.
Canonical tensor stored everywhere:
```
I = [[ Ixx, -Pxy, -Pxz],
     [-Pxy,  Iyy, -Pyz],
     [-Pxz, -Pyz,  Izz]]
```
Every imported record declares `inertia_convention`:
* `tensor` – the off-diagonal values are tensor elements (−P);
* `product` – the off-diagonal values are products P.
If products are non-zero and the convention is not declared, the inertia is **rejected**
(`MISSING_INERTIA`), mass and CG are kept. `inertia_reference` is `centroid`, `origin`
(part origin; converted by `I_cg = I_o − m[(d·d)E − d dᵀ]`) or `point` (with ref_x..z).
An unknown reference makes the inertia incomplete. Procedure P-3 in §03 explains how to
determine the convention of the NX and CATIA macros with an asymmetric test body.

## 4.3 Roll-up (`massprops.combine`, `rollup.py`)
For contributions i with mass mᵢ, CG rᵢ, centroidal tensor Iᵢ (local axes) and placement (Rᵢ, tᵢ):
* `M = Σ mᵢ`, `r_CG = Σ mᵢ rᵢ / M`
* `Iᵢ,global = Rᵢ Iᵢ,local Rᵢᵀ` (valid for reflections as well)
* about any point O, `dᵢ = rᵢ − r_O`: `I_O = Σ [Iᵢ,global + mᵢ((dᵢ·dᵢ)E − dᵢ dᵢᵀ)]`
* tensors about different points/axes are never added directly.

Numerical stability: `combine` uses a local anchor (the heaviest contribution), `math.fsum`
for mass and first moments, then applies the parallel-axis term with offsets measured from
the **combined CG** (small numbers). This avoids the catastrophic cancellation of
`Q − M c cᵀ` for bodies far from the origin (test `test_large_global_offsets_stable`:
1 000 000 m offset, relative error ≤ 1e-9).

Principal moments/axes: `numpy.linalg.eigh` (symmetric). Axes whose moments differ by less
than `1e-6 × max|λ|` are flagged **not unique** and shown as such in the UI/reports.
Radii of gyration `k = sqrt(I_ii / M)` are always labelled with their reference point and
axes (about CG, ship axes) and distinguished from principal radii.

Physical checks (`check_tensor`): symmetry, non-negative principal moments,
triangle inequality `I₃ ≤ I₁ + I₂`.

## 4.4 Additive mass-moment representation
For every contribution/fragment: `M = ∫dm`, `S = ∫r dm`, `Q = ∫r rᵀ dm`.
`r_CG = S/M`, `I_O = tr(Q)E − Q`, `Q_CG = Q − M r_CG r_CGᵀ`, `I_CG = tr(Q_CG)E − Q_CG`.
Rigid transform: `S' = R S + M t`, `Q' = R Q Rᵀ + (R S) tᵀ + t (R S)ᵀ + M t tᵀ`
(`geometry.elements.Moments.add_raw`). Accumulators keep (M,S,Q) about a **local anchor**
(element pole / bounding-box centre) and are converted to centroidal form once.

Hierarchical caching: each tree node stores its subtree aggregate. When one occurrence
changes, `IncrementalRollup.replace` recomputes that node and its ancestors only (no
subtraction of old moments, so no cancellation drift). Test TC12: 3 nodes recomputed of
154, result identical to a full roll-up.

## 4.5 Product structure semantics and duplicate prevention
Identity: an occurrence is identified by a persistent occurrence id or a
configuration-scoped path `parent/item[find_no]#n`; never by part number.
Definition key: `item/revision[/dataset]` → intrinsic properties stored **once**.

| # | Double-counting cause (req. §8) | Prevention | Test |
|---|---|---|---|
| 1 | parent and descendants selected | selection reduced to top-most selected nodes (`SELECTION_OVERLAP`) | TC7 |
| 2 | overlapping sub-exports | UPSERT on `(configuration, occurrence uid)`; sub-exports attached with `--attach-to` keep path ids consistent | TC8 |
| 3 | same file imported twice | `import_batch` unique on file hash + options; row UPSERT | TC8 |
| 4 | assembly + child properties | children with mass ⇒ assembly's own values not summed (`ASSEMBLY_PROPS_IGNORED`) | `test_assembly_and_child_props_not_double_counted` |
| 5 | reference geometry | `node_type=reference` excluded | `test_reference_suppressed_pattern…` |
| 6 | same occurrence in several systems | classification is an attribute/perspective, never a second contribution | `classification.breakdown` |
| 7 | allowance + calculated replacement | `supersede_items/occurrences` ⇒ allowance status *superseded* | `test_estimated_allowance_replacement` |
| 8 | complete body + fragments | fragments live only in section results; ship totals come from the ledger | TC1, reconciliation |
| 9 | fragments re-processed after interruption | `section_fragment` UNIQUE key + `partition_done` checkpoint | `test_interrupted_job_recovery` |
| 10 | mixed revisions of one occurrence | one row per occurrence uid; revision change on re-import reported `MIXED_REVISION` | service import |
| 11 | pattern parent + instances | pattern treated like an assembly | `test_reference_suppressed_pattern…` |

Identical definition at identical placement is **flagged** (`SAME_LOCATION`) for engineering
review, never removed automatically. Legitimate repeats (same part, different placements)
are all counted (TC6).

Quantity > 1 without instance placements: mass = q·m counted; CG, inertia and section
allocation reported *unlocated* (`QTY_NO_INSTANCES`). Coordinates are never invented.

## 4.6 Mass sources, precedence and overrides
Sources: measured, approved, cad, supplier, analytical, estimate, manual, unknown
(project-configurable precedence). Mass, CG and inertia are resolved **independently**
(`model.resolve_props`), so a component may have measured mass, CAD CG and no inertia.
Overrides (`model.Override`):
* `atomic` – approved values replace the subtree; children are *superseded* (never summed with it).
* `scale` – uniform density scaling (M, S, Q scale by k; CG unchanged) **only if**
  `confirmed_uniform` is set by the engineer; otherwise not applied and reported.
* `add` – separately located extra mass (e.g. concentrated outfitting).
* `mass_only` – the difference has unknown distribution: counted in mass, *unlocated* for CG/inertia/sections.

## 4.7 Missing and estimated mass
* Unknown physical mass is counted as **unknown**, never as zero (`n_unknown_mass`,
  completeness flag "INCOMPLETE – known mass only").
* Mass without CG → *unlocated mass*; located mass without intrinsic inertia → point mass
  (lower bound of inertia) + `mass_without_inertia`.
* Allowances (`model.Allowance`): manual, linear (length × λ), area (area × DFT × ρ),
  volume (V × ρ), count, percent-of-counted-mass; optional lower/upper bounds; spatial
  distribution: point, polyline path (harness/pipe routes → exact line integration),
  box, surfaces (paint on polygons). Unknown distribution ⇒ unlocated.
* A mass-based completeness percentage is **not** reported because the unknown mass is not
  estimable; occurrence counts and known/estimated/unlocated masses are reported instead.

## 4.8 Spatial partitioning (`sections.py`, `partition.py`, `geometry/`)
For component C and region Sⱼ: `Cⱼ = C ∩ Sⱼ`, `Mⱼ = ∫ρ dV`, `Sⱼ = ∫ρ r dV`, `Qⱼ = ∫ρ r rᵀ dV`.

**Regions** are convex intersections of half-spaces `n·r ≤ d` (closed) / `< d` (open).
* Stations along an axis: half-open intervals `[x₀,x₁), [x₁,x₂), …, [x_{n−1}, x_n]`.
* Arbitrary (inclined, non-parallel) planes: `cells_from_planes` splits a domain box
  recursively; the number of cells is whatever the geometry yields (two crossing planes → 4).
* Boxes; any user-defined convex region (JSON).
* The exact complement ("outside") is generated for station and cell schemes, so mass
  outside the sections is computed, not inferred from a difference.

**Exact element integration** (formulas in `geometry/elements.py` doc-string):
convex polyhedra (box, prism, plate with thickness) and closed triangle meshes
(non-convex allowed, via signed tetrahedra from a pole – each tetrahedron is convex and is
clipped exactly); idealised shells (triangle integrals + through-thickness term
`ρ t³/12 · A · n nᵀ`); beams/lines (segment integrals + section radii of gyration);
point masses; cylinders/tubes (exact for cuts normal to the axis; otherwise an
equal-area polygonal prism refined until fragment masses change < 1e-5, discretisation
error reported, fragments flagged *approximate*).

**Clipping**: Sutherland–Hodgman per face + convex cap polygon (2-D monotone chain on the
cut plane), vertices within a scale-aware tolerance snapped onto the plane. For station
schemes a sweep splits each convex element once per plane on the shrinking remainder.

**Spatial index**: station schemes select candidate intervals by bisection on the element
bounding box; elements with all vertices strictly inside a region reuse their complete
moments without clipping.

**Fidelity modes**: A (whole contribution to the region containing its CG; approximate,
reported `MODE_A`, used when no geometry exists or by policy), B (analytical/parametric
proxies – exact), C (CAD kernel through `GeometryKernel` – not available offline,
`UnavailableKernel` says so explicitly), D (meshes/discretised – exact for meshes,
converged for polygonal cylinders). Hybrid by contribution; the method of every fragment
is stored.

**Failure recovery**: a geometry exception ⇒ `GEOMETRY_FAILURE` error, Mode A fallback
flagged approximate, processing continues. A geometry proxy whose integrated mass differs
from the component's authoritative mass by > 0.1 % ⇒ `GEOMETRY_MASS_MISMATCH`; fragments are
**not** normalised unless the policy `scale_geometry_to_mass` is chosen, in which case the
adjustment factor is reported.

## 4.9 Boundary ownership and tolerances
* Volumes: a shared plane has zero volume; no duplicate mass possible.
* Points, lines, shells lying on a plane (within tolerance): owned by the **closed** side
  – for stations the section to the right (`[x_k, …)`), the last station plane belongs to
  the last section; for plane cells the positive side. The mass decided by this rule is
  reported per section as *boundary-owned mass*.
* Finite-thickness plates straddling a plane are split geometrically (TC5: 50/50).
* Tolerance: absolute `scheme.tolerance` (default 1e-9 m) or `1e-12 × element size`,
  whichever is larger – no tolerance inflation. Small fragments are never deleted.

## 4.10 Section results and reconciliation (`analysis.py`)
Per section: mass, CG, full tensor about own CG, ship CG, origin and an optional user point,
principal moments, radii of gyration, mass/length, estimated, Mode A, approximate-geometry
and boundary-owned mass, by-category mass. Outside and unlocated masses are listed separately.
Selection mode results are never summed (`sum_sections() → None`).

Reconciliation:
* per contribution: Σ(all fragments incl. outside) vs source, errors
  `ΔM/M`, `max|ΔS|/(M L)`, `max|ΔQ|/(M L²)` with L = bounding-box diagonal (normalisation
  robust to legitimately zero components);
* ship: Σ sections + outside vs located total (M, S, Q) and **I_ship about ship CG vs
  Σ I_section about ship CG**;
* limits: 1e-9 (exact methods), 1e-4 (converged discretisation); configurable (`Tolerances`).
* "PASSED" only if every applicable check passed. Conservation does not prove correct
  spatial distribution – that is what the analytical tests (TC1–TC5, Monte-Carlo
  cross-check) establish.

## 4.11 Configurations, fluids
Configuration = effectivity tags + per-occurrence installation status overrides
(installed, not_installed, partially_installed (with fraction), temporary, planned,
removed, unknown) + temporary-load inclusion. Unknown status ⇒ mass unknown.
Tank contents are separate objects: `fluids.fluid_props` clips the tank interior by the
free surface `g_up·r ≤ h` (heel/trim via `g_up`), solving h for a fill volume by
bisection; never the dry-tank CG.

## 4.12 Revisions and cache keys
* Occurrence fingerprint aspects: definition, intrinsic content hash (mass, CG, inertia,
  sources, density, geometry hash – revision id alone is not trusted), placement,
  quantity, installation, configuration, override, classification, parent, material.
* Changes: placement-only ⇒ reuse intrinsic properties, recompute ancestors + affected
  sections; intrinsic/definition/material ⇒ new extraction needed (`ChangeSet.needs_intrinsic`).
* Fragment cache key = CALC_VERSION + mode + geometry hash + scheme definition hash +
  placement fingerprint + mass/CG. Changing sections reuses intrinsic data and geometry;
  only clipping is repeated.
* Snapshots are immutable (DB triggers) and content-addressed (SHA-256); comparisons list
  added/removed/changed occurrences, mass, CG shift, tensor differences, section deltas and
  affected assemblies.

## 4.13 Downstream use – what the DMM does not claim
Rigid-body mass moments of inertia are distinct from geometric second moments of area,
section stiffness, waterplane moments, hydrodynamic added mass, sloshing and structural
flexibility. Support reactions of a multi-support (statically indeterminate) launch/cradle
system cannot be derived from mass and CG alone; the DMM supplies the longitudinal mass
distribution (mass per interval, section CGs, inertia) as input to a structural model with
support stiffness and contact conditions.
