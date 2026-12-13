from bisect import bisect_left, bisect_right
from collections import OrderedDict
from functools import partial
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QApplication, QFormLayout, QGraphicsScene, QGraphicsView, QListWidget, QListWidgetItem,
                               QMenu, QSpinBox, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget)

from paperweb.annotations import (ANNOTATION_TYPES, annotations, delete_annotation, export_annotations,
                                  reading_progress, save_annotation, save_progress)
from paperweb.files import portable_name, sha256
from paperweb.models import DEFAULT_ANNOTATION_COLORS
from paperweb.pdf import bounds, find_rects, inspect_pdf, page_texts, render_page, select_text
from paperweb.ui.common import (USER_ROLE, button, confirm, dialog, dialog_buttons, error, frame, label, open_web,
                                row, save_path)
from paperweb.ui.dialogs import combo, line, plain
from paperweb.ui.theme import icon


MODES = ("Continuous", "Single page", "Two pages")
ZOOMS = ("Fit width", "Fit page", "75%", "100%", "125%", "150%", "200%", "250%")


class RasterCache:
    def __init__(self, limit_mb):
        self.limit = limit_mb * 1024 * 1024
        self.content = OrderedDict()
        self.size = 0

    def get(self, key):
        if key in self.content:
            self.content.move_to_end(key)
            return self.content[key]
        return None

    def insert(self, key, raster):
        if key in self.content:
            self.size -= self.content.pop(key)[0].sizeInBytes()
        self.content[key] = raster
        self.size += raster[0].sizeInBytes()
        self.prune()

    def prune(self):
        while self.size > self.limit and len(self.content) > 1:
            self.size -= self.content.popitem(last=False)[1][0].sizeInBytes()

    def clear(self):
        self.content.clear()
        self.size = 0


class PDFCanvas(QGraphicsView):
    def __init__(self, document):
        super().__init__(QGraphicsScene(document))
        self.doc = document
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self.verticalScrollBar().valueChanged.connect(document.scrolled)
        self.horizontalScrollBar().valueChanged.connect(document.visible_soon)
        self.start = None
        self.end = None
        QShortcut(QKeySequence.StandardKey.Copy, self, activated=self.doc.copy_selection,
                  context=Qt.ShortcutContext.WidgetShortcut)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self.doc, "resize_timer"):
            self.doc.resize_timer.start()

    def drawBackground(self, painter, rect):
        doc = self.doc
        colors = doc.main.colors
        painter.fillRect(rect, QColor(colors["base"]))
        for index in doc.visible_indices(rect):
            paper = doc.rects[index]
            painter.fillRect(paper.adjusted(2, 4, 4, 5), QColor("#151622" if doc.main.theme_name == "Dark" else "#d9d9e7"))
            raster = doc.raster(index)
            if not raster:
                painter.fillRect(paper, QColor("#272b39" if doc.main.theme_name == "Dark" else "#ffffff"))
                painter.setPen(QColor(colors["muted"]))
                message = doc.page_errors.get(index, f"Rendering page {index + 1}…")
                painter.drawText(paper, Qt.AlignmentFlag.AlignCenter, message)
                continue
            image, geometry, _links = raster
            painter.drawImage(paper, image)
            for item in doc.annotation_pages.get(index, ()):
                color = QColor(item.color)
                color.setAlpha(105 if item.kind in {"Highlight", "Region"} else 235)
                for coords in item.rects:
                    area = self.view_rect(paper, geometry.view_rect(coords))
                    if item.kind in {"Underline", "Strikethrough"}:
                        y = area.bottom() if item.kind == "Underline" else area.center().y()
                        painter.setPen(QPen(color, 2))
                        painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                    elif item.kind in {"Sticky note", "Bookmark", "Comment"}:
                        painter.fillRect(QRectF(area.left(), area.top(), 11, 11), color)
                    else:
                        painter.fillRect(area, color)
                if not item.rects:
                    painter.fillRect(QRectF(paper.right() - 21, paper.top() + 11, 11, 15), color)
            if doc.selection_page == index:
                for coords in doc.selection_rects:
                    painter.fillRect(self.view_rect(paper, geometry.view_rect(coords)), QColor(68, 133, 237, 89))
            if doc.search_index >= 0:
                page, hits = doc.search_matches[doc.search_index]
                if page == index:
                    for coords in hits:
                        painter.fillRect(self.view_rect(paper, geometry.view_rect(coords)), QColor(246, 183, 65, 126))
        if self.start and self.end:
            painter.setPen(QPen(QColor(colors["blue"]), 1, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(118, 155, 255, 49))
            painter.drawRect(QRectF(self.start, self.end).normalized())

    @staticmethod
    def view_rect(paper, normalized):
        x1, y1, x2, y2 = normalized
        return QRectF(paper.left() + paper.width() * x1, paper.top() + paper.height() * y1,
                      paper.width() * (x2 - x1), paper.height() * (y2 - y1))

    def locate(self, pos):
        doc = self.doc
        for page in doc.visible_indices(QRectF(pos.x(), pos.y(), 1, 1)):
            rect, raster = doc.rects[page], doc.raster(page)
            if rect.contains(pos) and raster:
                return page, raster[1].to_page((pos.x() - rect.left()) / rect.width(),
                                               (pos.y() - rect.top()) / rect.height())
        return None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = self.mapToScene(event.position().toPoint())
            if self.locate(pos):
                self.setFocus()
                self.start, self.end = pos, None
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.end = self.mapToScene(event.position().toPoint())
            self.viewport().update()
        elif mapping := self.locate(self.mapToScene(event.position().toPoint())):
            if self.doc.link_at(*mapping):
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            else:
                self.setCursor(Qt.CursorShape.IBeamCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.start is not None:
            start, end = self.start, self.mapToScene(event.position().toPoint())
            self.start, self.end = None, None
            self.viewport().update()
            a, b = self.locate(start), self.locate(end)
            if a and b and a[0] == b[0]:
                if (end - start).manhattanLength() >= 5:
                    self.doc.pick(a[0], a[1], b[1])
                elif link := self.doc.link_at(*a):
                    if link.page is not None:
                        self.doc.go(link.page)
                    else:
                        open_web(self, link.url)
                else:
                    self.doc.clear_selection()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        self.doc.selection_menu(event.globalPos())


class ReaderDocument(QWidget):
    def __init__(self, workspace, paper, file, requested_page=None):
        super().__init__()
        self.workspace = workspace
        self.main, self.paper, self.file = workspace.main, paper, file
        self.key = ("reader", file.id)
        self.closed = False
        self.info = None
        self.rects = {}
        self.tops, self.ordered_pages = [], []
        self.render_keys = set()
        self.completed_keys = {}
        self.page_errors = {}
        self.thumb_requested = set()
        self.annotation_pages = {}
        self.search_matches, self.search_index = [], -1
        self.selection_page, self.selection_rects, self.selection_text = None, (), ""
        self.last_selection_region = ()
        self.rotation = 0
        self.offset_target = None
        self.layout_guard = False
        previous = reading_progress(self.main.library, file.id)
        self.page = min(max(0, requested_page if requested_page is not None else previous["page"]), file.page_count - 1)
        self.initial_scroll = previous["scroll"] if requested_page is None else 0.0
        self.zoom = previous["zoom"]
        self.fit_mode = self.main.library.database.setting(f"fit:{file.id}", "Fit width")
        self.mode = previous["mode"] if previous["mode"] in MODES else MODES[0]

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(3)
        tools, toolbar = frame("rail", margins=(12, 7, 12, 7), spacing=7)
        root.addWidget(tools)
        self.spin = QSpinBox()
        self.spin.setRange(1, max(1, file.page_count))
        self.spin.setValue(self.page + 1)
        self.spin.setAccessibleName("PDF page number")
        self.spin.setFixedWidth(70)
        self.spin.setKeyboardTracking(False)
        self.spin.valueChanged.connect(lambda value: self.go(value - 1))
        self.mode_control = combo(MODES, self.mode, "PDF page layout")
        self.mode_control.currentTextChanged.connect(self.set_mode)
        self.zoom_control = combo(ZOOMS, self.fit_mode if self.fit_mode != "Manual" else f"{round(self.zoom * 100)}%",
                                  "PDF zoom")
        self.zoom_control.currentTextChanged.connect(self.set_zoom)
        self.background = combo(("Paper", "Warm", "Night"),
                                self.main.library.database.setting("reader_background", "Paper"), "Reading background")
        self.background.currentTextChanged.connect(self.change_background)
        toolbar.addLayout(row(button("", lambda: self.toggle_panel(self.left_panel), "quiet",
                                     "menu", "Show or hide pages and outline"),
                              button("", lambda: self.go(self.page - (2 if self.mode == "Two pages" else 1)), "quiet",
                                     "back", "Previous page"),
                              self.spin, label(f"/ {file.page_count}", "muted"),
                              button("", lambda: self.go(self.page + (2 if self.mode == "Two pages" else 1)), "quiet",
                                     "next", "Next page"),
                              self.mode_control, self.zoom_control, self.background, None, button("Rotate", self.rotate, "quiet"),
                              button("Focus", self.main.toggle_focus, "quiet", tip="Hide navigation and side panels"),
                              button("Full screen", self.main.toggle_fullscreen, "quiet")))
        self.search_box = line(placeholder="Find in PDF…")
        self.search_box.setMinimumWidth(156)
        self.search_box.setMaximumWidth(260)
        self.search_box.setClearButtonEnabled(True)
        self.search_box.returnPressed.connect(self.run_search)
        self.match_label = label("", "muted")
        self.search_prev = button("", lambda: self.step_search(-1), "quiet", "back", tip="Previous matching passage")
        self.search_next = button("", lambda: self.step_search(1), "quiet", "next", tip="Next matching passage")
        self.search_prev.setEnabled(False)
        self.search_next.setEnabled(False)
        annot = button("Annotate", role="primary", image="edit")
        annot_menu = QMenu(annot)
        for kind in ANNOTATION_TYPES:
            annot_menu.addAction(kind, partial(self.annotate, kind))
        annot.setMenu(annot_menu)
        more = button("", role="quiet", image="more", tip="Document tools")
        menu = QMenu(more)
        menu.addAction("Export annotations…", self.export)
        menu.addAction("Export PDF text…", self.export_text)
        menu.addAction("Save selected region as PNG…", self.export_region)
        menu.addAction("New paper note", lambda: self.main.new_note(self.paper.id, self.file.id, self.page))
        menu.addAction("Run local OCR…", lambda: self.main.run_ocr(self.file.id))
        menu.addAction("Research worksheet…", lambda: self.main.worksheet(
            self.paper.id, self.selection_text, self.file.id, self.selection_page if self.selection_page is not None else self.page))
        menu.addAction("Review DOIs in selected text…", self.extract_references)
        menu.addAction("Copy page link", self.copy_page_link)
        menu.addAction("View record", lambda: self.main.record_dialog(self.paper.id))
        more.setMenu(menu)
        toolbar.addLayout(row(self.search_box, button("Find", self.run_search, image="search"), self.search_prev, self.search_next, self.match_label,
                              None, annot, button("Annotations", lambda: self.toggle_panel(self.right_panel), "quiet"), more))

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(1)
        root.addWidget(self.splitter, 1)
        self.left_panel = QTabWidget()
        self.left_panel.setMinimumWidth(110)
        self.left_panel.setMaximumWidth(300)
        self.thumbs, self.outline = QListWidget(), QListWidget()
        self.thumbs.setIconSize(QSize(70, 90))
        self.thumbs.setUniformItemSizes(True)
        self.thumbs.setSpacing(5)
        self.thumbs.itemClicked.connect(lambda item: self.go(item.data(USER_ROLE)))
        self.outline.itemClicked.connect(lambda item: self.go(item.data(USER_ROLE)) if item.data(USER_ROLE) is not None else None)
        self.left_panel.addTab(self.thumbs, "Pages")
        self.left_panel.addTab(self.outline, "Outline")
        self.splitter.addWidget(self.left_panel)
        self.canvas = PDFCanvas(self)
        self.splitter.addWidget(self.canvas)
        self.right_panel, panel = frame("inspector", margins=(10, 10, 10, 10))
        self.right_panel.setMinimumWidth(180)
        panel.addWidget(label("ANNOTATIONS", "section"))
        self.annotations_list = QListWidget()
        self.annotations_list.setWordWrap(True)
        self.annotations_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.annotations_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.annotations_list.itemClicked.connect(self.jump_to_annotation)
        self.annotations_list.itemDoubleClicked.connect(self.edit_annotation)
        self.annotations_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.annotations_list.customContextMenuRequested.connect(self.annotation_menu)
        panel.addWidget(self.annotations_list, 1)
        panel.addLayout(row(button("Bookmark page", lambda: self.annotate("Bookmark")), None))
        self.splitter.addWidget(self.right_panel)
        self.splitter.setStretchFactor(1, 1)
        widths = self.main.library.database.setting("reader_widths", [154, 760, 267])
        self.splitter.setSizes(widths)
        self.resize_timer = QTimer(self, interval=105, singleShot=True)
        self.resize_timer.timeout.connect(lambda: self.relayout(preserve=True))
        self.render_timer = QTimer(self, interval=45, singleShot=True)
        self.render_timer.timeout.connect(self.render_visible)
        self.save_timer = QTimer(self, interval=750, singleShot=True)
        self.save_timer.timeout.connect(self.save)
        self.left_panel.currentChanged.connect(self.visible_soon)
        self.thumbs.verticalScrollBar().valueChanged.connect(self.visible_soon)
        self.reload_annotations()
        self.main.jobs.submit((self.key, "open"), self.inspect_file, self.load_info, self.fail_open, priority=3)

    def inspect_file(self, _cancelled, _progress):
        if sha256(self.file.path) != self.file.sha256:
            raise ValueError("The PDF contents changed. Reconnect the original or attach the changed PDF as another version.")
        return inspect_pdf(self.file.path, structure=True)

    def fail_open(self, exc):
        self.match_label.setText("PDF unavailable")
        error(self, exc)

    def load_info(self, info):
        if self.closed:
            return
        self.info = info
        for i in range(info.pages):
            item = QListWidgetItem(str(i + 1))
            item.setData(USER_ROLE, i)
            item.setSizeHint(QSize(84, 91))
            self.thumbs.addItem(item)
        for depth, name, page in info.outline:
            item = QListWidgetItem("  " * depth + name)
            item.setData(USER_ROLE, page)
            self.outline.addItem(item)
        if not info.outline:
            self.outline.addItem("This PDF has no outline.")
        self.relayout()
        self.go(self.page, scroll=self.initial_scroll)
        if self.file.index_state == "No text":
            self.match_label.setText("No searchable text")

    def visible_indices(self, scene_rect):
        if self.mode != "Continuous":
            return [page for page, rect in self.rects.items() if rect.intersects(scene_rect)]
        left = max(0, bisect_right(self.tops, scene_rect.top()) - 1)
        right = min(len(self.tops), bisect_left(self.tops, scene_rect.bottom()) + 1)
        return [page for page in self.ordered_pages[left:right] if self.rects[page].intersects(scene_rect)]

    def relayout(self, preserve=False):
        if self.info is None or self.closed:
            return
        scroll = self.relative_scroll() if preserve else 0.0
        self.layout_guard = True
        self.canvas.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded if self.fit_mode == "Manual"
                                                 else Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box = self.canvas.viewport().size()
        count = len(self.info.sizes)
        which = (range(count) if self.mode == "Continuous" else
                 range(self.page - self.page % 2, min(count, self.page - self.page % 2 + 2)) if self.mode == "Two pages"
                 else range(self.page, self.page + 1))
        dimensions = {i: self.info.sizes[i][::-1] if self.rotation in (90, 270) else self.info.sizes[i] for i in which}
        gap = 17
        half = self.mode == "Two pages"
        available = max(90.0, (box.width() - 3 * gap - 14) / (2 if half else 1))
        pin_width = self.info.sizes[self.page][1 if self.rotation in (90, 270) else 0]
        horizontal, vertical = gap, gap
        sizes = {}
        for page, (width, height) in dimensions.items():
            if not (width > 0 and height > 0):
                width, height = 612, 792
            scale = min(available, max(600, min(990, pin_width * 1.2))) / width
            if self.fit_mode == "Fit page":
                scale = min(scale, max(120.0, box.height() - 2 * gap - 12) / height)
            elif self.fit_mode == "Manual":
                scale = self.zoom
            sizes[page] = (width * scale, height * scale)
        scene_width = (sum(width for width, _ in sizes.values()) + 3 * gap if half else
                       max((width for width, _ in sizes.values()), default=500) + 2 * gap)
        scene_width = max(scene_width, box.width() - 2)
        if half:
            horizontal = (scene_width - sum(width for width, _ in sizes.values()) - gap * (len(sizes) - 1)) / 2
        self.rects = {}
        for page, (width, height) in sizes.items():
            left = horizontal if half else (scene_width - width) / 2
            self.rects[page] = QRectF(left, vertical, width, height)
            if half:
                horizontal += width + gap
            else:
                vertical += height + gap
        scene_height = (max((h for _, h in sizes.values()), default=300) + 2 * gap if half else vertical)
        self.canvas.setSceneRect(0, 0, scene_width, max(scene_height, box.height() - 2))
        self.ordered_pages = list(self.rects)
        self.tops = [self.rects[page].top() for page in self.ordered_pages]
        self.stay_on(self.page, scroll)
        self.layout_guard = False
        self.canvas.viewport().update()
        self.visible_soon()

    def raster_key(self, page, width=None, thumbnail=False):
        if width is None:
            preferred = max(100, min(2340, self.rects[page].width() * self.canvas.devicePixelRatioF() * 1.15))
            width = round(preferred / 64) * 64
        return (str(self.file.path), self.file.sha256, page, width, 0 if thumbnail else self.rotation,
                "Paper" if thumbnail else self.background.currentText(), thumbnail)

    def raster(self, page):
        key = self.raster_key(page)
        cached = self.workspace.cache.get(key)
        if cached:
            return cached
        old = self.completed_keys.get(page)
        if old and old[4:] == key[4:]:
            return self.workspace.cache.get(old)
        return None

    def visible_soon(self, *_):
        if self.info is not None and not self.closed:
            self.render_timer.start()

    def render_visible(self):
        if self.closed or not self.isVisible():
            return
        rect = self.canvas.mapToScene(self.canvas.viewport().rect()).boundingRect()
        visible = self.visible_indices(rect.adjusted(0, -90, 0, 140))
        for page in visible:
            self.schedule_render(page, self.raster_key(page))
        if self.left_panel.isVisible() and self.left_panel.currentWidget() == self.thumbs:
            start = self.thumbs.indexAt(self.thumbs.viewport().rect().topLeft()).row()
            for page in range(max(start, 0), min(self.thumbs.count(), max(0, start) + 6)):
                if page not in self.thumb_requested:
                    self.schedule_render(page, self.raster_key(page, 88, True))

    def schedule_render(self, page, key):
        thumbnail = key[-1]
        if key in self.render_keys or (not thumbnail and page in self.page_errors):
            return
        if cached := self.workspace.cache.get(key):
            self.present_raster(page, key, cached)
            return
        self.render_keys.add(key)

        def render(_cancelled, _progress):
            return render_page(Path(key[0]), page, key[3], key[4], key[5], links=not thumbnail)

        def done(result):
            image = QImage(result.pixels, result.width, result.height, result.stride, QImage.Format.Format_RGB888).copy()
            raster = image, result.geometry, result.links
            self.workspace.cache.insert(key, raster)
            self.present_raster(page, key, raster)

        def failed(exc):
            if not thumbnail:
                self.page_errors[page] = str(exc)
                self.canvas.viewport().update()

        self.main.jobs.submit((self.key, key), render, done, failed,
                              finished=lambda: self.render_keys.discard(key), priority=0 if thumbnail else 3)

    def present_raster(self, page, key, raster):
        if self.closed:
            return
        if key[-1]:
            item = self.thumbs.item(page)
            if item:
                item.setIcon(QIcon(QPixmap.fromImage(raster[0])))
                self.thumb_requested.add(page)
        else:
            self.completed_keys[page] = key
            self.canvas.viewport().update()
            if self.offset_target and self.offset_target[0] == page:
                _, coords = self.offset_target
                self.offset_target = None
                self.center_selection(page, coords)

    def set_mode(self, mode):
        self.mode = mode
        self.relayout()
        self.save_timer.start()

    def set_zoom(self, zoom):
        self.fit_mode = "Manual" if zoom.endswith("%") else zoom
        if zoom.endswith("%"):
            self.zoom = int(zoom[:-1]) / 100
        self.relayout(preserve=True)
        self.save_timer.start()

    def change_background(self, background):
        self.main.library.database.set_setting("reader_background", background)
        self.visible_soon()
        self.canvas.viewport().update()

    def rotate(self):
        self.rotation = (self.rotation + 90) % 360
        self.page_errors.clear()
        self.relayout(preserve=True)

    def go(self, page, scroll=0.0):
        if self.closed:
            return
        self.page = min(max(page, 0), self.file.page_count - 1)
        if self.info is not None:
            if self.page not in self.rects:
                self.relayout()
            self.layout_guard = True
            self.stay_on(self.page, scroll)
            self.layout_guard = False
            self.update_page_widgets()
        self.visible_soon()
        self.save_timer.start()

    def stay_on(self, page, scroll):
        if page in self.rects:
            offset = 0 if self.mode != "Continuous" else self.rects[page].top() - 12
            content = self.canvas.verticalScrollBar()
            content.setValue(round(offset + self.rects[page].height() * max(0.0, scroll)))

    def relative_scroll(self):
        rect = self.rects.get(self.page)
        if rect is None:
            return 0.0
        origin = 0 if self.mode != "Continuous" else rect.top() - 12
        return max(0, (self.canvas.verticalScrollBar().value() - origin) / max(1, rect.height()))

    def scrolled(self, position):
        if self.info is None or self.layout_guard or self.closed:
            return
        if self.mode == "Continuous" and self.tops:
            offset = max(0, bisect_right(self.tops, position + min(60, self.canvas.viewport().height() / 3)) - 1)
            page = self.ordered_pages[offset]
            if page != self.page:
                self.page = page
                self.update_page_widgets()
        self.visible_soon()
        self.save_timer.start()

    def update_page_widgets(self):
        self.spin.blockSignals(True)
        self.spin.setValue(self.page + 1)
        self.spin.blockSignals(False)
        if self.left_panel.isVisible():
            self.thumbs.setCurrentRow(self.page)

    def link_at(self, page, point):
        raster = self.raster(page)
        if raster:
            x, y = point
            return next((link for link in raster[2] if link.rect[0] <= x <= link.rect[2]
                         and link.rect[1] <= y <= link.rect[3]), None)
        return None

    def center_selection(self, page, coords):
        self.go(page)
        raster = self.raster(page)
        if raster and coords:
            self.canvas.centerOn(PDFCanvas.view_rect(self.rects[page], raster[1].view_rect(coords[0])).center())
        elif coords:
            self.offset_target = page, coords

    def pick(self, page, start, end):
        self.main.jobs.submit((self.key, "select"), lambda _c, _p: select_text(self.file.path, page, start, end),
                              partial(self.selected, page, (bounds(start, end),)), lambda exc: error(self, exc), priority=4)

    def selected(self, page, region, selection):
        self.selection_page, self.last_selection_region = page, region
        self.selection_text, self.selection_rects = selection
        if not self.selection_rects:
            self.selection_rects = region
        self.canvas.viewport().update()
        if self.selection_text:
            self.main.status(f"{len(self.selection_text)} characters selected. Ctrl+C copies the passage.")

    def clear_selection(self):
        self.main.jobs.cancel((self.key, "select"))
        self.selection_page, self.selection_rects, self.selection_text, self.last_selection_region = None, (), "", ()
        self.canvas.viewport().update()

    def copy_selection(self):
        if self.selection_text:
            QApplication.clipboard().setText(self.selection_text)
            self.main.status("Selected PDF text copied.")

    def copy_page_link(self):
        title = self.paper.title.replace("[", "").replace("]", "").replace("|", " ")
        QApplication.clipboard().setText(f"[[page:{self.file.id}/{self.page + 1}|{title}, p. {self.page + 1}]]")
        self.main.status("PaperWeb page link copied.")

    def run_search(self):
        query = self.search_box.text().strip()
        if not query:
            self.search_matches, self.search_index = [], -1
            self.search_prev.setEnabled(False)
            self.search_next.setEnabled(False)
            self.match_label.clear()
            self.canvas.viewport().update()
            return
        self.match_label.setText("Searching…")
        library, file = self.main.library, self.file

        def collect(cancelled, _progress):
            refreshed = library.attachment(file.id)
            if refreshed and refreshed.index_state in {"Indexed", "Indexed with OCR"}:
                with library.database.connect() as db:
                    numbers = [(row["page"], row["kind"]) for row in db.execute(
                        """SELECT page,kind FROM search_docs WHERE kind IN ('pdf','ocr') AND object_id=?
                           AND instr(fold(replace(body,char(10),' ')),?) ORDER BY page""", (file.id, query.casefold()))]
            else:
                numbers = [(page, "pdf") for page in range(file.page_count)]
            matches = []
            for page, kind in numbers:
                if cancelled() or len(matches) >= 4000:
                    break
                if kind == "ocr":
                    matches.append((page, ()))
                else:
                    matches.extend((page, rects) for rects in find_rects(file.path, page, query))
            return matches[:4000]

        self.main.jobs.submit((self.key, "search"), collect, self.search_ready,
                              lambda exc: self.match_label.setText(str(exc)), priority=1)

    def search_ready(self, matches):
        self.search_matches, self.search_index = matches, -1
        self.search_prev.setEnabled(bool(matches))
        self.search_next.setEnabled(bool(matches))
        if matches:
            self.step_search(1)
        else:
            self.match_label.setText("No matches")
            self.canvas.viewport().update()

    def step_search(self, direction):
        if self.search_matches:
            self.search_index = (self.search_index + direction) % len(self.search_matches)
            page, rects = self.search_matches[self.search_index]
            self.match_label.setText(f"{self.search_index + 1} / {len(self.search_matches)}")
            self.center_selection(page, rects)
            self.canvas.viewport().update()

    def selection_menu(self, position):
        menu = QMenu(self)
        if self.selection_text:
            menu.addAction("Copy selected text", self.copy_selection)
            menu.addAction("Use in research worksheet…", lambda: self.main.worksheet(
                self.paper.id, self.selection_text, self.file.id, self.selection_page))
            menu.addAction("Review DOIs in selected text…", self.extract_references)
            for kind in ("Highlight", "Underline", "Strikethrough", "Comment"):
                menu.addAction(kind, partial(self.annotate, kind))
        if self.last_selection_region:
            menu.addAction("Highlight region", partial(self.annotate, "Region"))
            menu.addAction("Save selected region as PNG…", self.export_region)
        menu.addAction("Add sticky note", partial(self.annotate, "Sticky note"))
        menu.addAction("Bookmark this page", partial(self.annotate, "Bookmark"))
        menu.addAction("Copy page link", self.copy_page_link)
        menu.exec(position)

    def extract_references(self):
        from PySide6.QtWidgets import QInputDialog
        from paperweb.metadata import DOI, normalize_doi

        values = list(dict.fromkeys(normalize_doi(match.group()) for match in DOI.finditer(self.selection_text)))
        values = [doi for doi in values if doi and doi != self.paper.metadata.doi]
        if not values:
            self.main.status("Select a PDF passage containing a reference DOI.")
            return
        doi, selected = QInputDialog.getItem(self, "Review reference DOIs", "DOI found in the selected passage", values,
                                             editable=False)
        if selected:
            self.main.add_reference(self.paper.id, doi, initial_source=f"Selected text, PDF page {self.selection_page + 1}")

    def annotate(self, kind, existing=None):
        if kind in {"Highlight", "Underline", "Strikethrough", "Comment"} and not (existing or self.selection_text):
            self.main.status("Select text in the PDF to add this annotation.")
            return
        if kind == "Region" and not (existing or self.last_selection_region):
            self.main.status("Drag over a region in the PDF first.")
            return
        popup, root = dialog(self, kind if not existing else "Edit annotation")
        selected = existing.text if existing else self.selection_text
        if selected:
            root.addWidget(label(selected[:300] + ("…" if len(selected) > 300 else ""), "muted", True))
        colors = self.main.library.database.setting("annotation_colors", DEFAULT_ANNOTATION_COLORS)
        picker = combo([f"{meaning} ({color})" for color, meaning in colors.items()])
        preferred = existing.color if existing else self.main.library.database.setting("annotation_last_color", "#f8cc62")
        if preferred not in colors:
            picker.addItem(preferred)
            colors[preferred] = preferred
        picker.setCurrentIndex(list(colors).index(preferred))
        comment = plain(existing.comment if existing else "")
        form = QFormLayout()
        form.addRow("Color", picker)
        form.addRow("Comment", comment)
        root.addLayout(form)
        dialog_buttons(popup, root)
        if popup.exec():
            page = existing.page if existing else self.page if self.selection_page is None or kind == "Bookmark" else self.selection_page
            rects = existing.rects if existing else self.last_selection_region if kind == "Region" else (
                () if kind == "Bookmark" else self.selection_rects if kind != "Sticky note" else self.last_selection_region[:1])
            color = list(colors)[picker.currentIndex()]
            try:
                save_annotation(self.main.library, self.file.id, page, kind, rects,
                                "" if kind == "Bookmark" else selected, color, comment.toPlainText(),
                                existing.id if existing else None)
                self.main.library.database.set_setting("annotation_last_color", color)
                self.reload_annotations()
                self.clear_selection()
                self.main.status("Annotation saved.")
            except (ValueError, OSError) as exc:
                error(self, exc)

    def reload_annotations(self):
        self.annotation_pages = {}
        self.annotations_list.clear()
        for item in annotations(self.main.library, self.file.id):
            self.annotation_pages.setdefault(item.page, []).append(item)
            text = item.comment or item.text
            entry = QListWidgetItem(f"p. {item.page + 1} · {item.kind}" + (f"\n{text[:110]}" if text else ""))
            entry.setData(USER_ROLE, item)
            entry.setIcon(icon("star" if item.kind == "Bookmark" else "notes", item.color))
            entry.setToolTip(text)
            self.annotations_list.addItem(entry)
        if not self.annotations_list.count():
            self.annotations_list.addItem("Select text to annotate a passage.")
        self.canvas.viewport().update()

    def jump_to_annotation(self, item):
        if annotation := item.data(USER_ROLE):
            self.center_selection(annotation.page, annotation.rects)

    def edit_annotation(self, item):
        if annotation := item.data(USER_ROLE):
            self.annotate(annotation.kind, annotation)

    def annotation_menu(self, position):
        item = self.annotations_list.itemAt(position)
        if item is None or not (annotation := item.data(USER_ROLE)):
            return
        menu = QMenu(self)
        menu.addAction("Edit", lambda: self.edit_annotation(item))
        menu.addAction("Copy annotation link", lambda: QApplication.clipboard().setText(
            f"[[annotation:{annotation.id}|{annotation.kind}, p. {annotation.page + 1}]]"))

        def remove():
            if confirm(self, "Remove annotation", "Remove this annotation from the library?"):
                delete_annotation(self.main.library, annotation.id)
                self.reload_annotations()

        menu.addAction("Remove annotation…", remove)
        menu.exec(self.annotations_list.viewport().mapToGlobal(position))

    def set_focus_mode(self, focused):
        self.left_panel.setVisible(not focused)
        self.right_panel.setVisible(not focused)
        self.relayout(preserve=True)

    def toggle_panel(self, panel):
        panel.setVisible(not panel.isVisible())
        self.relayout(preserve=True)

    def export(self):
        path, _ = save_path(self, "Export annotations", portable_name(self.paper.title) + "-annotations",
                            "Markdown (*.md);;Text (*.txt);;JSON (*.json);;Annotated PDF copy (*.pdf)")
        if path:
            self.main.jobs.submit((self.key, "export"), lambda _c, _p: export_annotations(self.main.library, self.file.id, path),
                                  lambda _: self.main.status("Annotations exported."), lambda exc: error(self, exc))

    def export_text(self):
        path, _ = save_path(self, "Export PDF text", portable_name(self.paper.title), "Text (*.txt);;Markdown (*.md)")
        if not path:
            return

        def extract(cancelled, _progress):
            with path.open("w", encoding="utf-8") as stream:
                for first in range(0, self.file.page_count, 12):
                    if cancelled():
                        return
                    for page, text in page_texts(self.file.path, first, first + 12):
                        marker = "## " if path.suffix == ".md" else ""
                        stream.write(f"{marker}Page {page + 1}\n\n{text}\n\n")

        self.main.jobs.submit((self.key, "text"), extract, lambda _: self.main.status("PDF text exported."),
                              lambda exc: error(self, exc))

    def export_region(self):
        if not self.last_selection_region or self.selection_page not in self.rects:
            self.main.status("Drag over a region in the PDF first.")
            return
        raster = self.raster(self.selection_page)
        if raster:
            image, geometry, _ = raster
            x1, y1, x2, y2 = geometry.view_rect(self.last_selection_region[0])
            path, _ = save_path(self, "Export page region", f"{portable_name(self.paper.title)}-page-{self.selection_page + 1}",
                                "PNG image (*.png)")
            if path and not image.copy(round(x1 * image.width()), round(y1 * image.height()),
                                       max(1, round((x2 - x1) * image.width())),
                                       max(1, round((y2 - y1) * image.height()))).save(str(path)):
                error(self, "The page region could not be saved.")

    def save(self):
        if self.info and not self.closed:
            save_progress(self.main.library, self.file.id, self.page, self.relative_scroll(), self.zoom, self.mode)
            self.main.library.database.set_setting(f"fit:{self.file.id}", self.fit_mode)
            if self.left_panel.isVisible() and self.right_panel.isVisible():
                self.main.library.database.set_setting("reader_widths", self.splitter.sizes())

    def close_document(self):
        self.save()
        self.closed = True
        for key in tuple(self.main.jobs.current):
            if isinstance(key, tuple) and key[0] == self.key:
                self.main.jobs.cancel(key)
        self.save_timer.stop()
        self.resize_timer.stop()
        self.render_timer.stop()


class ReaderView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.cache = RasterCache(main.library.database.setting("cache_mb", 96))
        self.stack = QStackedWidget()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.stack)
        blank, root = frame("surface", margins=(26, 22, 26, 22))
        root.addWidget(label("Reader", "title"))
        panel, panel_layout = frame("panel")
        panel_layout.addStretch()
        title = label("Open a paper to start reading", "headline", True)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        panel_layout.addWidget(title)
        panel_layout.addLayout(row(None, button("Choose a paper", main.choose_document, "primary", "reader"), None))
        panel_layout.addStretch()
        root.addWidget(panel, 1)
        self.stack.addWidget(blank)
        self.tabs = QTabWidget()
        self.tabs.setTabsClosable(True)
        self.tabs.setMovable(True)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self.current_changed)
        plus = button("", main.choose_document, "quiet", "plus", "Open a document tab (Ctrl+T)")
        self.tabs.setCornerWidget(plus)
        self.stack.addWidget(self.tabs)

    def open(self, paper, attachment, page=None):
        for index in range(self.tabs.count()):
            document = self.tabs.widget(index)
            if document.file.id == attachment.id:
                self.tabs.setCurrentIndex(index)
                if page is not None:
                    document.go(page)
                return document
        document = ReaderDocument(self, paper, attachment, page)
        title = paper.title if len(paper.title) < 39 else paper.title[:36] + "…"
        index = self.tabs.addTab(document, title)
        self.tabs.setTabToolTip(index, paper.title)
        self.stack.setCurrentWidget(self.tabs)
        self.tabs.setCurrentIndex(index)
        return document

    def current(self):
        return self.tabs.currentWidget()

    def current_changed(self, _index):
        if current := self.current():
            current.visible_soon()

    def close_tab(self, index):
        if 0 <= index < self.tabs.count():
            document = self.tabs.widget(index)
            document.close_document()
            self.tabs.removeTab(index)
            document.deleteLater()
        if not self.tabs.count():
            self.stack.setCurrentIndex(0)

    def save_tabs(self):
        for i in range(self.tabs.count()):
            self.tabs.widget(i).save()
        self.main.library.database.set_setting("open_documents", [self.tabs.widget(i).file.id for i in range(self.tabs.count())])
        self.main.library.database.set_setting("active_document", self.current().file.id if self.current() else None)
