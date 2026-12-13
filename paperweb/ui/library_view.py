from functools import partial

from PySide6.QtCore import QAbstractTableModel, QEvent, QItemSelectionModel, QModelIndex, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QBoxLayout, QButtonGroup, QHeaderView, QListWidget, QListWidgetItem,
                               QMenu, QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QTableView,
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
COLS = ("Paper", "Year", "Topic", "Status", "File")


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
            return (("Result", "Match", "Excerpt") if self.results else COLS)[section]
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
            summary = item.snippet.replace("\x01", "").replace("\x02", "")
            values = (item.title, place, " ".join(summary.split()))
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
        self.tag_colors = {}

    def sizeHint(self, option, index):
        return QSize(option.rect.width(), 42 if self.compact else 61)

    def paint(self, painter, option, index):
        model = index.model()
        if index.column() == 0:
            self.draw_title(painter, option, index, model.results)
        elif not model.results and index.column() == 2:
            self.draw_topic(painter, option, index)
        elif not model.results and index.column() in (3, 4):
            self.draw_badge(painter, option, index)
        else:
            super().paint(painter, option, index)

    def background(self, painter, option, index) -> dict:
        colors = self.view.window().colors
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        background = (colors["accentBg"] if selected else colors["hover"] if hover else
                      colors["stripe"] if index.row() % 2 else colors["panel"])
        painter.fillRect(option.rect, QColor(background))
        if selected and index.column() == 0:
            painter.fillRect(option.rect.left(), option.rect.top(), 3, option.rect.height(), QColor(colors["accent"]))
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
        glyph = "pdf"
        if not results:
            paper, tags, _ = item
            subtitle = paper.author_line or "No authors listed"
            if paper.favorite:
                glyph, tint = "favorite", colors["amber"]
            elif not paper.attachment:
                tint = colors["subtle"]
        elif item.kind == "note":
            glyph, tint = "notes", colors["amber"]
        elif item.kind == "annotation":
            tint = colors["green"]
        glyph = icon(glyph, tint, 19).pixmap(19, 19)
        painter.drawPixmap(rect.left(), rect.center().y() - 9, glyph)
        rect.adjust(28, 0, 0, 0)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(colors["ink"]))
        fit = QFontMetrics(title_font).elidedText(index.data(), Qt.TextElideMode.ElideRight, rect.width())
        if subtitle and not self.compact:
            caption = QFont(option.font)
            caption.setPixelSize(max(11, option.font.pixelSize() - 1))
            top = (rect.height() - QFontMetrics(title_font).height() - QFontMetrics(caption).height() - 3) // 2
            painter.drawText(rect.adjusted(0, top, 0, 0), Qt.AlignmentFlag.AlignTop, fit)
            painter.setFont(caption)
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(rect.adjusted(0, top + QFontMetrics(title_font).height() + 3, 0, 0), Qt.AlignmentFlag.AlignTop,
                             QFontMetrics(caption).elidedText(subtitle, Qt.TextElideMode.ElideRight, rect.width()))
        else:
            painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter, fit)
        painter.restore()

    def draw_topic(self, painter, option, index):
        painter.save()
        colors = self.background(painter, option, index)
        rect = option.rect.adjusted(8, 0, -5, 0)
        text = index.data()
        if text in self.tag_colors:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.tag_colors[text]))
            painter.drawEllipse(QPointF(rect.left() + 4, rect.center().y()), 3.5, 3.5)
            rect.adjust(14, 0, 0, 0)
        painter.setPen(QColor(colors["muted"]))
        painter.setFont(option.font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignVCenter,
                         QFontMetrics(option.font).elidedText(text, Qt.TextElideMode.ElideRight, rect.width()))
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
        font.setPixelSize(max(11, option.font.pixelSize() - 1))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        width = min(QFontMetrics(font).horizontalAdvance(text) + 16, option.rect.width() - 10)
        height = QFontMetrics(font).height() + 6
        rect = QRectF(option.rect.left() + 6, option.rect.center().y() - height / 2, width, height)
        fill = QColor(color)
        fill.setAlpha(24)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 7, 7)
        painter.setPen(color)
        painter.drawText(rect.adjusted(5, 0, -5, 0), Qt.AlignmentFlag.AlignCenter,
                         QFontMetrics(font).elidedText(text, Qt.TextElideMode.ElideRight, int(width - 10)))
        painter.restore()


class PaperCards(QListWidget):
    def __init__(self):
        super().__init__()
        self.setObjectName("cards")
        self.setMouseTracking(True)
        self.setItemDelegate(CardDelegate(self))
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.viewport().width() - self.verticalScrollBar().sizeHint().width() - 6
        columns = max(1, width // 200)
        self.setGridSize(QSize(max(1, width // columns), max(150, 7 * self.fontMetrics().height() + 32)))


class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return self.parent().gridSize()

    def paint(self, painter, option, index):
        paper, tags, state = index.data(USER_ROLE)
        colors = self.parent().window().colors
        selected = option.state & QStyle.StateFlag.State_Selected
        hover = option.state & QStyle.StateFlag.State_MouseOver
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = option.rect.adjusted(3, 3, -6, -6)
        painter.setBrush(QColor(colors["accentBg" if selected else "hover" if hover else "panel"]))
        painter.setPen(QColor(colors["accent" if selected else "outline" if hover else "line"]))
        painter.drawRoundedRect(rect, 10, 10)
        content = rect.adjusted(14, 12, -14, -12)
        painter.setClipRect(content)
        glyph = icon("pdf", colors["blue" if state == "PDF" else "muted"]).pixmap(19, 19)
        painter.drawPixmap(content.topLeft(), glyph)
        if paper.favorite:
            painter.drawPixmap(content.right() - 18, content.top(), icon("favorite", colors["amber"]).pixmap(18, 18))
        painter.setPen(QColor(colors["muted"]))
        painter.setFont(option.font)
        info = "  ·  ".join(filter(None, (state, str(paper.metadata.year or ""))))
        painter.drawText(content.adjusted(24, 0, -20, 0), Qt.AlignmentFlag.AlignTop, info)
        title_font = QFont(option.font)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(colors["ink"]))
        lines = content.adjusted(0, 27, 0, -2 * option.fontMetrics.height() - 4)
        painter.save()
        painter.setClipRect(lines)
        painter.drawText(lines, Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop, paper.title)
        painter.restore()
        painter.setFont(option.font)
        for text, key, bottom in ((paper.author_line or "No authors listed", "muted", option.fontMetrics.height() + 4),
                                  (paper.status, "accent", 0)):
            painter.setPen(QColor(colors[key]))
            caption = option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, content.width())
            painter.drawText(content.adjusted(0, 0, 0, -bottom), Qt.AlignmentFlag.AlignBottom, caption)
        painter.restore()


class PaperInspector(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("inspector")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setMinimumWidth(257)
        self.paper = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 15, 16, 16)
        outer.setSpacing(12)
        hide = button("", main.toggle_inspector, "quiet", "close", "Hide details sidebar")
        outer.addLayout(row(label("PAPER DETAILS", "section"), None, hide))
        body, self.body = frame("transparent", margins=(0, 0, 3, 0), spacing=12)
        self.scroll = scrolling(body)
        self.scroll.setObjectName("detailsScroll")
        outer.addWidget(self.scroll, 1)
        self.tab_index = 0
        self.set_paper(None)

    def set_paper(self, paper, hit=None):
        if not self.paper or not paper or paper.id != self.paper.id:
            self.scroll.verticalScrollBar().setValue(0)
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
        title = label(paper.title, "inspectorTitle", True)
        title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(title)
        byline, metadata = frame("transparent", margins=(0, 0, 0, 0), spacing=4)
        metadata.addWidget(label(paper.author_line or "No authors listed", "muted", True))
        if meta.venue or meta.year:
            metadata.addWidget(label(" · ".join(part for part in (str(meta.year or ""), meta.venue) if part),
                                      "subtle", True))
        self.body.addWidget(byline)
        has_pdf = paper.attachment and paper.attachment.available
        primary = button("Open PDF" if has_pdf else "View record", lambda: main.open_paper(paper.id),
                         "primary", "reader" if has_pdf else "notes")
        favorite = button("", lambda: main.favorite_papers([paper.id]), "",
                          icon("favorite" if paper.favorite else "star", main.colors["amber" if paper.favorite else "muted"]),
                          "Remove from favorites" if paper.favorite else "Add to favorites")
        self.body.addLayout(row(primary, favorite, button("", lambda: main.edit_metadata(paper.id), "",
                                                        "edit", "Edit metadata")))
        tabs = QTabWidget()
        tabs.setObjectName("paperTabs")
        tabs.setDocumentMode(True)
        tabs.tabBar().setDrawBase(False)
        tabs.tabBar().setExpanding(True)
        overview, view = frame("transparent", margins=(0, 14, 0, 4), spacing=10)
        view.addWidget(label("READING STATUS", "section"))
        rating = f"  ·  {paper.rating}/5" if paper.rating else ""
        view.addWidget(button(paper.status + rating, lambda: main.rate_papers([paper.id]), image="edit",
                              tip="Change reading status or rating"))
        view.addSpacing(4)
        view.addWidget(label("ABSTRACT", "section"))
        if meta.abstract:
            abstract = label(meta.abstract, "muted", True)
            abstract.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            view.addWidget(abstract)
        else:
            view.addWidget(button("Add abstract", lambda: main.edit_metadata(paper.id), "quiet", "plus"))
        tags = main.library.tags(paper.id)
        topics = list(dict.fromkeys([*(tag for tag, _ in tags), *meta.keywords]))
        if topics:
            view.addSpacing(4)
            view.addWidget(label("TOPICS", "section"))
            view.addWidget(label("  ·  ".join(topics), "link", True))
        view.addSpacing(4)
        view.addWidget(label("BIBLIOGRAPHY", "section"))
        if meta.doi or meta.url:
            target = "https://doi.org/" + meta.doi if meta.doi else meta.url
            link = button("View DOI" if meta.doi else "Official record", lambda: open_web(self, target),
                          "quiet", "external", target)
            view.addWidget(link)
        for name, value in (("Citations", meta.citation_count), ("Notes", paper.note_count),
                            ("Connections", paper.connection_count)):
            metric = label(str(value) if value is not None else "—", "strong")
            if name == "Citations":
                metric.setToolTip("Reported by the source" if value is not None else "No citation count reported")
            view.addLayout(row(label(name, "muted"), None, metric))
        if paper.attachment:
            doc = paper.attachment
            pages = "page" if doc.page_count == 1 else "pages"
            view.addWidget(label(f"{doc.page_count} {pages} · {doc.file_size / 1024:.0f} KB · {doc.index_state}"
                                 + ("" if doc.available else " · Missing file"), "subtle", True))
        view.addWidget(button("Preview citation", lambda: main.cite_papers([paper.id]), image="quote"))
        view.addStretch()
        tabs.addTab(overview, "Overview")
        relationships, rel = frame("transparent", margins=(0, 14, 0, 4))
        rel.addWidget(button("Explore graph", lambda: main.show_graph(paper.id), image="graph"))
        rel.addWidget(button("Find related papers", lambda: main.show_related(paper.id)))
        rel.addWidget(button("References and citing papers", lambda: main.show_references(paper.id)))
        rel.addWidget(button("Connect to a paper", lambda: main.connect_papers([paper.id])))
        rel.addStretch()
        tabs.addTab(relationships, "Links")
        note_panel, notes = frame("transparent", margins=(0, 14, 0, 4))
        notes.addWidget(button("New paper note", lambda: main.new_note(paper.id), "primary", "plus"))
        linked = backlinks(main.library, "paper", paper.id)
        if not linked:
            notes.addWidget(label("Paper notes and backlinks appear here.", "muted", True))
        for note in linked[:18]:
            open_note = button(note.title, partial(main.open_note, note.id), "quiet", tip=note.title)
            open_note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            notes.addWidget(open_note)
        notes.addStretch()
        tabs.addTab(note_panel, "Notes")
        tabs.setCurrentIndex(self.tab_index)
        tabs.currentChanged.connect(self.remember_tab)
        self.body.addWidget(tabs)
        self.body.addStretch()

    def remember_tab(self, index):
        self.tab_index = index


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
        pane, self.central = frame("surface", margins=(24, 20, 24, 12), spacing=14)
        self.splitter.addWidget(pane)
        self.inspector = PaperInspector(main)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([800, 296])
        self.title = label("Library", "title")
        self.title.setMinimumWidth(100)
        self.matches = label("", "badge")
        self.matches.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.selected_label = label("", "muted", True)
        self.details_toggle = button("", main.toggle_inspector, "quiet", "details", "Show or hide paper details")
        self.details_toggle.setCheckable(True)
        self.clear_query = button("Clear search", main.clear_search, "quiet", "close", "Clear search")
        self.clear_query.hide()
        library_actions = button("", role="quiet", image="more", tip="Library actions")
        library_menu = QMenu(library_actions)
        library_menu.addAction("New bibliographic record", main.new_record)
        library_menu.addAction("Import identifier or URL…", main.import_identifier)
        library_menu.addAction("Watch folders…", main.watch_folders)
        library_menu.addAction("Refresh watched folders", main.refresh_watched)
        library_menu.addSeparator()
        library_menu.addAction("Export this view…", self.export_view)
        library_menu.addAction("Show or hide paper details", main.toggle_inspector)
        library_actions.setMenu(library_menu)
        self.central.addLayout(row(self.title, self.matches, None, self.clear_query,
                                   self.details_toggle, library_actions))
        self.subtitle = label("", "muted", True)
        self.central.addWidget(self.subtitle)
        self.subtitle.hide()

        self.banner, banner = frame("banner", margins=(14, 11, 12, 11), spacing=2)
        self.continue_title = label("", "strong", True)
        banner_text, content = frame("transparent", margins=(0, 0, 0, 0), spacing=3)
        content.addWidget(label("CONTINUE READING", "eyebrow"))
        content.addWidget(self.continue_title)
        self.continue_button = button("Resume", self.resume, "primary", "reader")
        banner_row = row(spacing=12)
        banner_row.addWidget(banner_text, 1)
        banner_row.addWidget(self.continue_button)
        banner.addLayout(banner_row)
        self.central.addWidget(self.banner)
        self.banner.hide()

        scope_bar, scopes = frame("segments", margins=(3, 3, 3, 3), spacing=0)
        scope_bar.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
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
        self.more.setObjectName("moreViews")
        self.more.activated.connect(lambda index: self.set_scope(self.more.itemText(index)) if index else self.highlight_scope())
        nav_row.addWidget(self.more)
        scopes.addLayout(nav_row)
        self.scope_bar = scope_bar

        self.filter_button = button("Filters", self.filter, image="filter")
        self.reset_filter = button("", self.clear_filters, "quiet", "close", "Clear all filters")
        self.reset_filter.hide()
        self.layout_picker = combo(("Table", "Compact", "Cards"), main.library.database.setting("library_layout", "Table"),
                                   "Paper view")
        self.layout_picker.currentTextChanged.connect(self.set_layout)
        self.sort = combo(SORTS, self.sort_name, "Sort papers")
        self.sort.currentTextChanged.connect(self.set_sort)
        self.toolbar = row(spacing=8)
        self.tools = row(self.filter_button, self.reset_filter, self.sort, self.layout_picker, spacing=7)
        self.toolbar.addWidget(scope_bar)
        self.toolbar.addLayout(self.tools)
        self.central.addLayout(self.toolbar)
        self.pane = pane
        self.pane.setMinimumWidth(465)
        self.tools.insertStretch(0, 1)
        self.tools.addStretch(0)
        self.content = QStackedWidget()
        self.central.addWidget(self.content, 1)

        self.table = QTableView()
        self.table.setAlternatingRowColors(True)
        self.table.setMouseTracking(True)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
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

        self.cards = PaperCards()
        self.cards.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.cards.setViewMode(QListWidget.ViewMode.IconMode)
        self.cards.setMovement(QListWidget.Movement.Static)
        self.cards.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.cards.itemSelectionChanged.connect(self.on_selection)
        self.cards.itemActivated.connect(lambda item: self.open_item(item.data(USER_ROLE)))
        self.cards.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.cards.customContextMenuRequested.connect(lambda pos: self.menu(self.cards.viewport().mapToGlobal(pos)))
        self.content.addWidget(self.cards)

        self.empty, empty = frame("panel", margins=(28, 26, 28, 26), spacing=12)
        empty.addStretch()
        self.empty_icon = label()
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_icon)
        self.empty_heading = label("Start your research library", "headline", True)
        self.empty_heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_heading)
        self.empty_body = label("", "muted", True)
        self.empty_body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty.addWidget(self.empty_body)
        self.empty_actions, actions = frame("transparent", margins=(0, 3, 0, 0))
        actions.addLayout(row(None, button("Import files", main.import_files, "primary", "plus"),
                              button("Import folder", main.import_folder, image="folder"), None))
        actions.addLayout(row(None, button("Open sample library", main.open_demo, "quiet"), None))
        empty.addWidget(self.empty_actions)
        empty.addStretch()
        self.content.addWidget(self.empty)

        self.previous = button("", self.previous_page, "quiet", "back", "Previous results")
        self.next = button("", self.next_page, "quiet", "next", "Next results")
        self.page_label = label("", "subtle")
        self.footer, footer = frame("transparent", margins=(0, 0, 0, 0))
        footer_row = row(self.selected_label, self.page_label, self.previous, self.next, spacing=5)
        footer_row.setStretch(0, 1)
        footer.addLayout(footer_row)
        self.central.addWidget(self.footer)
        self.results_total = 0
        self.resume_id = None
        self.pane.installEventFilter(self)
        self.highlight_scope()

    def refresh_style(self):
        colors = self.main.colors
        self.empty_icon.setPixmap(icon("brand", colors["accent"], 48).pixmap(48, 48))
        for index in range(self.layout_picker.count()):
            name = self.layout_picker.itemText(index).lower()
            self.layout_picker.setItemIcon(index, icon(name, colors["muted"]))
        for index in range(self.sort.count()):
            self.sort.setItemIcon(index, icon("sort", colors["muted"]))
        self.reflow()

    def eventFilter(self, watched, event):
        if watched is self.pane and event.type() == QEvent.Type.Resize:
            self.reflow()
        return super().eventFilter(watched, event)

    def reflow(self):
        available = self.pane.width() - self.central.contentsMargins().left() - self.central.contentsMargins().right()
        required = self.scope_bar.sizeHint().width() + self.tools.sizeHint().width() + self.toolbar.spacing()
        stacked = available < required
        self.clear_query.setText("Clear search" if available > 570 else "")
        heading = "Search results" if self.query else self.collection_title or "Library"
        reserved = 210 + (self.clear_query.sizeHint().width() if self.query else 0)
        self.title.setText(self.title.fontMetrics().elidedText(
            heading, Qt.TextElideMode.ElideRight, max(110, available - reserved)))
        self.title.setToolTip(heading if self.title.text() != heading else "")
        self.toolbar.setDirection(QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
        self.tools.setStretch(0, 0 if stacked else 1)
        self.tools.setStretch(self.tools.count() - 1, 1 if stacked else 0)
        if not self.model.results:
            self.table.setColumnHidden(2, available < 615)
            self.table.setColumnHidden(4, available < 500)

    def set_layout(self, mode: str):
        previous = self.content.currentWidget()
        self.delegate.compact = mode == "Compact"
        height = max(63, self.fontMetrics().height() * 2 + 17)
        self.table.verticalHeader().setDefaultSectionSize(42 if self.delegate.compact else height)
        target = self.cards if mode == "Cards" and not self.query else self.table
        if self.model.items and target != previous:
            indices = [idx.row() for idx in previous.selectionModel().selectedRows()] if previous != self.empty else []
            self.content.setCurrentWidget(target)
            target.clearSelection()
            flags = QItemSelectionModel.SelectionFlag
            for index in indices:
                target.selectionModel().select(target.model().index(index, 0), flags.Select | flags.Rows)
            if indices:
                first = target.model().index(indices[0], 0)
                target.selectionModel().setCurrentIndex(first, flags.NoUpdate)
                target.scrollTo(first)
            self.on_selection()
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
        self.more.setProperty("active", self.more.currentIndex() > 0)
        self.more.style().unpolish(self.more)
        self.more.style().polish(self.more)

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
            self.set_filters(values)

    def clear_filters(self):
        self.set_filters({})

    def set_filters(self, values):
        self.filters = values
        self.filter_button.setText(f"Filters · {len(values)}" if values else "Filters")
        self.reset_filter.setVisible(bool(values))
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
        self.matches.setText("Searching…" if query else "Loading…")
        self.clear_query.setVisible(bool(query))
        self.sort.setVisible(not query)
        self.layout_picker.setVisible(not query)
        self.reflow()
        current = next(iter(self.selected_ids()), None)

        def collect(cancelled, _progress):
            if query:
                hits = search(library, query, filters=filters, selected=selection, limit=PAGE_SIZE, offset=offset)
                return hits, hits[0].total if hits else 0, None, None, {}
            with library.database.connect() as db:
                flags, args = paper_filters(filters)
                total = (len(library.papers(filters)) if filters["view"] == "Missing PDFs" else
                         db.execute("SELECT count(*) FROM papers p WHERE " + " AND ".join(flags), args).fetchone()[0])
                global_count = db.execute("SELECT count(*) FROM papers").fetchone()[0]
                tags, colors = {}, {}
                for record in db.execute("SELECT pt.paper_id,t.title,t.color FROM paper_tags pt JOIN tags t ON t.id=pt.tag_id ORDER BY t.title"):
                    tags.setdefault(record[0], []).append(record[1])
                    colors[record[1]] = record[2]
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
            return results, total, global_count, resume, colors

        main.jobs.submit("library", collect, partial(self.render, bool(query), current), self.query_error)

    def query_error(self, exc):
        self.render(bool(self.query), None, ([], 0, -1, None, {}))
        self.empty_heading.setText("Check your search")
        self.empty_body.setText(str(exc))

    def render(self, is_search, current, data):
        items, total, global_count, resume, self.delegate.tag_colors = data
        self.results_total = total
        self.model.load(items, is_search)
        self.cards.blockSignals(True)
        self.cards.clear()
        self.banner.setVisible(bool(resume and not is_search and not self.collection_id and self.view_name == "All papers"))
        if resume:
            self.resume_id = resume.id
            self.continue_title.setText(resume.title)
        count = len(self.search_selection)
        context = (f"{count} selected paper{'s' if count != 1 else ''}" if count else
                   self.collection_title or self.view_name)
        self.subtitle.setText(f"Searching in {context}")
        self.subtitle.setVisible(is_search)
        unit = ("match" if total == 1 else "matches") if is_search else ("paper" if total == 1 else "papers")
        self.matches.setText(f"{total:,} {unit}")
        self.matches.setVisible(bool(global_count or is_search))
        self.scope_bar.setVisible(global_count != 0)
        self.filter_button.setVisible(global_count != 0)
        self.sort.setVisible(bool(global_count) and not is_search)
        self.layout_picker.setVisible(bool(global_count) and not is_search)
        self.reflow()
        self.footer.setVisible(bool(items or self.offset))
        self.previous.setVisible(bool(self.offset) or total > PAGE_SIZE)
        self.next.setVisible(total > PAGE_SIZE)
        self.previous.setEnabled(self.offset > 0)
        self.next.setEnabled(self.offset + PAGE_SIZE < total)
        self.page_label.setText(f"{self.offset + 1:,}–{min(self.offset + len(items), total):,} of {total:,}" if total > PAGE_SIZE else "")
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        if is_search:
            self.table.setColumnHidden(2, False)
            self.table.setColumnWidth(1, 102)
            header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        else:
            for index, width in enumerate((59, 110, 133, 86), start=1):
                header.setSectionResizeMode(index, QHeaderView.ResizeMode.Interactive)
                self.table.setColumnWidth(index, width)
            for paper, tags, state in items:
                card = QListWidgetItem(paper.title)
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
                                    "Drop PDFs here, import files, or explore the sample library." if global_count == 0 else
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
        hint = "Double-click a result to open its source" if self.model.results else "Double-click to open  ·  Right-click for more actions"
        self.selected_label.setText(f"{len(items)} selected" if len(items) > 1 else hint)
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
