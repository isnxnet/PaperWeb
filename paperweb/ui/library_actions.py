from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QFileDialog, QFormLayout, QListWidget,
                               QListWidgetItem, QSpinBox, QTabWidget)

from paperweb.academic import Crossref, HTTP
from paperweb.citations import export_bibliography, formatted
from paperweb.files import atomic_copy, portable_name
from paperweb.graph import recommend
from paperweb.importer import Importer, index_pdf
from paperweb.ocr import ocr_pdf
from paperweb.review import WORKSHEET_FIELDS
from paperweb.ui.common import (USER_ROLE, button, confirm, dialog, dialog_buttons, divider, error,
                                label, open_web, row, save_path)
from paperweb.ui.dialogs import cite_dialog, color_button, combo, edit_paper, line, paper_choice, plain


class LibraryActions:
    """Window commands that read or edit the selected library records."""

    def new_record(self):
        if paper_id := edit_paper(self, self.library):
            self.changed(paper_id)

    def edit_metadata(self, paper_id):
        if (paper := self.library.get(paper_id)) and edit_paper(self, self.library, paper):
            self.changed(paper.id)

    def archive_papers(self, ids, value):
        if ids:
            self.library.update_papers(ids, archived=value)
            self.changed()
            self.status(f"{len(ids)} paper{'s' if len(ids) != 1 else ''} {'archived' if value else 'restored'}.")

    def favorite_papers(self, ids):
        if ids and (first := self.library.get(ids[0])):
            self.library.update_papers(ids, favorite=not first.favorite)
            self.changed(first.id)
            self.status("Favorites updated.")

    def rate_papers(self, ids):
        if not ids or not (paper := self.library.get(ids[0])):
            return
        popup, layout = dialog(self, "Reading status and rating")
        status = combo(self.library.reading_statuses(), paper.status)
        rating = QSpinBox()
        rating.setRange(0, 5)
        rating.setSpecialValueText("Unrated")
        rating.setSuffix(" stars")
        rating.setValue(paper.rating)
        form = QFormLayout()
        form.addRow("Reading status", status)
        form.addRow("Rating", rating)
        layout.addLayout(form)
        dialog_buttons(popup, layout)
        if popup.exec():
            self.library.update_papers(ids, status=status.currentText(), rating=rating.value())
            self.changed(ids[0])

    def collection_dialog(self, original=None, parent_id=None):
        if isinstance(original, bool):
            original = None
        popup, layout = dialog(self, "Edit collection" if original else "New collection")
        title = line(original.title if original else "")
        parents = combo(["Top level"])
        for collection in self.library.collections():
            if not original or original.id != collection.id:
                parents.addItem(collection.title, collection.id)
        parents.setCurrentIndex(max(0, parents.findData(original.parent_id if original else parent_id)))
        use_color, color = color_button(original.color if original else self.colors["accent"], popup)
        form = QFormLayout()
        form.addRow("Name", title)
        form.addRow("Parent collection", parents)
        form.addRow("Category color", use_color)
        layout.addLayout(form)

        def apply():
            try:
                identifier = self.library.save_collection(title.text(), parents.currentData(), color[0],
                                                          original.id if original else None)
                popup.accept()
                self.refresh_collections()
                self.show_collection(identifier, title.text().strip())
            except Exception as exc:
                error(popup, exc)

        dialog_buttons(popup, layout, apply)
        popup.exec()

    def organize_papers(self, ids):
        if not ids:
            return
        popup, layout = dialog(self, "Collections and tags", 530)
        bulk = len(ids) > 1
        existing = self.library.collection_ids(ids[0]) if not bulk else set()
        contents = QListWidget()
        tags = self.library.tags(ids[0]) if not bulk else []
        all_tags = {name.casefold(): color for name, color in self.library.tags()}
        for collection in self.library.collections():
            item = QListWidgetItem(collection.title)
            item.setData(USER_ROLE, collection.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if collection.id in existing else Qt.CheckState.Unchecked)
            contents.addItem(item)
        if not contents.count():
            layout.addWidget(label("Create collections from the sidebar or add tags here.", "muted", True))
        else:
            layout.addWidget(label("Add to collections" if bulk else "Collection memberships", "section"))
            layout.addWidget(contents)
        tags_input = line(", ".join(name for name, _ in tags), "Comma-separated tags")
        chosen_color, color = color_button(self.colors["accent"], popup)
        replace_color = QCheckBox("Apply this color to existing tags too")
        layout.addWidget(label("ADD TAGS" if bulk else "TAGS", "section"))
        layout.addWidget(tags_input)
        layout.addLayout(row(chosen_color, replace_color, None))
        replace = QCheckBox("Replace existing memberships and tags")
        if bulk:
            layout.addWidget(replace)

        def save():
            try:
                selection = [contents.item(i).data(USER_ROLE) for i in range(contents.count())
                             if contents.item(i).checkState() == Qt.CheckState.Checked]
                style = [(name.strip(), color[0] if replace_color.isChecked() else all_tags.get(name.strip().casefold(), color[0]))
                         for name in tags_input.text().split(",") if name.strip()]
                self.library.set_memberships(ids, selection, replace=not bulk or replace.isChecked())
                self.library.set_tags(ids, style, replace=not bulk or replace.isChecked())
                popup.accept()
                self.changed(ids[0])
            except Exception as exc:
                error(popup, exc)

        dialog_buttons(popup, layout, save)
        popup.exec()

    def connect_papers(self, ids):
        if not ids:
            return
        paper = self.library.get(ids[0])
        if paper is None:
            return
        popup, layout = dialog(self, "Create a manual connection", 540)
        layout.addWidget(label(paper.title, "muted", True))
        available = [candidate for candidate in self.library.papers(sort="Title") if candidate.id != paper.id]
        selection = paper_choice(available, ids[1] if len(ids) > 1 else None)
        note = plain()
        form = QFormLayout()
        form.addRow("Connect to", selection)
        form.addRow("Reason", note)
        layout.addLayout(form)

        def save():
            if selection.currentData():
                self.library.connect_papers(paper.id, selection.currentData(), note.toPlainText().strip())
                popup.accept()
                self.changed(paper.id)
            else:
                error(popup, "Choose a second paper.")

        dialog_buttons(popup, layout, save)
        popup.exec()

    def citation_style(self):
        return self.library.database.setting("citation_style", "APA 7")

    def cite_papers(self, ids):
        papers = [paper for i in dict.fromkeys(ids) if (paper := self.library.get(i))]
        if papers:
            cite_dialog(self, papers, self.citation_style())

    def copy_citation(self):
        ids = self.current_paper_ids()
        papers = [paper for i in ids if (paper := self.library.get(i))]
        if papers:
            try:
                QApplication.clipboard().setText(formatted(papers, self.citation_style()))
                self.status("Formatted citation copied.")
            except Exception as exc:
                error(self, exc)
        else:
            self.status("Select a paper before copying a citation.")

    def export_papers(self, ids):
        papers = [paper for i in dict.fromkeys(ids) if (paper := self.library.get(i))]
        if not papers:
            self.status("Select one or more papers to export.")
            return
        path, selected = save_path(self, "Export bibliography", portable_name(papers[0].title) if len(papers) == 1 else "paperweb-bibliography",
            "BibTeX (*.bib);;RIS (*.ris);;CSV (*.csv);;JSON (*.json);;CSL-JSON (*.json);;Markdown (*.md);;Text (*.txt)")
        style = self.citation_style()
        if path:
            self.jobs.submit("export-papers", lambda _c, _p: export_bibliography(path, papers, style, csl_json=selected.startswith("CSL")),
                             lambda _: self.status(f"Exported {len(papers)} records."), lambda exc: error(self, exc))

    def record_dialog(self, paper_id):
        paper = self.library.get(paper_id)
        if paper is None:
            self.status("This paper no longer exists.")
            return
        meta = paper.metadata
        popup, layout = dialog(self, "Bibliographic record", 565)
        layout.addWidget(label(paper.title, "inspectorTitle", True))
        layout.addWidget(label(" · ".join(value for value in (paper.author_line, str(meta.year or ""), meta.venue) if value),
                               "muted", True))
        if meta.abstract:
            abstract = plain(meta.abstract, 125)
            abstract.setReadOnly(True)
            layout.addWidget(abstract)
        if meta.keywords:
            layout.addWidget(label(" · ".join(meta.keywords), "link", True))
        if paper.attachment:
            state = f"{paper.attachment.page_count} pages · {paper.attachment.index_state}"
            if not paper.attachment.available:
                state += " · Original file unavailable"
        else:
            state = "Metadata only"
        layout.addWidget(label(state, "muted"))
        if address := (meta.url or ("https://doi.org/" + meta.doi if meta.doi else "")):
            layout.addWidget(button("Open official record ↗", lambda: open_web(popup, address), "quiet"))
        if fields := self.library.custom_fields(paper.id):
            layout.addWidget(label("\n".join(f"{key}  ·  {value}" for key, value in fields.items()), "muted", True))
        layout.addWidget(divider())
        layout.addLayout(row(button("Edit metadata", lambda: self.edit_metadata(paper.id), "primary"),
                             button("PDF attachments", lambda: self.manage_attachments(paper.id)),
                             button("Citation", lambda: self.cite_papers([paper.id])), None))
        layout.addLayout(row(button("References", lambda: self.show_references(paper.id)),
                             button("Worksheet", lambda: self.worksheet(paper.id)),
                             button("New note", lambda: (popup.accept(), self.new_note(paper.id))), None))
        dialog_buttons(popup, layout, close_only=True)
        popup.exec()

    def manage_attachments(self, paper_id):
        paper = self.library.get(paper_id)
        if paper is None:
            return
        popup, layout = dialog(self, "PDF attachments", 580)
        layout.addWidget(label(paper.title, "muted", True))
        items = QListWidget()
        layout.addWidget(items)

        def populate():
            items.clear()
            for file in self.library.attachments(paper_id):
                name = file.path.name if not file.managed else f"Library copy · {file.sha256[:12]}.pdf"
                state = " · ".join(value for value in ("Primary" if file.primary else "Alternate",
                                   file.index_state if file.available else "File missing", f"{file.page_count} pages") if value)
                item = QListWidgetItem(name + "\n" + state)
                item.setData(USER_ROLE, file)
                item.setToolTip(str(file.path))
                items.addItem(item)
            if items.count():
                items.setCurrentRow(0)
            else:
                items.addItem("This record has no PDF attachments.")

        def chosen():
            return items.currentItem().data(USER_ROLE) if items.currentItem() else None

        def attach():
            name, _ = QFileDialog.getOpenFileName(popup, "Attach PDF", self.import_location(), "PDF (*.pdf)")
            if name:
                self.jobs.submit("attachment", lambda c, _p: Importer(self.library).pdf(
                    Path(name), paper_id=paper_id, managed=self.copy_storage(), cancelled=c), updated,
                    lambda exc: error(self, exc))

        def reconnect():
            if file := chosen():
                name, _ = QFileDialog.getOpenFileName(popup, "Reconnect the original PDF", self.import_location(), "PDF (*.pdf)")
                if name:
                    self.jobs.submit("attachment", lambda _c, _p: Importer(self.library).reconnect(file.id, Path(name)),
                                     updated, lambda exc: error(self, exc))

        def primary():
            if file := chosen():
                self.library.set_primary(paper_id, file.id)
                updated(None)

        def index():
            if file := chosen():
                self.jobs.submit("attachment", lambda cancelled, _p: index_pdf(self.library, file.id, cancelled),
                                 updated, lambda exc: error(self, exc))

        def updated(_result):
            if popup.isVisible():
                populate()
            self.changed(paper_id)

        def open_selected():
            if file := chosen():
                if file.available:
                    popup.accept()
                    self.open_attachment(file.id)
                else:
                    self.status("Reconnect this PDF before opening it.")

        def name_copy():
            if (file := chosen()) and file.available:
                family = paper.metadata.authors[0].family if paper.metadata.authors else ""
                suggested = "_".join(part for part in (family, str(paper.metadata.year or ""), paper.title[:60]) if part)
                path, _ = save_path(popup, "Export named PDF copy", portable_name(suggested), "PDF (*.pdf)")
                if path:
                    if path.resolve() == file.path.resolve() or path.exists() and path.samefile(file.path):
                        error(popup, "Choose a different path for this copy.")
                    else:
                        self.jobs.submit("named-copy", lambda _c, _p: atomic_copy(file.path, path, expected_hash=file.sha256),
                                         lambda _: self.status("PDF copy exported."), lambda exc: error(self, exc))

        layout.addLayout(row(button("Attach PDF", attach, "primary"), button("Reconnect", reconnect),
                             button("Make primary", primary), button("Reindex text", index), None))
        layout.addLayout(row(button("Open", open_selected), button("Export named copy", name_copy),
                             button("Run local OCR", lambda: self.run_ocr(chosen().id) if chosen() else None), None))
        items.itemActivated.connect(lambda _item: open_selected())
        dialog_buttons(popup, layout, close_only=True)
        populate()
        popup.exec()

    def run_ocr(self, file_id):
        db = self.library.database
        executable = db.setting("ocr_executable", "")
        if not executable:
            self.status("Choose an installed Tesseract executable in Settings to use local OCR.")
            return
        if "import" in self.jobs.current:
            self.status("Wait for the current PDF operation to finish.")
            return
        languages = db.setting("ocr_languages", "eng")
        self.import_progress.show()
        self.cancel_import.show()
        self.status("Preparing local OCR…", 0)

        def done(count):
            self.changed()
            self.status(f"Added OCR text for {count} page{'s' if count != 1 else ''}.")

        self.jobs.submit("import", lambda cancelled, progress: ocr_pdf(
            self.library, file_id, Path(executable), languages, cancelled, progress), done,
            lambda exc: error(self, exc), progress=lambda message: self.status(message, 0), finished=self.end_import)

    def show_references(self, paper_id):
        if not (paper := self.library.get(paper_id)):
            return
        popup, layout = dialog(self, "References and citing papers", 675)
        layout.addWidget(label(paper.title, "inspectorTitle", True))
        layout.addWidget(label("Citations use the recorded source. Provider citation counts are displayed separately.", "muted", True))
        tabs = QTabWidget()
        outgoing, incoming = QListWidget(), QListWidget()
        tabs.addTab(outgoing, "References")
        tabs.addTab(incoming, "Cited by")
        layout.addWidget(tabs)

        def populate():
            for widget, reverse in ((outgoing, False), (incoming, True)):
                widget.clear()
                for entry in self.library.references(paper_id, incoming=reverse):
                    text = f"{entry['name']}\n{'Verified' if entry['verified'] else 'Needs review'} · {entry['source']}"
                    item = QListWidgetItem(text)
                    item.setData(USER_ROLE, entry)
                    widget.addItem(item)
                if not widget.count():
                    widget.addItem("No references recorded." if not reverse else "No citing papers in this library.")

        def activate(item=None):
            if not isinstance(item, QListWidgetItem):
                item = tabs.currentWidget().currentItem()
            if item and (entry := item.data(USER_ROLE)):
                if entry["related_id"]:
                    popup.accept()
                    self.open_paper(entry["related_id"])
                elif entry["target"].startswith("doi:"):
                    open_web(popup, "https://doi.org/" + entry["target"][4:])

        outgoing.itemActivated.connect(activate)
        incoming.itemActivated.connect(activate)

        def add():
            if self.add_reference(paper_id):
                populate()

        def fetch():
            if not self.library.database.setting("online", False):
                error(popup, "Enable online discovery in Settings before retrieving Crossref references.")
                return
            if not paper.metadata.doi:
                error(popup, "The paper needs a Crossref DOI.")
                return
            email = self.library.database.setting("provider_email", "")

            def collect(_c, _p):
                data = Crossref(HTTP(self.library.database, email)).lookup(paper.metadata.doi)
                for doi, title in data.references:
                    self.library.add_reference(paper_id, doi=doi, title=title, source="Crossref deposited reference", verified=True)
                return len(data.references)

            def done(count):
                if popup.isVisible():
                    populate()
                self.changed(paper_id)
                self.status(f"Crossref reported {count} DOI references.")

            self.jobs.submit("enrich-references", collect, done, lambda exc: error(self, exc))
            self.status("Requesting citation references from Crossref…")

        layout.addLayout(row(button("Open selected", activate), button("Add reference", add),
                             button("Retrieve Crossref references", fetch), None))
        dialog_buttons(popup, layout, close_only=True)
        populate()
        popup.exec()

    def add_reference(self, paper_id, initial_doi="", *, initial_source=""):
        popup, layout = dialog(self, "Record a citation", 490)
        candidate = paper_choice([p for p in self.library.papers(sort="Title") if p.id != paper_id], empty="Enter DOI instead")
        doi = line(initial_doi)
        source = line(initial_source, "Publication reference list, page, or provider")
        verified = QCheckBox("I verified this paper cites the selected reference")
        form = QFormLayout()
        form.addRow("Local paper", candidate)
        form.addRow("External DOI", doi)
        form.addRow("Source", source)
        layout.addLayout(form)
        layout.addWidget(verified)
        value = []

        def save():
            try:
                self.library.add_reference(paper_id, target_id=candidate.currentData(), doi=doi.text(),
                                           source=source.text().strip(), verified=verified.isChecked())
                self.changed(paper_id)
                value.append(True)
                popup.accept()
            except (ValueError, OSError) as exc:
                error(popup, exc)

        dialog_buttons(popup, layout, save)
        popup.exec()
        return bool(value)

    def duplicates(self, paper_id):
        self.jobs.submit("duplicates", lambda _c, _p: self.library.duplicate_candidates(paper_id),
                         partial(self.show_duplicates, paper_id), lambda exc: error(self, exc))

    def show_duplicates(self, paper_id, matches):
        paper = self.library.get(paper_id)
        if not paper or not matches:
            self.status("No likely duplicates were found.")
            return
        popup, root = dialog(self, "Review potential duplicates", 680)
        root.addWidget(label(f"Keep {paper.title}", "muted", True))
        candidates = QListWidget()
        details = label("", "muted", True)
        for other, reason in matches:
            item = QListWidgetItem(other.title + "\n" + reason)
            item.setData(USER_ROLE, other)
            candidates.addItem(item)
        root.addWidget(candidates)
        root.addWidget(details)

        def describe(item):
            if item is None:
                return
            records = []
            from paperweb.annotations import annotations
            for record in (paper, item.data(USER_ROLE)):
                pdfs = self.library.attachments(record.id)
                annotated = sum(len(annotations(self.library, file.id)) for file in pdfs)
                records.append(f"{record.title} · {record.metadata.date or record.metadata.year or 'Year unavailable'}\n"
                               f"{record.author_line or 'Authors unavailable'} · {record.metadata.doi or 'DOI unavailable'}\n"
                               f"{sum(file.file_size for file in pdfs) / 1024:.0f} KB · "
                               f"{len(pdfs)} attachments · {annotated} annotations · {record.note_count} notes · "
                               f"{len(self.library.collection_ids(record.id))} collections")
            details.setText("\n\n".join(records))

        def merge():
            if (current := candidates.currentItem()) and confirm(
                popup, "Merge records", "Merge the selected record into the retained record? Both records’ PDF attachments, annotations and notes will be kept."
            ):
                try:
                    self.library.merge(paper_id, current.data(USER_ROLE).id)
                    popup.accept()
                    self.changed(paper_id)
                except (ValueError, OSError) as exc:
                    error(popup, exc)

        candidates.currentItemChanged.connect(lambda current, _before: describe(current))
        candidates.setCurrentRow(0)
        root.addWidget(button("Merge selected record…", merge, "primary"))
        dialog_buttons(popup, root, close_only=True)
        popup.exec()

    def compare_papers(self, a, b):
        left, right = self.library.get(a), self.library.get(b)
        if not left or not right:
            return

        def collect(_c, _p):
            left_refs = {ref["target"] for ref in self.library.references(a) if ref["verified"]}
            right_refs = {ref["target"] for ref in self.library.references(b) if ref["verified"]}
            related = next((match for match in recommend(self.library, a, limit=100000) if match.paper.id == b), None)
            return left_refs & right_refs, related

        def show(value):
            references, related = value
            popup, layout = dialog(self, "Compare papers", 695)
            for paper in (left, right):
                layout.addWidget(label(paper.title, "inspectorTitle", True))
                layout.addWidget(label(" · ".join(x for x in (str(paper.metadata.year or ""), paper.author_line) if x),
                                       "muted", True))
                notes = self.library.database.setting(f"worksheet:{paper.id}", {})
                for field, data in notes.items():
                    if data.get("value"):
                        layout.addWidget(label(f"{field} · {data['value']}", "muted", True))
            layout.addWidget(divider())
            layout.addWidget(label(f"{len(references)} shared recorded references", "section"))
            for reason in related.reasons if related else ("No overlapping signals met the recommendation criteria.",):
                layout.addWidget(label(reason, "muted", True))
            dialog_buttons(popup, layout, close_only=True)
            popup.exec()

        self.jobs.submit("compare", collect, show, lambda exc: error(self, exc))

    def worksheet(self, paper_id, extracted="", file_id=None, page=None):
        if not (paper := self.library.get(paper_id)):
            return
        key = f"worksheet:{paper_id}"
        worksheet = self.library.database.setting(key, {})
        popup, layout = dialog(self, "Paper research worksheet", 580)
        layout.addWidget(label(paper.title, "muted", True))
        field = combo(WORKSHEET_FIELDS)
        note = plain("", 180)
        location = label("", "subtle", True)
        current = ""
        quote_button = button("Use selected PDF passage")
        quote_button.setVisible(bool(extracted))
        layout.addLayout(row(field, None, quote_button))
        layout.addWidget(note)
        layout.addWidget(location)

        def preserve():
            if current:
                worksheet.setdefault(current, {})["value"] = note.toPlainText()

        def switch(next_field):
            nonlocal current
            preserve()
            current = next_field
            data = worksheet.get(current, {})
            note.setPlainText(data.get("value", ""))
            location.setText(f"Source page {data['page'] + 1}" if "page" in data else "User-authored worksheet field")

        def quote():
            note.insertPlainText(extracted)
            worksheet[current] = {"value": note.toPlainText(), "page": page, "file_id": file_id}
            location.setText(f"Source page {page + 1}")

        quote_button.clicked.connect(quote)
        field.currentTextChanged.connect(switch)
        switch(field.currentText())
        dialog_buttons(popup, layout)
        if popup.exec():
            preserve()
            self.library.database.set_setting(key, worksheet)

    def author_profile(self, name, canonical_orcid=None):
        candidates = self.library.papers({"author": name}, "Year")
        matched = [(paper, author) for paper in candidates for author in paper.metadata.authors
                   if author.name.casefold() == name.casefold() and (not canonical_orcid or canonical_orcid == author.orcid)]
        popup, layout = dialog(self, "Local author profile", 600)
        layout.addWidget(label(name, "inspectorTitle"))
        if canonical_orcid:
            layout.addWidget(button(canonical_orcid, lambda: open_web(popup, "https://orcid.org/" + canonical_orcid), "quiet"))
        else:
            layout.addWidget(label("Bibliographic name matches may represent different people. ORCIDs identify resolved records.", "muted", True))
        items = QListWidget()
        for paper, author in matched:
            coauthors = [item.name for item in paper.metadata.authors if item is not author]
            info = " · ".join(x for x in (str(paper.metadata.year or ""), author.orcid, ", ".join(author.affiliations),
                                        ", ".join(coauthors)) if x)
            item = QListWidgetItem(paper.title + ("\n" + info if info else ""))
            item.setData(USER_ROLE, paper.id)
            items.addItem(item)
        layout.addWidget(items)

        def show(item):
            popup.accept()
            self.open_paper(item.data(USER_ROLE))

        items.itemActivated.connect(show)
        key = canonical_orcid or "name:" + name.casefold()
        pinned = self.library.database.setting("author_bookmarks", {})
        bookmark = button("Remove bookmark" if key in pinned else "Bookmark author")

        def toggle():
            if key in pinned:
                del pinned[key]
            else:
                pinned[key] = {"name": name, "orcid": canonical_orcid}
            self.library.database.set_setting("author_bookmarks", pinned)
            bookmark.setText("Remove bookmark" if key in pinned else "Bookmark author")

        def network():
            popup.accept()
            graph = self.graph_view
            graph.filters = {"author": name}
            if canonical_orcid:
                graph.filters["author_id"] = canonical_orcid
            graph.node_types = {"Paper", "Author", "Institution"}
            graph.edge_types |= {"Author", "Institution", "Citation"}
            graph.filters_button.setText("Filters · 1")
            graph.layout_picker.blockSignals(True)
            graph.layout_picker.setCurrentText("Author centered")
            graph.layout_picker.blockSignals(False)
            self.show_graph()

        bookmark.clicked.connect(toggle)
        layout.addLayout(row(bookmark, button("Co-author network", network),
                             button("Find author online", lambda: (popup.accept(), self.navigate("Discover"),
                                                                   self.discover_view.by_author(name))), None))
        dialog_buttons(popup, layout, close_only=True)
        popup.exec()
