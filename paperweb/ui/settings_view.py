from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFileDialog, QFormLayout, QGroupBox, QSpinBox,
                               QVBoxLayout, QWidget)

from paperweb.citations import STYLES
from paperweb.graph import LAYOUTS
from paperweb.models import DEFAULT_ANNOTATION_COLORS, READING_STATUSES
from paperweb.ui.common import button, confirm, error, frame, label, row, scrolling
from paperweb.ui.dialogs import color_button, combo, line, plain


DEFAULTS = {
    "theme": "Dark", "accent": "", "font_size": 13, "note_font_size": 14, "storage": "Reference originals",
    "import_folder": "", "recursive": True, "citation_style": "APA 7", "reader_background": "Paper",
    "graph_layout": "Force directed", "graph_limit": 70, "similarity_threshold": 0.31, "cache_mb": 96,
    "online": False, "provider_email": "", "reading_analytics": False, "backup_hours": 24,
    "ocr_executable": "", "ocr_languages": "eng",
    "reading_statuses": [], "annotation_colors": DEFAULT_ANNOTATION_COLORS,
}


def spin(minimum, maximum, value, suffix=""):
    widget = QSpinBox()
    widget.setRange(minimum, maximum)
    widget.setValue(value)
    widget.setSuffix(suffix)
    return widget


class SettingsView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 20, 24, 15)
        outer.setSpacing(10)
        outer.addLayout(row(label("Settings", "title"), None, button("Reset defaults", self.reset),
                            button("Apply changes", self.apply, "primary")))
        content, root = frame("surface", margins=(0, 0, 8, 12), spacing=12)
        outer.addWidget(scrolling(content), 1)
        state = {key: main.library.database.setting(key, value) for key, value in DEFAULTS.items()}
        self.widgets = {}

        def group(title):
            box = QGroupBox(title)
            layout = QFormLayout(box)
            layout.setContentsMargins(18, 14, 18, 12)
            layout.setVerticalSpacing(10)
            layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            root.addWidget(box)
            return layout

        def add(layout, title, name, widget):
            self.widgets[name] = widget
            layout.addRow(title, widget)

        view = group("Appearance and reading")
        add(view, "Theme", "theme", combo(("Dark", "Light"), state["theme"]))
        self.accent_button, self.accent = color_button(state["accent"] or main.colors["accent"], self)
        self.accent[0] = state["accent"]
        if not state["accent"]:
            self.accent_button.setText("Choose color")
        view.addRow("Accent color", row(self.accent_button, button("Theme default", self.reset_accent), None))
        add(view, "Interface font size", "font_size", spin(11, 20, state["font_size"], " px"))
        add(view, "Note editor font size", "note_font_size", spin(11, 24, state["note_font_size"], " px"))
        add(view, "PDF background", "reader_background", combo(("Paper", "Warm", "Night"), state["reader_background"]))
        add(view, "Citation style", "citation_style", combo(STYLES, state["citation_style"]))
        analytics = QCheckBox("Measure active reading time on this device")
        analytics.setChecked(state["reading_analytics"])
        add(view, "Reading activity", "reading_analytics", analytics)

        storage = group("Library and imports")
        storage.addRow("Current library", label(str(main.library.workspace.root), "muted", True))
        storage.addRow("Workspace", row(button("Open another library", main.choose_workspace),
                                       button("Open sample library" if not main.is_demo else "Open personal library",
                                              main.open_demo if not main.is_demo else main.open_personal), None))
        if main.is_demo:
            storage.addRow("Sample data", button("Remove sample workspace…", main.remove_demo))
        add(storage, "PDF storage", "storage", combo(("Reference originals", "Copy to library"), state["storage"]))
        location = line(state["import_folder"], "System default")
        self.widgets["import_folder"] = location
        storage.addRow("Default import folder", row(location, button("Browse", self.pick_import)))
        recursive = QCheckBox("Include subfolders")
        recursive.setChecked(state["recursive"])
        add(storage, "Folder imports", "recursive", recursive)
        storage.addRow("Watched folders", row(button("Manage folders", main.watch_folders),
                                             button("Refresh folders", main.refresh_watched), None))
        add(storage, "PDF raster cache", "cache_mb", spin(24, 512, state["cache_mb"], " MB"))
        storage.addRow("Cache management", row(button("Clear PDF and provider caches", main.clear_caches), None))
        executable = line(state["ocr_executable"], "Optional local Tesseract executable")
        self.widgets["ocr_executable"] = executable
        storage.addRow("Local OCR", row(executable, button("Browse", self.pick_ocr)))
        add(storage, "OCR languages", "ocr_languages", line(state["ocr_languages"], "eng or eng+fra"))

        graph = group("Knowledge graph")
        add(graph, "Default layout", "graph_layout", combo(LAYOUTS, state["graph_layout"]))
        add(graph, "Default maximum nodes", "graph_limit", spin(5, 500, state["graph_limit"]))
        similarity = QDoubleSpinBox()
        similarity.setRange(0.05, 1.0)
        similarity.setSingleStep(0.05)
        similarity.setValue(state["similarity_threshold"])
        add(graph, "Minimum text similarity", "similarity_threshold", similarity)

        metadata = group("Academic discovery")
        online = QCheckBox("Allow explicit searches and downloads")
        online.setChecked(state["online"])
        add(metadata, "Online discovery", "online", online)
        add(metadata, "Provider contact email", "provider_email", line(state["provider_email"], "Optional for Crossref, required for PubMed"))
        metadata.addRow("Providers", label("Crossref, arXiv, and PubMed. Requests carry your search terms and configured contact email.", "muted", True))

        organization = group("Research organization")
        add(organization, "Additional reading statuses", "reading_statuses", plain("\n".join(state["reading_statuses"]), 70))
        add(organization, "Annotation colors", "annotation_colors",
            plain("\n".join(f"{color} {meaning}" for color, meaning in state["annotation_colors"].items()), 112))
        organization.addRow("", label("Enter one status per line. For colors, use #rrggbb followed by its meaning.", "muted", True))

        backup = group("Backup and portability")
        add(backup, "Automatic backup interval", "backup_hours", spin(0, 720, state["backup_hours"], " hours"))
        backup.addRow("", label("Set the interval to 0 to disable database snapshots.", "muted", True))
        backup.addRow("Database", row(button("Back up database", main.backup_database), button("Verify integrity", main.verify_library), None))
        backup.addRow("Portable workspace", row(button("Export workspace", main.backup_workspace),
                                                button("Restore to new folder", main.restore_workspace), None))
        root.addStretch()
        self.feedback = label("", "subtle")
        outer.addWidget(self.feedback)

    def pick_import(self):
        root = QFileDialog.getExistingDirectory(self, "Default import folder", self.widgets["import_folder"].text())
        if root:
            self.widgets["import_folder"].setText(root)

    def reset_accent(self):
        self.accent[0] = ""
        self.accent_button.setText("Choose color")

    def pick_ocr(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose the local Tesseract executable", "",
                                              "Tesseract (tesseract.exe tesseract);;All files (*)")
        if name:
            self.widgets["ocr_executable"].setText(name)

    def reset(self):
        if not confirm(self, "Restore default settings", "Reset the configurable preferences shown on this page?"):
            return
        self.reset_accent()
        for key, widget in self.widgets.items():
            value = DEFAULTS[key]
            if key == "reading_statuses":
                widget.clear()
            elif key == "annotation_colors":
                widget.setPlainText("\n".join(f"{color} {meaning}" for color, meaning in value.items()))
            elif isinstance(widget, QCheckBox):
                widget.setChecked(value)
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                widget.setValue(value)
            elif hasattr(widget, "setCurrentText"):
                widget.setCurrentText(value)
            else:
                widget.setText(value)
        self.apply()

    def apply(self):
        import re
        from paperweb.database import encode

        values = {"accent": self.accent[0]}
        for key, widget in self.widgets.items():
            if key in {"reading_statuses", "annotation_colors"}:
                continue
            if isinstance(widget, QCheckBox):
                values[key] = widget.isChecked()
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                values[key] = widget.value()
            elif hasattr(widget, "currentText"):
                values[key] = widget.currentText()
            else:
                values[key] = widget.text().strip()
        if values["provider_email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["provider_email"]):
            error(self, "Enter a valid contact email or leave it empty.")
            return
        statuses = [value.strip() for value in self.widgets["reading_statuses"].toPlainText().splitlines() if value.strip()]
        if len({value.casefold() for value in [*statuses, *READING_STATUSES]}) != len(statuses) + len(READING_STATUSES):
            error(self, "Use unique names for additional reading statuses.")
            return
        # Existing records may still use a status removed from the defaults.
        with self.main.library.database.connect() as db:
            used = [row[0] for row in db.execute("SELECT DISTINCT status FROM papers")]
        values["reading_statuses"] = list(dict.fromkeys([*statuses, *(value for value in used if value not in READING_STATUSES)]))
        colors = {}
        for entry in self.widgets["annotation_colors"].toPlainText().splitlines():
            if entry.strip():
                picked = re.fullmatch(r"(#[0-9a-fA-F]{6})\s+(.+)", entry.strip())
                if not picked:
                    error(self, "Use a hexadecimal color and a meaning on each line.")
                    return
                colors[picked.group(1).lower()] = picked.group(2)
        values["annotation_colors"] = colors or DEFAULT_ANNOTATION_COLORS
        with self.main.library.database.connect(write=True) as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?,?)", ((key, encode(value)) for key, value in values.items()))
        self.main.apply_preferences()
        self.feedback.setText("Preferences saved.")
