from functools import partial

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QHeaderView, QListWidget, QListWidgetItem,
                               QMenu, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QTableView,
                               QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

from paperweb.library import SORTS, paper_filters
from paperweb.notes import backlinks
from paperweb.search import search
from paperweb.ui.common import (USER_ROLE, button, clear_layout, divider, frame, label, marked_snippet,
                                open_web, row, scrolling)
from paperweb.ui.dialogs import combo, filter_papers
from paperweb.ui.theme import icon


PAGE_SIZE = 60
VIEWS = ("All papers", "Reading queue", "Favorites", "Recently added", "Recently opened",
         "Archived", "Missing metadata", "Missing PDFs")
COLS = ("Paper", "Year", "Topic", "Reading status", "Document")


class PaperTable(QAbstractTableModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.items = []
        self.results = False

    def load(self, items, results):
        self.beginResetModel()
        self.items = items
        self.results = results
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else (3 if self.results else len(COLS))

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return (("Result", "Match", "Excerpt") if self.results else COLS)[section].upper()
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not 0 <= index.row() < len(self.items):
            return None
        item = self.items[index.row()]
        if role == USER_ROLE:
            return item
        if self.results:
            place = f"Page {item.page + 1}" + (" · OCR" if item.kind == "ocr" else "") if item.page is not None else {
                "paper": "Metadata", "note": "Note", "annotation": "Annotation",
            }.get(item.kind, "PDF")
            values = (item.title, place, item.snippet.replace("\x01", "").replace("\x02", ""))
        else:
            paper, tags, file_state = item
            values = (paper.title, str(paper.metadata.year or "—"), tags[0] if tags else "—", paper.status, file_state)
        if role in {Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole}:
            return str(values[index.column()])
        return None


class PaperDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.compact = False

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 42 if self.compact else 61)

    def paint(self, painter, option, index):
        model = index.model()
        if index.column() == 0:
            self.draw_title(painter, option, index, model.results)
        elif not model.results and index.column() in (3, 4):
            self.draw_badge(painter, option, index)
        else:
            super().paint(painter, option, index)

    def background(self, painter, option, index) -> dict:
        colors = self.view.window().colors
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        background = (colors["accentBg"] if selected else colors["hover"] if hover else
                      colors["rail"] if index.row() % 2 else colors["panel"])
        painter.fillRect(option.rect, QColor(background))
        painter.setPen(QPen(QColor(colors["line"])))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        return colors

    def draw_title(self, painter, option, index, results):
        painter.save()
        colors = self.background(painter, option, index)
        rect = option.rect.adjusted(11, 0, -8, 0)
        item = index.data(USER_ROLE)
        subtitle = ""
        tint = colors["blue"]
        if not results:
            paper, tags, _ = item
            subtitle = paper.author_line or "Authors unavailable"
            tint = colors["accent"] if paper.favorite else colors["blue"]
        elif item.kind == "note":
            tint = colors["amber"]
        elif item.kind == "annotation":
            tint = colors["green"]
        glyph = icon("notes" if results and item.kind == "note" else "pdf", tint, 19).pixmap(19, 19)
        painter.drawPixmap(rect.left(), rect.center().y() - 9, glyph)
        rect.adjust(28, 0, 0, 0)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(colors["ink"]))
        fit = QFontMetrics(title_font).elidedText(index.data(), Qt.TextElideMode.ElideRight, rect.width())
        if subtitle and not self.compact:
            painter.drawText(rect.adjusted(0, 9, 0, 0), Qt.AlignmentFlag.AlignTop, fit)
            painter.setFont(option.font)
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(rect.adjusted(0, 30, 0, 0), Qt.AlignmentFlag.AlignTop,
                             QFontMetrics(option.font).elidedText(subtitle, Qt.TextElideMode.ElideRight, rect.width()))
        else:
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, fit)
        painter.restore()

    def draw_badge(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.background(painter, option, index)
        text = index.data()
        mapping = {"Completed": "green", "Currently reading": "accent", "Skimming": "blue",
                   "Revisit later": "amber", "PDF": "green", "No text": "amber", "Missing": "rose",
                   "Metadata": "muted"}
        color = QColor(colors[mapping.get(text, "muted")])
        font = QFont(option.font)
        font.setPixelSize(11)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        width = min(QFontMetrics(font).horizontalAdvance(text) + 14, option.rect.width() - 9)
        rect = QRectF(option.rect.left() + 6, option.rect.center().y() - 10, width, 21)
        fill = QColor(color)
        fill.setAlpha(24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 5, 5)
        painter.setPen(color)
        painter.drawText(rect.adjusted(5, 0, -5, 0), Qt.AlignmentFlag.AlignCenter,
                         QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(width - 10)))
        painter.restore()


class PaperInspector(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("inspector")
        self.setMinimumWidth(230)
        self.paper = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)
        hide = button("", main.toggle_inspector, "quiet", icon("close", main.colors["muted"]), "Hide details sidebar")
        outer.addLayout(row(label("PAPER DETAILS", "section"), None, hide))
        body, self.body = frame("surface", margins=(0, 0, 2, 0), spacing=11)
        outer.addWidget(scrolling(body), 1)
        self.set_paper(None)

    def set_paper(self, paper, hit=None):
        self.paper = paper
        clear_layout(self.body)
        main = self.main
        if hit:
            self.body.addWidget(label("SEARCH MATCH", "section"))
            excerpt = QTextBrowser()
            excerpt.setObjectName("flat")
            excerpt.setMaximumHeight(110)
            excerpt.setHtml(marked_snippet(hit.snippet) or "Matching text is in the title or record fields.")
            self.body.addWidget(excerpt)
            self.body.addWidget(button("Open result", lambda: main.open_hit(hit), "primary"))
            self.body.addWidget(divider())
        if not paper:
            self.body.addWidget(label("Select a paper to see its metadata, sources, and notes.", "muted", True))
            self.body.addStretch()
            return
        meta = paper.metadata
        self.body.addWidget(label(paper.title, "inspectorTitle", True))
        self.body.addWidget(label(paper.author_line or "Authors unavailable", "muted", True))
        if meta.venue or meta.year:
            self.body.addWidget(label(" · ".join(part for part in (str(meta.year or ""), meta.venue) if part),
                                      "subtle", True))
        self.body.addLayout(row(button("Open PDF" if paper.attachment and paper.attachment.available else "View record",
                                      lambda: main.open_paper(paper.id), "primary",
                                      icon("reader", main.colors["onAccent"], 17)),
                                button("", lambda: main.favorite_papers([paper.id]), "",
                                       icon("star", main.colors["accent" if paper.favorite else "muted"], 17),
                                       "Toggle favorite"),
                                button("", lambda: main.edit_metadata(paper.id), "",
                                       icon("notes", main.colors["muted"], 17), "Edit metadata")))
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        overview, view = frame("surface", margins=(4, 10, 4, 4))
        view.addWidget(label("ABSTRACT", "section"))
        abstract = label(meta.abstract or "Abstract unavailable. Add it in the metadata editor.", "muted", True)
        abstract.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        view.addWidget(abstract)
        tags = main.library.tags(paper.id)
        topics = list(dict.fromkeys([*(tag for tag, _ in tags), *meta.keywords]))
        if topics:
            view.addWidget(label("TOPICS", "section"))
            view.addWidget(label("  ·  ".join(topics), "link", True))
        view.addWidget(label("BIBLIOGRAPHY", "section"))
        if meta.doi:
            view.addWidget(button(meta.doi, lambda: open_web(self, "https://doi.org/" + meta.doi), "quiet"))
        elif meta.url:
            view.addWidget(button("Official record ↗", lambda: open_web(self, meta.url), "quiet"))
        counts = [f"Provider citations  {meta.citation_count}" if meta.citation_count is not None else
                  "Provider citation count unavailable", f"Notes  {paper.note_count}   •   Connections  {paper.connection_count}"]
        view.addWidget(label("\n".join(counts), "muted", True))
        if paper.attachment:
            doc = paper.attachment
            view.addWidget(label(f"{doc.page_count} pages · {doc.file_size / 1024:.0f} KB · {doc.index_state}"
                                 + ("" if doc.available else " · Missing file"), "muted", True))
        view.addWidget(button("Citation preview", lambda: main.cite_papers([paper.id])))
        view.addStretch()
        tabs.addTab(overview, "Overview")
        relationships, rel = frame("surface", margins=(4, 10, 4, 4))
        rel.addWidget(button("Explore graph", lambda: main.show_graph(paper.id)))
        rel.addWidget(button("Find related papers", lambda: main.show_related(paper.id)))
        rel.addWidget(button("References and citing papers", lambda: main.show_references(paper.id)))
        rel.addWidget(button("Connect to a paper", lambda: main.connect_papers([paper.id])))
        rel.addStretch()
        tabs.addTab(relationships, "Links")
        note_panel, notes = frame("surface", margins=(4, 10, 4, 4))
        notes.addWidget(button("New paper note", lambda: main.new_note(paper.id)))
        linked = backlinks(main.library, "paper", paper.id)
        if not linked:
            notes.addWidget(label("Paper notes and backlinks appear here.", "muted", True))
        for note in linked[:18]:
            notes.addWidget(button(note.title, partial(main.open_note, note.id), "quiet"))
        notes.addStretch()
        tabs.addTab(note_panel, "Notes")
        self.body.addWidget(tabs)
        self.body.addStretch()


class LibraryView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.view_name = main.library.database.setting("library_view", "All papers")
        self.sort_name = main.library.database.setting("library_sort", "Recently added")
        self.collection_id = None
        self.collection_title = ""
        self.filters = {}
        self.query = ""
        self.offset = 0
        self.search_selection = ()
        self.pending_selection = None
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        body.addWidget(self.splitter)
        pane, self.central = frame("surface", margins=(26, 23, 23, 15), spacing=15)
        self.splitter.addWidget(pane)
        self.inspector = PaperInspector(main)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([800, 296])
        self.title = label("Library", "title")
        self.subtitle = label("Papers, collections, and reading progress", "muted")
        title_block, title_layout = frame("surface", margins=(0, 0, 0, 0), spacing=3)
        title_layout.addWidget(self.title)
        title_layout.addWidget(self.subtitle)
        library_actions = button("", role="quiet", image=icon("more", main.colors["muted"]), tip="Library actions")
        library_menu = QMenu(library_actions)
        library_menu.addAction("New bibliographic record", main.new_record)
        library_menu.addAction("Import identifier or URL…", main.import_identifier)
        library_menu.addAction("Watch folders…", main.watch_folders)
        library_menu.addAction("Refresh watched folders", main.refresh_watched)
        library_menu.addSeparator()
        library_menu.addAction("Export this view…", self.export_view)
        library_menu.addAction("Show or hide paper details", main.toggle_inspector)
        library_actions.setMenu(library_menu)
        self.central.addLayout(row(title_block, None, library_actions))

        self.banner, banner = frame("banner", margins=(14, 11, 12, 11), spacing=2)
        self.continue_title = label("", "", True)
        self.continue_title.setStyleSheet("font-weight: 720;")
        banner_text, content = frame("transparent", margins=(0, 0, 0, 0), spacing=3)
        content.addWidget(label("CONTINUE READING", "section"))
        content.addWidget(self.continue_title)
        self.continue_button = button("Resume reading", self.resume, "quiet")
        banner_row = row(spacing=12)
        banner_row.addWidget(banner_text, 1)
        banner_row.addWidget(self.continue_button)
        banner.addLayout(banner_row)
        self.central.addWidget(self.banner)
        self.banner.hide()

        scope_bar, scopes = frame("transparent", margins=(0, 0, 0, 0), spacing=3)
        self.scope_buttons = {}
        self.scope_group = QButtonGroup(self)
        nav_row = row(spacing=3)
        for name in VIEWS[:3]:
            b = button(name, partial(self.set_scope, name), "segment")
            b.setCheckable(True)
            self.scope_group.addButton(b)
            self.scope_buttons[name] = b
            nav_row.addWidget(b)
        self.more = combo(("More views", *VIEWS[3:]), tip="Recently added, recently opened, archived, or incomplete records")
        self.more.activated.connect(lambda index: self.set_scope(self.more.itemText(index)) if index else None)
        nav_row.addWidget(self.more)
        nav_row.addStretch()
        scopes.addLayout(nav_row)
        self.scope_bar = scope_bar
        self.central.addWidget(scope_bar)

        self.filter_button = button("Filters", self.filter, "", icon("filter", main.colors["muted"], 16))
        self.layout_picker = combo(("Table", "Compact", "Cards"), main.library.database.setting("library_layout", "Table"),
                                   "Paper view")
        self.layout_picker.currentTextChanged.connect(self.set_layout)
        self.sort = combo(SORTS, self.sort_name, "Sort papers")
        self.sort.currentTextChanged.connect(self.set_sort)
        self.matches = label("", "muted")
        self.selected_label = label("", "muted")
        self.clear_query = button("Clear search", main.clear_search, "quiet")
        self.clear_query.hide()
        self.central.addLayout(row(self.matches, self.selected_label, None, self.clear_query,
                                   self.filter_button, self.sort, self.layout_picker, spacing=7))
        self.content = QStackedWidget()
        self.central.addWidget(self.content, 1)

        self.table = QTableView()
        self.table.setAlternatingRowColors(True)
        self.table.setMouseTracking(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(61)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(lambda pos: self.menu(self.table.viewport().mapToGlobal(pos)))
        self.model = PaperTable(self.table)
        self.table.setModel(self.model)
        self.delegate = PaperDelegate(self.table)
        self.table.setItemDelegate(self.delegate)
        self.table.selectionModel().selectionChanged.connect(self.on_selection)
        self.table.activated.connect(lambda index: self.open_item(self.model.items[index.row()]))
        self.content.addWidget(self.table)

        self.cards = QListWidget()
        self.cards.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cards.setViewMode(QListWidget.ViewMode.IconMode)
        self.cards.setMovement(QListWidget.Movement.Static)
        self.cards.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.cards.setIconSize(QSize(29, 29))
        self.cards.setGridSize(QSize(190, 122))
        self.cards.setWordWrap(True)
        self.cards.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.cards.itemSelectionChanged.connect(self.on_selection)
        self.cards.itemActivated.connect(lambda item: self.open_item(item.data(USER_ROLE)))
        self.cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cards.customContextMenuRequested.connect(lambda pos: self.menu(self.cards.viewport().mapToGlobal(pos)))
        self.content.addWidget(self.cards)

        self.empty, empty = frame("panel", margins=(28, 26, 28, 26), spacing=12)
        empty.addStretch()
        glyph = label()
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setPixmap(icon("brand", main.colors["accent"], 50).pixmap(50, 50))
        empty.addWidget(glyph)
        self.empty_heading = label("Start your research library", "headline", True)
        self.empty_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_heading)
        self.empty_body = label("Import a folder of research PDFs or add a bibliography.", "muted", True)
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_body)
        self.empty_actions, actions = frame("transparent", margins=(0, 3, 0, 0))
        actions.addLayout(row(None, button("Import folder", main.import_folder, "primary",
                                          icon("folder", main.colors["onAccent"], 18)),
                              button("Open sample library", main.open_demo), None))
        empty.addWidget(self.empty_actions)
        empty.addStretch()
        self.content.addWidget(self.empty)

        self.previous = button("", self.previous_page, "quiet", icon("back", main.colors["muted"]), "Previous results")
        self.next = button("", self.next_page, "quiet", icon("next", main.colors["muted"]), "Next results")
        self.page_label = label("", "subtle")
        self.central.addLayout(row(self.page_label, None, self.previous, self.next, spacing=3))
        self.results_total = 0
        self.resume_id = None
        self.highlight_scope()

    def set_layout(self, mode: str):
        self.delegate.compact = mode == "Compact"
        self.table.verticalHeader().setDefaultSectionSize(42 if self.delegate.compact else 61)
        if self.model.items:
            self.content.setCurrentWidget(self.cards if mode == "Cards" and not self.query else self.table)
        if self.main.library.database.setting("library_layout", "Table") != mode:
            self.main.library.database.set_setting("library_layout", mode)

    def set_sort(self, name: str):
        self.sort_name = name
        self.main.library.database.set_setting("library_sort", name)
        self.offset = 0
        self.refresh()

    def set_scope(self, name: str):
        self.collection_id, self.collection_title = None, ""
        self.view_name = name
        self.main.library.database.set_setting("library_view", name)
        self.main.clear_collection_selection()
        self.offset = 0
        self.highlight_scope()
        self.refresh()

    def highlight_scope(self):
        self.scope_group.setExclusive(False)
        for name, control in self.scope_buttons.items():
            control.setChecked(name == self.view_name and self.collection_id is None)
        self.scope_group.setExclusive(True)
        self.more.blockSignals(True)
        self.more.setCurrentText(self.view_name if self.view_name in VIEWS[3:] and self.collection_id is None else "More views")
        self.more.blockSignals(False)

    def show_collection(self, collection_id, title):
        self.collection_id, self.collection_title = collection_id, title
        self.offset = 0
        self.highlight_scope()
        self.refresh()

    def set_query(self, text, selected=()):
        self.query, self.search_selection = text.strip(), selected
        self.offset = 0
        self.refresh()

    def filter_values(self):
        return {"view": "All papers" if self.collection_id else self.view_name,
                **self.filters, **({"collection": self.collection_id} if self.collection_id else {})}

    def filter(self):
        if (values := filter_papers(self, self.main.library, self.filters)) is not None:
            self.filters = values
            self.filter_button.setText(f"Filters · {len(values)}" if values else "Filters")
            self.offset = 0
            self.refresh()

    def previous_page(self):
        self.offset = max(0, self.offset - PAGE_SIZE)
        self.refresh()

    def next_page(self):
        if self.offset + PAGE_SIZE < self.results_total:
            self.offset += PAGE_SIZE
            self.refresh()

    def refresh(self, select=None):
        main, library = self.main, self.main.library
        if select is not None:
            self.pending_selection = select
        query, offset, selection = self.query, self.offset, self.search_selection
        filters = self.filter_values()
        sort = self.view_name if self.view_name in {"Recently added", "Recently opened"} and not self.collection_id else self.sort_name
        self.title.setText("Search results" if query else self.collection_title or "Library")
        self.matches.setText("Searching…" if query else "Loading papers…")
        self.clear_query.setVisible(bool(query))
        self.sort.setEnabled(not bool(query))
        self.layout_picker.setEnabled(not bool(query))
        current = next(iter(self.selected_ids()), None)

        def collect(cancelled, _progress):
            if query:
                hits = search(library, query, filters=filters, selected=selection, limit=PAGE_SIZE, offset=offset)
                return hits, hits[0].total if hits else 0, None, None
            with library.database.connect() as db:
                flags, args = paper_filters(filters)
                total = (len(library.papers(filters)) if filters["view"] == "Missing PDFs" else
                         db.execute("SELECT count(*) FROM papers p WHERE " + " AND ".join(flags), args).fetchone()[0])
                global_count = db.execute("SELECT count(*) FROM papers").fetchone()[0]
                tags = {}
                for record in db.execute("SELECT pt.paper_id,t.title FROM paper_tags pt JOIN tags t ON t.id=pt.tag_id ORDER BY t.title"):
                    tags.setdefault(record[0], []).append(record[1])
            papers = library.papers(filters, sort, PAGE_SIZE, offset)
            resume = next((p for p in library.papers({"status": "Currently reading", "view": "All papers"},
                                                     "Recently opened", 5) if p.attachment and p.attachment.available), None)
            results = []
            for paper in papers:
                if cancelled():
                    break
                doc = paper.attachment
                file_state = ("Metadata" if not doc else "Missing" if not doc.available else
                              "No text" if doc.index_state == "No text" else "PDF")
                results.append((paper, tags.get(paper.id) or paper.metadata.keywords, file_state))
            return results, total, global_count, resume

        main.jobs.submit("library", collect, partial(self.render, bool(query), current), self.query_error)

    def query_error(self, exc):
        self.render(bool(self.query), None, ([], 0, -1, None))
        self.empty_heading.setText("Check your search")
        self.empty_body.setText(str(exc))

    def render(self, is_search, current, data):
        items, total, global_count, resume = data
        self.results_total = total
        self.model.load(items, is_search)
        self.cards.blockSignals(True)
        self.cards.clear()
        self.banner.setVisible(bool(resume and not is_search and not self.collection_id and self.view_name == "All papers"))
        if resume:
            self.resume_id = resume.id
            self.continue_title.setText(resume.title)
        self.subtitle.setText("Text matches across PDFs, metadata, notes, and annotations" if is_search else
                              "Papers, collections, and reading progress")
        self.matches.setText(f"{total:,} matches" if is_search else f"{total:,} paper{'s' if total != 1 else ''}")
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + PAGE_SIZE < total)
        self.page_label.setText(f"{self.offset + 1:,}–{min(self.offset + len(items), total):,} of {total:,}" if total else "")
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        if is_search:
            self.table.setColumnWidth(1, 88)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        else:
            for index, width in enumerate((54, 108, 125, 91), start=1):
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
                self.table.setColumnWidth(index, width)
            for paper, tags, state in items:
                title = paper.title if len(paper.title) <= 105 else paper.title[:103] + "…"
                card = QListWidgetItem(icon("pdf", self.main.colors["accent" if state == "PDF" else "muted"], 28),
                                       title + (f"\n{paper.metadata.year}" if paper.metadata.year else ""))
                card.setSizeHint(QSize(184, 116))
                card.setData(USER_ROLE, (paper, tags, state))
                card.setToolTip(paper.title + "\n" + paper.author_line)
                self.cards.addItem(card)
        self.cards.blockSignals(False)
        self.set_layout(self.layout_picker.currentText())
        if items:
            key = self.pending_selection or current
            index = next((idx for idx, item in enumerate(items) if (item.paper_id if is_search else item[0].id) == key), 0)
            if self.content.currentWidget() == self.cards:
                self.cards.setCurrentRow(index)
            else:
                self.table.selectRow(index)
                self.table.scrollTo(self.model.index(index, 0), QAbstractItemView.ScrollHint.EnsureVisible)
            self.pending_selection = None
        else:
            self.content.setCurrentWidget(self.empty)
            self.empty_actions.setVisible(global_count == 0)
            self.empty_heading.setText("No matches" if is_search else "Start your research library" if global_count == 0 else "No papers in this view")
            self.empty_body.setText("Try another phrase or clear a filter." if is_search else
                                    "Import a folder of research PDFs or add a bibliography." if global_count == 0 else
                                    "Change a filter or add papers to this view.")
        self.on_selection()

    def selected_items(self):
        if self.content.currentWidget() == self.cards:
            return [item.data(USER_ROLE) for item in self.cards.selectedItems()]
        if self.content.currentWidget() == self.table:
            return [self.model.items[index.row()] for index in self.table.selectionModel().selectedRows()]
        return []

    def selected_ids(self):
        items = self.selected_items()
        return list(dict.fromkeys(item.paper_id if self.model.results else item[0].id for item in items
                                  if not self.model.results or item.paper_id is not None))

    def on_selection(self, *_):
        items = self.selected_items()
        self.selected_label.setText(f"· {len(items)} selected" if len(items) > 1 else "")
        hit = items[0] if items and self.query and self.model.results else None
        first = (self.main.library.get(hit.paper_id) if hit and hit.paper_id else
                 items[0][0] if items and not self.model.results else None)
        self.inspector.set_paper(first, hit)

    def open_item(self, item):
        if self.model.results:
            self.main.open_hit(item)
        else:
            self.main.open_paper(item[0].id)

    def resume(self):
        if self.resume_id:
            self.main.open_paper(self.resume_id)

    def export_view(self):
        self.main.export_papers([paper.id for paper in self.main.library.papers(self.filter_values(), self.sort_name)])

    def menu(self, position):
        items = self.selected_items()
        ids = self.selected_ids()
        if not items:
            return
        main = self.main
        menu = QMenu(self)
        if len(items) == 1:
            menu.addAction("Open", lambda: self.open_item(items[0]))
        if len(ids) == 1:
            paper_id = ids[0]
            menu.addAction("Edit metadata…", lambda: main.edit_metadata(paper_id))
            menu.addAction("Manage PDF attachments…", lambda: main.manage_attachments(paper_id))
            menu.addAction("New paper note", lambda: main.new_note(paper_id))
            menu.addAction("View references and citing papers", lambda: main.show_references(paper_id))
            menu.addAction("Explore in knowledge graph", lambda: main.show_graph(paper_id))
            menu.addAction("Find related papers", lambda: main.show_related(paper_id))
            menu.addAction("Review potential duplicates…", lambda: main.duplicates(paper_id))
        if ids:
            menu.addSeparator()
            menu.addAction("Collections and tags…", lambda: main.organize_papers(ids))
            menu.addAction("Reading status and rating…", lambda: main.rate_papers(ids))
            menu.addAction("Toggle favorite", lambda: main.favorite_papers(ids))
            menu.addAction("Unarchive" if self.view_name == "Archived" else "Archive",
                           lambda: main.archive_papers(ids, self.view_name != "Archived"))
            if len(ids) <= 2:
                menu.addAction("Connect papers…", lambda: main.connect_papers(ids))
            if len(ids) == 2:
                menu.addAction("Compare papers…", lambda: main.compare_papers(*ids))
            menu.addAction("Search within selected papers", lambda: main.scope_search(ids))
            menu.addAction("Copy or preview citation…", lambda: main.cite_papers(ids))
            menu.addAction("Export bibliography…", lambda: main.export_papers(ids))
        menu.exec(position)
