---
name: paper-synthesis
description: >-
  Generate a deep, citation-strict, structured technical breakdown of scientific
  papers in Immunology, Vaccinology, NGS, ML, Protein Language Models (pLMs), AI,
  and Computational Biology—including per-figure and per-table analysis of goals,
  experimental/computational designs, and quantitative results, plus standardized
  local PDF filenames. Use this skill when analyzing a paper PDF, building or
  updating the app's Gemini API synthesis pipeline, or validating structured
  paper breakdown outputs.
---

# Deep Technical Paper Synthesis

Use this skill to transform scientific papers (wet-lab, computational, or hybrid) into a deeply technical, citation-strict, mobile-friendly structured breakdown while keeping raw PDFs stored locally.

## Core Principles

1. **Blended Direct Citation + Synthesized Summary:** Use a blend of concise synthesized prose and direct verbatim citations (with exact section, page, and figure/panel references). Every summary must be **self-contained**—never drop an orphaned quote (e.g., *"We overcome this..."*) that omits what problem is being solved.
   - **Nested-Bullet `TL;DR`:** Structure `executive_summary.tldr` using nested Markdown bullet points so the reader can scan the logical arc immediately:
     - **Background (Challenge):** Core biological or computational bottleneck prior work failed to solve.
     - **New Invention:** High-level framing of the new platform, method, model, or discovery, with nested sub-bullets:
       - **Method:** Core experimental and/or computational approach.
       - **Result:** Headline quantitative and mechanistic findings (with exact citations/quotes where they add precision).
     - **Significance:** Broader scientific, translational, or methodological impact.
   - **High-Level Lead-In for Key Technical Contributions:** In `executive_summary.key_contributions`, begin **each** contribution with a crisp **one-sentence high-level summary** explaining what problem or gap that specific technical contribution addresses, followed by the concrete mechanistic/algorithmic details and citations.
2. **Deep Technical Rigor & Figure-Linked Methods:** Preserve exact assays, cohorts, sample sizes (`n`), dosing/prime-boost regimens, sequencing pipelines, model architectures, loss functions (LaTeX), sequence-identity split cutoffs, baselines, effect sizes, and statistical tests. Never water down into generic high-level bullets. When breaking down `methodology` (`experimental_and_ngs` and/or `computational_and_ml`), **explicitly associate each model system, cohort, regimen, assay/readout, pipeline step, control, dataset, baseline, and ablation with its corresponding Figure(s), Table(s), or Panel(s)** (e.g., `(Fig. 1A–C, Extended Data Fig. 2)`).
3. **Domain-Adaptive:** Populate `methodology.experimental_and_ngs` for wet-lab/NGS/hybrid papers and `methodology.computational_and_ml` for ML/pLM/AI/comp-bio/hybrid papers. Omit or set to `null` whichever track does not apply.
4. **Complete Per-Figure & Per-Table Coverage with Embedded Visuals:** Analyze **every** main Figure and Table (plus any Extended Data or Supplementary figure that is central to a headline claim). Record each item's `page_number`, extract its image using [render_pdf_pages.swift](./scripts/render_pdf_pages.swift), and **embed the figure/table image directly inside its analysis section** in Markdown breakdowns. Never skip figures or lump multiple main figures together.
5. **No Hallucinated Numbers:** If a sample size, p-value, split cutoff, or control is not reported in the paper, explicitly state `"Not reported in main text"` rather than guessing.
6. **Standardized Local PDF Naming:** Always generate a `suggested_local_filename` using the exact format:
   `YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_Abbreviated_Title.pdf`
   (Use standard journal abbreviations like `Nat_Biotechnol`, `Nat_Immunol`, `Science`, `Cell`, `bioRxiv`, `arXiv`; underscores instead of spaces; no special punctuation.)

## Workflow

1. **Classify the Paper, Extract Metadata & Generate Local Filename**
   - Identify `title`, `authors` (with `institutions`), `journal`, `journal_abbreviation`, `year`, `doi` / `arxiv_id` / `biorxiv_id`, `paper_type` (`wet_lab` | `computational` | `hybrid`), `domain_tags`, fine-grained `suggested_topics`, `custom_group_keys` (user-assigned project/interest group keys, empty array by default if none specified), and `suggested_local_filename` (`YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_Abbreviated_Title.pdf`).
   - If processing a local PDF without a known URL, use extracted `doi`, `arxiv_id`, or `title` to resolve the canonical publication link via Crossref, OpenAlex, or arXiv APIs.
   - When renaming local PDFs (via CLI or manual workflow), rename to `suggested_local_filename` while keeping the PDF on local disk only.

2. **Synthesize Following the Canonical Schema**
   - Load the exact JSON schema from [references/schema.json](./references/schema.json).
   - For Gemini API calls (web app backend or local sync CLI), use the prompt template in [references/gemini_prompt.md](./references/gemini_prompt.md) together with `references/schema.json` as the structured output schema.
   - In `executive_summary`:
     - Format `tldr` as nested Markdown bullet points (`Background (Challenge)`, `New Invention` → `Method` / `Result`, `Significance`).
     - Start every entry in `key_contributions` with a **one-sentence high-level summary** clarifying what problem/need the contribution addresses, followed by the concrete technical details and citations.
   - In `methodology`, associate every model system, cohort, assay/readout, NGS/bioinformatics step, control, dataset/split, and baseline/ablation with the specific Figure(s)/Table(s)/Panel(s) where it is used or shown.
   - For each figure and table in `figures_and_tables`, always provide:
     - **Goal & Takeaway:** Hypothesis/question tested and bottom-line conclusion.
     - **Experiment / Computational Design:** Exact groups, controls, `n`, timepoints, assays/readouts, or datasets/splits/ablations/baselines for *that* figure or table.
     - **Results:** Quantitative and mechanistic findings (panel-by-panel when multi-panel, e.g., `A`, `B`, `C`), including effect sizes, metrics (IC50, neutralization titers, AUROC, Spearman ρ, perplexity, etc.), statistical significance, and negative controls.

3. **Critical Appraisal & Resource Extraction**
   - Distinguish **author-stated limitations** from **independent methodological caveats** (e.g., sequence-homology leakage in pLM benchmarks, batch effects in scRNA-seq, small cohort `n`, lack of orthogonal/in vivo validation, animal-to-human translatability).
   - Extract all public code repos (GitHub/Hugging Face), sequencing accessions (GEO/SRA/ENA), PDB IDs, model weights, and key cited references.

## Validation Checklist

Before finalizing any synthesis output (manual or automated), verify:
- [ ] Output strictly conforms to [references/schema.json](./references/schema.json).
- [ ] `executive_summary.tldr` is structured in nested Markdown bullet points (`Background (Challenge)`, `New Invention` → `Method` / `Result`, `Significance`) blending self-contained context with direct citations/quotes.
- [ ] Every item in `executive_summary.key_contributions` opens with a one-sentence high-level summary clearly stating what the contribution addresses, followed by technical specifics.
- [ ] Domain-specific methodology block(s) match `paper_type`, and each model system, cohort, assay/readout, pipeline step, control, dataset, and baseline is explicitly associated with its corresponding Figure(s)/Table(s)/Panel(s).
- [ ] Every main Figure and Table in the paper has its own entry in `figures_and_tables` with `page_number`, an embedded visual (rendered via `scripts/render_pdf_pages.swift` for Markdown reports), and all three required components (`goal_and_takeaway`, `experiment_design`, `results`).
- [ ] `suggested_local_filename` follows `YYYY_JOURNAL_NAME_ABBREVIATION_First_Author_Last_Name_Abbreviated_Title.pdf`.
- [ ] Raw PDF binary data is never uploaded to cloud storage.
