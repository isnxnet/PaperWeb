from collections import Counter
from datetime import date
from functools import partial

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QHeaderView, QListWidget, QListWidgetItem, QMenu,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from paperweb.annotations import annotations
from paperweb.files import portable_name
from paperweb.models import SCREENING_STATUSES
from paperweb.review import (REVIEW_FIELDS, add_to_review, edit_cell, edit_source, export_matrix,
                             projects, report, review_coverage, review_rows, save_project, save_task, tasks)
from paperweb.ui.common import USER_ROLE, button, dialog, dialog_buttons, error, frame, label, row, save_path
from paperweb.ui.dialogs import combo, line, paper_choice, paper_picker, plain


BUILT_IN = ("Paper", "Year", "Screening", "Exclusion reason")


class ReviewView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.projects = []
        self.rows = []
        self.fields = []
        self.project_data = None
        self.refreshing = False
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 15)
        root.setSpacing(11)
        root.addWidget(label("Literature Review", "title"))
        root.addWidget(label("Track screening decisions, compare methods, and link observations to source pages.", "muted"))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        root.addWidget(self.tabs, 1)
        matrix, layout = frame("surface", margins=(10, 11, 10, 11), spacing=11)
        self.tabs.addTab(matrix, "Review matrix")
        self.project = QComboBox()
        self.project.setMinimumWidth(190)
        self.project.setMaximumWidth(390)
        self.project.setAccessibleName("Research project")
        self.project.currentIndexChanged.connect(self.refresh_matrix)
        self.edit_button = button("Edit project", lambda: self.project_dialog(self.project_data))
        self.add_button = button("Add papers", self.add, image="plus")
        layout.addLayout(row(self.project, self.edit_button, self.add_button, None,
                             button("New project", self.project_dialog, "primary", "plus")))
        self.question = label("", "muted", True)
        layout.addWidget(self.question)
        self.counts = label("", "subtle", True)
        layout.addWidget(self.counts)
        self.filter_text = line(placeholder="Filter review rows…")
        self.filter_text.setClearButtonEnabled(True)
        self.filter_text.setMinimumWidth(164)
        self.filter_text.textChanged.connect(self.populate)
        self.filter_status = combo(("Any screening stage", *SCREENING_STATUSES), tip="Filter by screening stage")
        self.filter_status.currentTextChanged.connect(self.populate)
        self.flow = button("Project tools")
        action_menu = QMenu(self.flow)
        action_menu.addAction("Screening flow", self.screening)
        action_menu.addAction("Explore literature coverage", self.explore)
        action_menu.addAction("New project note", lambda: main.new_note(project_id=self.project_data["id"]))
        self.flow.setMenu(action_menu)
        self.export_button = button("Export matrix", self.export, image="export")
        self.report_button = button("Research report", self.export_report)
        layout.addLayout(row(self.filter_text, self.filter_status, None, self.flow, self.export_button, self.report_button))
        self.matrix = QTableWidget()
        self.matrix.setAlternatingRowColors(True)
        self.matrix.verticalHeader().hide()
        self.matrix.setWordWrap(True)
        self.matrix.setShowGrid(False)
        self.matrix.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self.matrix.setDragDropOverwriteMode(False)
        self.matrix.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.matrix.customContextMenuRequested.connect(self.matrix_menu)
        self.matrix.itemChanged.connect(self.set_cell)
        self.matrix.cellDoubleClicked.connect(self.open_title)
        self.matrix.horizontalHeader().setSectionsMovable(True)
        self.matrix.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.matrix.horizontalHeader().sectionMoved.connect(self.reorder)
        self.matrix.verticalHeader().setDefaultSectionSize(60)
        layout.addWidget(self.matrix, 1)
        self.matrix_status = label("", "subtle")
        layout.addWidget(self.matrix_status)
        task_page, task_layout = frame("surface", margins=(10, 11, 10, 11))
        self.tabs.addTab(task_page, "Research tasks")
        self.task_filter = combo(("Open tasks", "Today", "Upcoming", "Completed", "All tasks"))
        self.task_filter.currentTextChanged.connect(self.populate_tasks)
        task_layout.addLayout(row(self.task_filter, None, button("New task", self.task_dialog, "primary", "plus")))
        self.task_table = QTableWidget(0, 4)
        self.task_table.setHorizontalHeaderLabels(["TASK", "DUE", "PRIORITY", "STATE"])
        self.task_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.task_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.task_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.task_table.cellDoubleClicked.connect(lambda *_: self.edit_task())
        self.task_table.verticalHeader().hide()
        task_layout.addWidget(self.task_table, 1)
        self.task_status = label("", "muted")
        task_layout.addLayout(row(self.task_status, None, button("Edit selected", self.edit_task),
                                  button("Toggle completion", self.toggle_task)))
        self.refresh()

    def refresh(self, project_id=None):
        identifier = project_id or self.project.currentData()
        self.projects = projects(self.main.library)
        self.project.blockSignals(True)
        self.project.clear()
        self.project.addItem("Select a project", None)
        for project in self.projects:
            self.project.addItem(project["title"], project["id"])
        self.project.setCurrentIndex(max(self.project.findData(identifier), 1 if self.projects else 0))
        self.project.blockSignals(False)
        self.refresh_matrix()
        self.populate_tasks()

    def set_empty(self, empty):
        for widget in (self.edit_button, self.add_button, self.flow, self.export_button, self.report_button,
                       self.filter_text, self.filter_status):
            widget.setEnabled(not empty)

    def refresh_matrix(self, *_):
        self.project_data = next((p for p in self.projects if p["id"] == self.project.currentData()), None)
        if not self.project_data:
            self.set_empty(True)
            self.rows, self.fields = [], []
            self.question.setText("Create a research project to start a comparison matrix.")
        else:
            self.set_empty(False)
            self.rows = review_rows(self.main.library, self.project_data["id"])
            self.fields = list(self.project_data["fields"])
            self.question.setText(self.project_data["question"] or self.project_data["description"] or "No research question recorded.")
        self.populate()

    def populate(self, *_):
        self.refreshing = True
        selected = self.project_data
        self.matrix.setSortingEnabled(False)
        self.matrix.clear()
        self.matrix.setRowCount(0)
        self.matrix.setColumnCount(len(BUILT_IN) + len(self.fields))
        self.matrix.setHorizontalHeaderLabels([*BUILT_IN, *self.fields])
        header = self.matrix.horizontalHeader()
        for index in range(header.count()):
            if (previous := header.visualIndex(index)) != index:
                header.moveSection(previous, index)
        self.matrix.setColumnWidth(0, 240)
        self.matrix.setColumnWidth(1, 58)
        widths = [self.matrix.fontMetrics().horizontalAdvance(stage) for stage in SCREENING_STATUSES]
        self.matrix.setColumnWidth(2, max(widths) + 74)
        self.matrix.setColumnWidth(3, 138)
        for index, name in enumerate(self.fields, start=len(BUILT_IN)):
            self.matrix.setColumnWidth(index, max(168, self.matrix.fontMetrics().horizontalAdvance(name) + 24))
        if selected:
            stage_counts = Counter(item["stage"] for item in self.rows)
            self.counts.setText(f"{len(self.rows)} papers · {stage_counts['Included']} included · "
                                f"{stage_counts['Excluded']} excluded · {stage_counts['Unscreened']} unscreened")
            text = self.filter_text.text().strip().casefold()
            for item in self.rows:
                values = (item["title"], str(item["year"] or ""), item["stage"], item["reason"],
                          *(item["fields"].get(field, "") for field in self.fields))
                if text and text not in " ".join(values).casefold():
                    continue
                if self.filter_status.currentIndex() and item["stage"] != self.filter_status.currentText():
                    continue
                index = self.matrix.rowCount()
                self.matrix.insertRow(index)
                for col, (field, value) in enumerate(zip([*BUILT_IN, *self.fields], values)):
                    cell = QTableWidgetItem(value)
                    cell.setData(USER_ROLE, item["paper_id"])
                    if col <= 2:
                        cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    if source := item["sources"].get(field):
                        cell.setToolTip(f"Source page {source['page'] + 1}\n{value}")
                    else:
                        cell.setToolTip(value)
                    self.matrix.setItem(index, col, cell)
                stage = combo(SCREENING_STATUSES, item["stage"], "Screening stage")
                stage.currentTextChanged.connect(partial(self.set_status, selected["id"], item["paper_id"]))
                self.matrix.setCellWidget(index, 2, stage)
        else:
            self.counts.clear()
        self.matrix.setSortingEnabled(True)
        self.matrix_status.setText(f"{self.matrix.rowCount()} rows  ·  Double-click to edit  ·  Right-click to link a source"
                                   if selected else "No project selected")
        self.refreshing = False

    def set_status(self, project_id, paper_id, value):
        edit_cell(self.main.library, project_id, paper_id, "Screening", value)
        self.refresh_matrix()

    def set_cell(self, cell):
        if self.refreshing or not self.project_data or cell.column() < 3:
            return
        field = (*BUILT_IN, *self.fields)[cell.column()]
        edit_cell(self.main.library, self.project_data["id"], cell.data(USER_ROLE), field, cell.text())
        cell.setToolTip(cell.text())
        self.rows = review_rows(self.main.library, self.project_data["id"])

    def reorder(self, logical, _old, _new):
        if self.refreshing or not self.project_data:
            return
        header = self.matrix.horizontalHeader()
        if any(header.logicalIndex(number) != number for number in range(len(BUILT_IN))):
            self.populate()
            return
        columns = [self.fields[header.logicalIndex(number) - len(BUILT_IN)]
                   for number in range(len(BUILT_IN), header.count())]
        info = self.project_data
        save_project(self.main.library, info["title"], info["question"], info["description"], columns,
                     project_id=info["id"], collections=tuple(info["collections"]))
        self.refresh(info["id"])

    def open_title(self, r, col):
        if col == 0 and (item := self.matrix.item(r, 0)):
            self.main.open_paper(item.data(USER_ROLE))

    def project_dialog(self, existing=None):
        if isinstance(existing, bool):
            existing = None
        popup, root = dialog(self, "Edit research project" if existing else "New research project", 550)
        form = QFormLayout()
        title = line(existing["title"] if existing else "")
        question = line(existing["question"] if existing else "")
        description = plain(existing["description"] if existing else "")
        fields = plain("\n".join(existing["fields"] if existing else REVIEW_FIELDS), 178)
        collections = QComboBox()
        collections.addItem("No associated collection", None)
        for collection in self.main.library.collections():
            collections.addItem(collection.title, collection.id)
        if existing and existing["collections"]:
            collections.setCurrentIndex(max(0, collections.findData(existing["collections"][0])))
        form.addRow("Title", title)
        form.addRow("Research question", question)
        form.addRow("Description and objectives", description)
        form.addRow("Associated collection", collections)
        form.addRow("Matrix columns, in order", fields)
        root.addLayout(form)
        root.addWidget(label("Each line defines a column. Removing a column hides its saved values from the matrix.", "muted", True))

        def apply():
            try:
                associated = (collections.currentData(),) if collections.currentData() else ()
                identifier = save_project(self.main.library, title.text(), question.text(), description.toPlainText(),
                                          fields.toPlainText().splitlines(), project_id=existing["id"] if existing else None,
                                          collections=associated)
                popup.accept()
                self.refresh(identifier)
            except (ValueError, OSError) as exc:
                error(popup, exc)

        dialog_buttons(popup, root, apply)
        popup.exec()

    def add(self):
        if self.project_data:
            already = {item["paper_id"] for item in self.rows}
            collection = next(iter(self.project_data["collections"]), None)
            candidates = [p for p in self.main.library.papers(sort="Title") if p.id not in already]
            if collection:
                candidates.sort(key=lambda paper: collection not in self.main.library.collection_ids(paper.id))
            if chosen := paper_picker(self, candidates, "Add papers to matrix", multiple=True):
                add_to_review(self.main.library, self.project_data["id"], chosen)
                self.refresh_matrix()

    def matrix_menu(self, position):
        from PySide6.QtWidgets import QMenu
        cell = self.matrix.itemAt(position)
        if not self.project_data or cell is None:
            return
        pid = cell.data(USER_ROLE)
        field = (*BUILT_IN, *self.fields)[cell.column()]
        details = next(item for item in self.rows if item["paper_id"] == pid)
        menu = QMenu(self)
        menu.addAction("Open paper", lambda: self.main.open_paper(pid))
        menu.addAction("New project note", lambda: self.main.new_note(pid, project_id=self.project_data["id"]))
        if cell.column() >= 4:
            menu.addAction("Set source page or annotation…", lambda: self.select_source(pid, field))
            if source := details["sources"].get(field):
                menu.addAction("Go to source", lambda: self.main.open_attachment(
                    source["file"], source["page"], annotation_id=source.get("annotation")))
        menu.exec(self.matrix.viewport().mapToGlobal(position))

    def select_source(self, paper_id, field):
        docs = self.main.library.attachments(paper_id)
        if not docs:
            self.main.status("Attach a PDF before citing a source page.")
            return
        popup, root = dialog(self, "Link a source location")
        from PySide6.QtWidgets import QSpinBox
        documents = QComboBox()
        for attachment in docs:
            documents.addItem(attachment.path.name, attachment)
        page = QSpinBox()
        page.setMinimum(1)
        loc = QComboBox()
        form = QFormLayout()
        form.addRow("PDF version", documents)
        form.addRow("Page", page)
        form.addRow("Optional annotation", loc)
        root.addLayout(form)

        def populate(*_):
            file = documents.currentData()
            page.setMaximum(file.page_count)
            loc.clear()
            loc.addItem("Page only", None)
            for item in annotations(self.main.library, file.id, page.value() - 1):
                loc.addItem(f"{item.kind} · {(item.comment or item.text)[:45]}", item.id)

        documents.currentIndexChanged.connect(populate)
        page.valueChanged.connect(populate)
        populate()
        dialog_buttons(popup, root)
        if popup.exec():
            edit_source(self.main.library, self.project_data["id"], paper_id, field,
                        file_id=documents.currentData().id, page=page.value() - 1, annotation_id=loc.currentData())
            self.refresh_matrix()

    def screening(self):
        if not self.project_data:
            return
        popup, root = dialog(self, "Recorded screening flow", 600)
        root.addWidget(label(f"{len(self.rows)} records in {self.project_data['title']}. Counts are the current screening stages.",
                             "muted", True))
        counts = Counter(item["stage"] for item in self.rows)

        def stage_card(stage):
            box, content = frame("panel", margins=(12, 8, 12, 8))
            content.addLayout(row(label(stage), None, label(str(counts[stage]), "badge")))
            return box

        for stage in SCREENING_STATUSES[:-2]:
            root.addWidget(stage_card(stage))
            arrow = label("↓", "link")
            arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
            root.addWidget(arrow)
        root.addLayout(row(*(stage_card(stage) for stage in SCREENING_STATUSES[-2:])))
        dialog_buttons(popup, root, close_only=True)
        popup.exec()

    def explore(self):
        if self.project_data:
            project_id = self.project_data["id"]
            self.main.jobs.submit("coverage", lambda _c, _p: review_coverage(self.main.library, project_id),
                                  self.show_coverage, lambda exc: error(self, exc))

    def show_coverage(self, data):
        popup, root = dialog(self, "Literature coverage within the project", 620)
        root.addWidget(label("Explore the project’s recorded tags, methods, limitations, and research questions.", "muted", True))
        lists = QTabWidget()
        for title, values in (("Topics", [f"{name} · {count} papers" for name, count in data["topics"]]),
                              ("Uncommon combinations", [f"{left} + {right} · {count} papers" for count, left, right in data["pairs"]]),
                              ("Methods", [f"{name} · {count} recorded" for name, count in data["methods"]]),
                              ("Limitations", [f"{name} · {count} recorded" for name, count in data["limits"]])):
            lines = QListWidget()
            lines.addItems(values or ["No corresponding entries in this project."])
            lists.addTab(lines, title)
        questions = QListWidget()
        for identifier, title in data["questions"]:
            item = QListWidgetItem(title)
            item.setData(USER_ROLE, identifier)
            questions.addItem(item)
        questions.itemActivated.connect(lambda item: (popup.accept(), self.main.open_note(item.data(USER_ROLE))))
        lists.addTab(questions, "Questions")
        root.addWidget(lists)
        dialog_buttons(popup, root, close_only=True)
        popup.exec()

    def export(self):
        if self.project_data:
            path, _ = save_path(self, "Export literature review matrix", portable_name(self.project_data["title"]), "CSV (*.csv)")
            if path:
                try:
                    export_matrix(path, self.project_data, self.rows)
                    self.main.status("Review matrix exported.")
                except (ValueError, OSError) as exc:
                    error(self, exc)

    def export_report(self):
        if not self.project_data:
            return
        data, style = dict(self.project_data), self.main.citation_style()
        popup, layout = dialog(self, "Research report sections")
        controls = {}
        for name in ("Publication timeline", "Topic distribution", "Citation network", "Project notes", "Annotations", "Bibliography"):
            choice = QCheckBox(name)
            choice.setChecked(name in {"Project notes", "Bibliography"})
            layout.addWidget(choice)
            controls[name] = choice
        dialog_buttons(popup, layout)
        if not popup.exec():
            return
        chosen = {name for name, choice in controls.items() if choice.isChecked()}
        path, _ = save_path(self, "Export research report", portable_name(data["title"]),
                            "Markdown (*.md);;HTML (*.html);;PDF (*.pdf)")
        if path:
            self.main.jobs.submit("report", lambda _c, _p: report(self.main.library, data, style, chosen),
                                  partial(self.write_report, path), lambda exc: error(self, exc))

    def write_report(self, path, markdown):
        try:
            if path.suffix == ".md":
                path.write_text(markdown, encoding="utf-8")
            else:
                text = QTextDocument()
                text.setMarkdown(markdown, QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                                 QTextDocument.MarkdownFeature.MarkdownNoHTML)
                if path.suffix == ".html":
                    path.write_text(text.toHtml(), encoding="utf-8")
                else:
                    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
                    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
                    printer.setOutputFileName(str(path))
                    text.print_(printer)
            self.main.status("Research report exported.")
        except OSError as exc:
            error(self, exc)

    def populate_tasks(self, *_):
        self.task_table.setRowCount(0)
        today = date.today().isoformat()
        view = self.task_filter.currentText()
        for item in tasks(self.main.library):
            if (view == "Open tasks" and item["done"] or view == "Completed" and not item["done"]
                    or view == "Today" and (item["due"] != today or item["done"])
                    or view == "Upcoming" and (item["due"] <= today or item["done"])):
                continue
            index = self.task_table.rowCount()
            self.task_table.insertRow(index)
            for col, value in enumerate((item["title"], item["due"] or "—", item["priority"],
                                         "Completed" if item["done"] else "Open")):
                cell = QTableWidgetItem(value)
                cell.setData(USER_ROLE, item)
                self.task_table.setItem(index, col, cell)
        self.task_status.setText(f"{self.task_table.rowCount()} tasks")

    def edit_task(self):
        if item := self.task_table.item(self.task_table.currentRow(), 0):
            self.task_dialog(item.data(USER_ROLE))

    def task_dialog(self, existing=None):
        if not isinstance(existing, dict):
            existing = {}
        popup, root = dialog(self, "Edit research task" if existing else "New research task", 480)
        title = line(existing.get("title", ""))
        description = plain(existing.get("description", ""))
        due = line(existing.get("due", ""), "YYYY-MM-DD")
        priority = combo(("Low", "Normal", "High"), existing.get("priority", "Normal"))
        paper = paper_choice(self.main.library.papers(sort="Title"), existing.get("paper_id"), "No related paper")
        project = QComboBox()
        project.addItem("No related project", None)
        for item in self.projects:
            project.addItem(item["title"], item["id"])
        project.setCurrentIndex(max(0, project.findData(existing.get("project_id"))))
        form = QFormLayout()
        root.addLayout(form)
        for name, field in (("Task", title), ("Description", description), ("Due date", due), ("Priority", priority),
                            ("Paper", paper), ("Project", project)):
            form.addRow(name, field)

        def apply():
            try:
                day = due.text().strip()
                if day:
                    day = date.fromisoformat(day).isoformat()
                save_task(self.main.library, title.text(), description.toPlainText(), day, priority.currentText(),
                          paper.currentData(), project.currentData(), done=bool(existing.get("done")),
                          task_id=existing.get("id"))
                popup.accept()
                self.populate_tasks()
            except ValueError as exc:
                error(popup, exc)

        dialog_buttons(popup, root, apply)
        popup.exec()

    def toggle_task(self):
        if item := self.task_table.item(self.task_table.currentRow(), 0):
            task = item.data(USER_ROLE)
            save_task(self.main.library, task["title"], task["description"], task["due"], task["priority"],
                      task["paper_id"], task["project_id"], done=not task["done"], task_id=task["id"])
            self.populate_tasks()
