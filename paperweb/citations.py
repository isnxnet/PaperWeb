import csv
import json
import re
import warnings
from dataclasses import asdict
from pathlib import Path

import bibtexparser
from bibtexparser.bibdatabase import BibDatabase
from bibtexparser.bwriter import BibTexWriter
from citeproc import (Citation, CitationItem, CitationStylesBibliography,
                      CitationStylesStyle, formatter)
from citeproc.source.json import CiteProcJSON

from paperweb.config import ASSETS
from paperweb.models import Paper


STYLES = {"APA 7": "apa", "IEEE": "ieee", "MLA": "modern-language-association",
          "Chicago author–date": "chicago-author-date", "Vancouver": "nlm-citation-sequence",
          "Harvard": "harvard-anglia-ruskin-university"}
ITEM_TYPES = {
    "article": "article-journal", "journal-article": "article-journal", "article-journal": "article-journal",
    "inproceedings": "paper-conference", "proceedings-article": "paper-conference", "book": "book",
    "book-chapter": "chapter", "incollection": "chapter", "phdthesis": "thesis", "dissertation": "thesis",
    "techreport": "report", "report": "report", "posted-content": "manuscript", "preprint": "manuscript",
}


def csl_item(paper: Paper) -> dict:
    meta = paper.metadata
    value = {
        "id": paper.cite_key, "type": ITEM_TYPES.get(meta.publication_type.casefold(), "article-journal" if meta.venue else "document"),
        "title": meta.title, "container-title": meta.venue, "DOI": meta.doi, "URL": meta.url,
        "volume": meta.volume, "issue": meta.issue, "page": meta.pages, "publisher": meta.publisher,
        "ISSN": meta.issn, "ISBN": meta.isbn,
    }
    if meta.authors:
        value["author"] = [
            {"literal": author.literal} if author.literal else
            {key: name for key, name in (("given", author.given), ("family", author.family)) if name}
            for author in meta.authors if author.name
        ]
    if meta.year or (meta.date and re.fullmatch(r"\d{4}(?:-\d{2}){0,2}", meta.date)):
        parts = [int(part) for part in meta.date.split("-")] if re.fullmatch(
            r"\d{4}(?:-\d{2}){0,2}", meta.date) else [meta.year]
        value["issued"] = {"date-parts": [parts]}
    return {key: content for key, content in value.items() if content}


def missing_fields(paper: Paper) -> list[str]:
    meta = paper.metadata
    return [label for value, label in ((meta.title, "title"), (meta.authors, "authors"), (meta.year, "publication year")) if not value]


def formatted(papers: list[Paper], style: str, *, in_text: bool = False) -> str:
    if not papers:
        return ""
    path = ASSETS / "styles" / (STYLES.get(style, STYLES["APA 7"]) + ".csl")
    # citeproc-py can render supported constructs while reporting other CSL constructs.
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", module=r"citeproc(\..*)?")
        csl = CitationStylesStyle(str(path), validate=False)
        bibliography = CitationStylesBibliography(csl, CiteProcJSON([csl_item(paper) for paper in papers]), formatter.plain)
        items = [CitationItem(paper.cite_key) for paper in papers]
        if in_text:
            citation = Citation(items)
            bibliography.register(citation)
            return str(bibliography.cite(citation, lambda item: f"[{item.key}]"))
        for item in items:
            bibliography.register(Citation([item]))
        return "\n".join(str(entry) for entry in bibliography.bibliography())


def bibtex(papers: list[Paper]) -> str:
    database = BibDatabase()
    for paper in papers:
        meta = paper.metadata
        csl_type = csl_item(paper)["type"]
        entry_type = {"article-journal": "article", "paper-conference": "inproceedings", "book": "book",
                      "chapter": "incollection", "thesis": "phdthesis", "report": "techreport"}.get(csl_type, "misc")
        authors = " and ".join(
            "{" + author.literal + "}" if author.literal else ", ".join(
                part for part in (author.family, author.given) if part)
            for author in meta.authors
        )
        entry = {
            "ENTRYTYPE": entry_type, "ID": paper.cite_key, "title": meta.title,
            "author": authors, "year": str(meta.year or ""),
            "booktitle" if entry_type in {"inproceedings", "incollection"} else "journal": meta.venue,
            "doi": meta.doi, "url": meta.url, "volume": meta.volume, "number": meta.issue,
            "pages": meta.pages.replace("–", "--"), "abstract": meta.abstract,
            "keywords": ", ".join(meta.keywords), "publisher": meta.publisher,
            "issn": meta.issn, "isbn": meta.isbn, "eprint": meta.arxiv,
        }
        database.entries.append({key: value for key, value in entry.items() if value})
    writer = BibTexWriter()
    writer.order_entries_by = None
    return bibtexparser.dumps(database, writer)


def ris(papers: list[Paper]) -> str:
    records = []
    for paper in papers:
        meta = paper.metadata
        tag = {"article-journal": "JOUR", "paper-conference": "CPAPER", "book": "BOOK",
               "chapter": "CHAP", "thesis": "THES", "report": "RPRT"}.get(csl_item(paper)["type"], "GEN")
        start, _, end = re.sub(r"--|–|—", "-", meta.pages).partition("-")
        fields = [("TY", tag), ("ID", paper.cite_key), ("TI", meta.title),
                  *[("AU", author.literal or ", ".join(part for part in (author.family, author.given) if part))
                    for author in meta.authors], ("PY", str(meta.year or "")), ("DA", meta.date),
                  ("JO", meta.venue), ("DO", meta.doi), ("AB", meta.abstract), ("PB", meta.publisher),
                  ("VL", meta.volume), ("IS", meta.issue), ("SP", start), ("EP", end),
                  ("SN", meta.issn or meta.isbn), ("UR", meta.url), *[("KW", word) for word in meta.keywords]]
        records.append("\n".join(f"{key}  - {' '.join(value.splitlines())}" for key, value in fields if value) + "\nER  - ")
    return "\n\n".join(records) + "\n"


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def export_bibliography(path: Path, papers: list[Paper], style: str, *, csl_json: bool = False) -> None:
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["cite_key", "title", "authors", "year", "date", "venue", "doi", "abstract", "keywords",
                             "publisher", "volume", "issue", "pages", "issn", "isbn", "arxiv", "pmid",
                             "publication_type", "url", "citation_count", "reading_status", "rating", "added"])
            for paper in papers:
                meta = paper.metadata
                writer.writerow(map(csv_cell, (paper.cite_key, meta.title, "; ".join(a.name for a in meta.authors),
                    meta.year, meta.date, meta.venue, meta.doi, meta.abstract, "; ".join(meta.keywords), meta.publisher,
                    meta.volume, meta.issue, meta.pages, meta.issn, meta.isbn, meta.arxiv, meta.pmid,
                    meta.publication_type, meta.url, meta.citation_count, paper.status, paper.rating, paper.created)))
        return
    if suffix == ".bib":
        output = bibtex(papers)
    elif suffix == ".ris":
        output = ris(papers)
    elif suffix == ".json":
        rows = ([csl_item(paper) for paper in papers] if csl_json else
                [{"cite_key": paper.cite_key, **asdict(paper.metadata)} for paper in papers])
        output = json.dumps(rows, ensure_ascii=False, indent=2)
    elif suffix in {".txt", ".md"}:
        output = formatted(papers, style)
        if suffix == ".md":
            output = "# Bibliography\n\n" + output.replace("\n", "\n\n")
    else:
        raise ValueError("Choose BibTeX, RIS, CSV, JSON, Markdown or text.")
    path.write_text(output, encoding="utf-8")
