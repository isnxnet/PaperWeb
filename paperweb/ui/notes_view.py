import base64
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QStringListModel, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QTextCursor, QTextDocument
from PySide6.QtWidgets import (QBoxLayout, QCompleter, QFileDialog, QInputDialog, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QSplitter, QTextBrowser, QVBoxLayout, QWidget)

from paperweb.math_render import FORMULA, math_png
from paperweb.notes import (MARKDOWN_CODE, NOTE_KINDS, WIKI_LINK, attach_image, backlinks, export_notes, get_note,
                            note_list, remove_note, resolve, save_note)
from paperweb.review import projects
from paperweb.ui.common import USER_ROLE, button, confirm, error, frame, label, open_web, row
from paperweb.ui.dialogs import combo, paper_choice


class MarkdownPreview(QTextBrowser):
    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setObjectName("preview")
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self.activate)
        self.formulas = {}

    def loadResource(self, resource_type, name: QUrl):
        if resource_type in (QTextDocument.ResourceType.ImageResource, QTextDocument.ResourceType.ImageResource.value):
            path = name.toString()
            if re.fullmatch(r"images/[a-f0-9]{64}\.(?:png|jpe?g|gif|webp)", path):
                return QImage(str(self.view.main.library.workspace.root / path))
            if path in self.formulas:
                return self.formulas[path]
        return None

    def activate(self, address):
        if address.scheme() == "paperweb":
            try:
                decoded = base64.urlsafe_b64decode(address.path().encode("ascii")).decode()
            except (ValueError, UnicodeError):
                return
            kind, target, name = resolve(self.view.main.library, decoded, self.view.note_id)
            self.view.main.follow_link(kind, target, name)
        else:
            open_web(self, address.toString())

    def set_markdown(self, text, features):
        document = self.document()
        document.setMarkdown(text, features)
        anchors = []
        block = document.begin()
        while block.isValid():
            fragment = block.begin()
            while not fragment.atEnd():
                part = fragment.fragment()
                fmt = part.charFormat()
                if fmt.isAnchor():
                    fmt.setForeground(QColor(self.view.main.colors["accent"]))
                    anchors.append((part.position(), part.length(), fmt))
                fragment += 1
            block = block.next()
        cursor = QTextCursor(document)
        for position, length, fmt in anchors:
            cursor.setPosition(position)
            cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(fmt)

    def render(self, text: str):
        def link(match):
            raw = match.group(1)
            _, _, name = raw.partition("|")
            display = (name or raw).replace("[", "\\[").replace("]", "\\]")
            url = base64.urlsafe_b64encode(raw.encode()).decode()
            return f"[{display}](paperweb:{url})"
        segments = [WIKI_LINK.sub(link, segment) if i % 2 == 0 else segment
                    for i, segment in enumerate(MARKDOWN_CODE.split(text))]
        features = (QTextDocument.MarkdownFeature.MarkdownDialectGitHub |
                    QTextDocument.MarkdownFeature.MarkdownNoHTML)
        self.set_markdown("".join(segments), features)
        if not any(FORMULA.search(segment) for segment in segments[::2]):
            self.formulas.clear()
            self.view.main.jobs.cancel("note-math")
            return
        color = self.view.main.colors["ink"]

        def typeset(cancelled, _progress):
            rendered = {}

            def replace(match):
                if cancelled() or len(rendered) >= 40:
                    return match.group(0)
                expression = match.group(1) or match.group(2)
                try:
                    payload = math_png(expression, color)
                except (ValueError, RuntimeError, RecursionError):
                    return match.group(0)
                address = "paperweb-math:" + base64.urlsafe_b64encode((expression + color).encode()).decode()
                rendered[address] = payload
                return f"![Equation]({address})"

            return "".join(FORMULA.sub(replace, segment) if i % 2 == 0 else segment
                           for i, segment in enumerate(segments)), rendered

        def use(result):
            markdown, rendered = result
            self.formulas = {address: QImage.fromData(payload) for address, payload in rendered.items()}
            self.set_markdown(markdown, features)

        self.view.main.jobs.submit("note-math", typeset, use)


class NoteEditor(QPlainTextEdit):
    request_suggestions = Signal(str)

    def __init__(self):
        super().__init__()
        self.popup = QCompleter(self)
        self.popup.setWidget(self)
        self.popup.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.names = QStringListModel(self)
        self.popup.setModel(self.names)
        self.popup.setMaxVisibleItems(9)
        self.popup.activated.connect(self.insert_suggestion)
        self.suggestions = {}
        self.cursorPositionChanged.connect(self.maybe_suggest)

    def fragment(self):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        found = re.search(r"\[\[([^][]*)$", cursor.selectedText())
        return found.group(1) if found else None

    def maybe_suggest(self):
        fragment = self.fragment()
        if fragment is None:
            self.popup.popup().hide()
        else:
            self.request_suggestions.emit(fragment)

    def offer(self, fragment, suggestions):
        self.suggestions = suggestions
        self.names.setStringList(list(suggestions))
        self.popup.setCompletionPrefix("")
        if suggestions:
            rectangle = self.cursorRect()
            rectangle.setWidth(min(390, max(240, self.popup.popup().sizeHintForColumn(0) + 25)))
            self.popup.complete(rectangle)
        else:
            self.popup.popup().hide()

    def insert_suggestion(self, selected):
        fragment = self.fragment()
        if fragment is not None and selected in self.suggestions:
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(fragment) + 2)
            cursor.insertText(self.suggestions[selected])
            self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        if self.popup.popup().isVisible() and event.key() in {
            Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
        }:
            event.ignore()
            return
        super().keyPressEvent(event)


class NotesView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.note_id = None
        self.loading = False
        self.dirty = False
        self.link_choices = []
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 15)
        root.setSpacing(13)
        header, title = frame("transparent", margins=(0, 0, 0, 0), spacing=3)
        title.addWidget(label("Research Notes", "title"))
        title.addWidget(label("Markdown notes linked to your papers and projects.", "muted"))
        root.addLayout(row(header, None, button("Export Markdown", self.export, image="export"),
                           button("New note", self.new, "primary", "plus")))
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter, 1)
        side, list_layout = frame("panel", margins=(12, 12, 12, 12))
        side.setMinimumWidth(190)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search notes…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.populate_list)
        list_layout.addWidget(self.search)
        self.notes = QListWidget()
        self.notes.setWordWrap(True)
        self.notes.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.notes.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.notes.itemClicked.connect(lambda item: self.open(item.data(USER_ROLE)) if item.data(USER_ROLE) else None)
        list_layout.addWidget(self.notes, 1)
        self.backlink_button = button("Backlinks", self.show_backlinks, "quiet")
        list_layout.addWidget(self.backlink_button)
        self.splitter.addWidget(side)
        body, main_layout = frame("surface", margins=(12, 0, 0, 0), spacing=9)
        self.editor_title = QLineEdit()
        self.editor_title.setObjectName("noteTitle")
        self.editor_title.setPlaceholderText("Note title")
        self.editor_title.textEdited.connect(self.schedule)
        main_layout.addWidget(self.editor_title)
        self.kind = combo(NOTE_KINDS, tip="Note type")
        self.paper = paper_choice([], empty="No linked paper")
        self.project = combo(["No linked project"])
        for widget in (self.kind, self.paper, self.project):
            widget.currentIndexChanged.connect(self.schedule)
        self.paper.setToolTip("Associated paper")
        self.project.setToolTip("Associated research project")
        self.paper.currentTextChanged.connect(self.paper.setToolTip)
        self.project.currentTextChanged.connect(self.project.setToolTip)
        self.link_button = button("Insert link", self.insert_link, "quiet")
        self.image_button = button("Image", self.insert_image, "quiet")
        self.remove_button = button("Remove", self.remove, "quiet")
        self.note_tools = row()
        self.note_tools.addLayout(row(self.kind, self.paper, self.project))
        self.note_tools.addLayout(row(None, self.link_button, self.image_button, self.remove_button))
        main_layout.addLayout(self.note_tools)
        self.paper.setMaximumWidth(300)
        self.project.setMaximumWidth(235)
        pane = QSplitter(Qt.Orientation.Horizontal)
        pane.setHandleWidth(1)
        self.editor = NoteEditor()
        self.editor.setPlaceholderText("Write Markdown. Type [[ to link a paper or note.")
        self.editor.setAccessibleName("Markdown editor")
        self.editor.textChanged.connect(self.schedule)
        self.editor.request_suggestions.connect(self.suggest)
        self.preview = MarkdownPreview(self)
        self.preview.setAccessibleName("Rendered Markdown preview")
        pane.addWidget(self.editor)
        pane.addWidget(self.preview)
        pane.setSizes([400, 420])
        main_layout.addWidget(pane, 1)
        self.saved = label("", "subtle")
        main_layout.addLayout(row(self.saved, None, button("Save", self.flush, "quiet", tip="Save note (Ctrl+S)")))
        self.splitter.addWidget(body)
        self.note_body = body
        body.installEventFilter(self)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([228, 860])
        self.timer = QTimer(self, interval=340, singleShot=True)
        self.timer.timeout.connect(self.flush)
        self.preview_timer = QTimer(self, interval=120, singleShot=True)
        self.preview_timer.timeout.connect(lambda: self.preview.render(self.editor.toPlainText()))
        self.refresh()
        self.set_editable(False)

    def eventFilter(self, watched, event):
        if watched is self.note_body and event.type() == QEvent.Type.Resize:
            self.note_tools.setDirection(QBoxLayout.Direction.TopToBottom if watched.width() < 835
                                         else QBoxLayout.Direction.LeftToRight)
        return super().eventFilter(watched, event)

    def refresh(self):
        self.loading = True
        paper, project = self.paper.currentData(), self.project.currentData()
        papers = self.main.library.papers(sort="Title")
        all_notes = note_list(self.main.library)
        collections = self.main.library.collections()
        self.paper.clear()
        self.paper.addItem("No linked paper", None)
        for item in papers:
            self.paper.addItem(item.title, item.id)
        self.project.clear()
        self.project.addItem("No linked project", None)
        for item in projects(self.main.library):
            self.project.addItem(item["title"], item["id"])
        self.paper.setCurrentIndex(max(0, self.paper.findData(paper)))
        self.project.setCurrentIndex(max(0, self.project.findData(project)))
        self.link_choices = [(item.title, kind, item.id) for kind, items in (("paper", papers), ("note", all_notes),
                                                                           ("collection", collections)) for item in items]
        self.link_choices.extend((name, "topic", name) for name, _ in self.main.library.tags())
        self.link_choices.extend((author, "author", author) for author in sorted(
            {item.name for paper in papers for item in paper.metadata.authors if item.name}))
        self.loading = False
        self.populate_list()

    def populate_list(self, *_):
        text = self.search.text().casefold().strip()
        self.notes.clear()
        for note in note_list(self.main.library):
            if text and text not in (note.title + "\n" + note.body).casefold():
                continue
            entry = QListWidgetItem(f"{note.title}\n{note.kind}")
            entry.setData(USER_ROLE, note.id)
            self.notes.addItem(entry)
            if note.id == self.note_id:
                self.notes.setCurrentItem(entry)
        if not self.notes.count():
            self.notes.addItem("No matching notes" if text else "No notes yet")

    def set_editable(self, enabled):
        self.editor.setReadOnly(not enabled)
        for widget in (self.editor_title, self.kind, self.paper, self.project, self.link_button,
                       self.image_button, self.remove_button, self.backlink_button):
            widget.setEnabled(enabled)

    def new(self, paper_id=None, file_id=None, page=None, project_id=None):
        if isinstance(paper_id, bool):
            paper_id = None
        if not self.flush():
            return
        content = ""
        if file_id is not None and page is not None and (paper := self.main.library.get(paper_id)):
            name = paper.title.replace("|", " ").replace("[", "").replace("]", "")
            content = f"[[page:{file_id}/{page + 1}|{name}, p. {page + 1}]]\n\n"
        kind = "Paper note" if paper_id else "Project note" if project_id else "General"
        try:
            identifier = save_note(self.main.library, "Untitled note", content, kind, paper_id=paper_id, project_id=project_id)
            self.refresh()
            self.open(identifier)
            self.editor_title.setFocus()
            self.editor_title.selectAll()
        except Exception as exc:
            error(self, exc)

    def open(self, note_id):
        if not self.flush():
            return
        note = get_note(self.main.library, note_id)
        if note is None:
            self.main.status("This note is unavailable.")
            return
        self.loading = True
        self.note_id = note.id
        self.set_editable(True)
        self.editor_title.setText(note.title)
        self.editor.setPlainText(note.body)
        self.kind.setCurrentText(note.kind)
        self.paper.setCurrentIndex(max(0, self.paper.findData(note.paper_id)))
        self.project.setCurrentIndex(max(0, self.project.findData(note.project_id)))
        self.preview.render(note.body)
        self.saved.setText("Saved")
        self.loading = False
        self.dirty = False
        self.populate_list()

    def schedule(self, *_):
        if not self.loading and self.note_id is not None:
            self.dirty = True
            self.saved.setText("Editing…")
            self.timer.start()
            self.preview_timer.start()

    def flush(self):
        self.timer.stop()
        if self.note_id is None or not self.dirty:
            return True
        try:
            save_note(self.main.library, self.editor_title.text(), self.editor.toPlainText(), self.kind.currentText(),
                      note_id=self.note_id, paper_id=self.paper.currentData(), project_id=self.project.currentData())
            self.dirty = False
            self.saved.setText("Saved")
            self.populate_list()
            return True
        except Exception as exc:
            self.saved.setText("Could not save")
            error(self, exc)
            return False

    def suggest(self, fragment):
        matches = {}
        query = fragment.casefold()
        for title, kind, identifier in self.link_choices:
            if query in title.casefold() and not (kind == "note" and identifier == self.note_id):
                clean = title.replace("[", "").replace("]", "").replace("|", " ")
                matches[f"{title} · {kind}"] = f"[[{kind}:{identifier}|{clean}]]"
                if len(matches) >= 15:
                    break
        self.editor.offer(fragment, matches)

    def insert_link(self):
        if self.note_id is not None:
            self.editor.setFocus()
            self.editor.insertPlainText("[[")
            self.suggest("")

    def insert_image(self):
        if self.note_id is not None:
            name, _ = QFileDialog.getOpenFileName(self, "Attach note image", "", "Images (*.png *.jpg *.jpeg *.webp *.gif)")
            if name:
                try:
                    path = attach_image(self.main.library, Path(name))
                    self.editor.insertPlainText(f"![{Path(name).stem.replace(']', '')}]({path})")
                except (ValueError, OSError) as exc:
                    error(self, exc)

    def remove(self):
        if self.note_id is not None and confirm(self, "Remove note", "Remove this note and its outgoing links?"):
            remove_note(self.main.library, self.note_id)
            self.note_id = None
            self.dirty = False
            self.editor_title.clear()
            self.editor.clear()
            self.preview.clear()
            self.set_editable(False)
            self.saved.clear()
            self.refresh()

    def show_backlinks(self):
        if self.note_id is not None and self.flush():
            linked = backlinks(self.main.library, "note", self.note_id)
            if not linked:
                self.main.status("No other notes link here.")
                return
            names = [f"{note.title} ({note.id})" for note in linked]
            title, ok = QInputDialog.getItem(self, "Note backlinks", "Notes referencing this note", names, editable=False)
            if ok:
                self.open(linked[names.index(title)].id)

    def find(self):
        if self.note_id is not None:
            value, ok = QInputDialog.getText(self, "Find in note", "Text")
            if ok and value:
                if not self.editor.find(value):
                    self.editor.moveCursor(QTextCursor.MoveOperation.Start)
                    if not self.editor.find(value):
                        self.main.status("No matching text in this note.")
                self.editor.setFocus()
        else:
            self.search.setFocus()

    def export(self):
        if not self.flush():
            return
        selected = QFileDialog.getExistingDirectory(self, "Export notes as Markdown")
        if selected:
            self.main.jobs.submit("export-notes", lambda _c, _p: export_notes(self.main.library, Path(selected)),
                                  lambda count: self.main.status(f"Exported {count} Markdown notes."), lambda exc: error(self, exc))
