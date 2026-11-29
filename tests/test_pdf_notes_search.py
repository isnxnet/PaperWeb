import json

import pytest
from pypdf import PdfReader, PdfWriter

from paperweb.annotations import (add_reading_time, annotations, delete_annotation,
                                  export_annotations, get_annotation, reading_progress, save_annotation, save_progress)
from paperweb.demo import synthetic_pdf
from paperweb.importer import Importer
from paperweb.math_render import math_png
from paperweb.notes import attach_image, backlinks, export_notes, get_note, remove_note, resolve, save_note
from paperweb.ocr import ocr_pdf
from paperweb.pdf import find_rects, inspect_pdf, page_texts, render_page, select_text
from paperweb.search import parse_query, search

from conftest import record


def test_pdf_loads_text_outline_render_and_rotation(sample_pdf):
    info = inspect_pdf(sample_pdf, structure=True)
    assert info.pages == 3 and info.outline[1] == (0, "Methodology", 1)
    assert "reference resonators" in info.first_text
    assert [number for number, _ in page_texts(sample_pdf, 1, 30)] == [1, 2]
    assert "Limitations" in list(page_texts(sample_pdf, 2, 3))[0][1]
    for angle in (0, 90, 180, 270):
        rendered = render_page(sample_pdf, 0, 600, angle)
        assert rendered.width > 0 and len(rendered.pixels) == rendered.height * rendered.stride
        assert rendered.geometry.to_view(*rendered.geometry.to_page(0.22, 0.64)) == pytest.approx((0.22, 0.64))
    assert render_page(sample_pdf, 0, 100, background="Night").pixels != render_page(sample_pdf, 0, 100).pixels
    assert render_page(sample_pdf, 0, 100, background="Warm").pixels != render_page(sample_pdf, 0, 100).pixels
    rectangles = find_rects(sample_pdf, 0, "optical sensor")
    assert len(rectangles) == 1
    left, bottom, right, top = rectangles[0][0]
    passage, coords = select_text(sample_pdf, 0, (left, (bottom + top) / 2), (right - 1, (bottom + top) / 2))
    assert "optical sensor" in passage.casefold() and coords
    assert not find_rects(sample_pdf, 0, " ")


def test_locked_corrupt_and_image_only_documents(library, sample_pdf, tmp_path):
    locked = tmp_path / "locked.pdf"
    pdf = PdfWriter(clone_from=sample_pdf)
    pdf.encrypt("password")
    pdf.write(locked)
    with pytest.raises(ValueError, match="password-protected"):
        inspect_pdf(locked)
    corrupt = tmp_path / "broken.pdf"
    corrupt.write_text("invalid", encoding="utf-8")
    with pytest.raises(ValueError, match="could not be read"):
        inspect_pdf(corrupt)
    blank = tmp_path / "blank.pdf"
    pdf = PdfWriter()
    pdf.add_blank_page(width=400, height=500)
    pdf.write(blank)
    pid, _ = Importer(library).pdf(blank)
    assert library.get(pid).attachment.index_state == "No text"
    assert not search(library, "doesnotexist")


def test_annotation_and_reading_progress_exports(library, sample_pdf, tmp_path):
    pid, _ = Importer(library).pdf(sample_pdf)
    file = library.get(pid).attachment
    original = sample_pdf.read_bytes()
    color = "#aabbcc"
    rects = ((10, 22, 42, 81),)
    first = save_annotation(library, file.id, 2, "Highlight", rects, "extract", color, "observation")
    ids = [save_annotation(library, file.id, 0, kind, rects, "", color, "saved")
           for kind in ("Region", "Underline", "Strikethrough", "Sticky note", "Comment")]
    bookmark = save_annotation(library, file.id, 0, "Bookmark", (), "", color)
    item = get_annotation(library, first)
    assert item.rects == rects and item.comment == "observation" and item.created
    assert len(annotations(library, file.id, 0)) == 6
    save_annotation(library, file.id, 1, "Highlight", rects, "new passage", color, "revised comment", first)
    assert search(library, '"revised comment"')[0].page == 1
    assert not search(library, '"observation"', kind="annotation")
    with pytest.raises(ValueError, match="coordinates"):
        save_annotation(library, file.id, 0, "Highlight", ((10, 15, 1, 17),), "", color)
    with pytest.raises(ValueError, match="page"):
        save_annotation(library, file.id, 23, "Bookmark", (), "", color)
    delete_annotation(library, bookmark)
    assert get_annotation(library, bookmark) is None
    assert reading_progress(library, file.id)["page"] == 0
    save_progress(library, file.id, 1, 0.2, 1.25, "Continuous")
    save_progress(library, file.id, 2, 0.6, 1.5, "Two pages")
    save_progress(library, file.id, 100, 0.1, 1.5, "Two pages")
    assert library.get(pid).progress == pytest.approx(200 / 3)
    progress = reading_progress(library, file.id)
    assert progress["page"] == 2 and progress["scroll"] == 0.6 and progress["mode"] == "Two pages"
    add_reading_time(library, file.id, 8)
    add_reading_time(library, file.id, 5)
    with library.database.connect() as db:
        assert db.execute("SELECT seconds FROM reading_sessions").fetchone()[0] == 13
    path = tmp_path / "annotations"
    for suffix in (".md", ".txt", ".json", ".pdf"):
        export_annotations(library, file.id, path.with_suffix(suffix))
    assert "revised comment" in path.with_suffix(".md").read_text(encoding="utf-8")
    assert json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))[-1]["id"] == first
    copy = PdfReader(path.with_suffix(".pdf"))
    assert copy.pages[1]["/Annots"][0].get_object()["/Subtype"] == "/Highlight"
    assert sample_pdf.read_bytes() == original
    with pytest.raises(ValueError, match="separate filename"):
        export_annotations(library, file.id, sample_pdf)


def test_notes_internal_links_backlinks_and_portable_export(library, tmp_path):
    pid = record(library, "Laser pumping")
    first = save_note(library, "Reading session", "[[Laser pumping]]\n\n[[Methods]]\n\n# regression terms")
    assert resolve(library, "Laser pumping")[:2] == ("paper", str(pid))
    assert resolve(library, "Methods")[0] == "unresolved"
    second = save_note(library, "Methods", "Experimental conditions")
    assert [note.id for note in backlinks(library, "note", second)] == [first]
    draft = library.get(pid).metadata
    draft.title = "New paper title"
    library.edit_metadata(pid, draft, manual=True)
    assert resolve(library, "Laser pumping", first)[:2] == ("paper", str(pid))
    assert backlinks(library, "paper", pid)[0].id == first
    assert resolve(library, "page:12/6|Source page") == ("page", "12/6", "Source page")
    assert resolve(library, "topic:Reference optics")[:2] == ("topic", "reference optics")
    image = tmp_path / "capture.png"
    image.write_bytes(b"image bytes for portable export")
    reference = attach_image(library, image)
    note = get_note(library, first)
    save_note(library, note.title, f"{note.body}\n![capture]({reference})", note_id=first, kind="Research question")
    destination = tmp_path / "export"
    assert export_notes(library, destination) == 2
    text = (destination / f"Reading session-{first}.md").read_text(encoding="utf-8")
    assert f"](Methods-{second}.md)" in text and (destination / reference).read_bytes() == image.read_bytes()
    assert search(library, '"regression terms"', filters={"view": "All papers"})[0].kind == "note"
    note2 = save_note(library, "Methods", "")
    assert resolve(library, "Methods")[0] == "unresolved"
    remove_note(library, note2)
    remove_note(library, first)
    assert not search(library, '"regression terms"')
    assert not backlinks(library, "paper", pid)


def test_search_pages_relevance_filters_partial_pagination_and_fuzzy(library, sample_pdf, tmp_path):
    pid, _ = Importer(library).pdf(sample_pdf)
    paper = library.get(pid)
    meta = paper.metadata
    meta.year = 2024
    library.edit_metadata(pid, meta, manual=True)
    library.set_tags([pid], [("semiconductor", "#8883cc")])
    second = tmp_path / "reference.pdf"
    synthetic_pdf(second, "Graphene material modeling", "Rae Smith", "An optical sensor measures sensitivity again.")
    qid, _ = Importer(library).pdf(second)
    library.update_papers([qid], archived=True)
    assert search(library, 'author:Chen year:2024 tag:semi status:unread')[0].paper_id == pid
    assert search(library, 'silic AND micr', kind="paper")[0].paper_id == pid
    assert search(library, '"optical sensor" AND NOT graphene', selected=(pid,))[0].paper_id == pid
    matches = search(library, '"optical sensor"', limit=1)
    assert matches[0].total >= 2 and "\x01" in matches[0].snippet
    assert search(library, '"optical sensor"', offset=1, limit=1)[0] != matches[0]
    hit = search(library, '"optical sensor"', file_id=paper.attachment.id)[0]
    assert (hit.kind, hit.page) == ("pdf", 0)
    fuzzy = search(library, "sillicon microrngs")
    assert fuzzy[0].paper_id == pid and "Approximate" in fuzzy[0].snippet
    assert all(item.paper_id != qid for item in search(library, "graphene", filters={"view": "All papers"}))
    assert parse_query('(graph OR "photonics sensor") AND micro').expression
    assert parse_query('collection:"Quantum Sensors" citations:40').filters == {"collection": "Quantum Sensors", "citations": 40}
    for bad in ('"unclosed', "(unclosed", "search OR", "OR word", "year:today", "this ) nope", "x" * 1201):
        with pytest.raises(ValueError):
            parse_query(bad)


def test_math_and_links_in_code(library):
    assert math_png(r"\frac{\Delta x}{x_0} = \alpha^2", "#dedadf").startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        math_png(" ", "#000000")
    paper_id = record(library, "Research Methods")
    note = save_note(library, "Markdown example", "\x60[[Research Methods]]\x60\n\n\x60\x60\x60txt\n[[Research Methods]]\n\x60\x60\x60\n")
    assert backlinks(library, "paper", paper_id) == []
    current = get_note(library, note)
    save_note(library, current.title, current.body + "\n\n[[Research Methods]]", note_id=note)
    assert backlinks(library, "paper", paper_id)[0].id == note


def test_local_ocr_indexing_keeps_source_pages(library, tmp_path, monkeypatch):
    from types import SimpleNamespace
    image_only = tmp_path / "image-only.pdf"
    pdf = PdfWriter()
    pdf.add_blank_page(220, 270)
    pdf.write(image_only)
    paper, _ = Importer(library).pdf(image_only)
    file = library.get(paper).attachment
    executable = tmp_path / "tesseract.exe"
    executable.write_bytes(b"fixture")
    calls = []

    def process(args, **options):
        calls.append(args)
        assert options["input"].startswith(b"P6\n")
        return SimpleNamespace(stdout=b"Scanned record with lateral calibration controls.")

    monkeypatch.setattr("paperweb.ocr.subprocess.run", process)
    with pytest.raises(ValueError, match="language"):
        ocr_pdf(library, file.id, executable, "../bad", lambda: False, lambda _: None)
    messages = []
    assert ocr_pdf(library, file.id, executable, "eng", lambda: False, messages.append) == 1
    assert calls[0][1:5] == ["stdin", "stdout", "-l", "eng"]
    assert messages == ["OCR page 1 of 1"]
    assert library.attachment(file.id).index_state == "Indexed with OCR"
    hit = search(library, '"lateral calibration"', file_id=file.id)[0]
    assert (hit.kind, hit.page) == ("ocr", 0)
    assert ocr_pdf(library, file.id, executable, "eng", lambda: False, messages.append) == 0
