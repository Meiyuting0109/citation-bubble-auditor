#!/usr/bin/env python3
"""Generate a first-pass citation bubble audit.

Inputs:
- Zotero local API JSON from a running Zotero Desktop instance.
- CSL JSON export from Zotero, Better BibTeX, Paperpile, Mendeley, etc.
- BibTeX, RIS, or a plain bibliography/text file.

The script is intentionally conservative. It reports concentration and metadata
hints; it does not claim to know intellectual stance unless a curated
counter-canon or user thesis is supplied.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import collections
import csv
import datetime as dt
import json
import math
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

USER_AGENT = "CitationBubbleAuditor/0.2 (local research audit)"

ZOTERO_API = "http://localhost:23119/api/users/0"

WIKIDATA_ENTITY_PROPS = {
    "P101": "field of work",
    "P106": "occupation",
    "P108": "employer",
    "P135": "movement",
    "P1416": "affiliation",
    "P184": "doctoral advisor",
    "P185": "doctoral student",
    "P69": "educated at",
    "P463": "member of",
}


def http_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read().decode("utf-8"))


def http_json_with_headers(url: str, timeout: int = 20) -> Tuple[Any, Dict[str, str]]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        headers = dict(res.headers.items())
        data = json.loads(res.read().decode("utf-8"))
    return data, headers


def fetch_zotero_items(collection_key: Optional[str], limit: int) -> List[Dict[str, Any]]:
    base = f"{ZOTERO_API}/items"
    if collection_key:
        base = f"{ZOTERO_API}/collections/{collection_key}/items"

    items: List[Dict[str, Any]] = []
    start = 0
    page_size = 100

    while len(items) < limit:
        params = {
            "format": "json",
            "include": "data",
            "limit": str(min(page_size, limit - len(items))),
            "start": str(start),
            "sort": "dateModified",
            "direction": "desc",
        }
        url = base + "?" + urllib.parse.urlencode(params)
        page, headers = http_json_with_headers(url, timeout=10)
        if not page:
            break
        items.extend(page)
        start += len(page)
        total = int(headers.get("Total-Results", "0") or "0")
        if start >= total:
            break
    return items


def load_csl_json(path: Path) -> List[Dict[str, Any]]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("items", data.get("references", []))
    if not isinstance(data, list):
        raise ValueError("CSL JSON input must be a list of items or an object with items/references.")
    return data


def extract_bibtex_field(body: str, field: str) -> Optional[str]:
    pattern = re.compile(rf"\b{re.escape(field)}\s*=\s*([{{\"])", re.IGNORECASE)
    match = pattern.search(body)
    if not match:
        return None
    start = match.end()
    opener = match.group(1)
    closer = "}" if opener == "{" else '"'
    depth = 1 if opener == "{" else 0
    chars = []
    i = start
    while i < len(body):
        ch = body[i]
        if opener == "{":
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
        elif ch == closer:
            break
        chars.append(ch)
        i += 1
    return normalize_space("".join(chars))


def split_author_string(raw: str, source: str) -> List[str]:
    raw = normalize_space(raw)
    if not raw:
        return []
    if source == "bibtex":
        parts = re.split(r"\s+\band\b\s+", raw, flags=re.IGNORECASE)
    else:
        parts = re.split(r"\s+(?:and|&)\s+|;|；|、", raw, flags=re.IGNORECASE)
        comma_name_re = re.compile(r"([A-Z][A-Za-zÀ-ȕ́'’.\-]+),\s+((?:[A-Z]\.?\s*){1,4})")
        expanded = []
        for part in parts:
            matches = list(comma_name_re.finditer(part))
            if len(matches) >= 2:
                expanded.extend(match.group(0) for match in matches)
            else:
                expanded.append(part)
        parts = expanded
    names = []
    for part in parts:
        name = normalize_space(part.strip(" ,.;:："))
        name = re.sub(r",?\s+et al\.?$", "", name, flags=re.IGNORECASE)
        if not name:
            continue
        if "," in name and re.search(r"[A-Za-z]", name):
            bits = [normalize_space(bit) for bit in name.split(",") if normalize_space(bit)]
            if len(bits) == 2:
                name = f"{bits[1]} {bits[0]}"
        names.append(name)
    return names


def load_bibtex_records(path: Path) -> List[Dict[str, Any]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    records: List[Dict[str, Any]] = []
    for match in re.finditer(r"@(\w+)\s*\{", text):
        item_type = match.group(1).lower()
        start = match.end()
        depth = 1
        i = start
        while i < len(text) and depth:
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
            i += 1
        body = text[start : i - 1]
        raw_authors = extract_bibtex_field(body, "author") or extract_bibtex_field(body, "editor") or ""
        year = extract_bibtex_field(body, "year") or extract_bibtex_field(body, "date") or ""
        title = extract_bibtex_field(body, "title") or ""
        records.append(
            {
                "itemType": f"bibtex-{item_type}",
                "authors": split_author_string(raw_authors, "bibtex"),
                "date": year,
                "title": title,
            }
        )
    return records


def load_ris_records(path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    current: Dict[str, Any] = {"authors": []}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if len(line) < 6 or line[2:6] != "  - ":
            continue
        tag = line[:2]
        value = normalize_space(line[6:])
        if tag == "TY":
            current = {"itemType": f"ris-{value.lower()}", "authors": []}
        elif tag in {"AU", "A1", "ED"} and value:
            current.setdefault("authors", []).extend(split_author_string(value, "text"))
        elif tag in {"PY", "Y1", "DA"} and value:
            current["date"] = value
        elif tag in {"TI", "T1"} and value:
            current["title"] = value
        elif tag == "ER":
            records.append(current)
            current = {"authors": []}
    if current.get("authors") or current.get("title"):
        records.append(current)
    return records


def parse_text_bibliography_line(line: str) -> Optional[Dict[str, Any]]:
    line = normalize_space(line)
    if not line or line.startswith("#"):
        return None
    line = re.sub(r"^\s*[-*\d.）)、]+\s*", "", line)
    year_match = re.search(r"(1[5-9]\d{2}|20\d{2})", line)
    year = year_match.group(1) if year_match else ""
    if year_match:
        author_part = line[: year_match.start()]
    else:
        author_part = line
        for marker in ("：", ":"):
            if marker in author_part:
                author_part = author_part.split(marker, 1)[0]
                break
        if author_part == line:
            if "." in author_part:
                first, rest = author_part.split(".", 1)
                if len(first) <= 80:
                    author_part = first
        elif "." in author_part:
            first, rest = author_part.split(".", 1)
            if len(first) <= 80:
                author_part = first
    author_part = re.sub(r"\(\d{4}.*?\)", "", author_part)
    author_part = re.sub(r"\b(19|20)\d{2}\b.*$", "", author_part)
    author_part = re.sub(r"\s*\(\s*$", "", author_part)
    author_part = re.sub(r",?\s+et al\.?\s*$", "", author_part, flags=re.IGNORECASE)
    if "National Ancient Books Work" in author_part:
        return {"itemType": "bibliography-line", "authors": [normalize_space(author_part)], "date": year, "title": line}
    authors = split_author_string(author_part, "text")
    if not authors:
        return None
    return {"itemType": "bibliography-line", "authors": authors, "date": year, "title": line}


REFERENCE_START_RE = re.compile(r"^(?:National Ancient Books Work|[A-Z][^\n]{0,180}\(\d{4}[a-z]?\))")


def text_reference_entries(text: str) -> List[str]:
    entries: List[str] = []
    current: List[str] = []
    in_references = "References" not in text
    for raw_line in text.splitlines():
        line = normalize_space(raw_line.replace("\u00ad", ""))
        if not line:
            continue
        if line == "References":
            in_references = True
            continue
        if not in_references:
            continue
        if line.startswith("© The Author") or line.startswith("For commercial re-use"):
            break
        if line.startswith("Downloaded from ") or re.match(r"^\d{3,4}\s+", line):
            continue
        if (
            line in {"Full Paper", "J. Liu et al."}
            or line.startswith("Leveraging generative AI")
            or "Digital Scholarship in the Humanities" in line
        ):
            continue
        if REFERENCE_START_RE.match(line):
            if current:
                entries.append(normalize_space(" ".join(current)))
            current = [line]
        elif current:
            current.append(line)
    if current:
        entries.append(normalize_space(" ".join(current)))
    if entries:
        return entries
    return [normalize_space(line) for line in text.splitlines() if normalize_space(line)]


def load_text_records(path: Path) -> List[Dict[str, Any]]:
    records = []
    text = path.read_text(encoding="utf-8", errors="replace")
    for entry in text_reference_entries(text):
        record = parse_text_bibliography_line(entry)
        if record:
            records.append(record)
    return records


def pdf_page_count(path: Path) -> Optional[int]:
    try:
        result = subprocess.run(["pdfinfo", str(path)], check=True, capture_output=True, text=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None
    match = re.search(r"^Pages:\s+(\d+)", result.stdout, flags=re.MULTILINE)
    return int(match.group(1)) if match else None


def pdf_to_text(path: Path, tail_pages: int = 0) -> str:
    cmd = ["pdftotext", "-raw"]
    if tail_pages > 0:
        pages = pdf_page_count(path)
        if pages:
            start = max(1, pages - tail_pages + 1)
            cmd.extend(["-f", str(start), "-l", str(pages)])
    cmd.extend([str(path), "-"])
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
    except FileNotFoundError as exc:
        raise RuntimeError("pdftotext is required for --source pdf. Install poppler first.") from exc
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        raise RuntimeError(f"pdftotext failed for {path}: {stderr}") from exc
    return result.stdout


def load_pdf_records(path: Path, tail_pages: int = 0) -> List[Dict[str, Any]]:
    text = pdf_to_text(path, tail_pages=tail_pages)
    records = []
    for entry in text_reference_entries(text):
        record = parse_text_bibliography_line(entry)
        if record:
            records.append(record)
    return records


def detect_source(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return "pdf"
    if suffix in {".json", ".csl"}:
        return "csl-json"
    if suffix in {".bib", ".bibtex"}:
        return "bibtex"
    if suffix == ".ris":
        return "ris"
    return "text"


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def person_name_from_zotero_creator(creator: Dict[str, Any]) -> Optional[str]:
    if not isinstance(creator, dict):
        return None
    if creator.get("name"):
        return normalize_space(str(creator["name"]))
    first = normalize_space(str(creator.get("firstName", "")))
    last = normalize_space(str(creator.get("lastName", "")))
    if first and last:
        return f"{first} {last}"
    return first or last or None


def person_name_from_csl(person: Dict[str, Any]) -> Optional[str]:
    if not isinstance(person, dict):
        return None
    literal = person.get("literal")
    if literal:
        return normalize_space(str(literal))
    given = normalize_space(str(person.get("given", "")))
    family = normalize_space(str(person.get("family", "")))
    if given and family:
        return f"{given} {family}"
    return given or family or None


def name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", name.lower())


def zotero_record_to_authors(item: Dict[str, Any]) -> Tuple[str, List[str], Dict[str, Any]]:
    data = item.get("data", item)
    item_type = data.get("itemType", "")
    if item_type in {"attachment", "note", "annotation"}:
        return item_type, [], data
    authors = []
    for creator in data.get("creators", []) or []:
        ctype = creator.get("creatorType", "author")
        if ctype in {"author", "bookAuthor", "editor"}:
            name = person_name_from_zotero_creator(creator)
            if name:
                authors.append(name)
    return item_type, authors, data


def csl_record_to_authors(item: Dict[str, Any]) -> Tuple[str, List[str], Dict[str, Any]]:
    item_type = str(item.get("type", "unknown"))
    people = item.get("author") or item.get("editor") or []
    authors = [name for name in (person_name_from_csl(p) for p in people) if name]
    return item_type, authors, item


def simple_record_to_authors(item: Dict[str, Any]) -> Tuple[str, List[str], Dict[str, Any]]:
    item_type = str(item.get("itemType", item.get("type", "unknown")))
    authors = [normalize_space(str(author)) for author in item.get("authors", []) if normalize_space(str(author))]
    return item_type, authors, item


def extract_year(data: Dict[str, Any]) -> Optional[int]:
    for key in ("date", "issued", "event-date"):
        value = data.get(key)
        if isinstance(value, str):
            match = re.search(r"(1[5-9]\d{2}|20\d{2})", value)
            if match:
                return int(match.group(1))
        if isinstance(value, dict):
            parts = value.get("date-parts")
            if parts and parts[0]:
                try:
                    return int(parts[0][0])
                except (TypeError, ValueError):
                    pass
    return None


def extract_venue(data: Dict[str, Any], source_kind: str) -> Optional[str]:
    """Extract journal/venue name from a record regardless of source format."""
    # CSL-JSON and Zotero API
    for key in ("container-title", "journalAbbreviation", "publisher", "collection-title"):
        val = data.get(key)
        if val and isinstance(val, str):
            return normalize_space(val)
    # Zotero data wrapper
    inner = data.get("data", {})
    if inner:
        for key in ("publicationTitle", "publisher", "bookTitle", "encyclopediaTitle"):
            val = inner.get(key)
            if val and isinstance(val, str):
                return normalize_space(val)
    return None


def analyze_records(records: Sequence[Dict[str, Any]], source_kind: str) -> Dict[str, Any]:
    author_counts: collections.Counter[str] = collections.Counter()
    author_display: Dict[str, str] = {}
    type_counts: collections.Counter[str] = collections.Counter()
    year_counts: collections.Counter[int] = collections.Counter()
    venue_counts: collections.Counter[str] = collections.Counter()
    item_count = 0
    authored_item_count = 0

    if source_kind == "zotero-api":
        converter = zotero_record_to_authors
    elif source_kind == "csl-json":
        converter = csl_record_to_authors
    else:
        converter = simple_record_to_authors

    for record in records:
        item_type, authors, data = converter(record)
        if item_type in {"attachment", "note", "annotation"}:
            continue
        item_count += 1
        type_counts[item_type or "unknown"] += 1
        year = extract_year(data)
        if year:
            year_counts[year] += 1
        venue = extract_venue(data, source_kind)
        if venue:
            venue_counts[venue] += 1
        if authors:
            authored_item_count += 1
        for author in authors:
            key = name_key(author)
            author_display.setdefault(key, author)
            author_counts[key] += 1

    total_author_mentions = sum(author_counts.values())
    top = [
        {
            "name": author_display[key],
            "count": count,
            "share": (count / total_author_mentions) if total_author_mentions else 0.0,
            "key": key,
        }
        for key, count in author_counts.most_common(20)
    ]
    hhi = sum((count / total_author_mentions) ** 2 for count in author_counts.values()) if total_author_mentions else 0.0

    total_venue_mentions = sum(venue_counts.values())
    top_venues = [
        {"venue": v, "count": c, "share": c / total_venue_mentions if total_venue_mentions else 0.0}
        for v, c in venue_counts.most_common(10)
    ]
    venue_hhi = sum((c / total_venue_mentions) ** 2 for c in venue_counts.values()) if total_venue_mentions else 0.0

    return {
        "item_count": item_count,
        "authored_item_count": authored_item_count,
        "unique_authors": len(author_counts),
        "all_author_keys": sorted(author_counts.keys()),
        "total_author_mentions": total_author_mentions,
        "top_authors": top,
        "top5_share": sum(row["share"] for row in top[:5]),
        "top10_share": sum(row["share"] for row in top[:10]),
        "hhi": hhi,
        "type_counts": type_counts,
        "year_counts": year_counts,
        "venue_counts": venue_counts,
        "top_venues": top_venues,
        "venue_hhi": venue_hhi,
        "unique_venues": len(venue_counts),
    }


def topic_essential_authors(top_authors: Sequence[Dict[str, Any]], topic: Optional[str], thesis: Optional[str]) -> set:
    """Return name keys of authors whose names appear in topic or thesis text.

    Conservative: last-name substring match only. Treat as 'plausibly topic-essential'.
    """
    if not topic and not thesis:
        return set()
    combined = " ".join(filter(None, [topic, thesis])).lower()
    essential = set()
    for row in top_authors:
        parts = row["name"].lower().split()
        if any(part in combined for part in parts if len(part) > 2):
            essential.add(row["key"])
    return essential


def year_bias_analysis(year_counts: "collections.Counter[int]") -> Dict[str, Any]:
    """Analyse temporal distribution and return flags and a brief note."""
    if not year_counts:
        return {"flags": [], "median_year": None, "recent_3_share": 0.0, "note": ""}
    current_year = dt.datetime.now().year
    total = sum(year_counts.values())
    recent_3 = sum(c for y, c in year_counts.items() if y >= current_year - 3)
    years_present = sorted(year_counts.keys())
    median_year = years_present[len(years_present) // 2]
    flags: List[str] = []
    notes: List[str] = []
    if total > 0:
        recent_ratio = recent_3 / total
        old_ratio = sum(c for y, c in year_counts.items() if y <= current_year - 10) / total
        if recent_ratio > 0.60:
            flags.append("very_recent_heavy")
            notes.append(f"{recent_ratio:.0%} of refs from the last 3 years — foundational works may be missing.")
        if years_present and (current_year - years_present[-1]) > 5:
            flags.append("no_recent_refs")
            notes.append(f"No refs newer than {years_present[-1]} — recent literature may be absent.")
        if old_ratio < 0.10 and total >= 10:
            flags.append("shallow_historical_depth")
            notes.append("Fewer than 10% of refs are 10+ years old — historical depth may be thin.")
    return {"flags": flags, "median_year": median_year, "recent_3_share": recent_3 / total if total else 0.0, "note": " ".join(notes)}


def venue_risk_level(venue_hhi: float, unique_venues: int, item_count: int) -> str:
    if unique_venues == 0 or item_count < 5:
        return "n/a"
    if venue_hhi >= 0.15 or (unique_venues <= 3 and item_count >= 10):
        return "high"
    if venue_hhi >= 0.07:
        return "medium"
    return "low"


def search_wikidata(name: str) -> Optional[Dict[str, Any]]:
    params = {
        "action": "wbsearchentities",
        "search": name,
        "language": "en",
        "uselang": "en",
        "format": "json",
        "limit": "5",
    }
    url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(params)
    try:
        data = http_json(url, timeout=15)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return None
    for candidate in data.get("search", []):
        desc = (candidate.get("description") or "").lower()
        label = candidate.get("label") or ""
        if any(word in desc for word in ("scholar", "historian", "professor", "sinologist", "academic", "literary")):
            return {"qid": candidate.get("id"), "label": label, "description": candidate.get("description", "")}
    if data.get("search"):
        candidate = data["search"][0]
        return {"qid": candidate.get("id"), "label": candidate.get("label", ""), "description": candidate.get("description", "")}
    return None


def get_entities(qids: Iterable[str]) -> Dict[str, Any]:
    qid_list = sorted({qid for qid in qids if qid})
    if not qid_list:
        return {}
    params = {
        "action": "wbgetentities",
        "ids": "|".join(qid_list[:50]),
        "props": "labels|claims|descriptions",
        "languages": "en|zh",
        "format": "json",
    }
    url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(params)
    try:
        return http_json(url, timeout=20).get("entities", {})
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return {}


def claim_entity_ids(entity: Dict[str, Any], prop: str) -> List[str]:
    out = []
    for claim in entity.get("claims", {}).get(prop, []) or []:
        mainsnak = claim.get("mainsnak", {})
        value = mainsnak.get("datavalue", {}).get("value")
        if isinstance(value, dict) and value.get("entity-type") == "item":
            numeric_id = value.get("numeric-id")
            if numeric_id:
                out.append(f"Q{numeric_id}")
    return out


def label_for(entity: Dict[str, Any]) -> str:
    labels = entity.get("labels", {})
    if "en" in labels:
        return labels["en"]["value"]
    if "zh" in labels:
        return labels["zh"]["value"]
    return entity.get("id", "")


def wikidata_hints(authors: Sequence[Dict[str, Any]], top_n: int) -> Dict[str, Any]:
    matches = []
    qids = []
    for row in authors[:top_n]:
        match = search_wikidata(row["name"])
        if match and match.get("qid"):
            qids.append(match["qid"])
            matches.append({**row, **match})
        else:
            matches.append({**row, "qid": None, "label": "", "description": ""})
        time.sleep(0.6)

    entities = get_entities(qids)
    value_qids = []
    for match in matches:
        entity = entities.get(match.get("qid") or "", {})
        for prop in WIKIDATA_ENTITY_PROPS:
            value_qids.extend(claim_entity_ids(entity, prop))
    labels = get_entities(value_qids)

    enriched = []
    for match in matches:
        entity = entities.get(match.get("qid") or "", {})
        claims = {}
        for prop, prop_label in WIKIDATA_ENTITY_PROPS.items():
            vals = []
            for qid in claim_entity_ids(entity, prop):
                vals.append(label_for(labels.get(qid, {"id": qid})))
            if vals:
                claims[prop_label] = sorted(set(vals))
        enriched.append({**match, "claims": claims})

    relationships = infer_relationships(enriched)
    return {"authors": enriched, "relationships": relationships}


def infer_relationships(enriched: Sequence[Dict[str, Any]]) -> List[str]:
    rows = [row for row in enriched if row.get("qid")]
    relationships = []
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            shared = []
            for label in ("field of work", "employer", "educated at", "movement", "affiliation", "member of"):
                aset = set(a.get("claims", {}).get(label, []))
                bset = set(b.get("claims", {}).get(label, []))
                overlap = sorted(aset & bset)
                if overlap:
                    shared.append(f"{label}: {', '.join(overlap[:3])}")
            advisor_a = set(a.get("claims", {}).get("doctoral advisor", []))
            student_a = set(a.get("claims", {}).get("doctoral student", []))
            if b.get("label") in advisor_a:
                shared.append(f"{b['label']} appears as doctoral advisor of {a['label']}")
            if b.get("label") in student_a:
                shared.append(f"{b['label']} appears as doctoral student of {a['label']}")
            if shared:
                relationships.append(f"{a['name']} <-> {b['name']}: " + "; ".join(shared))
    return relationships


def load_countercanon(path: Optional[Path]) -> List[Dict[str, Any]]:
    if not path:
        return []
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data.get("scholars", [])
    if not isinstance(data, list):
        raise ValueError("Countercanon must be a list or an object with a scholars list.")
    return data


def missing_countercanon(countercanon: Sequence[Dict[str, Any]], observed_keys: Iterable[str]) -> List[Dict[str, Any]]:
    observed = set(observed_keys)
    missing = []
    for scholar in countercanon:
        name = str(scholar.get("name", "")).strip()
        if name and name_key(name) not in observed:
            missing.append(scholar)
    return missing


def risk_level(top5_share: float, hhi: float, unique_authors: int) -> Tuple[str, List[str]]:
    notes = []
    level = "low"
    if top5_share >= 0.50 or hhi >= 0.10:
        level = "high"
        notes.append("Top-author concentration is high.")
    elif top5_share >= 0.35 or hhi >= 0.06:
        level = "medium"
        notes.append("Top-author concentration is noticeable.")
    else:
        notes.append("Top-author concentration is not obviously high.")
    if unique_authors < 20:
        notes.append("The author pool is small; interpret concentration cautiously.")
    return level, notes


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def format_counter(counter: collections.Counter[Any], top_n: int = 10) -> str:
    if not counter:
        return "- No data."
    return "\n".join(f"- {key}: {value}" for key, value in counter.most_common(top_n))


def render_report(
    analysis: Dict[str, Any],
    source_label: str,
    wikidata: Optional[Dict[str, Any]],
    countercanon: Sequence[Dict[str, Any]],
    missing: Sequence[Dict[str, Any]],
    topic: Optional[str],
    thesis: Optional[str],
) -> str:
    level, notes = risk_level(analysis["top5_share"], analysis["hhi"], analysis["unique_authors"])
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

    lines = [
        "# Citation Bubble Audit",
        "",
        f"- Generated: {now}",
        f"- Source: {source_label}",
        f"- Topic: {topic or 'not provided'}",
        f"- Thesis/lens: {thesis or 'not provided'}",
        "",
        "## Executive Diagnosis",
        "",
        f"Bubble-risk level: **{level.upper()}**",
        "",
    ]
    lines.extend(f"- {note}" for note in notes)
    lines.extend(
        [
            "",
            "This is a first-pass citation-bubble audit. If the source is a Zotero library or collection, it measures library holdings, not necessarily actual citations in a draft.",
            "",
            "## Core Counts",
            "",
            f"- Items analyzed: {analysis['item_count']}",
            f"- Items with author/editor data: {analysis['authored_item_count']}",
            f"- Unique author/editor names: {analysis['unique_authors']}",
            f"- Total author/editor mentions: {analysis['total_author_mentions']}",
            f"- Top-5 share: {pct(analysis['top5_share'])}",
            f"- Top-10 share: {pct(analysis['top10_share'])}",
            f"- HHI: {analysis['hhi']:.4f}",
            "",
            "## Top Scholars",
            "",
            "| Rank | Scholar | Count | Share |",
            "|---:|---|---:|---:|",
        ]
    )
    for idx, row in enumerate(analysis["top_authors"][:10], 1):
        lines.append(f"| {idx} | {row['name']} | {row['count']} | {pct(row['share'])} |")

    lines.extend(
        [
            "",
            "## Item Types",
            "",
            format_counter(analysis["type_counts"]),
            "",
            "## Publication Years",
            "",
            format_counter(analysis["year_counts"]),
        ]
    )

    if wikidata:
        lines.extend(["", "## Wikidata Hints", ""])
        for row in wikidata.get("authors", []):
            qid = row.get("qid") or "no match"
            label = row.get("label") or ""
            desc = row.get("description") or ""
            lines.append(f"### {row['name']}")
            lines.append("")
            lines.append(f"- Match: {label} ({qid})")
            if desc:
                lines.append(f"- Description: {desc}")
            claims = row.get("claims", {})
            if claims:
                for key, values in claims.items():
                    lines.append(f"- {key}: {', '.join(values[:6])}")
            else:
                lines.append("- Claims: no lightweight relationship metadata found.")
            lines.append("")
        rels = wikidata.get("relationships", [])
        lines.extend(["## Relationship Signals", ""])
        if rels:
            lines.extend(f"- {rel}" for rel in rels)
        else:
            lines.append("- No direct or shared Wikidata relationship signals found among top authors.")
        lines.append("")
        lines.append("Treat these as metadata hints, not proof of intellectual alignment.")
    else:
        lines.extend(
            [
                "",
                "## Wikidata Hints",
                "",
                "- Not run. Re-run with `--wikidata` for lightweight metadata on the top authors.",
            ]
        )

    lines.extend(["", "## Missing Counter-Positions", ""])
    if countercanon:
        if missing:
            lines.append("The following scholars or positions appear in the counter-canon file but not in this source:")
            lines.append("")
            for row in missing:
                reason = row.get("position") or row.get("reason") or "counter-position candidate"
                lines.append(f"- {row.get('name')}: {reason}")
        else:
            lines.append("- No missing names from the supplied counter-canon file.")
    else:
        lines.append("- Not evaluated. Supply `--countercanon countercanon.json` plus a topic/thesis to make this section meaningful.")

    lines.extend(
        [
            "",
            "## Action List",
            "",
            "- Verify whether top scholars represent a necessary canon or an accidental dependency.",
            "- Add one or two scholars who disagree with the dominant method, archive, periodization, or interpretation.",
            "- Separate database-enabling literature from argument-shaping literature.",
            "- If this is a classical literature project, balance close reading, philology, historical context, and digital-method sources.",
            "- Re-run this audit on the actual chapter bibliography before submission.",
            "",
        ]
    )
    return "\n".join(lines)


def build_summary(
    analysis: Dict[str, Any],
    source_label: str,
    missing: Sequence[Dict[str, Any]],
    topic: Optional[str],
    thesis: Optional[str],
) -> Dict[str, Any]:
    level, notes = risk_level(analysis["top5_share"], analysis["hhi"], analysis["unique_authors"])
    v_risk = venue_risk_level(analysis["venue_hhi"], analysis["unique_venues"], analysis["item_count"])
    year_bias = year_bias_analysis(analysis["year_counts"])
    essential_keys = topic_essential_authors(analysis["top_authors"], topic, thesis)

    top_authors_annotated = []
    for row in analysis["top_authors"][:10]:
        entry = {"name": row["name"], "count": row["count"], "share": row["share"]}
        if row["key"] in essential_keys:
            entry["topic_essential"] = True
        top_authors_annotated.append(entry)

    summary = {
        "source": source_label,
        "topic": topic,
        "thesis": thesis,
        # author concentration
        "risk": level,
        "notes": notes,
        "items": analysis["item_count"],
        "authored_items": analysis["authored_item_count"],
        "unique_authors": analysis["unique_authors"],
        "total_author_mentions": analysis["total_author_mentions"],
        "top5_share": analysis["top5_share"],
        "top10_share": analysis["top10_share"],
        "hhi": analysis["hhi"],
        "top_authors": top_authors_annotated,
        # venue concentration
        "venue_risk": v_risk,
        "venue_hhi": analysis["venue_hhi"],
        "unique_venues": analysis["unique_venues"],
        "top_venues": analysis.get("top_venues", []),
        # temporal
        "years": dict(sorted(analysis["year_counts"].items())),
        "year_bias": year_bias,
        # types
        "item_types": dict(analysis["type_counts"].most_common()),
        "missing_counter_positions": list(missing),
    }
    summary["quality_flags"] = quality_flags(summary)
    return summary


def quality_flags(summary: Dict[str, Any]) -> List[str]:
    flags = []
    top_name = summary["top_authors"][0]["name"] if summary["top_authors"] else ""
    refs = int(summary["items"] or 0)
    if refs == 0:
        flags.append("no_references_detected")
    if refs > 200:
        flags.append("unusually_many_references_check_parsing")
    if any(marker in top_name for marker in ("�", "[", "]")):
        flags.append("top_author_looks_like_extraction_noise")
    if refs > 150:
        flags.append("many_references_check_if_article_or_issue")
    if top_name.lower().startswith(("retraction of", "downloaded from", "project muse", "library trends")) or "/" in top_name:
        flags.append("top_author_looks_like_non_author_text")
    if summary["unique_authors"] == 1 and refs > 5:
        flags.append("low_author_diversity_or_parse_failure")
    return flags


def render_short_summary(summary: Dict[str, Any]) -> str:
    top = summary["top_authors"][0] if summary["top_authors"] else {"name": "none", "count": 0, "share": 0.0}
    return (
        f"{summary['risk'].upper()} author-bubble risk: {summary['items']} refs, "
        f"{summary['unique_authors']} unique authors, top author {top['name']} "
        f"({top['count']}, {pct(top['share'])}), top-5 share {pct(summary['top5_share'])}, "
        f"HHI {summary['hhi']:.4f}."
        + (f" Flags: {', '.join(summary['quality_flags'])}." if summary.get("quality_flags") else "")
    )


def risk_label(risk: str) -> str:
    return {"low": "LOW / 低", "medium": "MEDIUM / 中", "high": "HIGH / 高"}.get(risk, risk.upper())


def interpret_summary(summary: Dict[str, Any]) -> str:
    if summary["quality_flags"]:
        return "這份結果帶有解析警示，適合先作篩查，不宜直接當成最終判斷。"
    if summary["risk"] == "high":
        return "作者集中度高。若文章本身研究某個小型技術社群、標準、工具或人物群，這可能是合理的核心文獻集中；若文章要提出較廣的方法論主張，則需要補入外部批判或相鄰學科文獻。"
    if summary["risk"] == "medium":
        return "作者集中度有跡象，但未必構成問題。建議檢查高頻作者是否只是必要經典，還是實際替代了更廣的學術對話。"
    return "作者層面的引用泡泡不明顯。下一步更值得看學科、語言、年代和方法來源是否偏窄。"


def render_counter_table(items: Dict[Any, int], key_header: str, count_header: str, limit: int = 12) -> List[str]:
    lines = [f"| {key_header} | {count_header} |", "|---|---:|"]
    for key, value in list(items.items())[:limit]:
        lines.append(f"| {key} | {value} |")
    if len(items) > limit:
        lines.append(f"| ... | {len(items) - limit} more |")
    return lines


def render_markdown_report(summary: Dict[str, Any], wikidata: Optional[Dict[str, Any]] = None) -> str:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    top = summary["top_authors"][0] if summary["top_authors"] else {"name": "none", "count": 0, "share": 0.0}
    risk_emoji = {"low": "🟢", "medium": "🟡", "high": "🔴"}.get(summary["risk"], "⚪")
    venue_emoji = {"low": "🟢", "medium": "🟡", "high": "🔴", "n/a": "⚪"}.get(summary.get("venue_risk", "n/a"), "⚪")

    lines = [
        "---",
        "type: citation-bubble-audit",
        f"created: {now}",
        f"risk: {summary['risk']}",
        f"refs: {summary['items']}",
        f"unique_authors: {summary['unique_authors']}",
        "---",
        "",
        "# Citation Bubble Audit",
        "",
        f"> **{risk_label(summary['risk'])} author-bubble risk.** {summary['items']} references, {summary['unique_authors']} unique authors. Top author: **{top['name']}** ({top['count']}, {pct(top['share'])}).",
        "",
        "## 快速結論",
        "",
        f"- 來源：`{summary['source']}`",
        f"- 風險：**{risk_label(summary['risk'])}**",
        f"- References：{summary['items']}",
        f"- 作者/機構數：{summary['unique_authors']}",
        f"- Top-5 share：{pct(summary['top5_share'])}",
        f"- Top-10 share：{pct(summary['top10_share'])}",
        f"- HHI：{summary['hhi']:.4f}",
    ]
    if summary.get("topic"):
        lines.append(f"- Topic：{summary['topic']}")
    if summary.get("thesis"):
        lines.append(f"- Thesis/lens：{summary['thesis']}")
    if summary.get("quality_flags"):
        lines.append(f"- Quality flags：`{'; '.join(summary['quality_flags'])}`")

    # ── Multi-dimension risk matrix ──────────────────────────────────────────
    lines.extend([
        "",
        "## 多維風險矩陣",
        "",
        "| 維度 | 指標 | 風險 |",
        "|---|---|:---:|",
        f"| 作者集中度 | HHI {summary['hhi']:.4f}，top-5 share {pct(summary['top5_share'])} | {risk_emoji} {risk_label(summary['risk'])} |",
    ])

    v_risk = summary.get("venue_risk", "n/a")
    v_hhi = summary.get("venue_hhi", 0.0)
    uv = summary.get("unique_venues", 0)
    v_label = risk_label(v_risk) if v_risk in ("low", "medium", "high") else "N/A（資料不足）"
    lines.append(f"| 期刊/出版來源集中度 | HHI {v_hhi:.4f}，{uv} 個不同來源 | {venue_emoji} {v_label} |")

    year_bias = summary.get("year_bias", {})
    yflags = year_bias.get("flags", [])
    if yflags:
        y_risk_str = "🟡 MEDIUM / 中"
        y_detail = f"{pct(year_bias.get('recent_3_share', 0))} 來自近3年" if "very_recent_heavy" in yflags else "年份分佈可能偏窄"
    else:
        y_risk_str = "🟢 LOW / 低"
        my = year_bias.get("median_year")
        y_detail = f"中位年份 {my}" if my else "分佈正常"
    lines.append(f"| 年份分佈 | {y_detail} | {y_risk_str} |")

    n_types = len(summary.get("item_types", {}))
    type_detail = f"{n_types} 種文獻類型"
    type_risk = "🟡 MEDIUM / 中" if n_types == 1 else "🟢 LOW / 低"
    lines.append(f"| 文獻類型多元性 | {type_detail} | {type_risk} |")

    lines.append("")

    # ── Interpretation ───────────────────────────────────────────────────────
    lines.extend(["## 如何解讀", "", interpret_summary(summary), ""])

    # ── Top authors with topic-essential annotation ───────────────────────────
    lines.extend(["## 高頻作者", ""])
    has_thesis = bool(summary.get("topic") or summary.get("thesis"))
    if has_thesis:
        lines.extend(["| Rank | Author | Count | Share | 標注 |", "|---:|---|---:|---:|---|"])
        for idx, row in enumerate(summary["top_authors"], 1):
            tag = "✅ topic-essential" if row.get("topic_essential") else ""
            lines.append(f"| {idx} | {row['name']} | {row['count']} | {pct(row['share'])} | {tag} |")
        lines.extend([
            "",
            "> ✅ topic-essential：作者姓名出現於 topic/thesis 文字中，集中度偏高屬合理範圍；其餘高頻作者仍應確認是否為必要核心。",
        ])
    else:
        lines.extend(["| Rank | Author | Count | Share |", "|---:|---|---:|---:|"])
        for idx, row in enumerate(summary["top_authors"], 1):
            lines.append(f"| {idx} | {row['name']} | {row['count']} | {pct(row['share'])} |")
        lines.extend([
            "",
            "> 提示：傳入 `topic` 或 `thesis` 參數可啟用 topic-essential 標注，幫助區分必要引用與習慣性引用。",
        ])

    # ── Venue concentration ──────────────────────────────────────────────────
    top_venues = summary.get("top_venues", [])
    if top_venues:
        lines.extend(["", "## 期刊／出版來源集中度", ""])
        lines.extend(["| Rank | Venue | Count | Share |", "|---:|---|---:|---:|"])
        for idx, v in enumerate(top_venues[:8], 1):
            lines.append(f"| {idx} | {v['venue']} | {v['count']} | {pct(v['share'])} |")
        lines.append("")

    # ── Year distribution ────────────────────────────────────────────────────
    lines.extend(["## 年份分佈", ""])
    lines.extend(render_counter_table(summary["years"], "Year", "Refs"))
    if year_bias.get("note"):
        lines.extend(["", f"> ⚠️ {year_bias['note']}"])
    lines.append("")

    # ── Item types ───────────────────────────────────────────────────────────
    lines.extend(["## 類型分佈", ""])
    lines.extend(render_counter_table(summary["item_types"], "Type", "Count"))
    lines.append("")

    # ── Missing counter-positions ────────────────────────────────────────────
    if summary.get("missing_counter_positions"):
        lines.extend(["## 缺席的反方/補充文獻", ""])
        for row in summary["missing_counter_positions"]:
            reason = row.get("position") or row.get("reason") or "counter-position candidate"
            lines.append(f"- **{row.get('name')}**：{reason}")
        lines.append("")

    # ── Wikidata ─────────────────────────────────────────────────────────────
    if wikidata:
        rels = wikidata.get("relationships", [])
        lines.extend(["## Wikidata 線索", ""])
        if rels:
            lines.extend(f"- {rel}" for rel in rels)
        else:
            lines.append("- 未發現明顯共享機構、師承或 movement 線索。")
        lines.append("")
    else:
        lines.extend([
            "## Wikidata 線索",
            "",
            "> 未執行（預設關閉，約增加 15–30 秒）。加上 `wikidata=true` 可查核：",
            "> - 高頻作者是否同屬一個機構或實驗室",
            "> - 是否存在師承關係（doctoral advisor / student）",
            "> - 是否屬於同一 intellectual movement",
            "> - 是否有撤稿或身分爭議紀錄（Wikidata 有時會收錄）",
            "",
        ])

    # ── Next steps ───────────────────────────────────────────────────────────
    lines.extend([
        "## 下一步",
        "",
        "- 若這是單篇論文，先判斷高頻作者是否屬於題目必需的核心文獻。",
        "- 若要寫文獻綜述，補查與主題相反的方法、材料或學科立場。",
        "- 若來自 PDF 快速抽取，遇到 quality flags 時應檢查 references 抽取是否混入頁眉、註腳或平台文字。",
    ])
    return "\n".join(lines) + "\n"


def write_result(
    output: Path,
    fmt: str,
    analysis: Dict[str, Any],
    source_label: str,
    wikidata: Optional[Dict[str, Any]],
    countercanon: Sequence[Dict[str, Any]],
    missing: Sequence[Dict[str, Any]],
    topic: Optional[str],
    thesis: Optional[str],
) -> None:
    summary = build_summary(analysis, source_label, missing, topic, thesis)
    if fmt == "json":
        output.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    elif fmt == "short":
        output.write_text(render_short_summary(summary) + "\n", encoding="utf-8")
    elif fmt == "md":
        output.write_text(render_markdown_report(summary, wikidata), encoding="utf-8")
    else:
        report = render_report(analysis, source_label, wikidata, countercanon, missing, topic, thesis)
        output.write_text(report, encoding="utf-8")


def load_records_for_source(source: str, input_path: Optional[Path], collection_key: Optional[str], limit: int, pdf_tail_pages: int = 0) -> Tuple[List[Dict[str, Any]], str, str]:
    if source == "auto":
        if not input_path:
            raise ValueError("--input is required for --source auto")
        source = detect_source(input_path)

    if source == "zotero-api":
        records = fetch_zotero_items(collection_key, limit)
        source_label = "Zotero local API"
        if collection_key:
            source_label += f" collection {collection_key}"
    elif source == "csl-json":
        if not input_path:
            raise ValueError("--input is required for --source csl-json")
        records = load_csl_json(input_path)
        source_label = f"CSL JSON export: {input_path}"
    elif source == "bibtex":
        if not input_path:
            raise ValueError("--input is required for --source bibtex")
        records = load_bibtex_records(input_path)
        source_label = f"BibTeX bibliography: {input_path}"
    elif source == "ris":
        if not input_path:
            raise ValueError("--input is required for --source ris")
        records = load_ris_records(input_path)
        source_label = f"RIS bibliography: {input_path}"
    elif source == "pdf":
        if not input_path:
            raise ValueError("--input is required for --source pdf")
        records = load_pdf_records(input_path, tail_pages=pdf_tail_pages)
        source_label = f"PDF bibliography: {input_path}"
        if pdf_tail_pages > 0:
            source_label += f" (tail {pdf_tail_pages} pages)"
    else:
        if not input_path:
            raise ValueError("--input is required for --source text")
        records = load_text_records(input_path)
        source_label = f"Plain-text bibliography: {input_path}"
    return records, source, source_label


def batch_row(path: Path, args: argparse.Namespace) -> Dict[str, Any]:
    try:
        source = detect_source(path) if args.source == "auto" else args.source
        records, resolved_source, source_label = load_records_for_source(source, path, args.collection_key, args.limit, args.pdf_tail_pages)
        analysis = analyze_records(records, resolved_source)
        summary = build_summary(analysis, source_label, [], args.topic, args.thesis)
        top = summary["top_authors"][0] if summary["top_authors"] else {"name": "", "count": 0, "share": 0.0}
        return {
            "file": str(path),
            "status": "warn" if summary["quality_flags"] else "ok",
            "quality_flags": ";".join(summary["quality_flags"]),
            "risk": summary["risk"],
            "refs": summary["items"],
            "unique_authors": summary["unique_authors"],
            "top_author": top["name"],
            "top_author_count": top["count"],
            "top_author_share": f"{top['share']:.4f}" if summary["top_authors"] else "0.0000",
            "top5_share": f"{summary['top5_share']:.4f}",
            "top10_share": f"{summary['top10_share']:.4f}",
            "hhi": f"{summary['hhi']:.4f}",
        }
    except Exception as exc:
        return {
            "file": str(path),
            "status": f"error: {exc}",
            "quality_flags": "",
            "risk": "",
            "refs": "",
            "unique_authors": "",
            "top_author": "",
            "top_author_count": "",
            "top_author_share": "",
            "top5_share": "",
            "top10_share": "",
            "hhi": "",
        }


def batch_audit(args: argparse.Namespace) -> int:
    folder = args.batch_folder
    if not folder:
        raise ValueError("--batch-folder is required for batch mode")
    pattern = args.batch_glob or "*.pdf"
    files = sorted(path for path in folder.glob(pattern) if path.is_file())
    if args.max_files:
        files = files[: args.max_files]
    output = args.output if args.output != Path("citation-bubble-audit.md") else Path("citation-bubble-batch.csv")
    if args.jobs > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as executor:
            rows = list(executor.map(lambda path: batch_row(path, args), files))
    else:
        rows = [batch_row(path, args) for path in files]
    with output.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "file",
                "status",
                "quality_flags",
                "risk",
                "refs",
                "unique_authors",
                "top_author",
                "top_author_count",
                "top_author_share",
                "top5_share",
                "top10_share",
                "hhi",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {output} ({len(rows)} files)")
    return 0


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=["auto", "zotero-api", "csl-json", "bibtex", "ris", "text", "pdf"], required=True)
    parser.add_argument("--input", type=Path, help="Input file for CSL JSON, BibTeX, RIS, or plain text bibliography.")
    parser.add_argument("--output", type=Path, default=Path("citation-bubble-audit.md"))
    parser.add_argument("--format", choices=["md", "full", "short", "json"], default="md")
    parser.add_argument("--pdf-tail-pages", type=int, default=0, help="For PDF input, extract only the final N pages. Use 0 for all pages.")
    parser.add_argument("--batch-folder", type=Path, help="Folder to audit as a batch.")
    parser.add_argument("--batch-glob", default="*.pdf", help="Glob pattern for --batch-folder. Default: *.pdf")
    parser.add_argument("--max-files", type=int, help="Optional cap for batch experiments.")
    parser.add_argument("--jobs", type=int, default=1, help="Parallel workers for batch mode. Default: 1.")
    parser.add_argument("--collection-key", help="Zotero collection key for --source zotero-api.")
    parser.add_argument("--limit", type=int, default=5000, help="Maximum Zotero API items to fetch.")
    parser.add_argument("--wikidata", action="store_true", help="Fetch lightweight Wikidata hints for top authors.")
    parser.add_argument("--wikidata-top-n", type=int, default=5)
    parser.add_argument("--countercanon", type=Path, help="JSON list of expected counter-position scholars.")
    parser.add_argument("--topic", help="Research topic for the report header.")
    parser.add_argument("--thesis", help="Working thesis or interpretive lens for the report header.")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    try:
        if args.batch_folder:
            return batch_audit(args)

        records, source, source_label = load_records_for_source(args.source, args.input, args.collection_key, args.limit, args.pdf_tail_pages)
        analysis = analyze_records(records, source)
        wd = wikidata_hints(analysis["top_authors"], args.wikidata_top_n) if args.wikidata else None
        counter = load_countercanon(args.countercanon)
        observed = analysis["all_author_keys"]
        missing = missing_countercanon(counter, observed)
        write_result(args.output, args.format, analysis, source_label, wd, counter, missing, args.topic, args.thesis)
        print(f"Wrote {args.output}")
        return 0
    except urllib.error.URLError as exc:
        print(f"Network or local API error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
