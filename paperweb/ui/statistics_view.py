import csv
import json
import math
from datetime import date

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (QFormLayout, QInputDialog, QListWidget, QListWidgetItem, QMenu, QSpinBox,
                               QTabWidget, QToolTip, QVBoxLayout, QWidget)

from paperweb.citations import csv_cell
from paperweb.graph import topic_clusters
from paperweb.statistics import statistics
from paperweb.ui.common import USER_ROLE, button, dialog, dialog_buttons, error, frame, label, row, save_path
from paperweb.ui.dialogs import combo, line, paper_picker


class BarChart(QWidget):
    activated = Signal(str)

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.data, self.areas = [], []
        self.setMouseTracking(True)
        self.setMinimumHeight(256)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        colors = self.main.colors
        painter.fillRect(self.rect(), QColor(colors["panel"]))
        self.areas = []
        if not self.data:
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No records for this measure.")
            return
        label_width = max(self.fontMetrics().horizontalAdvance(name) for name, _ in self.data)
        left, right = min(234, self.width() * 0.31, max(80, label_width + 36)), self.width() - 57
        height = max(20, min(39, (self.height() - 33) / len(self.data)))
        maximum = max(1, max(v for _, v in self.data))
        step = max(1, math.ceil(maximum / 5))
        maximum = step * math.ceil(maximum / step)
        colorset = [colors[key] for key in ("accent", "blue", "green", "amber", "rose")]
        painter.setPen(QPen(QColor(colors["line"]), 1))
        for tick in range(0, maximum + 1, step):
            x = left + (right - left) * tick / maximum
            painter.drawLine(QPointF(x, 10), QPointF(x, height * len(self.data) + 14))
            painter.setPen(QColor(colors["subtle"]))
            painter.drawText(QRectF(x - 25, height * len(self.data) + 14, 50, 16), Qt.AlignmentFlag.AlignCenter,
                             str(tick))
            painter.setPen(QColor(colors["line"]))
        for index, (name, value) in enumerate(self.data):
            y = 14 + height * index
            area = QRectF(0, y, self.width(), height)
            self.areas.append((area, name, value))
            width = max(1.0, (right - left) * value / maximum)
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(QRectF(10, y, left - 22, height), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                             QFontMetricsF(painter.font()).elidedText(name, Qt.TextElideMode.ElideRight, left - 22))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(colorset[index % len(colorset)]))
            painter.drawRoundedRect(QRectF(left, y + height * 0.24, width, height * 0.52), 4, 4)
            painter.setPen(QColor(colors["ink"]))
            painter.drawText(QRectF(left + width + 6, y, 45, height), Qt.AlignmentFlag.AlignVCenter, str(value))

    def mouseMoveEvent(self, event):
        for area, name, value in self.areas:
            if area.contains(event.position()):
                QToolTip.showText(event.globalPosition().toPoint(), f"{name} · {value}", self)
                return
        QToolTip.hideText()

    def mouseReleaseEvent(self, event):
        for area, name, _ in self.areas:
            if area.contains(event.position()):
                self.activated.emit(name)
                return


class StatisticsView(QWidget):
    def __init__(self, main):
        super().__init__()
        self.main = main
        self.results = {}
        self.clusters = []
        self.cluster_labels = {}
        self.timeline_offset = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 15)
        root.setSpacing(12)
        root.addLayout(row(label("Statistics", "title"), None, button("Export statistics", self.export, image="export")))
        root.addWidget(label("Counts and activity from your local research library.", "muted"))
        cards = row(spacing=10)
        self.cards = {}
        for key, title in (("papers", "PAPERS"), ("pdfs", "PDF ATTACHMENTS"), ("notes", "NOTES"),
                           ("annotations", "ANNOTATIONS"), ("topics", "TAGGED TOPICS")):
            card, layout = frame("tile", margins=(13, 10, 13, 10), spacing=1)
            layout.addWidget(label(title, "section"))
            value = label("—", "metric")
            layout.addWidget(value)
            self.cards[key] = value
            cards.addWidget(card, 1)
        root.addLayout(cards)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        root.addWidget(self.tabs, 1)

        stats, content = frame("surface", margins=(10, 11, 10, 11))
        self.tabs.addTab(stats, "Library breakdown")
        self.metric = combo(["Publication years"])
        self.metric.currentTextChanged.connect(self.render_chart)
        content.addLayout(row(self.metric, None, button("Bookmarked authors", self.bookmarked_authors),
                              button("Export chart", self.export_chart, image="export")))
        self.chart = BarChart(main)
        self.chart.activated.connect(self.chart_selected)
        content.addWidget(self.chart, 1)
        self.activity = label("", "muted", True)
        content.addWidget(self.activity)

        timeline, content = frame("surface", margins=(10, 11, 10, 11))
        self.tabs.addTab(timeline, "Publication timeline")
        self.range = QSpinBox()
        self.range.setRange(3, 18)
        self.range.setValue(12)
        self.range.setSuffix(" years shown")
        self.range.valueChanged.connect(self.render_timeline)
        content.addLayout(row(button("Earlier", lambda: self.move_timeline(-1)), button("Later", lambda: self.move_timeline(1)),
                              self.range, None, button("Mark milestone", self.milestone), button("Export timeline", self.export_timeline)))
        self.timeline = BarChart(main)
        self.timeline.activated.connect(lambda name: self.main.search_library("year:" + name))
        content.addWidget(self.timeline, 1)
        self.milestones = label("", "muted", True)
        content.addWidget(self.milestones)

        topic, content = frame("surface", margins=(10, 11, 10, 11))
        self.tabs.addTab(topic, "Suggested topics")
        self.cluster_number = QSpinBox()
        self.cluster_number.setRange(2, 12)
        self.cluster_number.setValue(5)
        self.cluster_number.setSuffix(" groups")
        content.addLayout(row(self.cluster_number, button("Analyze library", self.analyze, "primary"),
                              None, button("Export topics", self.export_topics)))
        content.addWidget(label("Suggested groups use title, abstract, and keyword vocabulary. Review them before assigning tags.",
                                "muted", True))
        self.groups = QListWidget()
        self.groups.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.groups.itemActivated.connect(self.show_cluster)
        content.addWidget(self.groups, 1)
        actions = button("Topic actions")
        menu = QMenu(actions)
        menu.addAction("View papers", self.show_cluster)
        menu.addAction("Rename suggestion", self.rename)
        menu.addAction("Merge selected suggestions", self.merge)
        menu.addAction("Split selection into a new suggestion", self.split)
        menu.addAction("Apply selected suggestions as tags", self.apply)
        actions.setMenu(menu)
        self.topic_status = label("", "muted")
        content.addLayout(row(self.topic_status, None, actions))

    def refresh(self):
        self.main.jobs.submit("statistics", lambda _c, _p: statistics(self.main.library), self.populate,
                              lambda exc: self.activity.setText(str(exc)))

    def populate(self, data):
        self.results = data
        totals = data["totals"]
        for key, widget in self.cards.items():
            widget.setText(f"{totals[key]:,}")
        active_minutes = totals["seconds"] // 60
        size = (f"{totals['bytes'] / 1024:.0f} KB" if totals["bytes"] < 1024**2 else
                f"{totals['bytes'] / 1024**2:.1f} MB")
        self.activity.setText(f"{totals['author_names']} reported author names · {size} of indexed PDF files"
                              f" · {totals['pages']} distinct pages viewed · {active_minutes} min active reading")
        metric = self.metric.currentText()
        self.metric.blockSignals(True)
        self.metric.clear()
        self.metric.addItems(data["breakdowns"].keys())
        self.metric.setCurrentText(metric)
        self.metric.blockSignals(False)
        self.render_chart()
        self.render_timeline()

    def render_chart(self, *_):
        self.chart.data = list(self.results.get("breakdowns", {}).get(self.metric.currentText(), {}).items())[:12]
        self.chart.update()

    def chart_selected(self, name):
        metric = self.metric.currentText()
        field = {"Publication years": "year", "Venue": "journal", "Topics and tags": "tag",
                 "Reading status": "status", "Personal rating": "rating"}.get(metric)
        if metric == "Author names":
            self.main.author_profile(name)
        elif field and name not in {"Unknown", "Unspecified"}:
            self.main.search_library(f'{field}:"{name.replace(chr(34), "")}"')

    def bookmarked_authors(self):
        people = self.main.library.database.setting("author_bookmarks", {})
        if not people:
            self.main.status("Bookmark authors from their local profiles in the graph or statistics.")
            return
        choices = {entry["name"] + (f" · {entry['orcid']}" if entry["orcid"] else ""): entry for entry in people.values()}
        name, selected = QInputDialog.getItem(self, "Bookmarked authors", "Local profile", sorted(choices), editable=False)
        if selected:
            self.main.author_profile(choices[name]["name"], choices[name]["orcid"])

    def render_timeline(self, *_):
        years = self.results.get("breakdowns", {}).get("Publication years", {})
        exact = {int(key): value for key, value in years.items() if key.isascii() and key.isdigit()}
        if exact:
            last = min(max(exact), max(min(exact) + self.range.value() - 1, max(exact) + self.timeline_offset))
            first = max(min(exact), last - self.range.value() + 1)
            self.timeline.data = [(str(year), exact.get(year, 0)) for year in range(first, last + 1)]
        else:
            self.timeline.data = []
        self.timeline.update()
        markers = self.main.library.database.setting("milestones", [])
        self.milestones.setText(" · ".join(f"{item['year']} {item['label']}" for item in markers) or "No milestones marked.")

    def move_timeline(self, direction):
        self.timeline_offset = min(0, self.timeline_offset + direction * max(1, self.range.value() // 2))
        self.render_timeline()

    def milestone(self):
        popup, root = dialog(self, "Mark a timeline milestone")
        form = QFormLayout()
        year = QSpinBox()
        year.setRange(1500, 2199)
        year.setValue(date.today().year)
        name = line()
        form.addRow("Publication year", year)
        form.addRow("Milestone", name)
        root.addLayout(form)
        dialog_buttons(popup, root)
        if popup.exec() and name.text().strip():
            database = self.main.library.database
            markers = database.setting("milestones", [])
            markers.append({"year": year.value(), "label": name.text().strip()})
            database.set_setting("milestones", sorted(markers, key=lambda item: item["year"]))
            self.render_timeline()

    def analyze(self):
        count = self.cluster_number.value()
        self.topic_status.setText("Analyzing library vocabulary…")
        library = self.main.library
        self.main.jobs.submit("clusters", lambda _c, _p: topic_clusters(library.papers({"view": "All papers"}), count),
                              self.render_topics, lambda exc: self.topic_status.setText(str(exc)))

    def render_topics(self, groups):
        self.clusters = groups
        self.groups.clear()
        for cluster in groups:
            entry = QListWidgetItem(f"{cluster['name']} · {len(cluster['papers'])} papers\n" + "  ·  ".join(cluster["keywords"]))
            entry.setData(USER_ROLE, cluster)
            self.groups.addItem(entry)
        self.topic_status.setText(f"{len(groups)} suggested topics" if groups else "Add papers with searchable metadata to identify topics.")

    def show_cluster(self, item=None):
        if not isinstance(item, QListWidgetItem):
            item = self.groups.currentItem()
        if item:
            group = item.data(USER_ROLE)
            papers = [self.main.library.get(identifier) for identifier in group["papers"]]
            if chosen := paper_picker(self, [paper for paper in papers if paper], group["name"]):
                self.main.open_paper(chosen[0])

    def rename(self):
        if item := self.groups.currentItem():
            group = item.data(USER_ROLE)
            name, ok = QInputDialog.getText(self, "Rename topic suggestion", "Name", text=group["name"])
            if ok and name.strip():
                self.render_topics([{**value, "name": name.strip()} if value == group else value for value in self.clusters])

    def merge(self):
        groups = [item.data(USER_ROLE) for item in self.groups.selectedItems()]
        if len(groups) < 2:
            self.topic_status.setText("Select at least two suggestions.")
            return
        name, ok = QInputDialog.getText(self, "Merge topic suggestions", "Combined name", text=groups[0]["name"])
        if ok and name.strip():
            combined = {"name": name.strip(), "papers": sorted({p for group in groups for p in group["papers"]}),
                        "keywords": list(dict.fromkeys(w for group in groups for w in group["keywords"]))[:8]}
            self.render_topics([*(group for group in self.clusters if group not in groups), combined])

    def split(self):
        if item := self.groups.currentItem():
            group = item.data(USER_ROLE)
            papers = [self.main.library.get(identifier) for identifier in group["papers"]]
            picked = paper_picker(self, [paper for paper in papers if paper], "Choose papers for a new suggestion", multiple=True)
            keep = [identifier for identifier in group["papers"] if identifier not in picked]
            if picked and keep:
                name, ok = QInputDialog.getText(self, "Split topic suggestion", "New name")
                if ok and name.strip():
                    self.render_topics([*({**value, "papers": keep} if value == group else value for value in self.clusters),
                                        {"name": name.strip(), "keywords": [], "papers": picked}])

    def apply(self):
        count = 0
        for item in self.groups.selectedItems():
            group = item.data(USER_ROLE)
            self.main.library.set_tags(group["papers"], [(group["name"], self.main.colors["accent"])], replace=False)
            count += 1
        if count:
            self.topic_status.setText(f"Applied {count} topic tags.")
            self.main.changed()

    def export(self):
        if not self.results:
            return
        path, _ = save_path(self, "Export library statistics", "paperweb-statistics", "JSON (*.json);;CSV (*.csv)")
        if path:
            try:
                if path.suffix.lower() == ".csv":
                    with path.open("w", newline="", encoding="utf-8-sig") as stream:
                        output = csv.writer(stream)
                        output.writerow(("Measure", "Group", "Value"))
                        for key, rows in self.results["breakdowns"].items():
                            output.writerows(map(csv_cell, (key, tag, value)) for tag, value in rows.items())
                else:
                    path.write_text(json.dumps(self.results, indent=2, ensure_ascii=False), encoding="utf-8")
                self.main.status("Statistics exported.")
            except OSError as exc:
                error(self, exc)

    def export_topics(self):
        if self.clusters:
            path, _ = save_path(self, "Export suggested topics", "paperweb-topics", "JSON (*.json)")
            if path:
                try:
                    path.write_text(json.dumps(self.clusters, ensure_ascii=False, indent=2), encoding="utf-8")
                    self.main.status("Topics exported.")
                except OSError as exc:
                    error(self, exc)

    def export_chart(self):
        self.export_visual(self.chart, "paperweb-statistics")

    def export_timeline(self):
        self.export_visual(self.timeline, "paperweb-publication-timeline")

    def export_visual(self, chart, name):
        path, _ = save_path(self, "Export visualization", name, "PNG (*.png);;SVG (*.svg)")
        if path:
            if path.suffix.lower() == ".svg":
                svg = QSvgGenerator()
                svg.setFileName(str(path))
                svg.setSize(chart.size())
                svg.setViewBox(chart.rect())
                painter = QPainter(svg)
                chart.render(painter, chart.rect().topLeft())
                painter.end()
            elif not chart.grab().save(str(path)):
                error(self, "Could not save the chart image.")
                return
            self.main.status("Visualization exported.")
