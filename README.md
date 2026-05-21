citation-bubble-auditor
A local MCP tool that audits research bibliographies for citation bubbles — patterns of over-concentration in authors, journals, or time periods that narrow a paper's intellectual scope without the author noticing.
Designed for researchers who want a quick, automated sanity check on their reference list before submission.

What It Detects
DimensionWhat It MeasuresAuthor concentrationHHI + top-5/10 share across all cited authorsJournal/venue concentrationWhether refs cluster around one or two outletsTemporal biasWhether refs skew too recent or lack historical depthDocument-type diversityMix of journal articles, books, chapters, reports
Optional Wikidata integration surfaces shared institutional affiliations, advisor–student relationships, and intellectual movement overlap among top-cited authors.

Supported Input Formats

Zotero local API (requires Zotero Desktop running)
CSL JSON export
BibTeX / RIS
PDF (extracts references via pdftotext)
Plain-text bibliography


Quick Start
bash# CSL JSON (e.g. exported from Zotero or Paperpile)
python3 scripts/citation_ecology.py \
  --source auto \
  --input bibliography.json \
  --format md \
  --topic "your research topic" \
  --output audit.md

# PDF (last 5 pages only, faster)
python3 scripts/citation_ecology.py \
  --source pdf \
  --input paper.pdf \
  --pdf-tail-pages 5 \
  --format md \
  --output audit.md

# With Wikidata hints for top authors (+15–30 sec)
python3 scripts/citation_ecology.py \
  --source auto \
  --input bibliography.bib \
  --wikidata \
  --output audit.md

# Batch audit a folder of PDFs
python3 scripts/citation_ecology.py \
  --source auto \
  --batch-folder ./papers \
  --batch-glob "*.pdf" \
  --jobs 4 \
  --output batch-audit.csv

Output Example
## 多維風險矩陣

| 維度              | 指標                              | 風險         |
|---|---|:---:|
| 作者集中度        | HHI 0.0131，top-5 share 8.8%     | 🟢 LOW      |
| 期刊/出版來源集中度 | HHI 0.9093，2 個不同來源          | 🔴 HIGH     |
| 年份分佈          | 67% 來自近3年                     | 🟡 MEDIUM   |
| 文獻類型多元性    | 1 種文獻類型                      | 🟡 MEDIUM   |
When --topic or --thesis is provided, high-frequency authors whose names appear in the topic text are annotated as ✅ topic-essential, distinguishing necessary concentration from habitual over-citation.

Parameters
ParameterDescription--sourceauto, csl-json, bibtex, ris, pdf, text, zotero-api--inputPath to input file--formatmd (default), json, short, full--topicResearch topic — enables topic-essential annotation--thesisWorking thesis or interpretive lens--wikidataFetch Wikidata metadata for top authors--countercanonJSON list of expected counter-position scholars--pdf-tail-pagesExtract only final N pages from PDF (faster)--batch-folderFolder for batch audit--jobsParallel workers for batch mode

MCP Integration
This tool runs as an MCP server via scripts/mcp_server.py. Add it to your MCP client config to call audit_citations directly from Claude or other MCP-compatible clients.

Version
Current: v0.3.0

v0.3.0 — Multi-dimension risk matrix, journal/venue concentration, temporal bias analysis, topic-essential annotation, improved Wikidata hint
v0.2.0 — Initial release with author HHI, Wikidata integration, counter-canon comparison
