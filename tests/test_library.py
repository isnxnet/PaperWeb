import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from zipfile import ZipFile, ZipInfo

import pytest

from paperweb.annotations import annotations, save_annotation, reading_progress, save_progress
from paperweb.config import Workspace
from paperweb.database import Database
from paperweb.files import archive_name, atomic_copy, portable_name, scan_folder, sha256
from paperweb.importer import Importer, index_pdf
from paperweb.library import Library
from paperweb.models import Author, Metadata
from paperweb.notes import backlinks, get_note, save_note
from paperweb.review import add_to_review, edit_cell, edit_source, review_rows, save_project, save_task, tasks
from paperweb.search import search

from conftest import record


def test_add_edit_reopen_and_metadata_provenance(library):
    first = record(library, "Optical resonators", year=2024, doi="10.1234/first")
    second = record(library, "Acoustic sensors", year=2024, doi="10.1234/second")
    item = library.get(first)
    assert item.cite_key != library.get(second).cite_key
    draft = item.metadata
    draft.title = "Corrected optical resonators"
    draft.abstract = "User observation imported as a metadata edit."
    draft.year = None
    library.edit_metadata(first, draft, key="Smith-optical_2024", custom={"Study": "Controlled"}, manual=True)
    updated, new = library.import_record(Metadata(doi="10.1234/first", title="Provider title", year=2005,
                                                  venue="Journal of testing").mark("Crossref"))
    assert (updated, new) == (first, False)
    reopened = Library(Workspace(library.workspace.root))
    item = reopened.get(first)
    assert item.title == draft.title and item.metadata.year is None
    assert item.metadata.provenance["year"]["source"] == "Manual"
    assert item.metadata.provenance["venue"]["source"] == "Crossref"
    assert reopened.custom_fields(first)["Study"] == "Controlled"
    assert search(reopened, '"corrected optical"')[0].paper_id == first
    assert not search(reopened, '"optical resonators" AND acoustic')
    with pytest.raises(ValueError, match="already in use"):
        reopened.edit_metadata(second, reopened.get(second).metadata, key=item.cite_key)
    with pytest.raises(ValueError, match="Use letters"):
        reopened.edit_metadata(second, reopened.get(second).metadata, key="bad key")
    with pytest.raises(ValueError, match="no longer exists"):
        reopened.edit_metadata(9876, draft)


def test_views_collections_and_filters(library):
    p1 = record(library, "Blue optical sensor", year=2024, meta=Metadata(title="Blue optical sensor", year=2024,
                venue="Photonics", authors=(Author("Émile", "Faure"),), citation_count=21, keywords=("Waveguide",)))
    p2 = record(library, "Signal bias in microfluidics", year=2021)
    p3 = record(library, "Thermal drift")
    parents = library.save_collection("Laboratory", None, "#89cbee")
    child = library.save_collection("Calibration", parents, "#901abc")
    assert library.save_collection("Calibrated studies", parents, "#91bebe", child) == child
    with pytest.raises(ValueError, match="itself"):
        library.save_collection("Laboratory", child, "#000011", parents)
    with pytest.raises(ValueError, match="name"):
        library.save_collection("  ", None, "#000001")
    library.set_memberships([p1], [child])
    library.set_tags([p1], [("Semiconductor", "#112233")])
    library.set_tags([p1], [("Drift", "#334455")], replace=False)
    assert library.collection_ids(p1) == {child}
    assert {name for name, _ in library.tags(p1)} == {"Drift", "Semiconductor"}
    assert [paper.id for paper in library.papers({
        "collection": parents, "after": 2022, "before": 2025, "author": "émi", "journal": "Photon",
        "topic": "waveguide", "year": 2024, "citations": 20,
    })] == [p1]
    assert [paper.id for paper in library.papers({"collection": "calibrated", "tag": "drift"})] == [p1]
    assert [paper.id for paper in library.papers({"view": "Missing metadata"})] == [p3]
    assert len(library.papers({"view": "Missing PDFs"}, limit=1, offset=1)) == 1
    library.update_papers([p1], status="Completed", rating=5, favorite=True)
    library.update_papers([p2], archived=True)
    library.mark_open(p1)
    assert [p.id for p in library.papers({"view": "Favorites", "rating": 4, "status": "read"})] == [p1]
    assert [p.id for p in library.papers({"view": "Archived"})] == [p2]
    assert [p.id for p in library.papers({"view": "Recently opened"})] == [p1]
    assert p1 not in {p.id for p in library.papers({"view": "Reading queue"})}
    assert [p.id for p in library.papers(sort="Year")] == [p1, p2, p3]
    library.database.set_setting("reading_statuses", ["Verifying"])
    library.update_papers([p3], status="Verifying")
    assert library.get(p3).status == "Verifying"
    with pytest.raises(ValueError, match="valid"):
        library.update_papers([p3], status="Other")


def test_citations_resolve_only_unique_dois(library):
    main = record(library, "Main")
    library.add_reference(main, doi="https://doi.org/10.1234/TARGET", title="A target",
                          source="Reviewed PDF p. 4", verified=True)
    assert library.references(main)[0]["target_id"] is None
    target = record(library, "Real target", doi="10.1234/target")
    assert library.references(main)[0]["related_id"] == target
    assert library.references(target, incoming=True)[0]["related_id"] == main
    duplicate = record(library, "Also registered", doi="10.1234/target")
    assert library.references(main)[0]["target_id"] is None
    library.merge(target, duplicate)
    assert library.references(main)[0]["related_id"] == target
    with pytest.raises(ValueError, match="different local"):
        library.add_reference(main, target_id=main, source="Invalid", verified=False)
    with pytest.raises(ValueError, match="needs a source"):
        library.add_reference(main, target_id=target, source="", verified=False)
    with pytest.raises(ValueError, match="different papers"):
        library.connect_papers(main, main, "")


def test_merge_preserves_both_versions_notes_annotations_progress_and_sources(library, sample_pdf, tmp_path):
    importer = Importer(library)
    first, _ = importer.pdf(sample_pdf)
    different = tmp_path / "second.pdf"
    from paperweb.demo import synthetic_pdf
    synthetic_pdf(different, "Phase-resolved sensing in silicon microrings", "Mira Chen", "A second version of the manuscript.")
    second, _ = importer.pdf(different)
    third = record(library, "Citing paper")
    one, two = library.get(first).attachment, library.get(second).attachment
    library.add_reference(third, target_id=second, source="Fixture", verified=True)
    library.add_reference(second, target_id=third, source="Fixture", verified=True)
    library.connect_papers(second, third, "Comparison")
    assert not library.references(first)
    child = library.save_collection("Methods", None, "#556677")
    library.set_memberships([second], [child])
    library.set_tags([second], [("Sensors", "#66bbcc")])
    note = save_note(library, "Keep these notes", f"[[paper:{second}|Draft]]", paper_id=second)
    mark = save_annotation(library, two.id, 2, "Highlight", ((1, 2, 5, 6),), "A supplemental annotation", "#aaccff")
    save_progress(library, two.id, 2, 0.21, 1.25, "Single page")
    project = save_project(library, "Implementation review", "What changed?", "", ["Methodology"])
    add_to_review(library, project, [first, second])
    edit_cell(library, project, first, "Methodology", "Original condition")
    edit_cell(library, project, second, "Methodology", "Alternate condition")
    edit_source(library, project, second, "Methodology", file_id=two.id, page=2, annotation_id=mark)
    task = save_task(library, "Read the new version", "", "", "Normal", second, project)
    library.update_papers([second], rating=4, favorite=True)
    assert library.duplicate_candidates(first)[0][0].id == second
    library.merge(first, second)
    assert library.get(second).id == first
    assert library.get(first).favorite and library.get(first).rating == 4
    assert library.get(first).attachment.id == one.id
    assert [file.id for file in library.attachments(first)] == [one.id, two.id]
    assert get_note(library, note).paper_id == first
    assert [item.id for item in backlinks(library, "paper", first)] == [note]
    assert library.collection_ids(first) == {child}
    assert library.tags(first)[0][0] == "Sensors"
    assert annotations(library, two.id)[0].id == mark
    assert json.loads(reading_progress(library, two.id)["pages_seen"]) == [2]
    assert search(library, '"supplemental annotation"')[0].paper_id == first
    assert library.references(third)[0]["related_id"] == first
    assert library.references(first)[0]["related_id"] == third
    row = review_rows(library, project)[0]
    assert row["sources"]["Methodology (merged record)"]["annotation"] == mark
    assert row["fields"]["Methodology (merged record)"] == "Alternate condition"
    assert tasks(library)[0]["id"] == task and tasks(library)[0]["paper_id"] == first
    library.set_primary(first, two.id)
    assert library.get(first).attachment.id == two.id
    with pytest.raises(ValueError, match="does not belong"):
        library.set_primary(third, two.id)


def test_import_folder_reference_copy_duplicate_reconnect_and_pending(library, tmp_path, sample_pdf):
    root = tmp_path / "folder"
    nested = root / "nested"
    nested.mkdir(parents=True)
    original = nested / "paper.PDF"
    atomic_copy(sample_pdf, original)
    importer = Importer(library)
    assert not list(scan_folder(root, recursive=False))
    assert list(scan_folder(root)) == [original]
    result = importer.run([root], managed=False)
    assert result.added == 1 and not result.errors
    paper = library.get(result.papers[0])
    assert not paper.attachment.managed and paper.attachment.path == original.resolve()
    assert library.file_by_hash(sha256(original)).id == paper.attachment.id
    original.rename(original.with_name("moved.pdf"))
    assert not library.get(paper.id).attachment.available
    result = importer.run([root], managed=True)
    assert result.matched == 1 and not result.errors
    file = library.get(paper.id).attachment
    assert file.managed and file.path.is_file()
    importer.reconnect(file.id, sample_pdf)
    assert library.attachment(file.id).path == sample_pdf.resolve()
    bogus = root / "bogus.pdf"
    bogus.write_bytes(b"Not a PDF.")
    with pytest.raises(ValueError, match="different contents"):
        importer.reconnect(file.id, bogus)
    result = importer.run([bogus, root / "unknown.exe"], managed=False)
    assert len(result.errors) == 2
    pending, _ = importer.pdf(sample_pdf, paper_id=record(library, "Duplicate by intent"), cancelled=lambda: True)
    pending_file = library.get(pending).attachment
    assert pending_file.index_state == "Pending"
    assert index_pdf(library, pending_file.id, lambda: True) == "Partial"
    assert index_pdf(library, pending_file.id) == "Indexed"
    with pytest.raises(ValueError, match="no longer"):
        index_pdf(library, 1234)


def test_zip_safety_and_bibliography_import(library, sample_pdf, tmp_path):
    importer = Importer(library)
    valid = tmp_path / "archive.zip"
    with ZipFile(valid, "w") as archive:
        archive.write(sample_pdf, "nested/research-paper.pdf")
        archive.writestr("chapter.txt", "ignored")
    ok = importer.run([valid], managed=False)
    assert ok.added == 1 and library.get(ok.papers[0]).attachment.managed
    unsafe = tmp_path / "escape.zip"
    with ZipFile(unsafe, "w") as archive:
        archive.write(sample_pdf, "../outside.pdf")
    rejected = importer.run([unsafe], managed=False)
    assert "unsafe" in rejected.errors[0] and not (tmp_path / "outside.pdf").exists()
    for name in ("..\\escape.pdf", "C:\\escape.pdf", "/escape.pdf", "safe/a:b.pdf"):
        with pytest.raises(ValueError):
            archive_name(ZipInfo(name))
    symlink = ZipInfo("a.pdf")
    symlink.external_attr = 0o120777 << 16
    with pytest.raises(ValueError):
        archive_name(symlink)
    metadata = tmp_path / "data.csv"
    metadata.write_text("title,doi,year,author\nThermal experiments,10.1234/demo,2024,Mira Chen\n,,,\n", encoding="utf-8")
    result = importer.run([metadata], managed=False)
    assert result.added == 1 and len(result.errors) == 1
    assert importer.run([metadata], managed=True).matched == 1
    assert importer.run([metadata], managed=True, cancelled=lambda: True).cancelled


def test_atomic_operations_rollback_and_cross_thread_transactions(library, tmp_path, sample_pdf):
    with pytest.raises(sqlite3.IntegrityError):
        with library.database.connect(write=True) as db:
            db.execute("INSERT INTO settings VALUES (?,?)", ("transient", "true"))
            db.execute("INSERT INTO settings VALUES (?,?)", ("transient", "false"))
    assert library.database.setting("transient") is None
    with ThreadPoolExecutor(max_workers=4) as pool:
        ids = list(pool.map(lambda i: record(library, f"Paper {i}", year=2020), range(12)))
    assert len(set(ids)) == len({paper.cite_key for paper in library.papers()}) == 12
    library.database.set_setting("theme", "Light")
    library.database.set_cached("test", {"fixture": ["only", 1]})
    assert Library(library.workspace).database.setting("theme") == "Light"
    assert library.database.cached("test")[1]["fixture"] == ["only", 1]
    assert library.database.cached("missing") is None
    with library.database.connect() as db:
        db.execute("PRAGMA user_version=200")
    with pytest.raises(ValueError, match="newer"):
        Database(library.workspace.database)
    target = tmp_path / "target.pdf"
    with pytest.raises(ValueError, match="changed"):
        atomic_copy(sample_pdf, target, expected_hash="wrong")
    assert not target.exists()
    assert portable_name(" NUL ") == "untitled"
    assert portable_name("abc/:title ") == "abc__title"
