import time

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit, QPushButton, QTabWidget

from paperweb.annotations import annotations, reading_progress
from paperweb.app import Controller
from paperweb.demo import seed_demo
from paperweb.library import Library
from paperweb.notes import get_note
from paperweb.pdf import find_rects
from paperweb.search import search
from paperweb.ui.main_window import MainWindow, SEARCH_EXAMPLES, SEARCH_HINT, WORKSPACES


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
        QApplication.processEvents()
        time.sleep(0.02)
    assert predicate()


def test_sample_search_examples_and_scopes(qt, library):
    seed_demo(library)
    for _, query in SEARCH_EXAMPLES:
        assert search(library, query), query
    window = MainWindow(Controller(library.workspace.root), library, is_demo=True)
    window.show()
    view = window.library_view
    try:
        wait_for(lambda: view.model.rowCount() == 12)
        example = SEARCH_EXAMPLES[0][1]

        def try_example():
            popup = qt.activeModalWidget()
            for control in popup.findChildren(QPushButton, "example"):
                if control.text() == example:
                    control.click()
                    break
            if popup.isVisible():
                popup.reject()

        window.scope_search([1])
        QTimer.singleShot(20, try_example)
        window.search_help()
        assert window.search.text() == example and window.scoped_papers == (1,)
        wait_for(lambda: view.model.results and view.model.rowCount())
        assert {hit.paper_id for hit in view.model.items} == {1}
        # The offscreen platform doesn't reactivate a modal dialog's parent on close.
        window.activateWindow()
        wait_for(window.search.hasFocus)
        QTest.keyClick(window.search, Qt.Key.Key_Escape)
        wait_for(lambda: not view.model.results and view.model.rowCount() == 12)
        assert not window.scoped_papers and window.search.placeholderText() == SEARCH_HINT
        view.set_filters({"year": 2025})
        wait_for(lambda: view.model.rowCount() == 2)
        view.reset_filter.click()
        wait_for(lambda: view.model.rowCount() == 12)
        assert not view.filters
    finally:
        window.close()


def test_library_selection_details_and_theme(qt, library):
    seed_demo(library)
    window = MainWindow(Controller(library.workspace.root), library, is_demo=True)
    window.show()
    view = window.library_view
    try:
        wait_for(lambda: view.model.rowCount() == 12)
        view.inspector.findChild(QTabWidget, "paperTabs").setCurrentIndex(1)
        view.table.selectRow(4)
        flags = QItemSelectionModel.SelectionFlag
        view.table.selectionModel().select(view.model.index(6, 0), flags.Select | flags.Rows)
        selected = set(view.selected_ids())
        assert len(selected) == 2
        for mode in ("Cards", "Compact", "Table"):
            view.layout_picker.setCurrentText(mode)
            qt.processEvents()
            assert set(view.selected_ids()) == selected
            assert view.inspector.tab_index == 1
        view.details_toggle.click()
        assert view.inspector.isHidden()
        view.details_toggle.click()
        assert view.inspector.isVisible()
        window.navigate("Settings")
        window.settings_view.widgets["theme"].setCurrentText("Light")
        window.settings_view.apply()
        assert window.theme_name == "Light"
        window.navigate("Library")
        wait_for(lambda: "library" not in window.jobs.current)
        assert view.inspector.paper.id in selected
    finally:
        window.close()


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
        window.search_library('"school survey"')
        wait_for(lambda: window.library_view.model.results and window.library_view.model.rowCount() >= 1)
        hit = next(item for item in window.library_view.model.items if item.kind == "pdf")
        assert hit.page == 0
        window.open_hit(hit)
        doc = window.reader_view.current()
        assert window.active_view == "Reader"
        wait_for(lambda: doc.info and 0 in doc.rects and doc.raster(0) is not None)
        doc.search_box.setText("school survey")
        doc.run_search()
        wait_for(lambda: doc.search_index == 0)
        rect = find_rects(paper.attachment.path, 0, "school survey")[0][0]
        left, bottom, right, top = rect
        doc.pick(0, (left, (bottom + top) / 2), (right - 1, (bottom + top) / 2))
        wait_for(lambda: "school survey" in doc.selection_text.lower())

        def accept_annotation():
            modal = qt.activeModalWidget()
            if modal:
                modal.findChild(QPlainTextEdit).setPlainText("Check the survey method.")
                box = modal.findChild(QDialogButtonBox)
                box.button(QDialogButtonBox.StandardButton.Save).click()

        QTimer.singleShot(90, accept_annotation)
        doc.annotate("Highlight")
        item = annotations(library, paper.attachment.id)[0]
        assert item.kind == "Highlight" and item.page == 0 and item.comment
        window.new_note(paper.id, paper.attachment.id, 0)
        note_id = window.notes_view.note_id
        window.notes_view.editor_title.setText("Test reading notes")
        window.notes_view.editor.insertPlainText(f"\n[[paper:{paper.id}|Evidence]]\n\nReview the survey results.")
        wait_for(lambda: not window.notes_view.dirty)
        assert get_note(library, note_id).paper_id == paper.id
        assert "Review the survey results" in window.notes_view.preview.toPlainText()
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
