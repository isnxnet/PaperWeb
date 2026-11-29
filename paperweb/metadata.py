import csv
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import bibtexparser
from bibtexparser.bparser import BibTexParser
from bibtexparser.customization import convert_to_unicode

from paperweb.models import Author, Metadata


DOI = re.compile(r"10\.\d{4,9}/[-._;()/:+%&a-z0-9]+", re.I)
ARXIV = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.-]+/\d{7})(?:v\d+)?", re.I)
YEAR = re.compile(r"(?<!\d)(1[5-9]\d{2}|20\d{2}|21\d{2})(?!\d)")
ORCID = re.compile(r"\d{4}-\d{4}-\d{4}-\d{3}[\dX]", re.I)


def normalize_doi(value: str) -> str:
    match = DOI.search(unquote(value.strip()))
    if not match:
        return ""
    doi = match.group().rstrip(".,;:").lower()
    while doi.endswith(")") and doi.count(")") > doi.count("("):
        doi = doi[:-1]
    return doi


def normalize_arxiv(value: str) -> str:
    value = re.sub(r"^arxiv:\s*|^https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/|\.pdf$", "",
                   value.strip(), flags=re.I)
    return re.sub(r"v\d+$", "", value.lower()) if ARXIV.fullmatch(value) else ""


def normalize_orcid(value: str) -> str:
    match = ORCID.fullmatch(value.strip().removeprefix("https://orcid.org/"))
    if not match:
        return ""
    candidate = match.group().upper()
    total = 0
    digits = candidate.replace("-", "")
    for digit in digits[:-1]:
        total = (total + int(digit)) * 2
    check = (12 - total % 11) % 11
    return candidate if digits[-1] == ("X" if check == 10 else str(check)) else ""


def parse_year(value: str | int | None) -> int | None:
    match = YEAR.search(str(value or ""))
    return int(match.group()) if match else None


def parse_authors(value: str) -> tuple[Author, ...]:
    names = re.split(r"\s+and\s+|[;\n]", value.strip(), flags=re.I)
    result = []
    for name in names:
        name = " ".join(name.strip().split())
        if not name:
            continue
        if name.startswith("{") and name.endswith("}"):
            result.append(Author(literal=name[1:-1]))
        elif "," in name:
            surname, given = name.split(",", 1)
            result.append(Author(given=given.strip(), family=surname.strip()))
        else:
            given, sep, family = name.rpartition(" ")
            result.append(Author(given=given, family=family) if sep else Author(literal=name))
    return tuple(result)


def clean(text: str) -> str:
    return " ".join((text or "").replace("\x00", "").split())


def split_keywords(text: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(clean(word) for word in re.split(r"[,;]", text) if clean(word)))


def web_url(value: str) -> str:
    value = value.strip()
    try:
        parts = urlsplit(value)
        if parts.scheme in {"https", "http"} and parts.hostname and not parts.username and not parts.password:
            return value
    except ValueError:
        pass
    return ""


def pdf_metadata(embedded: dict[str, str], first_page: str) -> Metadata:
    embedded_title = clean(embedded.get("Title", ""))
    title = embedded_title
    if title.lower() in {"untitled", "document", "microsoft word"} or title.lower().endswith((".docx", ".pdf")):
        title = ""
    author_text = clean(embedded.get("Author", ""))
    if author_text.casefold() in {"unknown", "author", "administrator", "user", "anonymous", "admin"}:
        author_text = ""
    info = Metadata(title=title, authors=parse_authors(author_text),
                    keywords=split_keywords(embedded.get("Keywords", ""))).mark("Embedded PDF", "Review")
    header = re.split(r"(?im)^\s*(?:references|bibliography)\s*$", first_page, maxsplit=1)[0]
    doi_line = re.search(r"(?im)\b(?:doi\s*:|https?://(?:dx\.)?doi\.org/)[^\r\n]+", header[:3500])
    doi = normalize_doi(doi_line.group() if doi_line else "")
    if doi:
        info.doi = doi
        info.provenance["doi"] = {"source": "PDF first page", "confidence": "Review"}
    arxiv_line = re.search(r"(?im)\barxiv:\s*([\w./-]+)", header[:3000])
    if arxiv_line and (arxiv := normalize_arxiv(arxiv_line.group(1))):
        info.arxiv = arxiv
        info.provenance["arxiv"] = {"source": "PDF first page", "confidence": "Review"}
    if not info.authors and (byline := re.search(r"(?im)^\s*authors?\s*:\s*([^\r\n]{3,240})", header[:2200])):
        info.authors = parse_authors(byline.group(1))
        if info.authors:
            info.provenance["authors"] = {"source": "First-page author byline", "confidence": "Review"}
    if not info.title:
        for line in header.splitlines()[:10]:
            candidate = clean(line)
            if (22 <= len(candidate) <= 180 and len(candidate.split()) >= 4
                    and not re.match(r'(?i)(abstract|arxiv|doi|http|copyright|proceedings|submitted|preprint|\d)', candidate)
                    and not candidate.endswith((".", ";")) and re.search(r"[^\W\d_]", candidate)):
                info.title = candidate
                info.provenance["title"] = {"source": "First-page heading candidate", "confidence": "Low"}
                break
    abstract = re.search(r"(?ims)^\s*abstract\b\s*[:.\u2014-]?\s*(.+?)"
                         r"(?=^\s*(?:key\s*words|index terms|(?:1[.\s]+)?introduction)\b)", header)
    if abstract and 40 <= len(clean(abstract.group(1))) <= 5000:
        info.abstract = clean(abstract.group(1))
        info.provenance["abstract"] = {"source": "PDF first page", "confidence": "Review"}
    return info


def _record(row: dict, source: str) -> Metadata:
    def value(*names: str) -> str:
        return next((str(row[name]).strip() for name in names if row.get(name)), "")

    date = value("date", "publication_date")
    raw_count = value("citation_count", "citations")
    return Metadata(
        title=clean(value("title", "paper")), authors=parse_authors(value("authors", "author")),
        year=parse_year(value("year", "publication_year") or date), date=date,
        venue=clean(value("venue", "journal", "booktitle", "conference")),
        doi=normalize_doi(value("doi") or value("url")), abstract=value("abstract"),
        keywords=split_keywords(value("keywords", "tags")), publisher=value("publisher"), volume=value("volume"),
        issue=value("issue", "number"), pages=value("pages"), issn=value("issn"), isbn=value("isbn"),
        arxiv=normalize_arxiv(value("arxiv", "eprint") or value("url")), pmid=value("pmid"),
        publication_type=value("publication_type", "entrytype", "type"), url=web_url(value("url")),
        citation_count=int(raw_count) if raw_count.isascii() and raw_count.isdigit() and len(raw_count) <= 10 else None,
    ).mark(source)


def read_bibliography(path: Path) -> list[tuple[Metadata, str]]:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    suffix = path.suffix.casefold()
    if suffix == ".bib":
        parser = BibTexParser(common_strings=True)
        parser.ignore_nonstandard_types = False
        parser.customization = convert_to_unicode
        rows = bibtexparser.loads(raw, parser=parser).entries
        return [(_record({key.lower(): value for key, value in row.items()}, "BibTeX"), row.get("ID", ""))
                for row in rows]
    if suffix == ".csv":
        with path.open(newline="", encoding="utf-8-sig", errors="replace") as stream:
            reader = csv.DictReader(stream)
            return [(_record({str(key).strip().lower(): value for key, value in row.items()}, "CSV"),
                     (row.get("cite_key") or "").strip()) for row in reader]
    if suffix == ".ris":
        return _read_ris(raw)
    raise ValueError(f"Unsupported bibliography format: {suffix}")


def _read_ris(text: str) -> list[tuple[Metadata, str]]:
    lookup = {"TI": "title", "T1": "title", "AU": "authors", "A1": "authors", "PY": "year", "Y1": "date",
              "DA": "date", "JO": "venue", "JF": "venue", "T2": "venue", "DO": "doi", "AB": "abstract",
              "N2": "abstract", "KW": "keywords", "PB": "publisher", "VL": "volume", "IS": "issue",
              "SN": "issn", "SP": "start", "EP": "end", "UR": "url", "TY": "type", "ID": "key"}
    types = {"JOUR": "article", "CPAPER": "inproceedings", "BOOK": "book", "CHAP": "incollection",
             "THES": "phdthesis", "RPRT": "techreport"}
    rows = []
    row: dict[str, str] = {}
    previous = ""
    for line in [*text.splitlines(), "ER  - "]:
        tag = re.match(r"^([A-Z0-9]{2})\s{2}-\s?(.*)$", line)
        if not tag:
            if previous and line.strip():
                row[previous] += "\n" + line.strip()
            continue
        key, value = tag.groups()
        if key in {"ER", "TY"} and row:
            row["pages"] = "\u2013".join(row[field] for field in ("start", "end") if row.get(field))
            row["type"] = types.get(row.get("type", ""), row.get("type", ""))
            if row["type"] in {"book", "incollection"}:
                row["isbn"] = row.pop("issn", "")
            rows.append((_record(row, "RIS"), row.get("key", "")))
            row = {}
        previous = lookup.get(key, "")
        if previous:
            if previous in {"authors", "keywords"} and row.get(previous):
                row[previous] += "; " + value.strip()
            else:
                row.setdefault(previous, value.strip())
    return rows
