# Deep Dive Markdown Format & Examples

Use this canonical format whenever creating or updating a `## Deep Dive` section (either in a standalone `data/<folder>/deep_dives.md` file or embedded inside a paper breakdown Markdown report).

## Two Modes

1. **`conceptual` (Default for scientific/mechanistic questions inspired by the paper):**
   - Directly answers the underlying scientific, biophysical, statistical, or methodological question using domain expertise and primary literature.
   - Briefly ties the answer back to the paper's experimental system via `**Paper Context:**` when useful—**without** auditing whether the paper contains evidence, and **without** `Verdict` or `Searched Locations` blocks.
   - Logs key external citations under `**Key Literature & References:**`.
2. **`paper_audit` (ONLY when the user explicitly asks whether/how the paper mentions, reports, tests, or provides evidence for something):**
   - Audits the raw paper PDF thoroughly and assigns a strict `Verdict` (`Explicitly Reported` | `Partially Reported` | `Inferred from Figures / Data / Code` | `Not Mentioned in Paper`).
   - Logs `**Verbatim Evidence & Citations:**` (with exact section, page, and figure/table) and `**Searched Locations:**` when absent or partial.

## Structural Rules

1. **Always include a `### Deep Dive Map`** at the top of `## Deep Dive` showing the full nested tree (2-space indentation) and any cross-branch chain links (`*chained from DD-X*`).
2. **Hierarchical IDs & Heading Depth:**
   - Root: `### DD-1: <Question>`
   - Child (depth 1): `#### ↳ DD-1.1: <Question>`
   - Grandchild (depth 2): `##### ↳ DD-1.1.1: <Question>`
   - Deeper (depth ≥ 3): `###### ↳ DD-1.1.1.1: <Question>` with `**Lineage:**` breadcrumb.
3. **Embed Markers:** Wrap `## Deep Dive` in `<!-- DEEP_DIVE_START -->` and `<!-- DEEP_DIVE_END -->` so `scripts/log_deep_dive.py --embed-in` updates in place cleanly.

---

## Example (Showing Both `conceptual` and `paper_audit` Modes, Nesting & Chains)

```markdown
<!-- DEEP_DIVE_START -->
## Deep Dive

### Deep Dive Map
- **`DD-1`** (`Conceptual`) — How well does TCR–pMHC affinity translate to activation and to NFAT signaling, if other factors are controlled?
  - **`DD-1.1`** (`Conceptual`, *chained from `DD-1`*) — How well does viral pMHC presentation + fluorescent reporter delivery mimic APC pMHC presentation + NFAT reporter activation?
- **`DD-2`** (`Partially Reported`) — Did the paper mention what statistical method is used for validation of true positive?
  - **`DD-2.1`** (`Not Mentioned in Paper`) — Did the authors check whether the FDR holds under correlated library clones?

---

### DD-1: How well does TCR–pMHC affinity translate to activation and to NFAT signaling, if other factors are controlled?
- **Mode:** `conceptual`
- **Anchors:** `TCR Biophysics`, `Affinity vs. Activation`, `NFAT Signaling`
- **Logged:** `2026-11-30 21:45 UTC`

**Answer:**
Even when TCR/pMHC density, co-receptors, and APC context are strictly controlled, 3D solution affinity ($K_D$) maps **non-linearly and often non-monotonically** onto T-cell activation and NFAT signaling...

**Paper Context:**
In Dobson et al. (2022), the `1G4` affinity series (`26 pM` to `6 µM`, Fig. 2a–b) is tested only for lentiviral entry, not NFAT or cytokine activation.

**Key Literature & References:**
- Lever et al., *PNAS* (2016) — Bell-shaped potency vs. affinity across the `1G4` NY-ESO-1 affinity panel.
- Sibener et al., *Cell* (2018) — 2D catch-bond lifetime under force separates agonists from high-affinity non-agonists.

**Caveats & Gaps:**
- Supraphysiological picomolar affinities can impair serial triggering at low antigen density.

---

### DD-2: Did the paper mention what statistical method is used for validation of true positive?
- **Mode:** `paper_audit`
- **Verdict:** `Partially Reported`
- **Anchors:** `Methods: Statistical Analysis`, `Figure 2C`
- **Logged:** `2026-11-30 21:50 UTC`

**Answer:**
Enrichment calling uses a one-sided Fisher's exact test with BH FDR < 0.01, whereas single-clone CD69 validation reports an empirical >3-fold MFI cutoff without a formal hypothesis test.

**Verbatim Evidence & Citations:**
- `Methods — Enrichment Calling` (p. 19, `Fig. 2B`, methods): *"Enriched pairs were called using a one-sided Fisher's exact test with Benjamini–Hochberg FDR < 0.01."*

**Searched Locations:**
- Methods (pp. 18–20); Results (pp. 5–7); Fig. 2 legend (p. 25); keywords: `true positive`, `precision`, `FDR`, `Fisher`, `validation`.
<!-- DEEP_DIVE_END -->
```
