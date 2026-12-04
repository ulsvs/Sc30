# 3. Integration strategy and procedures

## 3.1 Levels
| Level | Product structure | Mass properties | Status |
|---|---|---|---|
| 1 Standalone | `BomFileSource` – relational CSV/XLSX (occurrence_id, parent_occurrence_id) or indented (Level column, any depth; Structure Manager export) | `MassPropsFileSource` – CSV/XLSX with declared units & conventions; geometry JSON | implemented, tested |
| 2 Semi-automated | PLM XML / structured exports through the same importer | `MacroMassPropsSource` = `BatchRunner` (existing macros, sequential) + `MacroMapping` normaliser | implemented; macro command templates and mappings must be configured locally |
| 3 Integrated | `TeamcenterStructureSource` (SOA JSON-REST, read-only, reuses `tc_rev_compare`) | Teamcenter-stored mass data (`tc_weight_as_props`) when the site maps NX mass data to a BOM property | implemented on verified-in-repo services; **not tested against a live server** |

## 3.2 File formats (Level 1)

### BOM – relational (preferred)
| column | required | meaning |
|---|---|---|
| occurrence_id | yes | persistent occurrence id or configuration-scoped path |
| parent_occurrence_id | yes (empty for root) | |
| item_id, revision | yes | |
| name, node_type | no | node_type ∈ assembly, part, pattern, reference, phantom, group |
| quantity | no (1) | integer; >1 without placements ⇒ flagged |
| transform | no | 16 numbers; layout from `transform_layout` column or `--layout` |
| x, y, z (+ r11..r33) | alternative | translation (+ rotation matrix rows) |
| length_unit | no (`--unit`, default mm) | unit of translations |
| dataset_id, install_status, install_fraction, suppressed, effectivity (`;`-list), find_no, material, system | no | |
| any other column | – | stored as attribute (available to classification rules) |

### BOM – indented
`Level` (or Seviye) + `Item ID` (+ the optional columns above). Parent links are rebuilt
with a stack; level jumps are reported. Occurrence ids: `occurrence_id` column if present,
else `parent/item[find_no]#n`. Sub-exports: `--attach-to <parent uid>`.

### Mass properties
`item_id, revision, [dataset_id], source, mass, mass_unit, cg_x, cg_y, cg_z, length_unit,
ixx, iyy, izz, ixy, ixz, iyz, inertia_unit, inertia_convention (tensor|product),
inertia_reference (centroid|origin|point), [ref_x..z], [mass_source, cg_source, inertia_source],
[density, density_unit, volume, area, material, body_type, mass_lower, mass_upper,
geometry_ref, accuracy, timestamp]`. CG and inertia are in the component's own coordinate
system (the system its occurrence transforms refer to).

### Geometry (analytical proxies / lightweight representations)
JSON `{"length_unit": "m"|"mm", "geometries": {"<item>/<rev>": {"fidelity": "B",
"elements": [...]}}}` with element kinds `box, prism, convex, mesh, shell, segment,
point, cylinder` (see `dmm/io/geometry_io.py`). Densities kg/m³, linear densities kg/m.

### Allowances / overrides
JSON lists, see `examples/synthetic_ship/ship_allowances.json` and `examples/overrides_example.json`.

## 3.3 Level 2 – reuse of existing macros
1. Inspect one real macro output file; write a `MacroMapping` (column names, units).
2. Determine the sign convention and reference point with **procedure P-3**.
3. Configure `BatchRunner(command_template="… {dataset} … {output}")` using the
   company-approved batch invocation of the CAD system (the template is site data; no CAD
   API is called by the DMM). Datasets are processed sequentially; a failure is logged and
   the batch continues.
4. Import the normalised output; intrinsic properties are stored once per definition.

## 3.4 Level 3 – Teamcenter (read-only)
`TeamcenterStructureSource(cfg, user, password, rule_name, uid_property)` with the
`tc_rev_compare` configuration (`ayarlar.toml`). Uses: `Core-2011-06-Session/login`,
`Core-2007-01-DataManagement/getItemFromId`, `Core-2006-03-DataManagement/getProperties`,
`Cad-2007-01-StructureManagement/getRevisionRules`, `createBOMWindows`,
`Cad-2008-06-StructureManagement/expandPSAllLevels`, `closeBOMWindows`, `logout`.
No write operation exists in the adapter. SSO-only sites cannot use password login
(documented in the existing README) → use Level 1/2.

Event-driven automation (proposal, needs administrator approval): NX "generate mass data"
on save → Teamcenter property; a Teamcenter workflow handler or Dispatcher job (or a
scheduled read-only batch) exports changed revisions; the DMM imports, detects changes by
fingerprints (§4.12), recalculates only affected contributions/sections and stores a
snapshot. Until then: scheduled batch synchronisation with the same idempotent imports.

## 3.5 Mode C (CAD-kernel partitioning)
`GeometryKernel` contract: `partition(geometry_ref, regions) -> list[ClipResult]` on
temporary bodies only, never saving the source model. Default `UnavailableKernel` raises a
clear error which the engine turns into a flagged Mode A fallback. Candidate
implementations: NX Open (split body on a temporary copy + measure bodies), CATIA
Automation, or OCCT on STEP exports [all L].

## 3.6 Phase 0 verification procedures (to run in the company environment)
* **P-1 Export depth.** Export one deep assembly with all levels expanded; run
  `python -m dmm diagnose-export file.xlsx`; compare occurrence count with Structure Manager.
* **P-2 Transforms.** Export a part placed at a known location/rotation; import it; check
  CG in the DMM against the CAD measurement (layout row/column vector, units).
* **P-3 Inertia sign convention.** Model an asymmetric L-shaped steel body
  (e.g. 1000×200×20 mm + 200×600×20 mm), rotated 30° about Z; run the macro; compare its
  Ixy/Ixz/Iyz with `MeshSolid`/`ConvexSolid` integration of the same geometry in the DMM.
  Equal values ⇒ `tensor`; opposite sign ⇒ `product`. Also check whether values are about
  the CG or the part origin and in which axes. Repeat for CATIA.
* **P-4 Stored mass data.** Check whether the NX dataset has mass data (named reference
  `UGPART-MASSPR` / `UGPartMassPropsForm`) and which properties are exposed on BOM lines.
* **P-5 Occurrence identity.** Identify a persistent occurrence identifier property usable
  as `occurrence_id` (otherwise path ids are used and attached sub-exports must use
  `--attach-to`).
* **P-6 Permissions/licences.** Confirm SOA access (non-SSO), Dispatcher availability, W&B
  licence. Prefer read-only integration.
