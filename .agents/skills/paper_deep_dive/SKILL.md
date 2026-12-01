---
name: paper_deep_dive
description: >-
  Answer targeted technical, mechanistic, biophysical, statistical, or
  methodological questions connected to a scientific paper—operating in
  `conceptual` mode by default for substantive domain deep dives (e.g., "how
  well does TCR–pMHC affinity translate to NFAT signaling?") and in
  `paper_audit` mode ONLY when asked whether/how the paper itself mentions,
  tests, or provides evidence for a specific claim or method (e.g., "did the
  paper mention what statistical method is used for validation of true
  positive?"). Logs every result into a persistent Deep Dive section supporting
  both chained follow-up questions and arbitrarily nested sub-questions.
---

# Paper Deep Dive (Targeted Q&A & Chained/Nested Knowledge Log)

Use this skill whenever the user asks a **specific question** connected to a scientific paper (rather than requesting a full end-to-end breakdown, which belongs to `paper-synthesis`). Every deep dive logs its result into a persistent `## Deep Dive` section that preserves **nested sub-question trees** and **chained follow-ups**.

## Crucial First Step: Classify the Question Mode

Before investigating, decide which of two modes matches the user's intent—**do NOT run a "does the paper contain evidence?" audit unless the user actually asks for one**:

1. **`conceptual` Mode (Default for paper-inspired scientific / mechanistic / comparative questions):**
   - **When to use:** The user asks a substantive scientific, biophysical, biological, statistical, or methodological question related to the paper's topic, mechanism, or assay design—**without** asking whether the paper mentions, proves, or reports it.
     - *Examples:* *"How well does TCR–pMHC affinity translate to activation and to NFAT signaling, if other factors are controlled?"*, *"How well does viral pMHC presentation mimic APC presentation + NFAT signaling?"*, *"Why does sequence-identity clustering at 30% still leak remote homologs in pLMs?"*
   - **How to answer:** Answer the underlying scientific question directly, deeply, and quantitatively using domain knowledge and primary scientific literature (`search_web` when helpful to verify exact studies, numbers, and mechanisms). Read the paper only enough to understand its specific constructs/assay context so you can ground your explanation in `paper_connection`—**do NOT** frame the answer around "Not Mentioned in Paper / Partially Reported" or attach `Verdict` / `Searched Locations` blocks.
2. **`paper_audit` Mode (ONLY when explicitly asked about what the paper itself reports, tests, uses, or evidences):**
   - **When to use:** The user explicitly asks whether or how **the paper itself** mentions, measures, validates, implements, or provides evidence for something.
     - *Examples:* *"Did the paper mention what statistical method is used for validation of true positive?"*, *"What sequence-identity cutoff did the authors use?"*, *"Does the paper show CD8 expression on their J76 cells?"*
   - **How to answer:** Exhaustively audit the raw paper PDF (Main Text, Results, Methods/STAR Methods, Figure/Table Legends, Supplementary text) across exact terms and synonyms, classify a strict `verdict` (`Explicitly Reported` | `Partially Reported` | `Inferred from Figures / Data / Code` | `Not Mentioned in Paper`), include verbatim quotes with `(Section, p. X, Fig./Table Y)`, and log `searched_locations` when absent or partial.

## Core Principles

1. **Match the User's Intent (`conceptual` vs. `paper_audit`):** Never deflect a conceptual scientific question into an audit of what the paper omitted, and never fabricate paper citations during a `paper_audit`.
2. **Deep Technical & Quantitative Rigor:** Preserve exact mechanisms, biophysical regimes, statistical tests, equations (LaTeX), quantitative benchmarks, and key primary literature citations (`references` in `conceptual` mode; verbatim `evidence` in `paper_audit` mode).
3. **Always Log to a `## Deep Dive` Section:** Every invocation creates (if absent) or updates the paper's `## Deep Dive` section so insights accumulate as a durable knowledge log.
4. **First-Class Nesting & Chains:**
   - **Nested Sub-Questions (`parent_id`)**: Drill down into a specific aspect of an existing entry. Uses hierarchical IDs (`DD-1` → `DD-1.1` → `DD-1.1.1`; sibling `DD-1.2`) and nests visually under the parent in both the `Deep Dive Map` and headings.
   - **Chained Follow-Ups (`chained_from`)**: Link sequential or cross-branch questions triggered by one or more prior entries (e.g., `DD-2` chained from `DD-1.2`, or `DD-1.1` nested under and chained from `DD-1`), with a concise `chain_context` note.
   - **Lineage Continuity**: Before answering any nested or chained question, always read its ancestor/chained entries first so the follow-up builds directly on prior findings without redundant repetition.

## Workflow

### 1. Locate the Paper, Existing Deep Dive Log & Mode

1. Identify the target paper folder under `data/<YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle>/` (if present) and any active breakdown Markdown file/artifact.
2. Classify the question as **`conceptual`** (default) or **`paper_audit`** (only if asking whether/how the paper itself reports/evidences something).
3. Check existing deep-dive entries to determine whether the new question is a new root (`parent_id: null`), nested (`parent_id: "DD-..."`), and/or chained (`chained_from: ["DD-..."]`):
   ```bash
   python3 .agents/skills/paper_deep_dive/scripts/log_deep_dive.py list \
     --json data/<folder>/deep_dives.json
   ```

### 2. Load Lineage Context (For Nested or Chained Questions)

If nesting under `parent_id` or chaining from prior `DD-*` entries, inspect the prior lineage first:
```bash
python3 .agents/skills/paper_deep_dive/scripts/log_deep_dive.py show \
  --json data/<folder>/deep_dives.json \
  --id DD-1 \
  --with-lineage
```

### 3. Investigate According to Mode

- **In `conceptual` mode:**
  1. Skim the relevant section of the paper breakdown (or PDF) strictly to understand the exact assay/constructs/system the user is referencing (e.g., how Process A works in the paper).
  2. Research the scientific question deeply using domain expertise and targeted literature search (`search_web`) to verify quantitative relationships, classic/recent benchmark papers, mechanistic models, and key exceptions/boundary conditions.
  3. Synthesize a crisp, deeply technical answer directly addressing the question, plus a brief `paper_connection` linking back to the paper's setup and primary literature citations in `references`.
- **In `paper_audit` mode (only when asked whether the paper has evidence / mentions X):**
  1. Search the full raw PDF across exact terms and domain synonyms (e.g., via `.venv/bin/python` + `pypdfium2` page-indexed search and `read_file` on relevant pages/figure PNGs).
  2. Check Results, Methods/STAR Methods, Figure/Table Legends, and Supplementary mentions before assigning `Not Mentioned in Paper`.
  3. Record verbatim quotes with `(Section, p. X, Fig./Table Y)` and `searched_locations`.

### 4. Log the Result into the `## Deep Dive` Section

Follow [references/deep_dive_schema.json](./references/deep_dive_schema.json) and [references/markdown_template.md](./references/markdown_template.md).

Use [scripts/log_deep_dive.py](./scripts/log_deep_dive.py) (`add` for new entries, `update --id DD-...` to refine/re-answer an existing entry) to save `deep_dives.json` and deterministically render `deep_dives.md` (plus optional `--embed-in <breakdown.md>`):

```bash
python3 .agents/skills/paper_deep_dive/scripts/log_deep_dive.py add \
  --json data/<folder>/deep_dives.json \
  --paper-title "<Paper Title>" \
  --doi "<DOI>" \
  --local-pdf "<YYYY_JOURNAL_ABBR_FirstAuthor_AbbrevTitle.pdf>" \
  --embed-in "<optional_breakdown.md>" \
  --stdin <<'EOF'
{
  "mode": "conceptual",
  "parent_id": null,
  "chained_from": [],
  "chain_context": null,
  "question": "...",
  "answer": "...",
  "paper_connection": "...",
  "references": ["..."],
  "caveats_and_gaps": ["..."],
  "suggested_followups": ["..."],
  "anchor_sections": ["..."]
}
EOF
```

- For `paper_audit` mode, set `"mode": "paper_audit"`, `"verdict": "<Explicitly Reported|Partially Reported|Inferred from Figures / Data / Code|Not Mentioned in Paper>"`, `"evidence": [...]`, and `"searched_locations": [...]`.
- For automated Gemini API integration, see [references/gemini_prompt.md](./references/gemini_prompt.md).

### 5. Respond Clearly to the User

In your direct reply:
1. Reference the **Deep Dive ID** (and parent/chain link if nested or chained).
2. Present the rigorous technical answer directly (with key literature citations in `conceptual` mode, or verdict + verbatim paper evidence in `paper_audit` mode).
3. Include clickable links to the updated `deep_dives.md` (and embedded breakdown file if updated).
4. Suggest 1–2 concrete follow-up questions the user can immediately nest or chain.

## Validation Checklist

Before finalizing any deep dive, verify:
- [ ] Mode (`conceptual` vs. `paper_audit`) accurately matches what the user actually asked—paper-evidence auditing was ONLY performed if the user asked whether/how the paper mentions, reports, or evidences something.
- [ ] In `conceptual` mode: the scientific question is answered directly with rigorous mechanistic/quantitative detail, verified literature `references`, and clean `paper_connection` (no unnecessary `Verdict` or `Searched Locations`).
- [ ] In `paper_audit` mode: the raw PDF was audited directly, `verdict` is accurate, and claims are backed by verbatim citations (or explicit `searched_locations` if absent).
- [ ] Nested (`parent_id`) and chained (`chained_from`) relationships point to valid existing `DD-*` IDs, and prior lineage was consulted before answering.
- [ ] The `## Deep Dive` section (with `### Deep Dive Map`) is cleanly updated in `deep_dives.md` (and any active breakdown Markdown file).
