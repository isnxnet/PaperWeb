import time
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCompleter, QFileDialog, QGridLayout, QInputDialog, QLineEdit,
                               QListWidget, QMainWindow, QMenu, QProgressBar, QSizePolicy, QSplitter,
                               QStackedWidget, QStatusBar, QTreeWidget, QTreeWidgetItem)

from paperweb.annotations import add_reading_time, get_annotation
from paperweb.backup import export_workspace, restore, snapshot, verify_database
from paperweb.config import Workspace
from paperweb.files import scan_folder
from paperweb.importer import Importer
from paperweb.ui.common import (USER_ROLE, ActionButton, Jobs, button, confirm, dialog, dialog_buttons, divider, error,
                                frame, label, row, save_path)
from paperweb.ui.dialogs import paper_picker
from paperweb.ui.discover_view import DiscoverView
from paperweb.ui.graph_view import GraphView
from paperweb.ui.library_actions import LibraryActions
from paperweb.ui.library_view import LibraryView
from paperweb.ui.notes_view import NotesView
from paperweb.ui.reader import ReaderView
from paperweb.ui.review_view import ReviewView
from paperweb.ui.settings_view import DEFAULTS, SettingsView
from paperweb.ui.statistics_view import StatisticsView
from paperweb.ui.theme import apply_theme, icon, palette


WORKSPACES = {"Library": "library", "Reader": "reader", "Knowledge Graph": "graph", "Discover": "discover",
              "Notes": "notes", "Literature Review": "review", "Statistics": "stats", "Settings": "settings"}


SEARCH_HINT = "Search papers, PDF text, and notes"
SEARCH_EXAMPLES = (
    ("Exact phrase", '"study habits"'),
    ("Both terms", '"remote work" AND focus'),
    ("Exclude a word", "sleep NOT stress"),
    ("Author and year", "author:Rivera year:2025"),
    ("Unread papers by tag", "tag:learning status:unread"),
    ("Citation count and year", "citations:20 after:2020"),
    ("Within a collection", 'collection:"Work" citations:20'),
)


class MainWindow(QMainWindow, LibraryActions):
    def __init__(self, controller, library, *, is_demo=False):
        super().__init__()
        self.controller, self.library, self.is_demo = controller, library, is_demo
        self.closing = False
        self.theme_name = library.database.setting("theme", DEFAULTS["theme"])
        self.colors = palette(self.theme_name, library.database.setting("accent", DEFAULTS["accent"]))
        self.active_view = "Library"
        self.focus_mode = False
        self.scoped_papers = ()
        self.last_input = time.monotonic()
        self.last_read_tick = self.last_input
        self.shortcuts = []
        self.jobs = Jobs(self)
        self.setObjectName("paperweb")
        self.setWindowTitle("PaperWeb" + (" · Sample library" if is_demo else ""))
        self.setMinimumSize(1030, 690)
        self.resize(1450, 920)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setDockNestingEnabled(True)
        apply_theme(self, self.colors, library.database.setting("font_size", DEFAULTS["font_size"]))

        surface, root = frame("surface", margins=(0, 0, 0, 0), spacing=0)
        self.setCentralWidget(surface)
        self.top, top = frame("top", margins=(15, 9, 18, 9), spacing=0)
        self.top.setMinimumHeight(64)
        root.addWidget(self.top)
        self.rail_toggle = button("", self.toggle_rail, "quiet", "menu", "Collapse or expand navigation")
        self.rail_toggle.setFixedWidth(34)
        brand_icon = label()
        brand = label("PaperWeb", "brand")
        self.brand_icon = brand_icon
        self.crumb = button("Library", role="workspace", image="down", tip="Switch workspace")
        self.crumb.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        navmenu = QMenu(self.crumb)
        for workspace in WORKSPACES:
            navmenu.addAction(icon(WORKSPACES[workspace], self.colors["muted"]), workspace, partial(self.navigate, workspace))
        self.crumb.setMenu(navmenu)
        self.search = QLineEdit()
        self.search.setAccessibleName("Search across PaperWeb")
        self.search.setObjectName("globalSearch")
        self.search.setPlaceholderText(SEARCH_HINT)
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(300)
        self.search.setMaximumWidth(520)
        self.search.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.search_action = self.search.addAction(icon("search", self.colors["muted"], 19), QLineEdit.ActionPosition.LeadingPosition)
        self.search_action.triggered.connect(self.focus_search)
        self.search_action.setToolTip("Search the library (Ctrl+Shift+F)")
        hints = QCompleter(['author:""', 'year:', 'tag:""', 'status:unread', 'collection:""', 'citations:', 'journal:""'], self.search)
        hints.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.search.setCompleter(hints)
        self.search.textEdited.connect(lambda _value: self.search_timer.start())
        self.search.returnPressed.connect(self.commit_search)
        self.search_timer = QTimer(self, interval=310, singleShot=True)
        self.search_timer.timeout.connect(self.commit_search)
        search_help = button("", self.search_help, "quiet", "help", "Search tips")
        self.import_button = button("Import", self.import_files, "splitMain", "plus", "Import files (Ctrl+O)")
        self.import_options = button("", role="splitMenu", image="down", tip="More import options")
        import_menu = QMenu(self.import_options)
        import_menu.addAction("Import PDF, ZIP, BibTeX, RIS, or CSV…", self.import_files)
        import_menu.addAction("Import folder…", self.import_folder)
        import_menu.addAction("Look up identifier or URL…", self.import_identifier)
        import_menu.addSeparator()
        import_menu.addAction("New bibliographic record", self.new_record)
        import_menu.addAction("Manage watched folders…", self.watch_folders)
        self.import_options.setMenu(import_menu)
        top_row = row(self.rail_toggle, brand_icon, brand, self.crumb, None, spacing=9)
        top_row.addWidget(self.search, 4)
        top_row.addWidget(search_help)
        top_row.addStretch(2)
        top_row.addLayout(row(self.import_button, self.import_options, spacing=0))
        top.addLayout(top_row)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        root.addWidget(self.splitter, 1)
        self.rail, rail = frame("rail", margins=(13, 21, 13, 12), spacing=4)
        self.rail.setMinimumWidth(192)
        self.rail.setMaximumWidth(315)
        self.splitter.addWidget(self.rail)
        rail.addWidget(label("WORKSPACES", "section"))
        rail.addSpacing(4)
        self.nav = {}
        nav_group = QButtonGroup(self)
        nav_group.setExclusive(True)
        for name, glyph in WORKSPACES.items():
            item = button(name, partial(self.navigate, name), "nav", icon(glyph, self.colors["muted"], 19))
            item.setCheckable(True)
            item.setIconSize(QSize(19, 19))
            nav_group.addButton(item)
            rail.addWidget(item)
            self.nav[name] = item
        self.nav["Library"].setChecked(True)
        rail.addSpacing(11)
        rail.addWidget(divider())
        self.add_collection = button("", self.collection_dialog, "quiet", "plus", "New collection")
        rail.addLayout(row(label("COLLECTIONS", "section"), None, self.add_collection))
        self.collection_tree = QTreeWidget()
        self.collection_tree.setObjectName("collections")
        self.collection_tree.setHeaderHidden(True)
        self.collection_tree.setIndentation(14)
        self.collection_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.collection_tree.customContextMenuRequested.connect(self.collection_menu)
        self.collection_tree.itemClicked.connect(self.collection_clicked)
        self.collection_tree.itemActivated.connect(self.collection_clicked)
        self.sidebar_hint = button("New collection", self.collection_dialog, "quiet", "plus")
        rail.addWidget(self.sidebar_hint)
        rail.addWidget(self.collection_tree, 1)
        rail.addWidget(divider())
        self.workspace_badge = label("Sample library" if is_demo else "Local library", "muted")
        self.workspace_badge.setToolTip(str(library.workspace.root))
        self.workspace_icon = label()
        rail.addLayout(row(self.workspace_icon, self.workspace_badge, None,
                           button("", self.show_shortcuts, "quiet", "keyboard", "Keyboard shortcuts (F1)")))
        self.stack = QStackedWidget()
        self.splitter.addWidget(self.stack)
        width = library.database.setting("rail_width", 224)
        self.splitter.setSizes([width, 1050])
        self.splitter.setStretchFactor(1, 1)

        self.library_view = LibraryView(self)
        self.reader_view = ReaderView(self)
        self.graph_view = GraphView(self)
        self.discover_view = DiscoverView(self)
        self.notes_view = NotesView(self)
        self.review_view = ReviewView(self)
        self.statistics_view = StatisticsView(self)
        self.settings_view = SettingsView(self)
        self.views = dict(zip(WORKSPACES, (self.library_view, self.reader_view, self.graph_view, self.discover_view,
                                          self.notes_view, self.review_view, self.statistics_view, self.settings_view)))
        for widget in self.views.values():
            self.stack.addWidget(widget)
        self.library_view.delegate.compact = self.library_view.layout_picker.currentText() == "Compact"
        self.library_view.splitter.setSizes(library.database.setting("library_widths", [850, 322]))
        self.library_view.inspector.setVisible(library.database.setting("show_inspector", True))
        self.library_view.details_toggle.setChecked(not self.library_view.inspector.isHidden())
        self.graph_view.splitter.setSizes(library.database.setting("graph_widths", [850, 306]))
        self.notes_view.splitter.setSizes(library.database.setting("notes_widths", [228, 860]))
        self.rail.setVisible(library.database.setting("show_rail", True))
        if geometry := library.database.setting("geometry"):
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))

        self.footer = QStatusBar()
        self.footer.setSizeGripEnabled(True)
        self.setStatusBar(self.footer)
        self.network_status = label("", "subtle")
        self.footer.addPermanentWidget(self.network_status)
        self.import_progress = QProgressBar()
        self.import_progress.setRange(0, 0)
        self.import_progress.setMaximumWidth(116)
        self.cancel_import = button("Cancel", self.stop_import, "quiet")
        self.footer.addWidget(self.import_progress)
        self.footer.addWidget(self.cancel_import)
        self.import_progress.hide()
        self.cancel_import.hide()
        self.footer.showMessage("Ready")
        self.library_view.table.setFocus()
        self.install_shortcuts()
        self.refresh_collections()
        self.preference_timer = QTimer(self, interval=60_000)
        self.preference_timer.timeout.connect(self.scheduled)
        self.preference_timer.start()
        self.read_timer = QTimer(self, interval=15_000)
        self.read_timer.timeout.connect(self.read_tick)
        self.read_timer.start()
        QApplication.instance().installEventFilter(self)
        self.apply_preferences()
        self.library_view.pending_selection = library.database.setting("library_selection", 1 if is_demo else None)
        if remembered := library.database.setting("selected_collection"):
            if selected := next((c for c in library.collections() if c.id == remembered), None):
                self.library_view.collection_id, self.library_view.collection_title = selected.id, selected.title
                self.library_view.highlight_scope()
                self.select_collection_item(selected.id)
        QTimer.singleShot(0, self.restore_workspace_state)
        QTimer.singleShot(3500, self.scheduled)

    def apply_preferences(self):
        db = self.library.database
        self.theme_name = db.setting("theme", DEFAULTS["theme"])
        self.colors = palette(self.theme_name, db.setting("accent", ""))
        apply_theme(self, self.colors, db.setting("font_size", DEFAULTS["font_size"]))
        self.brand_icon.setPixmap(icon("brand", self.colors["accent"], 33).pixmap(33, 33))
        self.setWindowIcon(icon("brand", self.colors["accent"], 40))
        self.workspace_icon.setPixmap(icon("local", self.colors["green"], 18).pixmap(18, 18))
        self.search_action.setIcon(icon("search", self.colors["muted"], 19))
        for action, glyph in zip(self.crumb.menu().actions(), WORKSPACES.values()):
            action.setIcon(icon(glyph, self.colors["muted"]))
        for control in self.findChildren(ActionButton):
            control.refresh_icon()
        self.library_view.refresh_style()
        for name, widget in self.nav.items():
            widget.setIcon(icon(WORKSPACES[name], self.colors["accent"] if name == self.active_view else self.colors["muted"], 19))
        if hasattr(self, "reader_view"):
            self.reader_view.cache.limit = db.setting("cache_mb", DEFAULTS["cache_mb"]) * 1024 * 1024
            self.reader_view.cache.prune()
            for index in range(self.reader_view.tabs.count()):
                self.reader_view.tabs.widget(index).background.setCurrentText(db.setting("reader_background", "Paper"))
            self.graph_view.limit = db.setting("graph_limit", DEFAULTS["graph_limit"])
            self.graph_view.threshold = db.setting("similarity_threshold", DEFAULTS["similarity_threshold"])
            self.graph_view.layout_picker.blockSignals(True)
            self.graph_view.layout_picker.setCurrentText(db.setting("graph_layout", DEFAULTS["graph_layout"]))
            self.graph_view.layout_picker.blockSignals(False)
            note_font = self.font()
            note_font.setPixelSize(db.setting("note_font_size", DEFAULTS["note_font_size"]))
            self.notes_view.editor.setFont(note_font)
            self.notes_view.preview.setFont(note_font)
            self.notes_view.preview.render(self.notes_view.editor.toPlainText())
            self.discover_view.refresh()
        if hasattr(self, "network_status"):
            self.network_status.setText(("Online search enabled" if db.setting("online", False) else "Offline") + "  ")

    def restore_workspace_state(self):
        if self.closing:
            return
        documents = self.library.database.setting("open_documents", [])
        current_id = self.library.database.setting("active_document")
        for file_id in documents[:20]:
            if (file := self.library.attachment(file_id)) and file.available and (paper := self.library.get(file.paper_id)):
                self.reader_view.open(paper, file)
        for index in range(self.reader_view.tabs.count()):
            if self.reader_view.tabs.widget(index).file.id == current_id:
                self.reader_view.tabs.setCurrentIndex(index)
                break
        self.navigate(self.library.database.setting("active_workspace", "Library"))

    def navigate(self, name):
        if name not in self.views:
            name = "Library"
        if self.focus_mode and name != "Reader":
            self.toggle_focus()
        if self.active_view == "Notes" and name != "Notes" and not self.notes_view.flush():
            return
        self.active_view = name
        self.stack.setCurrentWidget(self.views[name])
        self.nav[name].setChecked(True)
        self.crumb.setText(name)
        for workspace, item in self.nav.items():
            item.setIcon(icon(WORKSPACES[workspace], self.colors["accent"] if name == workspace else self.colors["muted"], 19))
        if name == "Library":
            self.library_view.refresh()
        elif name == "Knowledge Graph":
            self.graph_view.refresh()
        elif name == "Discover":
            self.discover_view.refresh()
        elif name == "Notes":
            self.notes_view.refresh()
        elif name == "Literature Review":
            self.review_view.refresh()
        elif name == "Statistics":
            self.statistics_view.refresh()
        elif name == "Reader" and (doc := self.reader_view.current()):
            doc.visible_soon()
        self.network_status.setText(("Online search enabled" if self.library.database.setting("online", False) else "Offline") + "  ")

    def status(self, text: str, timeout: int = 6000):
        if not self.closing:
            self.footer.showMessage(text, timeout)

    def refresh_collections(self):
        selected = self.library_view.collection_id if hasattr(self, "library_view") else None
        self.collection_tree.clear()
        collections = self.library.collections()
        self.collection_entries = {}
        for item in collections:
            widget = QTreeWidgetItem([item.title])
            widget.setIcon(0, icon("folder", item.color, 18))
            widget.setData(0, USER_ROLE, item)
            self.collection_entries[item.id] = widget
        for item in collections:
            widget = self.collection_entries[item.id]
            if item.parent_id in self.collection_entries:
                self.collection_entries[item.parent_id].addChild(widget)
            else:
                self.collection_tree.addTopLevelItem(widget)
        self.collection_tree.expandAll()
        self.select_collection_item(selected)
        self.sidebar_hint.setVisible(not bool(collections))
        self.add_collection.setVisible(bool(collections))

    def select_collection_item(self, collection_id):
        if collection_id in self.collection_entries:
            self.collection_tree.setCurrentItem(self.collection_entries[collection_id])

    def clear_collection_selection(self):
        self.collection_tree.clearSelection()

    def collection_clicked(self, item, _column):
        collection = item.data(0, USER_ROLE)
        if (self.active_view == "Library" and collection.id == self.library_view.collection_id
                and not self.search.text() and not self.scoped_papers and not self.library_view.offset):
            return
        self.show_collection(collection.id, collection.title)

    def collection_menu(self, position):
        item = self.collection_tree.itemAt(position)
        menu = QMenu(self)
        if item is not None:
            collection = item.data(0, USER_ROLE)
            menu.addAction("Open collection", lambda: self.show_collection(collection.id, collection.title))
            menu.addAction("Edit collection", lambda: self.collection_dialog(collection))
            menu.addAction("New subcollection", lambda: self.collection_dialog(parent_id=collection.id))
            menu.addAction("Export collection", lambda: self.export_papers(
                [p.id for p in self.library.papers({"collection": collection.id})]))
        else:
            menu.addAction("New collection", self.collection_dialog)
        menu.exec(self.collection_tree.viewport().mapToGlobal(position))

    def show_collection(self, collection_id, title):
        self.search.clear()
        self.search.setPlaceholderText(SEARCH_HINT)
        self.search_timer.stop()
        self.library_view.query = ""
        self.library_view.search_selection = ()
        self.scoped_papers = ()
        self.select_collection_item(collection_id)
        self.library_view.collection_id, self.library_view.collection_title = collection_id, title
        self.library_view.offset = 0
        self.library_view.highlight_scope()
        self.navigate("Library")

    def toggle_rail(self):
        self.rail.setVisible(not self.rail.isVisible())

    def toggle_inspector(self):
        side = self.library_view.inspector
        side.setVisible(side.isHidden())
        self.library_view.details_toggle.setChecked(not side.isHidden())

    def search_help(self):
        popup, layout = dialog(self, "Search the library", 526)
        layout.addWidget(label("Choose an example to run it in the current view.", "muted", True))
        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        for index, (title, example) in enumerate(SEARCH_EXAMPLES):
            grid.addWidget(label(title, "strong"), index, 0)
            run = button(example, role="example", image=icon("search", self.colors["accent"]),
                         tip="Search for " + example)
            run.setAccessibleName(f"{title}. Search for {example}")
            run.clicked.connect(partial(self.run_example, popup, example))
            grid.addWidget(run, index, 1)
        layout.addLayout(grid)
        layout.addWidget(divider())
        layout.addWidget(label("Unquoted words match prefixes. If a plain search finds no text, "
                               "PaperWeb checks for similar titles and author names.", "muted", True))
        dialog_buttons(popup, layout, close_only=True)
        popup.exec()

    def run_example(self, popup, example):
        popup.accept()
        self.search_library(example, self.scoped_papers)
        self.search.setFocus()
        self.search.setCursorPosition(len(example))

    def search_library(self, text, selected=()):
        self.scoped_papers = tuple(selected) if text.strip() else ()
        if not self.scoped_papers:
            self.search.setPlaceholderText(SEARCH_HINT)
        self.search.setText(text)
        self.search_timer.stop()
        self.library_view.query, self.library_view.search_selection, self.library_view.offset = text.strip(), self.scoped_papers, 0
        self.navigate("Library")

    def commit_search(self):
        self.search_timer.stop()
        self.search_library(self.search.text(), self.scoped_papers)

    def clear_search(self):
        self.search.setPlaceholderText(SEARCH_HINT)
        self.search_library("")

    def scope_search(self, ids):
        self.scoped_papers = tuple(ids)
        self.search.setPlaceholderText(f"Search within {len(ids)} selected paper{'s' if len(ids) != 1 else ''}")
        self.search.setFocus()
        self.search.selectAll()

    def open_hit(self, result):
        if result.kind == "note":
            self.open_note(result.object_id)
        elif result.kind == "annotation":
            if item := get_annotation(self.library, result.object_id):
                self.open_attachment(item.file_id, item.page, annotation_id=item.id)
        elif result.kind in {"pdf", "ocr"}:
            self.open_attachment(result.object_id, result.page)
        elif result.paper_id:
            self.open_paper(result.paper_id)

    def open_paper(self, paper_id, page=None):
        paper = self.library.get(paper_id)
        if paper is None:
            self.status("This paper is unavailable.")
        elif paper.attachment and paper.attachment.available:
            return self.open_attachment(paper.attachment.id, page)
        else:
            self.record_dialog(paper.id)
        return None

    def open_attachment(self, file_id, page=None, annotation_id=None):
        attachment = self.library.attachment(file_id)
        if attachment is None:
            self.status("The PDF attachment is unavailable.")
            return None
        if not attachment.available:
            self.record_dialog(attachment.paper_id)
            return None
        paper = self.library.get(attachment.paper_id)
        if paper is None:
            return None
        self.library.mark_open(paper.id)
        self.navigate("Reader")
        document = self.reader_view.open(paper, attachment, page)
        if annotation_id and (item := get_annotation(self.library, annotation_id)):
            document.center_selection(item.page, item.rects)
        if self.focus_mode:
            document.set_focus_mode(True)
        document.visible_soon()
        return document

    def choose_document(self):
        papers = [p for p in self.library.papers(sort="Title") if p.attachment and p.attachment.available]
        if not papers:
            self.status("Import a PDF before opening a document tab.")
            return
        if selected := paper_picker(self, papers, "Open paper in reader"):
            self.open_paper(selected[0])

    def current_paper_ids(self):
        if self.active_view == "Reader" and (doc := self.reader_view.current()):
            return [doc.paper.id]
        if self.active_view == "Knowledge Graph" and self.graph_view.selected in self.graph_view.graph:
            item = self.graph_view.graph.nodes[self.graph_view.selected]
            if item["kind"] == "Paper":
                return [item["ref"]]
        return self.library_view.selected_ids()

    def new_note(self, paper_id=None, file_id=None, page=None, *, project_id=None):
        if isinstance(paper_id, bool):
            paper_id = None
        self.navigate("Notes")
        self.notes_view.new(paper_id, file_id, page, project_id)

    def open_note(self, note_id):
        self.navigate("Notes")
        self.notes_view.open(note_id)

    def follow_link(self, kind, target, title):
        if kind == "paper":
            self.open_paper(int(target))
        elif kind == "note":
            self.open_note(int(target))
        elif kind == "collection":
            if collection := next((item for item in self.library.collections() if item.id == int(target)), None):
                self.show_collection(collection.id, collection.title)
            else:
                self.status("This collection is unavailable.")
        elif kind == "annotation":
            if item := get_annotation(self.library, int(target)):
                self.open_attachment(item.file_id, item.page, annotation_id=item.id)
            else:
                self.status("This annotation is unavailable.")
        elif kind == "page":
            file, page = (int(value) for value in target.split("/"))
            self.open_attachment(file, page - 1)
        elif kind == "author":
            self.author_profile(title)
        elif kind == "topic":
            self.search_library(f'topic:"{target.replace(chr(34), "")}"')
        else:
            self.status(f"Unresolved or ambiguous link · {title}")

    def show_graph(self, paper_id=None):
        if isinstance(paper_id, bool):
            paper_id = None
        self.graph_view.focus_id, self.graph_view.depth = paper_id, 1 if paper_id else 0
        self.graph_view.hidden.clear()
        self.graph_view.selected = f"paper:{paper_id}" if paper_id else None
        self.navigate("Knowledge Graph")

    def show_related(self, paper_id):
        self.navigate("Discover")
        self.discover_view.show_related(paper_id)

    def changed(self, paper_id=None):
        if paper_id:
            self.library_view.pending_selection = paper_id
        if self.active_view == "Library":
            self.library_view.refresh(paper_id)
        elif self.active_view == "Knowledge Graph":
            self.graph_view.refresh()
        elif self.active_view == "Discover":
            self.discover_view.refresh()
        elif self.active_view == "Statistics":
            self.statistics_view.refresh()

    def import_location(self):
        return self.library.database.setting("import_folder", "") or self.library.database.setting("last_import_folder", "")

    def copy_storage(self):
        return self.library.database.setting("storage", "Reference originals") == "Copy to library"

    def import_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Import into PaperWeb", self.import_location(),
            "Supported files (*.pdf *.zip *.bib *.ris *.csv);;PDF (*.pdf);;Bibliographic files (*.bib *.ris *.csv);;ZIP (*.zip)")
        if paths:
            self.library.database.set_setting("last_import_folder", str(Path(paths[0]).parent))
            self.begin_import([Path(path) for path in paths])

    def import_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Import a folder of PDFs", self.import_location())
        if path:
            self.library.database.set_setting("last_import_folder", path)
            self.begin_import([Path(path)])

    def import_identifier(self):
        text, ok = QInputDialog.getText(self, "Import an academic identifier", "DOI, arXiv, PubMed ID, or supported URL")
        if ok and text.strip():
            self.navigate("Discover")
            self.discover_view.identifier(text.strip())

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.begin_import(paths)
            event.acceptProposedAction()

    def begin_import(self, paths, watched=False):
        if "import" in self.jobs.current:
            if not watched:
                self.status("An import is already in progress.")
            return
        copy, recursive = self.copy_storage(), self.library.database.setting("recursive", True)
        collection = self.library_view.collection_id if self.active_view == "Library" and not watched else None
        self.import_progress.show()
        self.cancel_import.show()
        self.status("Checking watched folders…" if watched else "Preparing import…", 0)

        def load(cancelled, progress):
            importer = Importer(self.library)
            selected = paths
            known = self.library.database.setting("watch_index", {}) if watched else {}
            discovered = {}
            if watched:
                for root in paths:
                    if not root.is_dir():
                        continue
                    for path in scan_folder(root, recursive):
                        if cancelled():
                            break
                        try:
                            stat = path.stat()
                        except OSError:
                            continue
                        stamp = [stat.st_mtime_ns, stat.st_size]
                        discovered[str(path)] = stamp
                selected = [Path(path) for path, stamp in discovered.items() if known.get(path) != stamp]
            result = importer.run(selected, managed=copy, recursive=recursive, cancelled=cancelled, progress=progress)
            if selected and collection and result.papers:
                self.library.set_memberships(result.papers, [collection], replace=False)
            if watched and not result.cancelled and not result.errors:
                self.library.database.set_setting("watch_index", discovered)
            return result

        self.jobs.submit("import", load, partial(self.import_done, watched), lambda exc: error(self, exc),
                         progress=lambda message: self.status(message, 0), finished=self.end_import)

    def stop_import(self):
        self.jobs.cancel("import")
        self.status("Finishing the current import operation…", 0)

    def end_import(self):
        self.import_progress.hide()
        self.cancel_import.hide()
        if self.footer.currentMessage().startswith("Finishing"):
            self.changed()
            self.status("Import cancelled. Completed records are in your library.")

    def import_done(self, watched, result):
        if result.papers:
            self.changed(result.papers[-1])
        if not watched or result.papers:
            self.status(f"Imported {result.added} new records · {result.matched} existing records")
        else:
            self.status("Watched folders are up to date.")
        if result.errors:
            popup, layout = dialog(self, "Import results", 590)
            layout.addWidget(label(f"{result.added} added · {result.matched} matched · {len(result.errors)} items need attention",
                                   "muted", True))
            items = QListWidget()
            items.addItems(result.errors)
            for i in range(items.count()):
                items.item(i).setToolTip(items.item(i).text())
            layout.addWidget(items)
            dialog_buttons(popup, layout, close_only=True)
            popup.exec()

    def watch_folders(self):
        database = self.library.database
        paths = database.setting("watched_folders", [])
        popup, layout = dialog(self, "Watched folders", 562)
        layout.addWidget(label("PaperWeb scans these folders for new or changed PDFs while the library is open.", "muted", True))
        contents = QListWidget()
        contents.addItems(paths)
        layout.addWidget(contents)

        def choose():
            value = QFileDialog.getExistingDirectory(popup, "Watch a folder", self.import_location())
            if value and not any(contents.item(index).text() == value for index in range(contents.count())):
                contents.addItem(value)

        def remove():
            if contents.currentRow() >= 0:
                contents.takeItem(contents.currentRow())

        layout.addLayout(row(button("Add folder", choose), button("Remove from watch list", remove), None))
        dialog_buttons(popup, layout)
        if popup.exec():
            database.set_setting("watched_folders", [contents.item(i).text() for i in range(contents.count())])
            self.refresh_watched()

    def refresh_watched(self):
        paths = [Path(path) for path in self.library.database.setting("watched_folders", [])]
        if paths:
            self.begin_import(paths, watched=True)
        else:
            self.status("Choose a watched folder first.")

    def scheduled(self):
        if self.closing:
            return
        db = self.library.database
        if db.setting("watched_folders", []):
            self.refresh_watched()
        hours = db.setting("backup_hours", DEFAULTS["backup_hours"])
        last = db.setting("last_backup")
        now = datetime.now(timezone.utc)
        if hours and "auto-backup" not in self.jobs.current and (
                not last or now - datetime.fromisoformat(last) >= timedelta(hours=hours)):
            target = self.library.workspace.backups / (now.strftime("auto-%Y%m%d-%H%M%S") + ".sqlite3")
            self.jobs.submit("auto-backup", lambda _c, _p: snapshot(self.library, target),
                             lambda _: db.set_setting("last_backup", now.isoformat()),
                             lambda exc: self.status(f"Automatic backup failed. {exc}"))

    def backup_database(self):
        path, _ = save_path(self, "Back up library database", "paperweb-backup", "SQLite database (*.sqlite3)")
        if path:
            self.jobs.submit("backup", lambda _c, _p: snapshot(self.library, path),
                             lambda _: self.status("Database backup created."), lambda exc: error(self, exc))

    def backup_workspace(self):
        path, _ = save_path(self, "Export portable PaperWeb workspace", "paperweb-workspace", "Workspace archive (*.zip)")
        if path:
            self.status("Exporting the database, available PDFs, and note images…", 0)
            self.jobs.submit("backup", lambda _c, _p: export_workspace(self.library, path),
                             lambda result: self.status(f"Workspace exported · {result[0]} PDFs included · {result[1]} unavailable"),
                             lambda exc: error(self, exc))

    def restore_workspace(self):
        name, _ = QFileDialog.getOpenFileName(self, "Open a PaperWeb backup", str(self.library.workspace.backups),
                                              "PaperWeb backups (*.zip *.sqlite3 *.db)")
        if name:
            folder = QFileDialog.getExistingDirectory(self, "Choose an empty destination")
            if folder:
                target = Workspace(Path(folder).resolve())
                self.status("Validating and restoring workspace…", 0)
                self.jobs.submit("restore", lambda _c, _p: restore(Path(name), target, self.library.workspace),
                                 lambda _: self.controller.open(target.root), lambda exc: error(self, exc))

    def verify_library(self):
        self.jobs.submit("integrity", lambda _c, _p: verify_database(self.library.workspace.database),
                         lambda _: self.status("SQLite integrity and foreign keys verified."), lambda exc: error(self, exc))

    def clear_caches(self):
        with self.library.database.connect(write=True) as db:
            db.execute("DELETE FROM academic_cache")
        self.reader_view.cache.clear()
        if current := self.reader_view.current():
            current.visible_soon()
        self.status("PDF raster and academic response caches cleared.")

    def choose_workspace(self):
        value = QFileDialog.getExistingDirectory(self, "Open a PaperWeb library", str(self.library.workspace.root.parent))
        if value:
            self.controller.open(Path(value))

    def open_demo(self):
        self.controller.open_demo()

    def open_personal(self):
        self.controller.open(self.controller.personal_root)

    def remove_demo(self):
        if self.is_demo and confirm(self, "Remove sample workspace", "Move the synthetic workspace out of PaperWeb? A new sample can be created later."):
            self.controller.remove_demo(self)

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def toggle_focus(self):
        self.focus_mode = not self.focus_mode
        self.top.setVisible(not self.focus_mode)
        self.rail.setVisible(not self.focus_mode and self.library.database.setting("show_rail", True))
        self.footer.setVisible(not self.focus_mode)
        for index in range(self.reader_view.tabs.count()):
            self.reader_view.tabs.widget(index).set_focus_mode(self.focus_mode)

    def escape(self):
        if self.search.hasFocus() and (self.search.text() or self.scoped_papers):
            self.clear_search()
        elif self.focus_mode:
            self.toggle_focus()
        elif self.isFullScreen():
            self.showNormal()

    def route_find(self):
        if self.active_view == "Reader" and (doc := self.reader_view.current()):
            doc.search_box.setFocus()
            doc.search_box.selectAll()
        elif self.active_view == "Notes":
            self.notes_view.find()
        elif self.active_view == "Knowledge Graph":
            self.graph_view.search.setFocus()
        else:
            self.focus_search()

    def focus_search(self):
        if self.focus_mode:
            self.toggle_focus()
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    def bookmark(self):
        if self.active_view == "Reader" and (doc := self.reader_view.current()):
            doc.annotate("Bookmark")
        else:
            self.favorite_papers(self.current_paper_ids())

    def export_current(self):
        handlers = {"Notes": self.notes_view.export, "Knowledge Graph": self.graph_view.export,
                    "Literature Review": self.review_view.export, "Statistics": self.statistics_view.export}
        if self.active_view == "Reader" and (doc := self.reader_view.current()):
            doc.export()
        elif self.active_view in handlers:
            handlers[self.active_view]()
        else:
            self.export_papers(self.current_paper_ids())

    def install_shortcuts(self):
        self.shortcut_list = [
            ("Ctrl+O", "Import files", self.import_files), ("Ctrl+Shift+O", "Import folder", self.import_folder),
            ("Ctrl+F", "Find in the current workspace", self.route_find),
            ("Ctrl+Shift+F", "Search the library", self.focus_search), ("Ctrl+N", "New note", self.new_note),
            ("Ctrl+T", "Open a document tab", self.choose_document),
            ("Ctrl+W", "Close the current document tab", lambda: self.reader_view.close_tab(
                self.reader_view.tabs.currentIndex()) if self.active_view == "Reader" else None),
            ("Ctrl+S", "Save current note", self.notes_view.flush), ("Ctrl+E", "Export from the current workspace", self.export_current),
            ("Ctrl+G", "Open knowledge graph", self.show_graph), ("Ctrl+L", "Open library", lambda: self.navigate("Library")),
            ("Ctrl+D", "Bookmark a page or favorite a paper", self.bookmark),
            ("Ctrl+Shift+C", "Copy formatted citation", self.copy_citation),
            ("F11", "Toggle full screen", self.toggle_fullscreen), ("Esc", "Clear search or exit full screen or focus mode", self.escape),
            ("F1", "Keyboard shortcuts", self.show_shortcuts),
        ]
        for sequence, _text, callback in self.shortcut_list:
            self.shortcuts.append(QShortcut(QKeySequence(sequence), self, activated=callback))

    def show_shortcuts(self):
        popup, layout = dialog(self, "Keyboard shortcuts", 520)
        search = QLineEdit()
        search.setPlaceholderText("Find an action or shortcut")
        layout.addWidget(search)
        listing = QListWidget()
        layout.addWidget(listing)

        def populate(term=""):
            listing.clear()
            for keys, title, _ in self.shortcut_list:
                if term.casefold() in (keys + " " + title).casefold():
                    listing.addItem(f"{keys}   ·   {title}")

        search.textChanged.connect(populate)
        populate()
        dialog_buttons(popup, layout, close_only=True)
        popup.exec()

    def eventFilter(self, watched, event):
        if (self.isActiveWindow() and event.type() in {QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress,
                                                     QEvent.Type.Wheel, QEvent.Type.MouseMove}):
            self.last_input = time.monotonic()
        return super().eventFilter(watched, event)

    def read_tick(self):
        now = time.monotonic()
        seconds = min(15, int(now - self.last_read_tick))
        self.last_read_tick = now
        if (self.isActiveWindow() and self.active_view == "Reader" and now - self.last_input <= 90
                and self.library.database.setting("reading_analytics", False) and (doc := self.reader_view.current()) and doc.info):
            add_reading_time(self.library, doc.file.id, seconds)

    def closeEvent(self, event):
        if self.closing:
            event.accept()
            return
        if not self.notes_view.flush():
            event.ignore()
            return
        self.reader_view.save_tabs()
        values = {
            "geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"), "active_workspace": self.active_view,
            "show_rail": self.rail.isVisible() if not self.focus_mode else self.library.database.setting("show_rail", True),
            "rail_width": self.rail.width(), "library_widths": self.library_view.splitter.sizes(),
            "notes_widths": self.notes_view.splitter.sizes(), "graph_widths": self.graph_view.splitter.sizes(),
            "show_inspector": not self.library_view.inspector.isHidden(),
            "library_selection": next(iter(self.library_view.selected_ids()), None),
            "selected_collection": self.library_view.collection_id,
        }
        from paperweb.database import encode
        with self.library.database.connect(write=True) as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", ((key, encode(value)) for key, value in values.items()))
        self.closing = True
        self.jobs.stop()
        QApplication.instance().removeEventFilter(self)
        self.controller.closed(self)
        event.accept()
