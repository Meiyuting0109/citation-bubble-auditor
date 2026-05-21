---
name: citation-bubble-auditor
description: Audit a bibliography, Zotero collection, CSL JSON export, BibTeX file, RIS file, manuscript bibliography, or citation list for citation bubbles and over-dependence on the same scholars, institutions, schools, languages, periods, or intellectual camps. Use when the user asks whether a literature review, dissertation chapter, paper bibliography, or research library is trapped in one scholarly circle; when they ask for citation ecology, bibliography diversity, missing counter-position, or literature-review bias analysis.
---

# Citation Bubble Auditor

## Overview

This skill audits the ecology of a research bibliography: who dominates it, what intellectual or institutional clusters appear, and what counter-positions may be missing. It is designed for graduate research workflows, especially humanities and digital-humanities projects.

## Core Distinctions

- A Zotero library measures holdings, not actual manuscript citations. Say this clearly unless the user gives a draft, footnotes, or bibliography.
- A bibliography measures included sources, not necessarily what the argument depends on most. Ask for the thesis when interpreting missing positions.
- Wikidata can suggest fields, institutions, advisors, memberships, and movements, but it usually cannot prove a scholar's "academic stance." Treat stance labels as hints requiring human verification.
- Missing opposing scholars cannot be inferred from names alone. To evaluate absence, use a topic, thesis, method, or curated counter-canon list.

## Input Decision Tree

Prefer the source closest to the actual paper:

1. BibTeX / RIS / CSL JSON export: best for stable structured data.
2. Manuscript bibliography or footnotes as `.txt` / `.md`: best for a specific chapter or paper.
3. PDF with references: useful for quick screening, but check `quality_flags`.
4. Zotero collection via local API: useful when Zotero Desktop is running.
5. Whole Zotero library: useful for "my general reading ecology," weaker for a single paper.

If Zotero API fails, do not block. Ask the user to export one of:

- `CSL JSON`
- `BibTeX`
- `RIS`
- plain text bibliography copied from Word/Google Docs/Markdown

## Quick Script

Use `scripts/citation_ecology.py` for a first-pass report.

Fast one-line audit for a PDF:

```bash
python3 scripts/citation_ecology.py --source pdf --input paper.pdf --format short --output paper-audit.txt
```

Readable Markdown audit for Obsidian or manual reading:

```bash
python3 scripts/citation_ecology.py --source pdf --input paper.pdf --format md --output paper-audit.md
```

Faster PDF mode when references are at the end:

```bash
python3 scripts/citation_ecology.py --source pdf --input paper.pdf --pdf-tail-pages 5 --format md --output paper-audit.md
```

JSON summary for Codex to interpret with low token use:

```bash
python3 scripts/citation_ecology.py --source auto --input bibliography.bib --format json --output bibliography-summary.json
```

Batch audit a folder of PDFs:

```bash
python3 scripts/citation_ecology.py --source auto --batch-folder /path/to/pdfs --batch-glob '*.pdf' --output batch-audit.csv
```

Parallel batch audit:

```bash
python3 scripts/citation_ecology.py --source auto --batch-folder /path/to/pdfs --batch-glob '*.pdf' --pdf-tail-pages 5 --jobs 4 --output batch-audit.csv
```

Auto-detect file type:

```bash
python3 scripts/citation_ecology.py --source auto --input bibliography.bib --output citation-bubble-audit.md
```

Analyze plain text bibliography:

```bash
python3 scripts/citation_ecology.py --source text --input bibliography.txt --output citation-bubble-audit.md
```

Analyze CSL JSON, BibTeX, or RIS:

```bash
python3 scripts/citation_ecology.py --source csl-json --input export.json --output citation-bubble-audit.md
python3 scripts/citation_ecology.py --source bibtex --input export.bib --output citation-bubble-audit.md
python3 scripts/citation_ecology.py --source ris --input export.ris --output citation-bubble-audit.md
```

Analyze a PDF directly:

```bash
python3 scripts/citation_ecology.py --source pdf --input paper.pdf --output citation-bubble-audit.md
```

Analyze running Zotero:

```bash
python3 scripts/citation_ecology.py --source zotero-api --output citation-bubble-audit.md
```

Include Wikidata hints for the top authors:

```bash
python3 scripts/citation_ecology.py --source auto --input bibliography.bib --wikidata --output citation-bubble-audit.md
```

Compare against a manually curated counter-position list:

```bash
python3 scripts/citation_ecology.py --source auto --input bibliography.bib --countercanon countercanon.json --output citation-bubble-audit.md
```

## Report Shape

Use `references/report-template.md` as the output standard. A useful report usually contains:

- Executive diagnosis: low, medium, or high citation-bubble risk.
- Top five scholars by item count or actual citation count.
- Concentration metrics: top-5 share, top-10 share, and HHI.
- Cluster hints: shared institution, field, advisor/student relation, movement, or membership.
- Diversity checks: publication years, item types, languages if available, regions, and disciplines.
- Missing counter-positions: only when a topic/thesis or counter-canon is available.
- Action list: what to add, what to verify, and what to read next.

Default output is `--format md`, a readable Markdown report with YAML frontmatter, a one-paragraph interpretation, tables, and next steps. Use `--format short` when the user wants speed. Use `--format json` when Codex should read only the summary and write a short interpretation instead of loading references or PDF text. Use `--format full` for the older detailed machine-style report.

For long PDFs, use `--pdf-tail-pages N` to extract only the final N pages. This is much faster when references are at the end. If the result has `no_references_detected` or looks suspicious, rerun without `--pdf-tail-pages`. For large folders, add `--jobs 4` or another modest worker count; avoid very high values because `pdftotext` is already fast and disk I/O can become the bottleneck.

Batch CSV columns include `quality_flags`. Treat rows with `unusually_many_references_check_parsing`, `top_author_looks_like_extraction_noise`, or `top_author_looks_like_non_author_text` as screening results that need manual review.

## Wikidata Use

For top authors, retrieve only lightweight Wikidata metadata. See `references/wikidata-properties.md`.

Recommended claims:

- P101 field of work
- P106 occupation
- P108 employer
- P135 movement
- P1416 affiliation
- P184 doctoral advisor
- P185 doctoral student
- P69 educated at
- P463 member of

Do not overstate relationships. If two scholars share an employer or field, call it "shared metadata," not proof of a school.

## Humanities Interpretation

When the bibliography concerns classical Chinese literature, history, or digital humanities, add discipline-aware questions:

- Is the bibliography dominated by literary interpretation, social history, philology, or digital methods?
- Are database-driven claims balanced with close reading?
- Are canonical authors overrepresented compared with local, marginal, religious, women, or manuscript/epigraphic sources?
- Are English-language DH debates over-weighted relative to Chinese/Japanese scholarship, or the reverse?
- Does the bibliography include scholars who would object to the method, not only scholars who enable it?

## Safety

- Read Zotero data only. Do not create, edit, tag, or delete Zotero records for this report unless the user explicitly asks.
- When matching scholars to Wikidata, show uncertainty and QIDs so the user can catch false matches.
- If a result is based on Zotero holdings rather than actual draft citations, label it as "library ecology," not "citation ecology."
