# Wikidata Properties For Citation Ecology

Use Wikidata as a metadata source, not as a final intellectual-history authority.

## Useful Properties

| Property | Meaning | Use |
|---|---|---|
| P101 | field of work | Broad disciplinary overlap |
| P106 | occupation | Scholar/historian/sinologist/professor hints |
| P108 | employer | Shared institution |
| P135 | movement | Sometimes useful for intellectual movement |
| P1416 | affiliation | Institutional or organizational affiliation |
| P184 | doctoral advisor | Direct genealogical relation |
| P185 | doctoral student | Direct genealogical relation |
| P69 | educated at | Training background |
| P463 | member of | Society/school/organization memberships |

## Interpretation Rules

- Shared employer is not the same as shared school.
- Shared field is not the same as shared method.
- Missing Wikidata data is not evidence that no relation exists.
- For living scholars and humanities scholars, Wikidata may be sparse or uneven.
- Always show QIDs or labels so false matches can be corrected.

## Counter-Position Workflow

To identify missing opposing scholars, combine Wikidata with one of:

- User-provided thesis.
- User-provided topic keywords.
- A curated counter-canon JSON file.
- Additional catalog or article search.

Example counter-canon JSON:

```json
[
  {
    "name": "Example Scholar",
    "position": "Critiques database-driven literary history",
    "reason": "Useful counterweight for a DH-heavy bibliography"
  }
]
```
