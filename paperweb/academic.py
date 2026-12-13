import base64
import hashlib
import json
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as XML

from paperweb import __version__
from paperweb.database import Database
from paperweb.metadata import clean, normalize_arxiv, normalize_doi, normalize_orcid, parse_authors, parse_year, web_url
from paperweb.models import Author, Metadata


SOURCES = ("Crossref", "arXiv", "PubMed")
QUERY_FIELDS = ("All fields", "Title", "Author", "Keyword", "Journal", "Institution", "Identifier")
PUBLICATION_TYPES = ("", "journal-article", "proceedings-article", "book", "preprint")
_GATES = defaultdict(Lock)
_NEXT: dict[str, float] = defaultdict(float)


@dataclass(frozen=True)
class DiscoveryRecord:
    metadata: Metadata
    source: str
    references: tuple[tuple[str, str], ...] = ()
    pdf_url: str = ""


class ProviderError(ValueError):
    pass


class SameSiteRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = urlsplit(newurl)
        if new.scheme != "https" or new.hostname != urlsplit(req.full_url).hostname:
            raise ProviderError("The provider redirected to an unexpected host. Open its official link in your browser.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class HTTP:
    def __init__(self, database: Database, email: str = "", open_url=None):
        self.database = database
        self.email = email.strip()
        self.open_url = open_url or build_opener(SameSiteRedirect()).open

    def get(self, provider: str, endpoint: str, params: dict, *, gap: float,
            accepts: str = "application/json", limit: int = 6 * 1024 * 1024, cache: bool = True) -> bytes:
        url = endpoint + ("?" + urlencode(params) if params else "")
        key = provider + ":" + hashlib.sha256(url.encode()).hexdigest()
        if cache and (entry := self.database.cached(key)):
            if datetime.fromisoformat(entry[0]) > datetime.now(timezone.utc) - timedelta(hours=24):
                return base64.b64decode(entry[1])
        agent = f"PaperWeb/{__version__}"
        if self.email:
            agent += f" (mailto:{self.email})"
        request = Request(url, headers={"User-Agent": agent, "Accept": accepts})
        with _GATES[provider]:
            for attempt in range(2):
                remaining = _NEXT[provider] - time.monotonic()
                if remaining > 5.0:
                    raise ProviderError(f"{provider} asked PaperWeb to wait before retrying.")
                time.sleep(max(0.0, remaining))
                _NEXT[provider] = time.monotonic() + gap
                try:
                    with self.open_url(request, timeout=9) as response:
                        payload = response.read(limit + 1)
                        if len(payload) > limit:
                            raise ProviderError("The response exceeded PaperWeb’s download limit.")
                        if cache:
                            self.database.set_cached(key, base64.b64encode(payload).decode("ascii"))
                        return payload
                except HTTPError as error:
                    if error.code == 404:
                        raise ProviderError(f"{provider} could not find that record.") from error
                    delay = error.headers.get("Retry-After", "")
                    delay = int(delay) if delay.isdigit() and len(delay) < 7 else 2
                    if error.code == 429:
                        _NEXT[provider] = max(_NEXT[provider], time.monotonic() + min(delay, 120))
                    if attempt == 0 and error.code in {429, 500, 502, 503, 504} and delay <= 5:
                        time.sleep(delay)
                        continue
                    raise ProviderError(f"{provider} returned HTTP {error.code}. Try again later.") from error
                except (URLError, TimeoutError, OSError) as error:
                    raise ProviderError(f"{provider} could not be reached. Check your connection and try again.") from error
        raise ProviderError(f"{provider} is unavailable.")


class _PlainMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _plain(value: str) -> str:
    parser = _PlainMarkup()
    parser.feed(value or "")
    return clean(" ".join(parser.parts))


def _first(item: dict, key: str) -> str:
    return next((clean(value) for value in item.get(key, []) if isinstance(value, str) and clean(value)), "")


def from_crossref(item: dict) -> DiscoveryRecord:
    raw_date = next((date for key in ("published", "published-print", "published-online", "issued")
                     if (date := item.get(key, {}).get("date-parts", [[]])[0])), [])
    year = parse_year(raw_date[0]) if raw_date else None
    date = "-".join(f"{part:02}" for part in raw_date if isinstance(part, int))
    authors = tuple(
        Author(given=clean(author.get("given", "")), family=clean(author.get("family", "")),
               literal=clean(author.get("name", "")), orcid=normalize_orcid(author.get("ORCID", "")),
               affiliations=tuple(clean(aff.get("name", "")) for aff in author.get("affiliation", []) if aff.get("name")))
        for author in item.get("author", [])
    )
    doi = normalize_doi(item.get("DOI", ""))
    references = tuple(dict.fromkeys((value, clean(ref.get("article-title", ""))) for ref in item.get("reference", [])
                                      if (value := normalize_doi(ref.get("DOI", ""))) and value != doi))
    meta = Metadata(title=_first(item, "title"), authors=tuple(author for author in authors if author.name),
                    year=year, date=date, venue=_first(item, "container-title"), doi=doi,
                    abstract=_plain(item.get("abstract", "")), keywords=tuple(item.get("subject", [])),
                    publisher=clean(item.get("publisher", "")), volume=item.get("volume", ""), issue=item.get("issue", ""),
                    pages=item.get("page", ""), issn=_first(item, "ISSN"), isbn=_first(item, "ISBN"),
                    publication_type=item.get("type", ""), url=web_url(item.get("URL", "")) or (f"https://doi.org/{doi}" if doi else ""),
                    citation_count=item.get("is-referenced-by-count")).mark("Crossref")
    return DiscoveryRecord(meta, "Crossref", references)


class Crossref:
    endpoint = "https://api.crossref.org/v1/works"

    def __init__(self, http: HTTP):
        self.http = http

    def lookup(self, doi: str) -> DiscoveryRecord:
        doi = normalize_doi(doi)
        if not doi:
            raise ProviderError("Enter a valid Crossref DOI.")
        params = {"mailto": self.http.email} if self.http.email else {}
        return from_crossref(json.loads(self.http.get("Crossref", self.endpoint + "/" + quote(doi, safe="/"),
                                                       params, gap=1.1))["message"])

    def search(self, text: str, field: str = "All fields", year: int | None = None,
               publication_type: str = "", limit: int = 25) -> list[DiscoveryRecord]:
        if field == "Identifier" or (normalize_doi(text) and (text.casefold().startswith(("10.", "doi:", "http")))):
            return [self.lookup(text)]
        keys = {"Title": "query.title", "Author": "query.author", "Journal": "query.container-title",
                "Institution": "query.affiliation", "Keyword": "query.bibliographic"}
        params = {keys.get(field, "query.bibliographic"): text, "rows": min(limit, 30)}
        filters = []
        if year:
            filters.extend((f"from-pub-date:{year}-01-01", f"until-pub-date:{year}-12-31"))
        if publication_type:
            filters.append("type:" + ("posted-content" if publication_type == "preprint" else publication_type))
        if filters:
            params["filter"] = ",".join(filters)
        if self.http.email:
            params["mailto"] = self.http.email
        response = json.loads(self.http.get("Crossref", self.endpoint, params, gap=1.1))
        return [record for value in response["message"]["items"] if (record := from_crossref(value)).metadata.title]


class Arxiv:
    endpoint = "https://export.arxiv.org/api/query"

    def __init__(self, http: HTTP):
        self.http = http

    def search(self, text: str, field: str = "All fields", year: int | None = None,
               publication_type: str = "", limit: int = 25) -> list[DiscoveryRecord]:
        if publication_type and publication_type != "preprint":
            return []
        identifier = normalize_arxiv(text)
        params: dict = {"max_results": min(limit, 30)}
        if identifier:
            parsed = re.search(r"v\d+(?:\.pdf)?$", text.strip(), re.I)
            params["id_list"] = identifier + (parsed.group().casefold().removesuffix(".pdf") if parsed else "")
        elif field == "Identifier":
            raise ProviderError("Enter an arXiv ID or an arxiv.org paper URL.")
        else:
            prefix = {"Title": "ti", "Author": "au", "Keyword": "abs", "Journal": "jr"}.get(field, "all")
            params["search_query"] = f'{prefix}:"{text.replace(chr(34), "").strip()}"'
            if year:
                params["search_query"] += f" AND submittedDate:[{year}01010000 TO {year}12312359]"
        raw = self.http.get("arXiv", self.endpoint, params, gap=3.15, accepts="application/atom+xml")
        return parse_arxiv(raw)


def parse_arxiv(payload: bytes) -> list[DiscoveryRecord]:
    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
    results = []
    for item in XML.fromstring(payload).findall("atom:entry", ns):
        def value(path: str) -> str:
            return clean(item.findtext(path, default="", namespaces=ns))

        raw_id = value("atom:id")
        identifier = normalize_arxiv(raw_id)
        if not identifier:
            continue
        versioned = urlsplit(raw_id).path.removeprefix("/abs/")
        if not normalize_arxiv(versioned):
            versioned = identifier
        authors = []
        for author in item.findall("atom:author", ns):
            names = parse_authors(author.findtext("atom:name", default="", namespaces=ns))
            affiliations = tuple(clean(field.text or "") for field in author.findall("arxiv:affiliation", ns) if field.text)
            authors.extend(Author(name.given, name.family, name.literal, affiliations=affiliations) for name in names)
        published = value("atom:published")[:10]
        meta = Metadata(title=value("atom:title"), authors=tuple(authors), date=published, year=parse_year(published),
                        doi=normalize_doi(value("arxiv:doi")), abstract=value("atom:summary"),
                        keywords=tuple(dict.fromkeys(cat.get("term") for cat in item.findall("atom:category", ns) if cat.get("term"))),
                        venue=value("arxiv:journal_ref"), arxiv=identifier, publication_type="preprint", open_access=True,
                        url=f"https://arxiv.org/abs/{versioned}").mark("arXiv")
        results.append(DiscoveryRecord(meta, "arXiv", pdf_url=f"https://arxiv.org/pdf/{versioned}"))
    return results


class PubMed:
    endpoint = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"

    def __init__(self, http: HTTP):
        self.http = http

    def search(self, text: str, field: str = "All fields", year: int | None = None,
               publication_type: str = "", limit: int = 25) -> list[DiscoveryRecord]:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", self.http.email):
            raise ProviderError("Add your contact email in Settings to use NCBI PubMed.")
        params = {"db": "pubmed", "tool": "PaperWeb", "email": self.http.email}
        identifier = re.fullmatch(r"(?:pmid:\s*|https?://pubmed\.ncbi\.nlm\.nih\.gov/)?(\d{1,12})/?",
                                  text.strip(), re.I)
        if identifier:
            ids = [identifier.group(1)]
        else:
            if field == "Identifier":
                raise ProviderError("Enter a PMID or a PubMed paper URL.")
            tag = {"Title": "Title", "Author": "Author", "Keyword": "Title/Abstract",
                   "Journal": "Journal", "Institution": "Affiliation"}.get(field)
            term = text + (f"[{tag}]" if tag else "")
            if year:
                term += f" AND {year}[Date - Publication]"
            ncbi_type = {"journal-article": "Journal Article", "book": "Books and Documents",
                         "preprint": "Preprint"}.get(publication_type)
            if ncbi_type:
                term += f" AND {ncbi_type}[Publication Type]"
            search_params = {**params, "term": term, "retmax": min(limit, 30), "retmode": "json"}
            search = self.http.get("PubMed", self.endpoint + "esearch.fcgi", search_params, gap=0.5)
            ids = json.loads(search)["esearchresult"].get("idlist", [])
        if not ids:
            return []
        raw = self.http.get("PubMed", self.endpoint + "efetch.fcgi",
                            {**params, "id": ",".join(ids), "retmode": "xml"}, gap=0.5, accepts="application/xml")
        return parse_pubmed(raw)


def parse_pubmed(payload: bytes) -> list[DiscoveryRecord]:
    def text(element, path: str) -> str:
        found = element.find(path)
        return clean("".join(found.itertext())) if found is not None else ""

    output = []
    for entry in XML.fromstring(payload).findall("PubmedArticle"):
        citation = entry.find("MedlineCitation")
        if citation is None or (article := citation.find("Article")) is None:
            continue
        pmid = text(citation, "PMID")
        identifiers = {node.get("IdType"): clean(node.text or "") for node in entry.findall("./PubmedData/ArticleIdList/ArticleId")}
        authors = tuple(Author(given=text(author, "ForeName"), family=text(author, "LastName"),
                               literal=text(author, "CollectiveName"),
                               orcid=normalize_orcid(text(author, "Identifier[@Source='ORCID']")),
                               affiliations=tuple(clean("".join(field.itertext())) for field in author.findall("AffiliationInfo/Affiliation")))
                        for author in article.findall("AuthorList/Author"))
        abstracts = [clean("".join(node.itertext())) for node in article.findall("Abstract/AbstractText")]
        keywords = tuple(clean("".join(node.itertext())) for node in citation.findall("KeywordList/Keyword"))
        year = parse_year(text(article, "Journal/JournalIssue/PubDate/Year") or
                          text(article, "Journal/JournalIssue/PubDate/MedlineDate"))
        meta = Metadata(title=text(article, "ArticleTitle"), authors=tuple(author for author in authors if author.name),
                        year=year, venue=text(article, "Journal/Title"), doi=normalize_doi(identifiers.get("doi", "")),
                        abstract="\n\n".join(abstracts), keywords=keywords,
                        volume=text(article, "Journal/JournalIssue/Volume"), issue=text(article, "Journal/JournalIssue/Issue"),
                        pages=text(article, "Pagination/MedlinePgn"), pmid=pmid, issn=text(article, "Journal/ISSN"),
                        publication_type="preprint" if text(article, "PublicationTypeList/PublicationType") == "Preprint" else "journal-article",
                        url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "").mark("PubMed")
        output.append(DiscoveryRecord(meta, "PubMed"))
    return output


def adapter(provider: str, http: HTTP):
    return {"Crossref": Crossref, "arXiv": Arxiv, "PubMed": PubMed}[provider](http)


def guess_provider(identifier: str) -> str:
    if normalize_arxiv(identifier):
        return "arXiv"
    if re.fullmatch(r"(?:pmid:\s*|https?://pubmed\.ncbi\.nlm\.nih\.gov/)?\d{1,12}/?", identifier, re.I):
        return "PubMed"
    return "Crossref"
