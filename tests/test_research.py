import io
import json
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

import pytest

from paperweb.academic import (Arxiv, Crossref, HTTP, ProviderError, PubMed, from_crossref, guess_provider,
                               parse_arxiv, parse_pubmed)
from paperweb.backup import export_workspace, restore, snapshot, verify_database
from paperweb.citations import STYLES, bibtex, export_bibliography, formatted, missing_fields, ris
from paperweb.config import Workspace
from paperweb.demo import seed_demo
from paperweb.graph import EDGE_COLORS, LAYOUTS, build_graph, citation_metrics, positions, recommend, topic_clusters
from paperweb.importer import Importer
from paperweb.library import Library
from paperweb.metadata import (normalize_arxiv, normalize_doi, normalize_orcid, parse_authors,
                               parse_year, pdf_metadata, read_bibliography, web_url)
from paperweb.models import Author, Metadata
from paperweb.notes import save_note
from paperweb.review import add_to_review, edit_cell, edit_source, export_matrix, projects, report, review_rows, save_project
from paperweb.statistics import statistics

from conftest import record


@pytest.mark.parametrize(("value", "expected"), [
    ("https://doi.org/10.1109/Example.123.", "10.1109/example.123"),
    ("<https://dx.doi.org/10.1016%2FExample>", "10.1016/example"),
    ("doi:10.5555/bar(a))", "10.5555/bar(a)"),
    ("wrong number", ""),
])
def test_doi_normalization(value, expected):
    assert normalize_doi(value) == expected


def test_metadata_parsers_keep_unknown_fields_empty():
    assert normalize_arxiv("https://arxiv.org/pdf/hep-th/9901002v2.pdf") == "hep-th/9901002"
    assert normalize_arxiv("arXiv:2601.00001v9") == "2601.00001"
    assert not normalize_arxiv("https://example.org/abs/1")
    assert normalize_orcid("https://orcid.org/0000-0002-1825-0097") == "0000-0002-1825-0097"
    assert not normalize_orcid("0000-0002-1825-0098")
    assert parse_year("September 2025") == 2025 and parse_year("unknown") is None
    assert [item.name for item in parse_authors("Smith, Rae and Mira Chen; {Methods Group}")] == [
        "Rae Smith", "Mira Chen", "Methods Group"]
    meta = pdf_metadata({"Title": "Untitled", "Author": "Administrator"},
                        "An optical sensor for controlled calibration\narXiv:2601.00001v3\n"
                        "doi: 10.1234/Test\nAbstract\nAn experimental protocol compares response under thermal drift.\n"
                        "Keywords\nReference resonators\nIntroduction\n")
    assert not meta.authors and meta.year is None and meta.title.startswith("An optical")
    assert meta.doi == "10.1234/test" and meta.abstract.startswith("An experimental")
    assert meta.arxiv == "2601.00001" and meta.provenance["title"]["confidence"] == "Low"
    assert web_url("https://example.org/article") and not web_url("file:///sample.pdf")
    assert not web_url("https://name:pw@example.org/a")


def test_bibliographies_roundtrip_and_csl(library, tmp_path):
    data = Metadata(title="Calibrating optical sensors", abstract="A synthetic abstract",
                    authors=(Author("Mira", "Chen"), Author(literal="Methods Group")), year=2024,
                    date="2024-03-08", doi="10.1234/sensor", venue="Fictional Optical Methods",
                    publication_type="journal-article", pages="12–20", volume="7", issue="2",
                    keywords=("calibration", "spectrometry"), url="https://doi.org/10.1234/sensor")
    pid = record(library, "", meta=data)
    paper = library.get(pid)
    minimal = library.get(library.add_record(Metadata(doi="10.1234/unknown")))
    for style in STYLES:
        assert "Chen" in formatted([paper], style)
        assert formatted([paper], style, in_text=True)
    assert "2024" in formatted([paper], "APA 7")
    assert "Preprint" not in formatted([minimal], "Harvard")
    assert "[" in formatted([paper], "IEEE", in_text=True)
    assert "title" in missing_fields(minimal) and not missing_fields(paper)
    assert formatted([], "APA 7") == ""
    for extension in (".bib", ".ris", ".csv", ".json", ".txt", ".md"):
        target = tmp_path / ("library" + extension)
        export_bibliography(target, [paper], "APA 7")
        if extension in {".bib", ".csv", ".ris"}:
            imported, key = read_bibliography(target)[0]
            assert imported.doi == "10.1234/sensor" and imported.year == 2024
            assert key == paper.cite_key and imported.title == data.title
        else:
            assert target.stat().st_size > 30
    path = tmp_path / "csl.json"
    export_bibliography(path, [paper], "APA 7", csl_json=True)
    assert json.loads(path.read_text())[0]["issued"]["date-parts"] == [[2024, 3, 8]]
    assert "@article" in bibtex([paper]) and "AU  - Chen, Mira" in ris([paper])
    with pytest.raises(ValueError, match="Unsupported"):
        read_bibliography(tmp_path / "library.json")
    with pytest.raises(ValueError, match="Choose"):
        export_bibliography(tmp_path / "wrong.ext", [paper], "IEEE")


def test_graph_keeps_citations_similarity_and_author_names_distinct(library):
    same_name = Author("Rae", "Smith")
    resolved = Author("Mira", "Chen", orcid="0000-0002-1825-0097", affiliations=("Lab A",))
    a = record(library, "", meta=Metadata(title="Optical sensing", year=2026, authors=(same_name, resolved),
                                         abstract="Sensitive optical resonator thermal drift calibration", keywords=("Photonics",),
                                         venue="Optics Research"))
    b = record(library, "Foundational measurements", year=2023, doi="10.1234/b")
    c = record(library, "Detector calibration", year=2022)
    d = record(library, "", meta=Metadata(title="Thermal drift optical sensing", year=2025,
                    authors=(same_name, resolved), keywords=("Photonics",),
                    abstract="Sensitive optical resonator thermal drift calibration"))
    e = record(library, "Related thermal drift calibration sensors", year=2025,
               keywords=("Photonics",), abstract="Sensitive optical resonator thermal drift calibration")
    f = record(library, "Threaded forest canopy")
    library.add_reference(a, target_id=b, source="Producer metadata", verified=True)
    library.add_reference(a, target_id=c, source="Producer metadata", verified=True)
    library.add_reference(b, target_id=c, source="Review", verified=True)
    library.add_reference(d, doi="10.1234/b", source="Review", verified=True)
    library.add_reference(a, target_id=e, source="Candidate PDF text", verified=False)
    library.connect_papers(a, d, "Methods comparison")
    collection = library.save_collection("Calibration", None, "#99aacc")
    library.set_memberships([a], [collection])
    library.set_tags([a], [("sensing", "#998877")])
    note = save_note(library, "Exploratory controls", f"[[paper:{a}|Optical sensing]]", paper_id=a)
    graph = build_graph(library, limit=80, threshold=0.20)
    pa, pb, pc, pd, pe, pf = (f"paper:{i}" for i in (a, b, c, d, e, f))
    assert any(data["kind"] == "Citation" and data["source"] == "Producer metadata" and data["verified"]
               for data in graph[pa][pb].values())
    assert {data["kind"] for data in graph[pa][pe].values()} >= {"Unverified reference", "Similarity"}
    assert not any(data["kind"] == "Citation" for data in graph[pa][pe].values())
    assert {data["kind"] for data in graph[pa][pd].values()} >= {"Shared references", "Manual"}
    assert any(data["kind"] == "Co-citation" for data in graph[pb][pc].values())
    assert len([data for _, data in graph.nodes(data=True) if data["kind"] == "Author" and data["label"] == "Rae Smith"]) >= 2
    assert len([data for _, data in graph.nodes(data=True) if data["label"] == "Mira Chen"]) == 1
    assert "institution:lab a" in graph and f"note:{note}" in graph and f"collection:{collection}" in graph
    only = build_graph(library, filters={"after": 2024}, node_types={"Paper"}, edge_types={"Citation"}, limit=5)
    assert len(only) == 3 and only.number_of_edges() == 0
    nearby = build_graph(library, node_types={"Paper"}, edge_types=set(EDGE_COLORS), focus=a, depth=2, limit=10)
    assert pa in nearby and pb in nearby and pf not in nearby
    for mode in LAYOUTS:
        layout = positions(graph, mode, {pa: (17, 31)})
        assert len(layout) > 5 and layout[pa] == (17, 31)
    values = citation_metrics(graph)
    assert values["papers"][pc]["local_citations"] == 2
    assert values["papers"][pe]["local_citations"] == 0
    assert values["components"] >= 2 and values["communities"] >= 1
    rec = next(item for item in recommend(library, a) if item.paper.id == d)
    assert any("shared reference" in reason for reason in rec.reasons)
    assert any("ORCID" in reason for reason in rec.reasons)
    assert all(item.paper.id != f for item in recommend(library, a))
    groups = topic_clusters(library.papers(), 3)
    assert sum(len(item["papers"]) for item in groups) == 6
    assert len(groups) == 3 and all(item["keywords"] for item in groups)


def test_project_matrix_sources_reporting_and_statistics(library, sample_pdf, tmp_path):
    pid, _ = Importer(library).pdf(sample_pdf, managed=True)
    file = library.get(pid).attachment
    group = save_project(library, "Methods review", "Which controls matter?", "An offline report", ["Methods", "Limitations"])
    add_to_review(library, group, [pid, pid])
    edit_cell(library, group, pid, "Screening", "Full-text screened")
    edit_cell(library, group, pid, "Methods", "Controlled temperature")
    edit_cell(library, group, pid, "Exclusion reason", "Awaiting review")
    edit_source(library, group, pid, "Methods", file_id=file.id, page=1)
    rows = review_rows(library, group)
    assert len(rows) == 1 and rows[0]["fields"]["Methods"] == "Controlled temperature"
    with pytest.raises(ValueError, match="stage"):
        edit_cell(library, group, pid, "Screening", "Invalid stage")
    with pytest.raises(ValueError, match="valid page"):
        edit_source(library, group, pid, "Methods", file_id=file.id, page=30)
    with pytest.raises(ValueError, match="different page"):
        edit_source(library, group, pid, "Methods", file_id=file.id, page=1, annotation_id=100)
    with pytest.raises(ValueError, match="unique columns"):
        save_project(library, "Invalid", "", "", ["Paper"])
    save_project(library, "Methods review", "Which controls matter?", "", ["Limitations", "Methods"], project_id=group)
    project = projects(library)[0]
    save_note(library, "Review thought", "An actual note.", project_id=group)
    markdown = report(library, project, "APA 7")
    assert "source page 2" in markdown and "User-authored" in markdown and "An actual note." in markdown
    path = tmp_path / "matrix.csv"
    export_matrix(path, project, rows)
    assert "Methods (page 2)" in path.read_text(encoding="utf-8-sig")
    totals = statistics(library)["totals"]
    assert totals["papers"] == totals["notes"] == totals["pdfs"] == 1


def test_snapshot_and_portable_restore(library, sample_pdf, tmp_path):
    first, _ = Importer(library).pdf(sample_pdf)
    snap = tmp_path / "snapshot.sqlite3"
    snapshot(library, snap)
    verify_database(snap)
    with pytest.raises(ValueError, match="active database"):
        snapshot(library, library.workspace.database)
    note = save_note(library, "Portable notes", "This note is in the full workspace.", paper_id=first)
    archive = tmp_path / "workspace.zip"
    assert export_workspace(library, archive) == (1, 0)
    portable = Workspace(tmp_path / "portable")
    restore(archive, portable)
    restored = Library(portable)
    assert restored.get(first).attachment.managed
    assert restored.get(first).attachment.path.read_bytes() == sample_pdf.read_bytes()
    assert restored.get(first).note_count == 1
    with pytest.raises(ValueError, match="empty folder"):
        restore(archive, portable)
    restored_snapshot = Workspace(tmp_path / "restored-snapshot")
    restore(snap, restored_snapshot, library.workspace)
    assert Library(restored_snapshot).get(first).note_count == 0
    unsafe = tmp_path / "unsafe.zip"
    with ZipFile(unsafe, "w") as content:
        content.write(snap, "library.sqlite3")
        content.writestr("pdf/../../outside.pdf", b"data")
    with pytest.raises(ValueError, match="unsafe"):
        restore(unsafe, Workspace(tmp_path / "unsafe"))
    with pytest.raises(ValueError, match="existing"):
        verify_database(tmp_path / "missing")
    plain = tmp_path / "plain"
    plain.write_text("plain text")
    with pytest.raises(ValueError, match="readable"):
        verify_database(plain)


def test_demo_is_idempotent_separate_and_labeled(library):
    seed_demo(library)
    records = library.papers()
    assert len(records) == 12 and library.database.setting("demo_initialized") is True
    assert sum(p.attachment is None for p in records) == 2
    assert all(p.metadata.provenance["title"]["source"] == "Synthetic demo" for p in records)
    seed_demo(library)
    assert len(library.papers()) == len(records)


def test_provider_adapters_are_mocked_and_cache_responses(library, monkeypatch):
    monkeypatch.setattr("paperweb.academic.time.sleep", lambda _seconds: None)
    work = {"title": ["An optics test"], "DOI": "10.1234/demo", "published": {"date-parts": [[2025, 1]]},
            "author": [{"given": "Mira", "family": "Chen", "ORCID": "https://orcid.org/0000-0002-1825-0097",
                        "affiliation": [{"name": "Lab A"}]}], "abstract": "<jats:p>Clear abstract</jats:p>",
            "type": "journal-article", "container-title": ["Demo Journal"], "is-referenced-by-count": 12,
            "reference": [{"DOI": "10.1234/ref", "article-title": "Fixture source"}, {"unstructured": "Unknown"}]}
    calls = []

    def response(req, timeout):
        calls.append(req.full_url)
        message = {"items": [work]} if "query" in req.full_url else work
        return io.BytesIO(json.dumps({"message": message}).encode())

    http = HTTP(library.database, "fixture@example.org", open_url=response)
    crossref = Crossref(http)
    result = crossref.lookup("https://doi.org/10.1234/Demo")
    assert result.metadata.doi == "10.1234/demo" and result.metadata.citation_count == 12
    assert result.metadata.abstract == "Clear abstract" and result.metadata.authors[0].affiliations == ("Lab A",)
    assert result.references == (("10.1234/ref", "Fixture source"),) and result.metadata.date == "2025-01"
    assert crossref.lookup("10.1234/demo") == result and len(calls) == 1
    assert crossref.search("Optics", "Author", 2025, "journal-article")[0] == result
    assert "query.author" in calls[-1] and "from-pub-date" in calls[-1]
    assert crossref.search("10.1234/demo", "Identifier") == [result]
    assert not from_crossref({}).metadata.authors
    with pytest.raises(ProviderError, match="valid"):
        crossref.lookup("invalid")


ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>https://arxiv.org/abs/2401.00001v2</id><title>Optical sensor preprint</title>
<summary>Example description.</summary><published>2024-01-01T11:00:00Z</published>
<author><name>Mira Chen</name><arxiv:affiliation>Lab A</arxiv:affiliation></author><category term="physics.optics"/>
</entry><entry><id>https://arxiv.org/api/errors</id></entry></feed>"""

PUBMED = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>1456</PMID><Article>
<ArticleTitle>Sensor methods</ArticleTitle><AuthorList><Author><ForeName>Mira</ForeName><LastName>Chen</LastName></Author></AuthorList>
<Journal><Title>Fixture journal</Title><JournalIssue><PubDate><Year>2024</Year></PubDate></JournalIssue></Journal>
<Abstract><AbstractText>Methods from an offline <i>fixture</i>.</AbstractText></Abstract></Article></MedlineCitation>
<PubmedData><ArticleIdList><ArticleId IdType="doi">10.4567/source</ArticleId></ArticleIdList></PubmedData>
</PubmedArticle></PubmedArticleSet>"""


def test_arxiv_and_pubmed_identifiers_and_errors(library, monkeypatch):
    monkeypatch.setattr("paperweb.academic.time.sleep", lambda _seconds: None)
    urls = []

    def response(req, timeout):
        urls.append(req.full_url)
        if "arxiv" in req.full_url:
            return io.BytesIO(ATOM)
        if "esearch" in req.full_url:
            return io.BytesIO(b'{"esearchresult":{"idlist":["1456"]}}')
        return io.BytesIO(PUBMED)

    http = HTTP(library.database, "test@example.org", open_url=response)
    preprint = Arxiv(http).search("arXiv:2401.00001v2", "Identifier")[0]
    assert preprint.metadata.arxiv == "2401.00001" and preprint.pdf_url.endswith("v2")
    assert parse_arxiv(ATOM)[0].metadata.open_access
    assert Arxiv(http).search("photonic chips", "Title", 2024)[0] == preprint and "submittedDate" in urls[-1]
    assert Arxiv(http).search("test", publication_type="book") == []
    with pytest.raises(ProviderError, match="arXiv ID"):
        Arxiv(http).search("bad", "Identifier")
    pmid = PubMed(http).search("PMID:1456", "Identifier")[0]
    assert pmid.metadata.pmid == "1456" and pmid.metadata.doi == "10.4567/source"
    assert "offline fixture" in parse_pubmed(PUBMED)[0].metadata.abstract
    assert PubMed(http).search("microrings", "Title", 2024)
    assert any("esearch" in url for url in urls)
    assert guess_provider("2401.00001") == "arXiv"
    assert guess_provider("https://pubmed.ncbi.nlm.nih.gov/1456/") == "PubMed"
    assert guess_provider("10.4567/source") == "Crossref"
    with pytest.raises(ProviderError, match="contact email"):
        PubMed(HTTP(library.database, open_url=response)).search("1456")
    with pytest.raises(ProviderError, match="PMID"):
        PubMed(http).search("bad", "Identifier")

    def failure(req, timeout):
        raise HTTPError(req.full_url, 429, "rate limit", {"Retry-After": "12"}, None)

    with pytest.raises(ProviderError, match="429"):
        HTTP(library.database, open_url=failure).get("Mock", "https://fixture.example", {}, gap=0.1)

    def offline(req, timeout):
        raise URLError("offline fixture")

    with pytest.raises(ProviderError, match="could not be reached"):
        HTTP(library.database, open_url=offline).get("Mock2", "https://fixture.example", {}, gap=0.1)
