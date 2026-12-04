# 1. Industrial benchmarking and technical feasibility

Status legend used in this document:
**[V]** verified against the cited public source during this development session ·
**[L]** must be verified locally in the company environment (version/licence/site configuration dependent) ·
**[N]** could not be verified; not relied upon.

## 1.1 The current workflow and its real bottlenecks

| Step | Bottleneck | Root cause | DMM answer |
|---|---|---|---|
| Manual assembly selection in Structure Manager | repetitive, error prone, overlapping selections | no persistent "what was already counted" record | occurrence-uid ledger, overlap reduction (`rollup.resolve_selection`) |
| Excel BOM export | hierarchy > 8 levels unusable | see §1.3 | relational import with explicit level / parent (any depth) |
| Opening CAD models, running macros | unnecessary loading of the same part many times | mass properties computed per occurrence instead of per definition | intrinsic properties stored once per definition key; occurrences only carry placement |
| Consolidating output files | double counting, missing files | no idempotency, no data-quality accounting | import batches keyed by file hash; UPSERT on occurrence uid; completeness accounting |
| Ship totals | no inertia, no sections, no traceability | spreadsheets sum masses only | full tensor roll-up, exact section partitioning, reconciliation, immutable snapshots |

## 1.2 Comparable industrial solutions

| Solution | What could be verified | Relevance / reuse decision |
|---|---|---|
| **Siemens NX + Teamcenter mass data** | NX save option "Generate Weight Data / Generated Mass Data" stores mass properties in Teamcenter (form `UGPartMassPropsForm`, NX dataset named reference `UGPART-MASSPR`); assemblies imported via NX Manager must be opened and saved in NX to get weight data; BMIDE mapping can expose mass on Item Revision forms **[V]** ([KB PL7006606](https://support.sw.siemens.com/en-US/okba/PL7006606/Is-there-a-way-to-view-weight-data-of-a-NX-model-in-Teamcenter/index.html), [KB PL8565631](https://support.sw.siemens.com/en-US/okba/PL8565631/How-to-show-Mass-value-in-Teamcenter-Item-Rev-properties-form/index.html), [KB PL7008896](https://support.sw.siemens.com/en-US/okba/PL7008896/How-to-map-mass-property-in-TC,-UGPartMassPropsForm,-to-a-NX-drawing/index.html), [KB PL8333186](https://support.sw.siemens.com/en-US/okba/PL8333186/How-to-record-mass-properties-for-an-assembly-in-managed-mode-via-part_utility/index.html)). Siemens describes publishing component mass properties from NX to Teamcenter for BOM roll-up for weight and balance from the December 2023 NX release **[V, blog]** ([NX tips: mass properties](https://blogs.sw.siemens.com/designcenter/nx-tips-and-tricks-mass-properties/)). Teamcenter weight and balance management is positioned as a replacement for offline weight databases **[V, blog]** ([Teamcenter blog](https://blogs.sw.siemens.com/teamcenter/weight-and-balance-plan-track-and-meet-design-to-target-objectives/)). | **Reuse first.** If the site already generates mass data on save, the per-definition intrinsic properties exist in Teamcenter and only need to be *read* (Level 2/3); no CAD opening is needed. Whether the site's Teamcenter version/licence includes the weight & balance application, which inertia components are stored, and in which sign convention, is **[L]**. |
| **Teamcenter Dispatcher** | Dispatcher Services is bundled with Teamcenter for translation jobs on a dedicated server (e.g. CATIA→JT); NX translators such as `nxtransdirect` exist and background JT creation is controlled by a preference **[V]** ([TC 12 translation docs](https://docs.plm.automation.siemens.com/docs/tcic/12.0.0/doc/in_translation/translation.htm), [KB PL8013924](https://support.sw.siemens.com/en-US/okba/PL8013924/New-TC-preference-to-enable-JT-file-creation-as-a-batch-translation-in-the-background-in-Dispatcher-server/index.html)). | Candidate for server-side, event-driven execution of the **existing** mass macros or JT generation (Level 3). Custom translator configuration requires administrator involvement **[L]**. |
| **Dassault 3DEXPERIENCE Weight & Balance** | CATIA roles *Weight and Balance Designer*, *Weight and Balance Manager* (convergence of weight, CG and inertia across the configured product), *Analyst*, *Intelligence Analyst* **[V, community/partner pages]** ([3DSwym designer](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-weight-and-balance-designer_XjXc2meuSI-EykHjRkCvnw), [manager](https://3dswym.3dexperience.3ds.com/wiki/catia-user-community/catia-weight-and-balance-manager_cv_cIqqJQpy4KopE1DeQjg)). | Confirms the industrial pattern: values authored at definition level, consolidated over the *configured* product, CG+inertia tracked, maturity/targets. Only relevant if the CATIA side runs on 3DEXPERIENCE **[L]**. |
| **Altair Weight Analytics** | Enterprise weight & balance tool; manages weight, CG and moment of inertia with value maturity levels (estimated, calculated, weighed…); functional views map the BOM **[V]** ([Altair WA help](https://help.altair.com/WA/user-manual/intro/wa_intro_c.htm), [2025 release notes](https://help.altair.com/WA/weight_cost_analytics_2025_release_notes_c.htm)). | Confirms field-level maturity (adopted: independent source/maturity for mass, CG, inertia) and multiple classification views (adopted: perspectives). |
| **ShipWeight (BAS Engineering)** | Weight estimation from historical ships plus tracking/monitoring during construction; link from ShipConstructor 3D model weights into ShipWeight described in 2015 trade press and NSRP projects **[V, trade press]** ([Marine News 2015](https://magazines.marinelink.com/Magazines/MarineNews/201512/page/46), [NSRP](https://www.nsrp.org/project/leveraging-detail-design-data-in-weight-engineering-phase-2/)). Current interface details **[N]**. | Confirms shipbuilding practice: 3D model feeds item weights, weight system owns classification (SWBS), estimates replaced as design matures (adopted: allowances with supersession). |
| **MassTrack** | No verifiable product information found **[N]**. | Not used. |
| **NASA / JPL, CNES practice** | Specific internal methodologies were not verified in this session **[N]**. Public ISO 22010 (below) is used as the space-domain reference. | Principles adopted only where they coincide with ISO 22010 scope: maturity-based margins, uncertainty, mass-properties control plan. |
| **SWBS** | US Navy hierarchical breakdown; group 100 hull structure, 200 propulsion plant, 300 electric plant, 400 command & surveillance, 500 auxiliary systems… ESWBS adds digits **[V]** ([MARAD lightship report](https://www.maritime.dot.gov/sites/marad.dot.gov/files/docs/national-defense/office-ship-operations/rrf/2611/lightship-weight-report.pdf), [SAWE paper 923](https://www.sawe.org/product/paper-0923)). | Implemented as an example exclusive classification perspective (`classification.default_perspectives`), configurable; not hard-coded. |

### Standards
* **ISO 22010:2022** *Space systems — Mass properties control*, edition 2 (Nov 2022), replaces ISO 22010:2007 **[V]** ([ISO 81693](https://www.iso.org/standard/81693.html)). Space domain; used as a methodological reference (control plan, maturity, margins), not as a ship requirement.
* **ISO 19901-5:2021** *Petroleum and natural gas industries — Specific requirements for offshore structures — Part 5: Weight management*, edition 3 (Nov 2021); earlier editions (2003, 2016) were titled *Weight control during engineering and construction* **[V]** ([ISO 73039](https://www.iso.org/standard/73039.html)). Closest published standard to ship/offshore weight control (weight & CG through all lifecycle phases). Applicability to this ship project is a contractual decision **[L]**.

### How the benchmarked systems answer the key questions (synthesis)
| Question | Common industrial answer | DMM implementation |
|---|---|---|
| Structure retrieval | from PLM BOM with configuration (revision rule/effectivity) | Level 1 files, Level 3 SOA `expandPSAllLevels` (already used in this repo) |
| CAD extraction | at CAD save (NX "generate mass data"), batch macros, or server translators | reuse existing macros through `adapters/cad_macro.py`; read stored data where available |
| Storage | per definition/revision, with maturity | `intrinsic_props` per def_key + source + content hash |
| Roll-up | over configured BOM with placements | `rollup.py` with ledger, overlap & assembly-override rules |
| Revisions | change detection, re-roll-up | aspect fingerprints, incremental cache |
| Repeated occurrences | definition once, occurrences many | same |
| Inertia | full tensor where tools support it | mandatory full tensor at every level |
| Incomplete data | estimates/allowances with maturity | allowances, field-level sources, bounds, unknown counts |
| Spatial distribution | usually CG-based per item | **exact geometric partitioning** + Mode A fallback |

## 1.3 The "eight-level" problem – diagnosis

Facts:
* Excel outline (row grouping) supports at most **8 levels** **[V]** ([Microsoft support](https://support.microsoft.com/office/outline-group-data-in-a-worksheet-08ce98c4-0063-4d42-8ac7-8278c49e9aff), [Excel add-in docs](https://learn.microsoft.com/office/dev/add-ins/excel/excel-add-ins-ranges-group)).
* The Teamcenter SOA operation `Cad-2008-06-StructureManagement/expandPSAllLevels` (already used by `tc_rev_compare/teamcenter.py` in this repository) expands **all** levels: the product structure itself is not limited to 8.

Possible causes and how to distinguish them (implemented in `python -m dmm diagnose-export FILE`):

| Cause | Symptom in the exported file | Data lost? |
|---|---|---|
| Excel outline limit only | explicit level column deeper than max outline level (outline saturates at 7) | **No** – import the level column |
| No level column, hierarchy only in grouping | no level/parent column | **Yes** for depth > 8 – re-export |
| Structure Manager expansion / export template depth | childless *assembly* rows all at the same deepest level; hard cut-off | **Yes** – re-export with all levels expanded or attach sub-exports with `--attach-to` |
| Packed lines (`PSEAutoPackPref`) | quantity > 1 without placements | placements lost (DMM keeps mass, flags CG/inertia/sections) |
| Combination | several of the above | per symptom |

The synthetic dataset demonstrates both outcomes: `examples/synthetic_ship/sm_export_full.xlsx` (level column to 27, outline capped at 7 → "display only") and `sm_export_truncated.xlsx` (cut at level 8 → "INCOMPLETE coverage"). The DMM cannot recreate rows that were never exported; it reports them.

## 1.4 Integration options compared

| Approach | Permissions | Licence | Install | Offline | Depth | Config/effectivity | Occurrence transforms | Revision trace | Performance | Complexity |
|---|---|---|---|---|---|---|---|---|---|---|
| Native TC Weight & Balance | TC user + W&B role [L] | W&B licence [L] | admin | site-internal | unlimited | yes | yes | yes | server-side | high (configuration) |
| SOA (JSON-REST/.NET/Java) | normal TC login | none extra (client) | none (this repo uses `requests`) | site-internal | unlimited (`expandPSAllLevels`) | revision rule (+effectivity params) | BOM line properties e.g. `bl_plmxml_occ_xform` (used by `tc_rev_compare`) | item revision ids | batches of `getProperties` | medium |
| ITK | server code deployment | none | admin + compile | site-internal | unlimited | yes | yes | yes | best | high; usually not allowed for end users |
| REST (Active Workspace) | AW access | AW | none client | site-internal | depends on service [L] | [L] | [L] | yes | medium | medium |
| Rich Client extension | RAC plugin deployment | none | admin | yes | unlimited | yes | yes | yes | good | high |
| Dispatcher | admin config | bundled | server | yes | n/a (jobs) | via job | via job | yes | async | high |
| PLM XML export | normal user | none | none | yes | unlimited | as exported | yes (transforms in PLM XML) | yes | good | low/medium |
| JT metadata | normal user | none | none | yes | as exported | as exported | yes | partial | good | medium (needs JT reader) [L] |
| Structured BOM export (CSV/XLSX with level/parent) | normal user | none | none | **yes** | unlimited if level column exported | as exported | if transform column exported | yes | good | **low** |
| CAD automation | CAD user | CAD licence | none | yes | per opened assembly | CAD-side | yes | partial | slow (loads CAD) | medium |

## 1.5 Recommended integration levels
* **Level 1 – standalone (implemented, tested):** structured BOM (relational or level-indented, any depth) + CAD-macro/supplier/measured mass-property tables + analytical geometry proxies. No Teamcenter access needed.
* **Level 2 – semi-automated (implemented contracts; needs local verification):** BOM by PLM XML/structured export; existing CAD macros executed sequentially by `BatchRunner` from a configured command template; macro output normalised with an explicit unit/sign-convention mapping. Optional: read NX-generated mass data mapped to a Teamcenter property (`tc_weight_as_props`).
* **Level 3 – integrated (adapter implemented on the existing read-only SOA client; untested against a live server):** `TeamcenterStructureSource` (login → item/revision → revision rule → `createBOMWindows` → `expandPSAllLevels` → `getProperties` → close). Event-driven updates through Teamcenter workflow/Dispatcher are a proposal requiring administrator approval.

## 1.6 Feasibility conclusions
1. Level 1 removes the Excel outline limitation immediately, provided the export carries a level or parent column and (for CG/inertia) a transform column.
2. The decisive data items to confirm locally (Phase 0 checklist, `docs/03_integration.md` §3.6): occurrence transform property and its layout/units; persistent occurrence identifier; whether NX mass data is generated on save and where it is stored; inertia sign convention and reference point of each macro; revision rule used for the pre-launch configuration.
3. No requirement in this project needs unauthorised database access, credential extraction or modification of production CAD models.
