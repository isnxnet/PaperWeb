import argparse
import logging
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QLockFile, QTimer, Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from paperweb import __version__
from paperweb.citations import formatted
from paperweb.config import Workspace, application_root
from paperweb.demo import seed_demo
from paperweb.library import Library
from paperweb.ui.main_window import MainWindow
from paperweb.ui.common import error


log = logging.getLogger(__name__)


class Controller:
    def __init__(self, personal_root: Path, *, interactive: bool = True):
        self.personal_root = personal_root.resolve()
        # Leave earlier sample libraries intact, including any notes their readers added.
        self.demo_root = self.personal_root.with_name(self.personal_root.name + "-demo-v2")
        self.windows = {}
        self.locks = {}
        self.interactive = interactive

    def open(self, path: Path, *, demo=False):
        path = path.resolve()
        if path in self.windows:
            window = self.windows[path]
            window.showNormal() if window.isMinimized() else window.show()
            window.raise_()
            window.activateWindow()
            return window
        workspace = Workspace(path)
        try:
            workspace.prepare()
            lock = QLockFile(str(path / ".paperweb.lock"))
            lock.setStaleLockTime(0)
            if not lock.tryLock(0):
                raise ValueError("Another PaperWeb process is using this library, or the library cannot be locked.")
            library = Library(workspace)
            window = MainWindow(self, library, is_demo=demo or library.database.setting("demo_initialized", False))
            self.locks[path] = lock
            self.windows[path] = window
            window.show()
            if demo and not library.database.setting("demo_initialized", False):
                window.status("Creating the synthetic sample libraryâ€¦", 0)

                def ready(_result):
                    window.refresh_collections()
                    window.library_view.sort.setCurrentText(library.database.setting("library_sort", "Year"))
                    window.changed(1)
                    window.status("Sample library ready.")

                window.jobs.submit("seed-demo", lambda _c, _p: seed_demo(library), ready,
                                   lambda exc: error(window, exc) if self.interactive else log.error("%s", exc))
            return window
        except Exception as exc:
            log.exception("Unable to open workspace")
            if "lock" in locals() and lock.isLocked():
                lock.unlock()
            if self.interactive:
                box = QMessageBox(QMessageBox.Icon.Warning, "PaperWeb could not open the library",
                                  str(exc), QMessageBox.StandardButton.Ok)
                box.setTextFormat(Qt.TextFormat.PlainText)
                box.exec()
            return None

    def open_demo(self):
        return self.open(self.demo_root, demo=True)

    def closed(self, window):
        path = window.library.workspace.root
        self.windows.pop(path, None)
        if lock := self.locks.pop(path, None):
            lock.unlock()

    def remove_demo(self, window):
        path = window.library.workspace.root.resolve()
        if path != self.demo_root.resolve() or not window.is_demo:
            window.status("Only the separate sample workspace can be removed here.")
            return
        if not self.open(self.personal_root):
            return
        window.close()
        if path not in self.windows:
            suffix = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            target = self.demo_root.with_name(self.demo_root.name + "-removed-" + suffix)
            if target.resolve().parent == path.parent:
                try:
                    path.rename(target)
                    self.windows[self.personal_root].status("Sample workspace moved to " + str(target))
                except OSError as exc:
                    self.windows[self.personal_root].status(str(exc))


def parser():
    arguments = argparse.ArgumentParser(prog="PaperWeb", description="Native desktop research library")
    arguments.add_argument("--workspace", type=Path, default=None, help="Choose the personal library directory.")
    arguments.add_argument("--demo", action="store_true", help="Open a separate library of synthetic papers.")
    arguments.add_argument("--version", action="version", version=__version__)
    arguments.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    return arguments


def smoke_test(app, window, demo):
    if not demo:
        QTimer.singleShot(1000, window.close)
        return
    deadline = time.monotonic() + 22
    phase = "sample"

    def check():
        nonlocal phase
        try:
            if time.monotonic() > deadline:
                raise RuntimeError(f"PaperWeb smoke check timed out at {phase}.")
            if phase == "sample" and window.library.database.setting("demo_initialized", False):
                paper = window.library.get(1)
                if not paper or paper.title not in formatted([paper], "APA 7"):
                    raise RuntimeError("The reference styles or sample record could not load.")
                window.open_paper(paper.id)
                phase = "reader"
            if phase == "reader" and (document := window.reader_view.current()) and document.info and document.raster(0):
                window.show_graph()
                phase = "graph"
            if phase == "graph" and len(window.graph_view.nodes) >= 12:
                window.close()
                app.exit(0)
                return
            QTimer.singleShot(100, check)
        except Exception:
            log.exception("PaperWeb startup verification failed")
            app.exit(3)

    QTimer.singleShot(100, check)


def main(argv=None):
    options = parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("PaperWeb")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("PaperWeb")
    app.setStyle("Fusion")
    controller = Controller(options.workspace or application_root(), interactive=not options.smoke_test)
    window = controller.open_demo() if options.demo else controller.open(controller.personal_root)
    if window is None:
        return 1
    if options.smoke_test:
        smoke_test(app, window, options.demo)
    return app.exec()
