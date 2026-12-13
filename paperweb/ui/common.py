import html
import logging
from collections.abc import Callable
from pathlib import Path
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QSize, QThreadPool, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from paperweb.metadata import web_url
from paperweb.ui.theme import icon


log = logging.getLogger(__name__)
USER_ROLE = Qt.ItemDataRole.UserRole


def label(text: str = "", role: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    widget.setWordWrap(wrap)
    return widget


class ActionButton(QPushButton):
    """Resolve named icons against the owning library's current theme."""
    glyph = ""

    def refresh_icon(self):
        if self.glyph and (colors := getattr(self.window(), "colors", None)):
            tone = "onAccent" if self.objectName() in {"primary", "splitMain", "splitMenu"} else "muted"
            self.setIcon(icon(self.glyph, colors[tone]))

    def showEvent(self, event):
        self.refresh_icon()
        super().showEvent(event)


def button(text: str, action: Callable | None = None, role: str = "", image: QIcon | str | None = None,
           tip: str = "") -> QPushButton:
    widget = ActionButton(text)
    widget.setObjectName(role)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if isinstance(image, str):
        widget.glyph = image
    elif image is not None:
        widget.setIcon(image)
    if image is not None:
        widget.setIconSize(QSize(18, 18))
        if not text:
            widget.setProperty("iconOnly", True)
            widget.setFixedWidth(36)
    if tip:
        widget.setToolTip(tip)
        widget.setAccessibleName(text or tip)
    if action:
        widget.clicked.connect(action)
    return widget


def frame(role: str, *, margins: tuple[int, int, int, int] = (16, 16, 16, 16), spacing: int = 10):
    widget = QFrame()
    widget.setObjectName(role)
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return widget, layout


def row(*widgets, spacing: int = 8) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(spacing)
    for widget in widgets:
        layout.addStretch(1) if widget is None else layout.addWidget(widget)
    return layout


def divider() -> QLabel:
    return label("", "divider")


def scrolling(widget: QWidget) -> QScrollArea:
    scroll = QScrollArea()
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setWidgetResizable(True)
    scroll.setWidget(widget)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return scroll


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())


def dialog(parent, title: str, minimum_width: int = 430):
    widget = QDialog(parent)
    widget.setWindowTitle(title)
    widget.setMinimumWidth(minimum_width)
    root = QVBoxLayout(widget)
    root.setContentsMargins(22, 19, 22, 20)
    root.setSpacing(14)
    root.addWidget(label(title, "headline"))
    return widget, root


def dialog_buttons(widget, layout, accepted=None, *, close_only: bool = False):
    standard = QDialogButtonBox.StandardButton
    box = QDialogButtonBox(standard.Close if close_only else standard.Save | standard.Cancel)
    if not close_only:
        box.button(standard.Save).setObjectName("primary")
    for control in box.buttons():
        control.setCursor(Qt.CursorShape.PointingHandCursor)
    box.rejected.connect(widget.reject)
    box.accepted.connect(accepted or widget.accept)
    layout.addWidget(box)
    return box


def error(parent, exc) -> None:
    import sqlite3

    if isinstance(exc, sqlite3.IntegrityError):
        message = "A record with that name already exists, or the selected parent is no longer available."
    elif isinstance(exc, sqlite3.Error):
        message = "PaperWeb could not complete the database operation. Check that the library is accessible."
    elif isinstance(exc, PermissionError):
        message = "PaperWeb does not have permission to access this file or folder."
    else:
        message = str(exc) or "PaperWeb could not complete the operation."
    message_box = QMessageBox(QMessageBox.Icon.Warning, "PaperWeb", message, QMessageBox.StandardButton.Ok, parent)
    message_box.setTextFormat(Qt.TextFormat.PlainText)
    message_box.exec()


def confirm(parent, title: str, text: str) -> bool:
    box = QMessageBox(QMessageBox.Icon.Question, title, text,
                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    return box.exec() == QMessageBox.StandardButton.Yes


def open_web(parent, address: str) -> None:
    if web_url(address) and confirm(parent, "Open external link", f"Open this address in your browser?\n\n{address}"):
        QDesktopServices.openUrl(QUrl(address))


def save_path(parent, title: str, default_name: str, filters: str) -> tuple[Path | None, str]:
    name, selected = QFileDialog.getSaveFileName(parent, title, default_name, filters)
    if not name:
        return None, selected
    path = Path(name)
    if not path.suffix and "(*." in selected:
        path = path.with_suffix("." + selected.split("(*.", 1)[1].split(")", 1)[0].split(" ", 1)[0])
    return path, selected


def marked_snippet(text: str) -> str:
    return html.escape(text).replace("\x01", '<span style="background-color:#ded4ff;color:#1b1732;">').replace("\x02", "</span>")


class JobSignals(QObject):
    result = Signal(object)
    failed = Signal(object)
    progress = Signal(str)
    finished = Signal()


class Job(QRunnable):
    def __init__(self, call):
        super().__init__()
        self.signals = JobSignals()
        self.cancelled = Event()
        self.call = call

    def run(self):
        try:
            if not self.cancelled.is_set():
                value = self.call(self.cancelled.is_set, self.signals.progress.emit)
                if not self.cancelled.is_set():
                    self.signals.result.emit(value)
        except Exception as exc:
            log.debug("Background operation failed", exc_info=True)
            if not self.cancelled.is_set():
                self.signals.failed.emit(exc)
        finally:
            self.signals.finished.emit()


class Jobs(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(5)
        self.active = {}
        self.current = {}

    def submit(self, key, call, done, failed=None, progress=None, finished=None, priority: int = 0):
        self.cancel(key)
        job = Job(call)
        self.current[key] = job
        self.active[id(job)] = job
        queued = Qt.ConnectionType.QueuedConnection

        def dispatch(callback, *values):
            if callback is not None and self.current.get(key) is job and not job.cancelled.is_set():
                callback(*values)

        def release():
            self.active.pop(id(job), None)
            current = self.current.get(key) is job
            if current:
                self.current.pop(key, None)
                if finished is not None:
                    finished()

        job.signals.result.connect(lambda value: dispatch(done, value), queued)
        job.signals.failed.connect(lambda exc: dispatch(failed, exc), queued)
        job.signals.progress.connect(lambda message: dispatch(progress, message), queued)
        job.signals.finished.connect(release, queued)
        self.pool.start(job, priority)
        return job

    def cancel(self, key):
        if previous := self.current.get(key):
            previous.cancelled.set()

    def stop(self):
        for job in self.active.values():
            job.cancelled.set()
        self.pool.clear()
        self.pool.waitForDone()
