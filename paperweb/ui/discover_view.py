import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QHeaderView, QListWidget, QListWidgetItem, QSplitter,
                               QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from paperweb.academic import HTTP, PUBLICATION_TYPES, QUERY_FIELDS, SOURCES, adapter, guess_provider
from paperweb.graph import recommend
from paperweb.importer import Importer
from paperweb.metadata import parse_year
from paperweb.ui.common import USER_ROLE, button, clear_layout, error, frame, label, open_web, row, scrolling
from paperweb.ui.dialogs import combo, line


class DiscoverView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.records = []
        self.online_fields = ()
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 15)
        root.setSpacing(11)
        root.addWidget(label("Discover", "title"))
        root.addWidget(label("Find related research in your library or search participating academic indexes.", "muted"))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        root.addWidget(self.tabs, 1)
        local, local_layout = frame("surface", margins=(12, 12, 12, 12), spacing=12)
        self.tabs.addTab(local, "Across your library")
        self.local_paper = combo(["Choose a paper"], tip="Paper to use for recommendations")
        self.local_paper.setMinimumWidth(205)
        self.local_paper.setMaximumWidth(380)
        self.local_collection = combo(["Any collection"])
        self.unread = QCheckBox("Unread")
        local_layout.addLayout(row(self.local_paper, self.local_collection, self.unread,
                                   button("Find related papers", self.run_local, "primary", "search"), None))
        local_layout.addWidget(label("Matches can use shared vocabulary, keywords, ORCIDs, and recorded references.", "muted", True))
        self.local_results = QListWidget()
        self.local_results.setWordWrap(True)
        self.local_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.local_results.itemActivated.connect(self.open_local)
        local_layout.addWidget(self.local_results, 1)
        self.local_status = label("Choose a paper to compare it with the rest of your library.", "subtle")
        local_layout.addLayout(row(self.local_status, None, button("Open selected paper", self.open_local)))
        online, online_layout = frame("surface", margins=(12, 12, 12, 12), spacing=11)
        self.tabs.addTab(online, "Online discovery")
        self.network_notice, notice = frame("banner", margins=(12, 9, 12, 9))
        self.network_label = label("", "muted", True)
        self.enable = button("Enable online discovery", self.enable_online)
        notice.addLayout(row(self.network_label, None, self.enable))
        online_layout.addWidget(self.network_notice)
        self.provider = combo(SOURCES, tip="Academic metadata provider")
        self.field = combo(QUERY_FIELDS, tip="Search by title, author, keyword, venue, institution, or identifier")
        self.query = line(placeholder="Topic, title, author, DOI, arXiv ID, or PMID")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.run_online)
        self.search_button = button("Search", self.run_online, "primary", "search")
        online_layout.addLayout(row(self.provider, self.field, self.query, self.search_button))
        self.year = line(placeholder="Publication year")
        self.year.setMaximumWidth(130)
        self.kind = combo(("Any publication type", *PUBLICATION_TYPES[1:]), tip="Publication type")
        self.access = combo(("Any access status", "Open access", "Access unknown"), tip="Filter by reported access")
        self.sort = combo(("Relevance", "Newest", "Provider citations", "Title"), tip="Sort discovery results")
        self.access.currentTextChanged.connect(self.render_online)
        self.sort.currentTextChanged.connect(self.render_online)
        online_layout.addLayout(row(self.year, self.kind, self.access, self.sort, None))
        split = QSplitter()
        split.setChildrenCollapsible(False)
        online_layout.addWidget(split, 1)
        self.results = QTableWidget(0, 4)
        self.results.setHorizontalHeaderLabels(["Title", "Year", "Citations", "Source"])
        self.results.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.results.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.results.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.results.setWordWrap(True)
        self.results.setShowGrid(False)
        self.results.verticalHeader().hide()
        self.results.verticalHeader().setDefaultSectionSize(54)
        self.results.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.results.setColumnWidth(1, 54)
        self.results.setColumnWidth(2, 82)
        self.results.setColumnWidth(3, 85)
        self.results.itemSelectionChanged.connect(self.selection_changed)
        split.addWidget(self.results)
        details, self.detail_layout = frame("panel", margins=(13, 12, 13, 12))
        details.setMinimumWidth(238)
        split.addWidget(scrolling(details))
        split.setSizes([670, 285])
        self.online_status = label("", "muted")
        online_layout.addWidget(self.online_status)
        self.refresh()
        self.selection_changed()

    def refresh(self):
        previous = self.local_paper.currentData()
        collection_id = self.local_collection.currentData()
        self.local_paper.clear()
        self.local_paper.addItem("Choose a paper", None)
        for paper in self.main.library.papers({"view": "All papers"}, "Title"):
            self.local_paper.addItem(paper.title, paper.id)
        self.local_paper.setCurrentIndex(max(0, self.local_paper.findData(previous)))
        self.local_collection.clear()
        self.local_collection.addItem("Any collection", None)
        for collection in self.main.library.collections():
            self.local_collection.addItem(collection.title, collection.id)
        self.local_collection.setCurrentIndex(max(0, self.local_collection.findData(collection_id)))
        enabled = self.main.library.database.setting("online", False)
        self.network_label.setText("Search terms and the configured contact email go to the selected provider." if enabled else
                                   "Online search is off. Local recommendations work offline.")
        self.enable.setVisible(not enabled)
        self.search_button.setEnabled(enabled)

    def enable_online(self):
        self.main.library.database.set_setting("online", True)
        self.refresh()
        self.online_status.setText("Choose a provider and enter a bibliographic search.")

    def show_related(self, paper_id):
        self.tabs.setCurrentIndex(0)
        self.refresh()
        self.local_paper.setCurrentIndex(max(0, self.local_paper.findData(paper_id)))
        self.run_local()

    def run_local(self):
        if not (paper_id := self.local_paper.currentData()):
            self.local_status.setText("Choose a paper first.")
            return
        self.local_status.setText("Comparing library records…")
        library = self.main.library
        collection_id = self.local_collection.currentData()
        unread = self.unread.isChecked()
        self.main.jobs.submit("local-discover",
            lambda _c, _p: recommend(library, paper_id, limit=30, collection_id=collection_id, unread_only=unread),
            self.render_local, lambda exc: self.local_status.setText(str(exc)))

    def render_local(self, items):
        self.local_results.clear()
        for item in items:
            record = QListWidgetItem(item.paper.title + "\n" + "  ·  ".join(item.reasons))
            record.setData(USER_ROLE, item.paper.id)
            record.setToolTip("\n".join(item.reasons))
            self.local_results.addItem(record)
        self.local_status.setText(f"{len(items)} related paper{'s' if len(items) != 1 else ''}" if items else
                                  "No related papers matched the current scope.")
        if items:
            self.local_results.setCurrentRow(0)

    def open_local(self, item=None):
        if isinstance(item, bool) or item is None:
            item = self.local_results.currentItem()
        if item and item.data(USER_ROLE):
            self.main.open_paper(item.data(USER_ROLE))

    def identifier(self, value):
        self.tabs.setCurrentIndex(1)
        self.provider.setCurrentText(guess_provider(value.strip()))
        self.field.setCurrentText("Identifier")
        self.query.setText(value)
        self.query.setFocus()
        if self.main.library.database.setting("online", False):
            self.run_online()

    def by_author(self, name):
        self.tabs.setCurrentIndex(1)
        self.field.setCurrentText("Author")
        self.query.setText(name)
        self.query.setFocus()

    def run_online(self):
        library = self.main.library
        if not library.database.setting("online", False):
            self.online_status.setText("Enable online discovery first.")
            return
        text = self.query.text().strip()
        if not text or len(text) > 550:
            self.online_status.setText("Enter a search between 1 and 550 characters.")
            return
        year_text = self.year.text().strip()
        year = parse_year(year_text)
        if year_text and (year is None or len(year_text) != 4):
            self.online_status.setText("Enter a four-digit year or leave it blank.")
            return
        source, field, kind = self.provider.currentText(), self.field.currentText(), self.kind.currentText()
        publication = kind if self.kind.currentIndex() else ""
        email = library.database.setting("provider_email", "")
        self.online_status.setText(f"Searching {source}…")
        self.search_button.setEnabled(False)
        self.main.jobs.submit("online-discover",
            lambda _c, _p: adapter(source, HTTP(library.database, email)).search(text, field, year, publication),
            self.online_ready, lambda exc: self.online_status.setText(f"{source} · {exc}"),
            finished=lambda: self.search_button.setEnabled(library.database.setting("online", False)))

    def online_ready(self, records):
        self.records = records
        self.render_online()

    def render_online(self, *_):
        items = self.records
        access = self.access.currentText()
        if access == "Open access":
            items = [item for item in items if item.metadata.open_access is True]
        elif access == "Access unknown":
            items = [item for item in items if item.metadata.open_access is None]
        sort = self.sort.currentText()
        if sort == "Newest":
            items = sorted(items, key=lambda item: -(item.metadata.year or 0))
        elif sort == "Provider citations":
            items = sorted(items, key=lambda item: -(item.metadata.citation_count if item.metadata.citation_count is not None else -1))
        elif sort == "Title":
            items = sorted(items, key=lambda item: item.metadata.title.casefold())
        self.results.setRowCount(len(items))
        for index, item in enumerate(items):
            metadata = item.metadata
            values = (metadata.title, str(metadata.year or "—"),
                      str(metadata.citation_count) if metadata.citation_count is not None else "—", item.source)
            for col, text in enumerate(values):
                cell = QTableWidgetItem(text)
                cell.setData(USER_ROLE, item)
                self.results.setItem(index, col, cell)
        self.online_status.setText(f"{len(items)} results" if items else "No records matched the current search and filters.")
        if items:
            self.results.selectRow(0)
        self.selection_changed()

    def selection_changed(self):
        clear_layout(self.detail_layout)
        current = self.results.currentRow()
        if current < 0 or self.results.item(current, 0) is None:
            self.detail_layout.addWidget(label("Select a result to see its metadata and source.", "muted", True))
            self.detail_layout.addStretch()
            return
        item = self.results.item(current, 0).data(USER_ROLE)
        metadata = item.metadata
        self.detail_layout.addWidget(label(item.source.upper(), "section"))
        self.detail_layout.addWidget(label(metadata.title, "inspectorTitle", True))
        if metadata.authors:
            self.detail_layout.addWidget(label(", ".join(author.name for author in metadata.authors), "muted", True))
        self.detail_layout.addWidget(label(" · ".join(part for part in (str(metadata.year or ""), metadata.venue) if part),
                                           "subtle", True))
        self.detail_layout.addWidget(button("Save to library", lambda: self.save_result(item), "primary"))
        if item.pdf_url:
            self.detail_layout.addWidget(button("Save with arXiv PDF", lambda: self.save_result(item, download=True)))
        if metadata.url:
            self.detail_layout.addWidget(button("Open official record ↗", lambda: open_web(self, metadata.url), "quiet"))
        if metadata.doi:
            self.detail_layout.addWidget(label(metadata.doi, "subtle", True))
        if metadata.abstract:
            self.detail_layout.addWidget(label("ABSTRACT", "section"))
            self.detail_layout.addWidget(label(metadata.abstract, "muted", True))
        else:
            self.detail_layout.addWidget(label("Abstract unavailable from this provider.", "muted", True))
        self.detail_layout.addStretch()

    def save_result(self, record, download=False):
        library = self.main.library
        if download and not library.database.setting("online", False):
            self.main.status("Enable online discovery before downloading the PDF.")
            return
        email = library.database.setting("provider_email", "")

        def store(cancelled, _progress):
            paper_id, added = library.import_record(record.metadata)
            for doi, title in record.references:
                library.add_reference(paper_id, doi=doi, title=title, source=record.source + " deposited reference", verified=True)
            if download and not cancelled():
                try:
                    payload = HTTP(library.database, email).get("arXiv PDF", record.pdf_url, {}, gap=3.15,
                                                               accepts="application/pdf", limit=45 * 1024**2, cache=False)
                    if not payload.startswith(b"%PDF-"):
                        raise ValueError("The official arXiv link did not return a PDF.")
                    with tempfile.TemporaryDirectory(dir=library.workspace.root) as temporary:
                        path = Path(temporary) / (record.metadata.arxiv.replace("/", "-") + ".pdf")
                        path.write_bytes(payload)
                        Importer(library).pdf(path, managed=True, paper_id=paper_id, cancelled=cancelled)
                except (ValueError, OSError) as exc:
                    return paper_id, f"Metadata saved. PDF download failed. {exc}"
            return paper_id, "Paper added to your library." if added else "Existing bibliographic record updated."

        def done(result):
            paper_id, message = result
            self.main.changed(paper_id)
            self.online_status.setText(message)

        self.main.jobs.submit("save-discovery", store, done, lambda exc: error(self, exc))
