# 10. Assumption register, known limitations, engineering risks

## 10.1 Assumptions (reversible)
| id | assumption | consequence if wrong | how to reverse |
|---|---|---|---|
| A-01 | Ship axes X fwd, Y port, Z up from baseline (synthetic data) | sign of Y/Z results | root transform / import mapping |
| A-02 | Default import length unit mm, transforms column-vector unless stated | wrong positions | `--unit`, `--layout` per import |
| A-03 | Root occurrence without transform is in ship coordinates | CG offset | provide root transform or set `root_is_ship_frame=false` |
| A-04 | Mass-property CG/inertia are in the component's own coordinate system referenced by its occurrence transform | wrong CG | declare per macro in mapping (P-2) |
| A-05 | Assembly own properties are not summed when children carry mass | under-count if the assembly holds extra parts not modelled as children (welds etc.) | model them as `add` override or allowance |
| A-06 | Uniform density inside each geometric element | section split error for non-homogeneous parts | split into multi-material elements |
| A-07 | Default tolerances: 1e-9 m geometry, 1e-9 relative conservation (exact), 1e-4 (discretised), 0.1 % geometry vs component mass | false alarms or missed issues | `Tolerances`, scheme tolerance |
| A-08 | Partially installed items scale uniformly with `install_fraction` | wrong CG if the installed part is not representative | model installed part explicitly |
| A-09 | Example SWBS rules map the synthetic `system` attribute | wrong groups for real data | edit perspectives |

## 10.2 Known limitations
1. **No CAD geometry kernel offline (Mode C).** Geometric partitioning uses analytical
   proxies and meshes. CAD bodies must be supplied as proxies/tessellations (watertight,
   oriented) or partitioned via a future `GeometryKernel` adapter.
2. User-defined regions must be convex (non-convex regions = several convex regions in
   selection or partition mode).
3. Cylinders cut by planes not normal to their axis use a converged polygonal approximation
   (flagged approximate, error reported); beam section inertia under inclined cuts uses the
   beam idealisation.
4. Shell elements are planar convex polygons; curved hull shells need faceting (many shell
   elements) or a mesh solid.
5. The NX/CATIA macro adapter executes configured command lines and parses files; it does
   not call NX Open/CATIA APIs. Sign conventions must be verified (P-3).
6. Teamcenter adapter untested against a server; SSO-only logins unsupported by the reused client.
7. Lightweight 2-D visualisation only (no 3-D viewer).
8. Pure-Python clipping: performance figures in `docs/results`; large boundary-heavy models at
   fine station spacing take minutes (measured, see benchmark).
9. Single-user SQLite; concurrent writers are not supported.
10. Classification rules and WBS mapping are examples.

## 10.3 Engineering risks
| risk | effect | mitigation in DMM | residual action |
|---|---|---|---|
| Unverified inertia sign convention of macros | wrong products of inertia | convention mandatory; rejected otherwise | P-3 in Phase 0 |
| Export truncation not detectable without type info | silent missing mass | diagnostics; unknown counts; compare counts with PLM | P-1 |
| Path-based occurrence ids change when structure is re-parented | old/new occurrences seen as removed/added | persistent id column supported | P-5 |
| Geometry proxies not matching authoritative mass | section distribution error | mismatch error, no silent normalisation | review/scale by policy |
| Mode A on large items | wrong longitudinal distribution | reported per section; policy | provide proxies for large items |
| Overlapping CAD solids (design inconsistency) | over-count | `SAME_LOCATION` only for identical placements | CAD interference check (needs kernel) |
| Unknown masses | optimistic total | INCOMPLETE flag, counts, bounds | data campaign |
| Statically indeterminate launch supports | misuse of CG for reactions | documented scope (§4.13) | structural model |
