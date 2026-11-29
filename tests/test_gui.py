import time

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit

from paperweb.annotations import annotations, reading_progress
from paperweb.app import Controller
from paperweb.library import Library
from paperweb.notes import get_note
from paperweb.pdf import find_rects
from paperweb.ui.main_window import MainWindow, WORKSPACES


@pytest.fixture(scope="module")
def qt():
    application = QApplication.instance() or QApplication([])
    application.setStyle("Fusion")
    return application


def wait_for(predicate, timeout=7):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        QTest.qWait(20)
    assert predicate()


def test_desktop_workflow_and_reopen(qt, library, sample_pdf, monkeypatch):
    def unexpected_error(_parent, exc):
        raise AssertionError(f"Unexpected message dialog: {exc}") from exc

    monkeypatch.setattr("paperweb.ui.notes_view.error", unexpected_error)
    monkeypatch.setattr("paperweb.ui.reader.error", unexpected_error)
    controller = Controller(library.workspace.root)
    window = MainWindow(controller, library)
    window.resize(1450, 900)
    window.show()
    try:
        wait_for(lambda: window.library_view.empty.isVisible())
        window.begin_import([sample_pdf.parent])
        wait_for(lambda: window.library_view.model.rowCount() == 1 and "import" not in window.jobs.current)
        paper = library.papers()[0]
        assert paper.attachment.index_state == "Indexed"
        window.search_library('"optical sensor"')
        wait_for(lambda: window.library_view.model.results and window.library_view.model.rowCount() >= 1)
        hit = next(item for item in window.library_view.model.items if item.kind == "pdf")
        assert hit.page == 0
        window.open_hit(hit)
        doc = window.reader_view.current()
        assert window.active_view == "Reader"
        wait_for(lambda: doc.info and 0 in doc.rects and doc.raster(0) is not None)
        doc.search_box.setText("optical sensor")
        doc.run_search()
        wait_for(lambda: doc.search_index == 0)
        rect = find_rects(paper.attachment.path, 0, "optical sensor")[0][0]
        left, bottom, right, top = rect
        doc.pick(0, (left, (bottom + top) / 2), (right - 1, (bottom + top) / 2))
        wait_for(lambda: "optical sensor" in doc.selection_text.lower())

        def accept_annotation():
            modal = qt.activeModalWidget()
            if modal:
                modal.findChild(QPlainTextEdit).setPlainText("Check the optical measurement.")
                box = modal.findChild(QDialogButtonBox)
                box.button(QDialogButtonBox.StandardButton.Save).click()

        QTimer.singleShot(90, accept_annotation)
        doc.annotate("Highlight")
        item = annotations(library, paper.attachment.id)[0]
        assert item.kind == "Highlight" and item.page == 0 and item.comment
        window.new_note(paper.id, paper.attachment.id, 0)
        note_id = window.notes_view.note_id
        window.notes_view.editor_title.setText("Test reading notes")
        window.notes_view.editor.insertPlainText(f"\n[[paper:{paper.id}|Evidence]]\n\nReview the filtered trace.")
        wait_for(lambda: not window.notes_view.dirty)
        assert get_note(library, note_id).paper_id == paper.id
        assert "Review the filtered trace" in window.notes_view.preview.toPlainText()
        window.show_graph(paper.id)
        wait_for(lambda: f"paper:{paper.id}" in window.graph_view.nodes)
        assert f"note:{note_id}" in window.graph_view.nodes
        window.graph_view.select(f"paper:{paper.id}")
        assert window.graph_view.selected == f"paper:{paper.id}"
        for name in WORKSPACES:
            window.navigate(name)
            assert window.stack.currentWidget() == window.views[name]
        window.navigate("Reader")
        doc.go(2)
        doc.set_zoom("125%")
        doc.save()
        assert reading_progress(library, paper.attachment.id)["page"] == 2
        window.close()
        assert library.database.setting("active_workspace") == "Reader"
    finally:
        if not window.closing:
            window.close()

    reopened = MainWindow(controller, Library(library.workspace))
    reopened.show()
    try:
        wait_for(lambda: reopened.reader_view.current() and reopened.reader_view.current().info)
        restored = reopened.reader_view.current()
        assert reopened.active_view == "Reader" and restored.page == 2
        assert restored.zoom == 1.25 and annotations(library, paper.attachment.id)[0].id == item.id
        assert get_note(library, note_id).body
    finally:
        reopened.close()
