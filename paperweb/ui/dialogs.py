from dataclasses import replace

from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFormLayout, QLineEdit,
                               QListWidget, QListWidgetItem, QPlainTextEdit, QTabWidget, QTableWidget,
                               QTableWidgetItem, QWidget)

from paperweb.citations import STYLES, bibtex, formatted, missing_fields
from paperweb.metadata import normalize_arxiv, normalize_doi, normalize_orcid, parse_authors, parse_year, split_keywords, web_url
from paperweb.models import Metadata
from paperweb.ui.common import USER_ROLE, button, dialog, dialog_buttons, error, label, row


def combo(items, current="", tip=""):
    widget = QComboBox()
    widget.addItems(items)
    if current:
        widget.setCurrentText(current)
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(tip)
    return widget


def line(value="", placeholder=""):
    widget = QLineEdit(str(value) if value is not None else "")
    widget.setPlaceholderText(placeholder)
    return widget


def plain(value="", height=90):
    widget = QPlainTextEdit(value)
    widget.setFixedHeight(height)
    return widget


def paper_choice(papers, current=None, empty="Select a paper"):
    widget = QComboBox()
    if empty is not None:
        widget.addItem(empty, None)
    for paper in papers:
        widget.addItem(paper.title + (f" ({paper.metadata.year})" if paper.metadata.year else ""), paper.id)
    if current:
        widget.setCurrentIndex(max(widget.findData(current), 0))
    return widget


def color_button(color: str, parent):
    colors = [color]
    widget = button(color)

    def choose():
        picked = QColorDialog.getColor(QColor(colors[0]), parent, "Choose color")
        if picked.isValid():
            colors[0] = picked.name()
            widget.setText(colors[0])

    widget.clicked.connect(choose)
    return widget, colors


def edit_paper(parent, library, paper=None, prefill: Metadata | None = None) -> int | None:
    current = paper.metadata if paper else prefill or Metadata()
    popup, layout = dialog(parent, "Edit paper metadata" if paper else "New bibliographic record", 640)
    tabs = QTabWidget()
    layout.addWidget(tabs)
    bibliography = QWidget()
    form = QFormLayout(bibliography)
    controls = {}
    for field, name in (("title", "Title"), ("year", "Publication year"), ("date", "Publication date"),
                        ("venue", "Journal or conference"), ("publication_type", "Publication type"), ("publisher", "Publisher"),
                        ("volume", "Volume"), ("issue", "Issue"), ("pages", "Page range"), ("keywords", "Keywords")):
        value = getattr(current, field)
        controls[field] = line(", ".join(value) if field == "keywords" else value)
        form.addRow(name, controls[field])
    abstract = plain(current.abstract)
    form.addRow("Abstract", abstract)
    tabs.addTab(bibliography, "Bibliography")

    authors = QWidget()
    form = QFormLayout(authors)
    initial_names = []
    for author in current.authors:
        name = "{" + author.literal + "}" if author.literal else ", ".join(
            part for part in (author.family, author.given) if part)
        entry = " | ".join((name, author.orcid, "; ".join(author.affiliations))).rstrip(" |")
        initial_names.append(entry)
    author_text = plain("\n".join(initial_names), 110)
    author_text.setPlaceholderText("Family, Given | ORCID | Affiliation")
    form.addRow("One author per line", author_text)
    for field, name in (("doi", "DOI"), ("arxiv", "arXiv"), ("pmid", "PubMed ID"), ("url", "Official URL"),
                        ("issn", "ISSN"), ("isbn", "ISBN"), ("citation_count", "Provider citation count")):
        controls[field] = line(getattr(current, field))
        form.addRow(name, controls[field])
    key = line(paper.cite_key if paper else "", "Generated when empty")
    form.addRow("Citation key", key)
    tabs.addTab(authors, "Authors and identifiers")

    sources = QTableWidget(0, 3)
    sources.setHorizontalHeaderLabels(["Metadata field", "Source", "Confidence"])
    sources.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    sources.horizontalHeader().setStretchLastSection(True)
    for field, origin in sorted(current.provenance.items()):
        index = sources.rowCount()
        sources.insertRow(index)
        for col, value in enumerate((field.replace("_", " ").capitalize(), origin["source"], origin["confidence"])):
            sources.setItem(index, col, QTableWidgetItem(value))
    sources.resizeColumnsToContents()
    tabs.addTab(sources, "Provenance")

    custom = plain("\n".join(f"{k} = {v}" for k, v in library.custom_fields(paper.id).items()) if paper else "", 200)
    custom.setPlaceholderText("Field name = value")
    tabs.addTab(custom, "Custom fields")
    outcome = []

    def save():
        try:
            values = {field: control.text().strip() for field, control in controls.items()}
            if values["year"] and (len(values["year"]) != 4 or parse_year(values["year"]) is None):
                raise ValueError("Enter a four-digit publication year or leave it blank.")
            values["year"] = parse_year(values["year"])
            for field, normalize in (("doi", normalize_doi), ("arxiv", normalize_arxiv), ("url", web_url)):
                if values[field] and not normalize(values[field]):
                    raise ValueError(f"Enter a valid {field.upper()} or clear the field.")
                values[field] = normalize(values[field])
            if values["pmid"] and not (values["pmid"].isascii() and values["pmid"].isdigit()):
                raise ValueError("PubMed IDs contain only digits.")
            count = values["citation_count"]
            if count and (not count.isascii() or not count.isdigit() or len(count) > 10):
                raise ValueError("Enter a nonnegative citation count or clear the field.")
            values["citation_count"] = int(count) if count else None
            author_items = []
            if author_text.toPlainText() == "\n".join(initial_names):
                author_items = list(current.authors)
            else:
                for author_row in author_text.toPlainText().splitlines():
                    name, identifier, affiliation = (author_row.split("|", 2) + ["", ""])[:3]
                    orcid = normalize_orcid(identifier)
                    if identifier.strip() and not orcid:
                        raise ValueError(f"Check the ORCID for {name.strip()}.")
                    author_items.extend(replace(author, orcid=orcid, affiliations=split_keywords(affiliation))
                                        for author in parse_authors(name.strip()))
            values["authors"] = tuple(author_items)
            values["abstract"] = abstract.toPlainText().strip()
            values["keywords"] = split_keywords(values["keywords"])
            if not paper and not any(values[field] for field in ("title", "doi", "arxiv", "pmid")):
                raise ValueError("Enter a title or an identifier.")
            fields = {}
            for entry in custom.toPlainText().splitlines():
                if entry.strip():
                    name, separator, value = entry.partition("=")
                    if not separator or not name.strip():
                        raise ValueError("Enter each custom field as Name = value.")
                    fields[name.strip()] = value.strip()
            if paper:
                library.edit_metadata(paper.id, Metadata(**values, open_access=current.open_access),
                                      key=key.text().strip(), custom=fields, manual=True)
                outcome.append(paper.id)
            else:
                paper_id = library.add_record(Metadata(**values).mark("Manual", "User entered"), key=key.text().strip())
                if fields:
                    library.edit_metadata(paper_id, library.get(paper_id).metadata, custom=fields)
                outcome.append(paper_id)
            popup.accept()
        except Exception as exc:
            error(popup, exc)

    dialog_buttons(popup, layout, save)
    popup.exec()
    return outcome[0] if outcome else None


def filter_papers(parent, library, current: dict) -> dict | None:
    popup, root = dialog(parent, "Filter papers")
    form = QFormLayout()
    root.addLayout(form)
    fields = {}
    for key, title in (("author", "Author"), ("journal", "Venue"), ("topic", "Research topic"),
                       ("after", "From year"), ("before", "Through year"), ("citations", "Minimum provider citations"),
                       ("rating", "Minimum rating")):
        fields[key] = line(current.get(key, ""))
        form.addRow(title, fields[key])
    statuses = combo(["Any status", *library.reading_statuses()], current.get("status", ""))
    form.addRow("Reading status", statuses)
    collection = QComboBox()
    collection.addItem("Any collection")
    for item in library.collections():
        collection.addItem(item.title, item.id)
    collection.setCurrentIndex(max(collection.findData(current.get("collection")), 0))
    form.addRow("Collection", collection)
    output = []

    def apply():
        values = {}
        for field, control in fields.items():
            text = control.text().strip()
            if text:
                if field in {"after", "before", "citations", "rating"}:
                    if not text.isascii() or not text.isdigit() or len(text) > 9 or (field == "rating" and int(text) > 5):
                        error(popup, "Enter valid nonnegative numbers. Rating ranges from 0 to 5.")
                        return
                    text = int(text)
                values[field] = text
        if statuses.currentIndex():
            values["status"] = statuses.currentText()
        if identifier := collection.currentData():
            values["collection"] = identifier
        output.append(values)
        popup.accept()

    def reset():
        output.append({})
        popup.accept()

    root.addWidget(button("Clear filters", reset, "quiet"))
    box = dialog_buttons(popup, root, apply)
    box.button(box.StandardButton.Save).setText("Apply")
    popup.exec()
    return output[0] if output else None


def cite_dialog(parent, papers, preferred):
    popup, root = dialog(parent, "Formatted citation" if len(papers) == 1 else "Formatted bibliography", 650)
    selector = combo(STYLES, preferred, "Citation style")
    in_text = QCheckBox("In-text citation")
    root.addLayout(row(selector, in_text, None))
    gaps = [f"{paper.title} · {', '.join(missing)}" for paper in papers if (missing := missing_fields(paper))]
    if gaps:
        root.addWidget(label("Missing bibliographic fields\n" + "\n".join(gaps[:5]), "muted", True))
    text = QPlainTextEdit()
    text.setReadOnly(True)
    text.setMinimumHeight(170)
    root.addWidget(text)

    def refresh():
        try:
            text.setPlainText(formatted(papers, selector.currentText(), in_text=in_text.isChecked()))
        except (ValueError, KeyError, IndexError, OSError) as exc:
            text.setPlainText(f"Citation could not be formatted. {exc}")

    def copy(value):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(value)

    selector.currentIndexChanged.connect(refresh)
    in_text.toggled.connect(refresh)
    root.addLayout(row(button("Copy citation", lambda: copy(text.toPlainText()), "primary"),
                       button("Copy BibTeX", lambda: copy(bibtex(papers))),
                       button("Copy DOI", lambda: copy("\n".join(p.metadata.doi for p in papers if p.metadata.doi))), None))
    refresh()
    dialog_buttons(popup, root, close_only=True)
    popup.exec()


def paper_picker(parent, papers, title: str = "Choose papers", *, multiple: bool = False) -> list[int]:
    popup, root = dialog(parent, title, 540)
    search = line(placeholder="Filter by title or author")
    root.addWidget(search)
    items = QListWidget()
    if multiple:
        items.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
    for paper in papers:
        item = QListWidgetItem(paper.title + (" · " + paper.author_line if paper.author_line else ""))
        item.setData(USER_ROLE, paper.id)
        items.addItem(item)
    root.addWidget(items)
    search.textChanged.connect(lambda text: [
        items.item(i).setHidden(text.casefold() not in items.item(i).text().casefold()) for i in range(items.count())
    ])
    if not multiple:
        items.itemDoubleClicked.connect(lambda _item: popup.accept())
    dialog_buttons(popup, root).button(QDialogButtonBox.StandardButton.Save).setText("Choose")
    if popup.exec():
        return [item.data(USER_ROLE) for item in items.selectedItems()]
    return []
