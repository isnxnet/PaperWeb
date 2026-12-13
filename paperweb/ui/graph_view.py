import hashlib
import math
from functools import partial

import networkx as nx
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (QCheckBox, QDoubleSpinBox, QFormLayout, QGraphicsItem, QGraphicsPathItem,
                               QGraphicsScene, QGraphicsView, QInputDialog, QLineEdit, QMenu, QSizePolicy, QSpinBox,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from paperweb.graph import EDGE_COLORS, LAYOUTS, NODE_COLORS, build_graph, citation_metrics, positions
from paperweb.ui.common import (button, clear_layout, dialog, dialog_buttons, divider, error, frame,
                                label, row, save_path, scrolling)
from paperweb.ui.dialogs import combo, filter_papers
from paperweb.ui.theme import icon


class NodeItem(QGraphicsItem):
    def __init__(self, view, uid, data, radius):
        super().__init__()
        self.view, self.uid, self.data, self.radius = view, uid, data, radius
        self.edges = []
        self.highlighted = False
        self.hovered = False
        self.pinned = uid in view.pins
        self.label_font = QFont(self.view.main.font().family(), 10)
        metrics = QFontMetricsF(self.label_font)
        self.caption = metrics.elidedText(data["label"], Qt.TextElideMode.ElideRight, 188)
        width = metrics.horizontalAdvance(self.caption) + 12
        self.label_rect = QRectF(-width / 2, radius + 5, width, metrics.height() + 4)
        self.setZValue(3)
        self.setAcceptHoverEvents(True)
        self.setFlags(self.GraphicsItemFlag.ItemIsMovable | self.GraphicsItemFlag.ItemIsSelectable |
                      self.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(data["label"] + ("\n" + data["summary"] if data.get("summary") else ""))

    def boundingRect(self):
        extent = self.radius + 9
        return QRectF(-extent, -extent, 2 * extent, 2 * extent).united(self.label_rect)

    def place_label(self, occupied):
        """Try several near-node positions without moving pinned or saved nodes."""
        gap = self.radius + 5
        width, height = self.label_rect.width(), self.label_rect.height()
        candidates = ((-width / 2, gap), (-width / 2, -gap - height),
                      (gap, -height / 2), (-gap - width, -height / 2),
                      (0, gap), (-width, gap), (0, -gap - height), (-width, -gap - height))
        for x, y in candidates:
            rect = QRectF(x, y, width, height)
            scene_rect = rect.translated(self.pos())
            if not any(scene_rect.intersects(other) for other in occupied):
                self.prepareGeometryChange()
                self.label_rect = rect
                break
        occupied.append(self.label_rect.translated(self.pos()).adjusted(-2, -2, 2, 2))

    def shape(self):
        path = QPainterPath()
        path.addEllipse(QPointF(0, 0), self.radius + 5, self.radius + 5)
        return path

    def paint(self, painter, option, widget=None):
        colors = self.view.main.colors
        color = QColor(self.data["color"])
        selected = self.isSelected() or self.highlighted
        if selected or self.hovered:
            halo = QColor(color)
            halo.setAlpha(36)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(halo)
            painter.drawEllipse(QPointF(), self.radius + 8, self.radius + 8)
        painter.setPen(QPen(QColor(colors["ink"]) if selected else color, 1.5 if selected else 1.1))
        fill = QColor(color)
        fill.setAlpha(185 if self.data["kind"] == "Paper" or selected else 122)
        painter.setBrush(fill)
        if self.data["kind"] == "Note":
            painter.drawRoundedRect(QRectF(-self.radius, -self.radius, 2 * self.radius, 2 * self.radius), 3, 3)
        else:
            painter.drawEllipse(QPointF(), self.radius, self.radius)
        if self.pinned:
            painter.setBrush(QColor(colors["ink"]))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(self.radius * 0.62, -self.radius * 0.72), 2.6, 2.6)
        if self.view.labels or selected or self.hovered:
            painter.setFont(self.label_font)
            rect = self.label_rect
            background = QColor(colors["graph"])
            background.setAlpha(235)
            painter.setBrush(background)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 3, 3)
            painter.setPen(QColor(colors["ink"] if selected else colors["muted"]))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self.caption)

    def itemChange(self, change, value):
        if change == self.GraphicsItemChange.ItemPositionChange and getattr(self, "pinned", False) and self.scene():
            return self.pos()
        if change == self.GraphicsItemChange.ItemPositionHasChanged:
            for edge in self.edges:
                edge.update_path()
        return super().itemChange(change, value)

    def hoverEnterEvent(self, event):
        self.hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event):
        self.hovered = False
        self.update()
        super().hoverLeaveEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.view.activate(self.uid)
        event.accept()

    def contextMenuEvent(self, event):
        self.view.node_menu(self.uid, event.screenPos())
        event.accept()


class EdgeItem(QGraphicsPathItem):
    def __init__(self, a, b, data, bend):
        super().__init__()
        self.a, self.b, self.data, self.bend = a, b, data, bend
        kind = data["kind"]
        self.directed = kind in {"Citation", "Unverified reference"}
        color = QColor(EDGE_COLORS[kind])
        color.setAlpha(220 if kind == "Citation" else 150 if kind in {"Note", "Topic", "Manual"} else 120)
        self.setPen(QPen(color, 1.65 if kind in {"Citation", "Manual"} else 1.15,
                         Qt.PenStyle.DashLine if kind in {"Similarity", "Unverified reference", "Shared references"} else
                         Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        self.setToolTip(f"{kind} · {data['source']}" + (f"\n{data['description']}" if data.get("description") else ""))
        a.edges.append(self)
        b.edges.append(self)
        self.update_path()

    def update_path(self):
        a, b = self.a.pos(), self.b.pos()
        dx, dy = b.x() - a.x(), b.y() - a.y()
        length = math.hypot(dx, dy)
        if length < 1:
            self.setPath(QPainterPath())
            return
        unit = QPointF(dx / length, dy / length)
        normal = QPointF(-unit.y(), unit.x())
        start, end = a + unit * (self.a.radius + 1), b - unit * (self.b.radius + 2)
        path = QPainterPath(start)
        middle = (start + end) / 2 + normal * self.bend
        path.quadTo(middle, end)
        if self.directed:
            vector = end - middle
            distance = math.hypot(vector.x(), vector.y()) or 1
            along = vector / distance
            side = QPointF(-along.y(), along.x())
            path.moveTo(end - along * 9 + side * 4)
            path.lineTo(end)
            path.lineTo(end - along * 9 - side * 4)
        self.setPath(path)


class GraphCanvas(QGraphicsView):
    def __init__(self, view):
        super().__init__(QGraphicsScene(view))
        self.owner = view
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setObjectName("graphCanvas")
        self.pan_position = None

    def wheelEvent(self, event):
        factor = 1.16 if event.angleDelta().y() > 0 else 1 / 1.16
        if 0.11 <= self.transform().m11() * factor <= 4.5:
            self.scale(factor, factor)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan_position = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.pan_position is not None:
            delta = event.position() - self.pan_position
            self.pan_position = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(delta.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.pan_position = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def drawBackground(self, painter, rect):
        colors = self.owner.main.colors
        painter.fillRect(rect, QColor(colors["graph"]))
        color = QColor(colors["line"])
        color.setAlpha(135)
        painter.setPen(QPen(color, 0))
        step = 28 if self.transform().m11() > 0.37 else 56
        left, top = math.floor(rect.left() / step) * step, math.floor(rect.top() / step) * step
        dot_x = range(left, math.ceil(rect.right()), step)
        dot_y = range(top, math.ceil(rect.bottom()), step)
        painter.drawPoints([QPointF(x, y) for x in dot_x for y in dot_y])


class GraphView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.graph = nx.MultiDiGraph()
        self.nodes = {}
        self.pins = {}
        self.hidden = set()
        self.focus_id, self.depth = None, 0
        self.filters = {}
        self.node_types = {"Paper", "Topic", "Note"}
        self.edge_types = {"Citation", "Unverified reference", "Manual", "Topic", "Note", "Similarity", "Author",
                           "Collection", "Institution", "Journal"}
        self.limit = main.library.database.setting("graph_limit", 70)
        self.threshold = main.library.database.setting("similarity_threshold", 0.31)
        self.labels, self.edges = True, True
        self.size, self.metric, self.color_by = 100, "Local degree", "Node type"
        self.selected = None
        self.saved_positions = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        self.splitter.setChildrenCollapsible(False)
        outer.addWidget(self.splitter)
        workspace, layout = frame("surface", margins=(24, 20, 24, 15), spacing=14)
        self.splitter.addWidget(workspace)

        header, title = frame("transparent", margins=(0, 0, 0, 0), spacing=3)
        title.addWidget(label("Knowledge Graph", "title"))
        title.addWidget(label("Explore how papers, topics, and notes connect in your library.", "muted"))
        layout.addLayout(row(header, None, button("Export", self.export, image="export"), button("Full screen", main.toggle_fullscreen)))
        self.layout_picker = combo(LAYOUTS, main.library.database.setting("graph_layout", "Force directed"), "Graph layout")
        self.layout_picker.currentTextChanged.connect(self.refresh)
        self.search = QLineEdit()
        self.search.setMinimumWidth(140)
        self.search.setMaximumWidth(230)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Find a node…")
        self.search.setAccessibleName("Find graph node")
        self.search.textChanged.connect(self.highlight)
        self.search.returnPressed.connect(self.first_match)
        self.filters_button = button("Filters", self.change_filters, "", "filter")
        options = button("Display", self.options, image="settings")
        layout.addLayout(row(self.layout_picker, self.filters_button, options, None, self.search))
        self.canvas = GraphCanvas(self)
        self.canvas.scene().selectionChanged.connect(self.on_selection)
        layout.addWidget(self.canvas, 1)
        self.summary = label("", "muted")
        pan = button("Pan", lambda enabled: self.canvas.setDragMode(
            QGraphicsView.DragMode.ScrollHandDrag if enabled else QGraphicsView.DragMode.RubberBandDrag), "quiet",
            tip="Drag the background to pan. Turn off Pan to drag a selection box.")
        pan.setCheckable(True)
        layout.addLayout(row(self.summary, None, pan, button("Fit view", self.fit, "quiet"),
                             button("Reset layout", self.reset_layout, "quiet")))
        self.legend = label("", "subtle", True)
        self.legend.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.legend)

        self.inspector, panel = frame("inspector", margins=(16, 17, 16, 15), spacing=12)
        self.inspector.setMinimumWidth(225)
        self.splitter.addWidget(self.inspector)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setSizes([760, 276])
        panel.addWidget(label("NETWORK DETAILS", "section"))
        content, self.detail = frame("transparent", margins=(0, 1, 4, 0), spacing=10)
        details = scrolling(content)
        details.setObjectName("detailsScroll")
        panel.addWidget(details, 1)
        bottom = button("Saved layouts", role="quiet")
        menu = QMenu(bottom)
        menu.addAction("Save current layout…", self.save_layout)
        menu.addAction("Open saved layout…", self.load_layout)
        menu.addAction("Citation metrics…", self.metrics)
        bottom.setMenu(menu)
        panel.addLayout(row(bottom, None))
        self.show_node(None)

    def focus(self, paper_id):
        self.focus_id, self.depth = paper_id, 1 if paper_id else 0
        self.hidden.clear()
        self.selected = f"paper:{paper_id}" if paper_id else None
        self.refresh()

    def refresh(self, *_):
        config = {"filters": {"view": "All papers", **self.filters}, "node_types": set(self.node_types),
                  "edge_types": set(self.edge_types), "limit": self.limit, "threshold": self.threshold,
                  "focus": self.focus_id, "depth": self.depth}
        method, pinned, hidden = self.layout_picker.currentText(), dict(self.pins), set(self.hidden)
        library = self.main.library
        self.summary.setText("Building the graph…")

        def collect(_cancelled, _progress):
            graph = build_graph(library, **config)
            graph.remove_nodes_from(hidden)
            return graph, positions(graph, method, pinned)

        self.main.jobs.submit("graph", collect, self.populate, lambda exc: self.summary.setText(str(exc)))

    def populate(self, data):
        self.graph, coords = data
        scene = self.canvas.scene()
        scene.blockSignals(True)
        self.nodes.clear()
        scene.clear()
        if self.saved_positions is not None:
            coords.update({uid: point for uid, point in self.saved_positions.items() if uid in coords})
            self.saved_positions = None
        for uid, point in coords.items():
            info = dict(self.graph.nodes[uid])
            if self.color_by == "Primary topic" and info["kind"] == "Paper" and info.get("topic"):
                shades = ["#a99bff", "#72bfdc", "#edab78", "#8dd6ac", "#dc97b6"]
                key = hashlib.sha256(info["topic"].encode()).digest()[0] % len(shades)
                info["color"] = shades[key]
            if self.metric == "Provider citations":
                weight = math.log1p(info.get("citations", 0))
            elif self.metric == "Rating":
                weight = info.get("rating", 0) * 0.70
            elif self.metric == "Publication year":
                weight = max(0, min(8, (info.get("year", 0) - 2000) / 4))
            else:
                weight = math.sqrt(self.graph.degree(uid))
            radius = (10 if info["kind"] == "Paper" else 8) + min(10, weight * 1.4)
            node = NodeItem(self, uid, info, radius * self.size / 100)
            node.setPos(*point)
            scene.addItem(node)
            self.nodes[uid] = node
        if self.labels:
            occupied = [QRectF(n.x() - n.radius - 3, n.y() - n.radius - 3, 2 * n.radius + 6, 2 * n.radius + 6)
                        for n in self.nodes.values()]
            for node in self.nodes.values():
                node.place_label(occupied)
        counts = {}
        for a, b, info in self.graph.edges(data=True):
            endpoints = tuple(sorted((a, b)))
            number = counts.get(endpoints, 0)
            counts[endpoints] = number + 1
            bend = ((number + 1) // 2) * (15 if number % 2 else -15)
            edge = EdgeItem(self.nodes[a], self.nodes[b], info, bend)
            edge.setVisible(self.edges)
            scene.addItem(edge)
        if not self.nodes:
            message = scene.addSimpleText("Import papers or change the graph filters.")
            message.setFont(QFont(self.main.font().family(), 15))
            message.setBrush(QColor(self.main.colors["muted"]))
        bounds = scene.itemsBoundingRect().adjusted(-28, -28, 28, 28)
        scene.setSceneRect(bounds.adjusted(-340, -260, 340, 260))
        if self.selected in self.nodes:
            self.nodes[self.selected].setSelected(True)
        scene.blockSignals(False)
        self.fit()
        self.highlight(self.search.text())
        info = f"{len(self.nodes)} nodes · {self.graph.number_of_edges()} relationships"
        if self.focus_id:
            info += f" · Focused neighborhood ({self.depth} step{'s' if self.depth != 1 else ''})"
        self.summary.setText(info)
        legend = [f'<span style="color:{color}">●</span> {kind}' for kind, color in NODE_COLORS.items()
                  if any(n.data["kind"] == kind for n in self.nodes.values())]
        if self.graph.number_of_edges():
            legend.extend(('→ verified citation', '┄ similarity or unverified'))
        if self.color_by == "Primary topic":
            legend.append("Paper colors follow primary topics")
        self.legend.setText(" &nbsp; ".join(legend))
        self.show_node(self.selected if self.selected in self.nodes else None)

    def fit(self):
        scene = self.canvas.scene()
        if scene.items():
            self.canvas.resetTransform()
            bounds = scene.itemsBoundingRect().adjusted(-40, -34, 40, 34)
            self.canvas.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)
            if self.canvas.transform().m11() > 1.45:
                factor = 1.45 / self.canvas.transform().m11()
                self.canvas.scale(factor, factor)
                self.canvas.centerOn(bounds.center())

    def reset_layout(self):
        self.pins.clear()
        self.hidden.clear()
        self.focus_id, self.depth = None, 0
        self.refresh()

    def highlight(self, text):
        fragment = text.strip().casefold()
        for node in self.nodes.values():
            node.highlighted = bool(fragment and fragment in (node.data["label"] + " " + node.data.get("summary", "")).casefold())
            node.update()

    def first_match(self):
        for node in self.nodes.values():
            if node.highlighted:
                self.canvas.scene().clearSelection()
                node.setSelected(True)
                self.canvas.centerOn(node)
                return

    def change_filters(self):
        picked = filter_papers(self, self.main.library, self.filters)
        if picked is not None:
            self.filters = picked
            self.filters_button.setText(f"Filters · {len(picked)}" if picked else "Filters")
            self.refresh()

    def options(self):
        popup, root = dialog(self, "Graph display", 530)
        nodes, edges = {}, {}
        for categories, current, controls, title in ((NODE_COLORS, self.node_types, nodes, "Nodes"),
                                                     (EDGE_COLORS, self.edge_types, edges, "Relationships")):
            root.addWidget(label(title.upper(), "section"))
            for i, kind in enumerate(categories):
                if i % 3 == 0:
                    strip = row()
                    root.addLayout(strip)
                select = QCheckBox(kind)
                select.setChecked(kind in current)
                strip.addWidget(select)
                controls[kind] = select
        form = QFormLayout()
        maximum = QSpinBox()
        maximum.setRange(5, 500)
        maximum.setValue(self.limit)
        similarity = QDoubleSpinBox()
        similarity.setRange(0.05, 1.0)
        similarity.setSingleStep(0.05)
        similarity.setValue(self.threshold)
        metric = combo(("Local degree", "Provider citations", "Rating", "Publication year"), self.metric)
        colors = combo(("Node type", "Primary topic"), self.color_by)
        size = QSpinBox()
        size.setRange(50, 180)
        size.setSuffix("%")
        size.setValue(self.size)
        labels, lines = QCheckBox("Show labels"), QCheckBox("Show relationships")
        labels.setChecked(self.labels)
        lines.setChecked(self.edges)
        form.addRow("Maximum nodes", maximum)
        form.addRow("Minimum text similarity", similarity)
        form.addRow("Node size represents", metric)
        form.addRow("Paper color represents", colors)
        form.addRow("Node scale", size)
        root.addLayout(form)
        root.addLayout(row(labels, lines, None))
        dialog_buttons(popup, root)
        if popup.exec():
            self.node_types = {kind for kind, c in nodes.items() if c.isChecked()}
            self.edge_types = {kind for kind, c in edges.items() if c.isChecked()}
            self.limit, self.threshold = maximum.value(), similarity.value()
            self.labels, self.edges = labels.isChecked(), lines.isChecked()
            self.metric, self.size = metric.currentText(), size.value()
            self.color_by = colors.currentText()
            self.refresh()

    def on_selection(self):
        selected = [item for item in self.canvas.scene().selectedItems() if isinstance(item, NodeItem)]
        self.selected = selected[0].uid if selected else None
        self.show_node(self.selected, len(selected))

    def show_node(self, uid, selection=1):
        clear_layout(self.detail)
        if uid is None:
            self.detail.addWidget(label("Select a node to inspect its relationships.", "muted", True))
            if self.focus_id:
                self.detail.addWidget(button("Show all papers", lambda: self.focus(None)))
            self.detail.addStretch()
            return
        data = self.graph.nodes[uid]
        if selection > 1:
            self.detail.addWidget(label(f"{selection} nodes selected", "section"))
        self.detail.addWidget(label(data["kind"].upper(), "section"))
        self.detail.addWidget(label(data["label"], "inspectorTitle", True))
        if data.get("summary"):
            self.detail.addWidget(label(data["summary"], "muted", True))
        if data["kind"] in {"Paper", "Note", "Collection", "Topic", "Author", "Journal", "Institution"}:
            name = "Open paper" if data["kind"] == "Paper" else "Open note" if data["kind"] == "Note" else "Browse related papers"
            self.detail.addWidget(button(name, lambda: self.activate(uid), "primary"))
        self.detail.addLayout(row(button("Center", lambda: self.canvas.centerOn(self.nodes[uid])),
                                  button("Unpin" if uid in self.pins else "Pin", lambda: self.toggle_pin(uid)), None))
        if data["kind"] == "Paper":
            self.detail.addWidget(button("Expand neighborhood", lambda: self.expand(uid, 1)))
            if self.focus_id:
                self.detail.addWidget(button("Collapse neighborhood" if self.depth > 1 else "Show all papers",
                                             lambda: self.expand(uid, -1) if self.depth > 1 else self.focus(None)))
        self.detail.addWidget(divider())
        self.detail.addWidget(label("RELATIONSHIPS", "section"))
        neighbors = [(b, edge) for _, b, edge in self.graph.out_edges(uid, data=True)] + [
            (a, edge) for a, _, edge in self.graph.in_edges(uid, data=True)]
        if not neighbors:
            self.detail.addWidget(label("No relationships in this view.", "muted", True))
        # Multiple supporting passages can connect the same pair of records.
        evidence = {}
        for target, edge in neighbors:
            source = edge["source"] + (f" · {edge['description']}" if edge.get("description") else "")
            evidence.setdefault((target, edge["kind"]), []).append(source)
        for target, kind in sorted(evidence, key=lambda pair: (pair[1], self.graph.nodes[pair[0]]["label"]))[:25]:
            title = self.graph.nodes[target]["label"]
            width = max(145, self.inspector.width() - 86)
            caption = QFontMetricsF(self.main.font()).elidedText(
                f"{kind} · {title}", Qt.TextElideMode.ElideRight, width)
            control = button(caption, partial(self.select, target), "quiet",
                             tip="\n".join([title, *evidence[target, kind]]))
            control.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            self.detail.addWidget(control)
        self.detail.addStretch()

    def activate(self, uid):
        data = self.graph.nodes[uid]
        if data["kind"] == "Paper":
            self.main.open_paper(data["ref"])
        elif data["kind"] == "Note":
            self.main.open_note(data["ref"])
        elif data["kind"] == "Collection":
            self.main.show_collection(data["ref"], data["label"])
        elif data["kind"] == "Author":
            self.main.author_profile(data["label"], data.get("orcid") or None)
        else:
            field = {"Topic": "topic", "Author": "author", "Journal": "journal"}.get(data["kind"])
            if field:
                self.main.search_library(f'{field}:"{data["label"].replace(chr(34), "")}"')
            else:
                self.main.search_library('"' + data["label"].replace('"', "") + '"')

    def select(self, uid):
        if uid in self.nodes:
            self.canvas.scene().clearSelection()
            self.nodes[uid].setSelected(True)
            self.canvas.centerOn(self.nodes[uid])

    def node_menu(self, uid, position):
        self.select(uid)
        menu = QMenu(self)
        menu.addAction("Open", lambda: self.activate(uid))
        menu.addAction("Center node", lambda: self.canvas.centerOn(self.nodes[uid]))
        menu.addAction("Unpin node" if uid in self.pins else "Pin node", lambda: self.toggle_pin(uid))
        menu.addAction("Hide node", lambda: self.hide_node(uid))
        if self.graph.nodes[uid]["kind"] == "Paper":
            menu.addAction("Expand neighbors", lambda: self.expand(uid, 1))
        menu.exec(position)

    def toggle_pin(self, uid):
        node = self.nodes[uid]
        if uid in self.pins:
            del self.pins[uid]
        else:
            self.pins[uid] = (node.x(), node.y())
        node.pinned = uid in self.pins
        node.update()
        self.show_node(uid)

    def hide_node(self, uid):
        self.hidden.add(uid)
        self.selected = None
        self.refresh()

    def expand(self, uid, delta):
        paper_id = self.graph.nodes[uid]["ref"]
        self.depth = min(3, max(1, self.depth + delta if self.focus_id == paper_id else 1))
        self.focus_id = paper_id
        self.selected = uid
        self.refresh()

    def save_layout(self):
        name, accepted = QInputDialog.getText(self, "Save graph layout", "Layout name")
        if accepted and name.strip():
            from paperweb.database import encode
            definition = {"method": self.layout_picker.currentText(), "positions": {uid: (n.x(), n.y()) for uid, n in self.nodes.items()},
                          "pins": self.pins, "filters": self.filters, "node_types": sorted(self.node_types),
                          "edge_types": sorted(self.edge_types), "focus": self.focus_id, "depth": self.depth,
                          "limit": self.limit, "threshold": self.threshold, "metric": self.metric, "size": self.size,
                          "labels": self.labels, "edges": self.edges, "hidden": sorted(self.hidden), "color_by": self.color_by}
            with self.main.library.database.connect(write=True) as db:
                db.execute("INSERT OR REPLACE INTO graph_layouts VALUES (?,?)", (name.strip(), encode(definition)))
            self.main.status("Graph layout saved.")

    def load_layout(self):
        import json
        with self.main.library.database.connect() as db:
            layouts = dict(db.execute("SELECT name,definition FROM graph_layouts ORDER BY name"))
        if not layouts:
            self.main.status("No graph layouts have been saved.")
            return
        name, ok = QInputDialog.getItem(self, "Open saved layout", "Layout", list(layouts), editable=False)
        if ok:
            state = json.loads(layouts[name])
            self.pins, self.saved_positions, self.filters = state["pins"], state["positions"], state["filters"]
            self.node_types, self.edge_types = set(state["node_types"]), set(state["edge_types"])
            self.focus_id, self.depth = state["focus"], state["depth"]
            self.limit, self.threshold, self.metric, self.size = state["limit"], state["threshold"], state["metric"], state["size"]
            self.labels, self.edges, self.hidden = state["labels"], state["edges"], set(state["hidden"])
            self.color_by = state.get("color_by", "Node type")
            self.layout_picker.blockSignals(True)
            self.layout_picker.setCurrentText(state["method"])
            self.layout_picker.blockSignals(False)
            self.refresh()

    def metrics(self):
        self.main.jobs.submit("graph-metrics", lambda _c, _p: citation_metrics(self.graph), self.render_metrics,
                              lambda exc: error(self, exc))

    def render_metrics(self, results):
        popup, root = dialog(self, "Local citation metrics", 660)
        root.addWidget(label(f"{results['components']} connected components · {results['communities']} communities\n"
                             "Calculated from verified citations in the visible graph. Coverage depends on the records in this library.",
                             "muted", True))
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels(["Paper", "Local citations", "Degree", "Betweenness", "PageRank"])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for uid, values in sorted(results["papers"].items(), key=lambda item: -item[1]["pagerank"]):
            if uid not in self.graph:
                continue
            r = table.rowCount()
            table.insertRow(r)
            texts = [self.graph.nodes[uid]["label"], str(values["local_citations"]),
                     *(f"{values[key]:.4f}" for key in ("degree", "betweenness", "pagerank"))]
            for col, text in enumerate(texts):
                table.setItem(r, col, QTableWidgetItem(text))
        table.setColumnWidth(0, 250)
        root.addWidget(table)
        dialog_buttons(popup, root, close_only=True)
        popup.exec()

    def export(self):
        if not self.nodes:
            self.main.status("Build a graph before exporting it.")
            return
        path, _ = save_path(self, "Export knowledge graph", "paperweb-graph",
                            "PNG image (*.png);;SVG image (*.svg);;GraphML (*.graphml);;GEXF (*.gexf)")
        if path is None:
            return
        try:
            if path.suffix in {".graphml", ".gexf"}:
                output = self.graph.copy()
                for uid, node in self.nodes.items():
                    output.nodes[uid].update(x=node.x(), y=node.y())
                (nx.write_graphml if path.suffix == ".graphml" else nx.write_gexf)(output, path)
            else:
                rect = self.canvas.scene().itemsBoundingRect().adjusted(-35, -30, 35, 30)
                scale = min(2.0, 3600 / max(1, rect.width(), rect.height()))
                size = QSize(max(1, round(rect.width() * scale)), max(1, round(rect.height() * scale)))
                if path.suffix == ".svg":
                    target = QSvgGenerator()
                    target.setFileName(str(path))
                    target.setSize(size)
                    target.setViewBox(QRectF(0, 0, size.width(), size.height()))
                    target.setTitle("PaperWeb Knowledge Graph")
                else:
                    target = QImage(size, QImage.Format.Format_RGB32)
                    target.fill(QColor(self.main.colors["graph"]))
                painter = QPainter(target)
                painter.setRenderHints(self.canvas.renderHints())
                area = QRectF(0, 0, size.width(), size.height())
                painter.fillRect(area, QColor(self.main.colors["graph"]))
                self.canvas.scene().render(painter, area, rect)
                painter.end()
                if isinstance(target, QImage) and not target.save(str(path)):
                    raise OSError("Could not write the graph image.")
            self.main.status("Graph exported.")
        except (OSError, ValueError, nx.NetworkXException) as exc:
            error(self, exc)
