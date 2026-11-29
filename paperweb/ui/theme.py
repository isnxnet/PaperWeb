from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPen, QPixmap, QPolygonF


DARK = {
    "base": "#10121a", "rail": "#151824", "panel": "#191c29", "raised": "#202435",
    "hover": "#262b3e", "line": "#2c3145", "ink": "#f1f0fa", "muted": "#a5a9be",
    "subtle": "#858ba7", "accent": "#ada2ff", "accentBg": "#292540",
    "onAccent": "#151225", "green": "#78dcc1", "blue": "#87b8f4",
    "amber": "#efc585", "rose": "#eda3af", "graph": "#131622",
}
LIGHT = {
    "base": "#f5f5fa", "rail": "#eeeef6", "panel": "#ffffff", "raised": "#f0f0f8",
    "hover": "#e8e7f5", "line": "#d9d8e8", "ink": "#1f2032", "muted": "#505571",
    "subtle": "#5e6581", "accent": "#5a46b9", "accentBg": "#e9e2ff",
    "onAccent": "#ffffff", "green": "#166c5c", "blue": "#245b9c",
    "amber": "#80500b", "rose": "#9e4051", "graph": "#f6f5fc",
}


def palette(theme: str, accent: str = "") -> dict:
    values = dict(LIGHT if theme == "Light" else DARK)
    if accent and QColor(accent).isValid():
        values["accent"] = accent
        c = QColor(accent)
        luminance = 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
        values["onAccent"] = "#171323" if luminance >= 0.57 else "#ffffff"
    return values


STYLE = """
* { color: @ink; }
QMainWindow, QWidget#surface { background: @base; }
QWidget#top, QWidget#rail, QStatusBar { background: @rail; }
QWidget#top { border-bottom: 1px solid @line; }
QWidget#rail { border-right: 1px solid @line; }
QFrame#panel, QWidget#inspector, QFrame#tile { background: @panel; border: 1px solid @line; border-radius: 10px; }
QWidget#inspector { border-radius: 0; border-top: 0; border-right: 0; border-bottom: 0; }
QFrame#banner { background: @accentBg; border: 1px solid @line; border-radius: 12px; }
QLabel#brand { font-size: 21px; font-weight: 750; }
QLabel#title { font-size: 32px; font-weight: 720; }
QLabel#headline { font-size: 23px; font-weight: 700; }
QLabel#inspectorTitle { font-size: 21px; font-weight: 700; }
QLabel#section { color: @subtle; font-size: 11px; font-weight: 700; letter-spacing: 1.1px; }
QLabel#muted { color: @muted; }
QLabel#subtle { color: @subtle; }
QLabel#metric { font-size: 30px; font-weight: 700; }
QLabel#badge { color: @accent; background: @accentBg; padding: 4px 8px; border-radius: 6px; font-weight: 650; }
QLabel#keycap { color: @subtle; background: @raised; border: 1px solid @line; border-radius: 4px; padding: 2px 5px; }
QLabel#link { color: @accent; }
QLabel#divider { background: @line; min-height: 1px; max-height: 1px; }
QPushButton, QToolButton, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
    background: @raised; border: 1px solid @line; border-radius: 6px;
    padding: 5px 10px; min-height: 22px; font-weight: 550;
}
QPushButton:hover, QToolButton:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover { background: @hover; }
QPushButton:focus, QToolButton:focus, QComboBox:focus { border-color: @accent; }
QPushButton:disabled, QToolButton:disabled { color: @subtle; background: @rail; }
QPushButton#primary, QToolButton#primary { background: @accent; color: @onAccent; border: 1px solid @accent; font-weight: 750; }
QPushButton#primary:hover, QToolButton#primary:hover { background: @blue; border-color: @blue; }
QPushButton#primary:disabled, QToolButton#primary:disabled { background: @accentBg; color: @muted; border-color: @line; }
QPushButton#quiet, QToolButton#quiet { background: transparent; border-color: transparent; }
QPushButton#quiet:hover, QToolButton#quiet:hover { background: @hover; }
QPushButton#nav, QToolButton#nav { background: transparent; color: @muted; border-color: transparent;
    padding: 6px 10px; text-align: left; font-weight: 650; min-height: 26px; }
QPushButton#nav:hover { background: @hover; }
QPushButton#nav:checked { background: @accentBg; color: @accent; border: 1px solid @line; }
QPushButton#segment { background: transparent; color: @muted; border-color: transparent; padding: 4px 11px; }
QPushButton#segment:hover { background: @hover; }
QPushButton#segment:checked { background: @raised; color: @ink; border-color: @line; }
QLineEdit, QPlainTextEdit, QTextEdit, QDateEdit {
    background: @base; border: 1px solid @line; border-radius: 6px; padding: 6px 9px;
    selection-background-color: @accent; selection-color: @onAccent;
}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: @accent; }
QLineEdit#globalSearch { background: @base; min-height: 25px; }
QTextBrowser#preview { background: @base; border: 1px solid @line; padding: 12px; }
QTextBrowser#flat { background: transparent; border: none; padding: 0px; }
QDialog, QMessageBox, QFileDialog, QMenu { background: @panel; }
QMenu { border: 1px solid @line; padding: 5px; }
QMenu::item { padding: 7px 23px 7px 12px; border-radius: 4px; }
QMenu::item:selected { background: @accentBg; color: @accent; }
QMenu::separator { height: 1px; background: @line; margin: 5px; }
QToolTip { background: @raised; color: @ink; border: 1px solid @line; padding: 4px; }
QTableView, QTableWidget, QTreeView, QListView {
    background: @panel; alternate-background-color: @rail; border: 1px solid @line;
    border-radius: 8px; outline: none; gridline-color: @line;
    selection-background-color: @accentBg; selection-color: @ink;
}
QTableView::item, QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid @line; }
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected { background: @accentBg; color: @ink; }
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover { background: @hover; }
QHeaderView { background: @raised; border-radius: 7px; }
QHeaderView::section { color: @muted; background: @raised; font-weight: 680;
    padding: 9px 8px; border: 0; border-bottom: 1px solid @line; }
QTreeWidget#collections { background: transparent; border: 0; }
QTreeWidget#collections::item { padding: 5px 0; border-radius: 4px; }
QListWidget::item { padding: 9px 8px; border-bottom: 1px solid @line; }
QScrollArea, QScrollArea QWidget#surface { border: none; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle { background: @line; border-radius: 3px; min-height: 23px; min-width: 23px; }
QScrollBar::handle:hover { background: @subtle; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: @line; }
QSplitter::handle:hover { background: @accent; }
QGraphicsView#graphCanvas { background: @graph; border: 1px solid @line; border-radius: 8px; }
QTabWidget::pane { border: 1px solid @line; border-radius: 6px; background: @panel; }
QTabBar::tab { background: @rail; color: @muted; border: 1px solid @line; padding: 8px 12px; }
QTabBar::tab:selected { background: @panel; color: @accent; border-top: 2px solid @accent; }
QTabBar::tab:hover { background: @hover; }
QProgressBar { background: @base; border: 1px solid @line; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: @accent; border-radius: 3px; }
QGroupBox { border: 1px solid @line; border-radius: 8px; margin-top: 14px; padding-top: 14px; font-weight: 650; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; color: @muted; }
QCheckBox, QRadioButton { spacing: 7px; }
QStatusBar::item { border: 0; }
"""


def apply_theme(app, colors: dict, font_size: int):
    font = QFont("Segoe UI" if "Segoe UI" in QFontDatabase.families() else app.font().family())
    font.setPixelSize(font_size)
    app.setFont(font)
    stylesheet = STYLE
    # Longer names must be replaced first so @accentBg is never partially expanded.
    for key in sorted(colors, key=len, reverse=True):
        stylesheet = stylesheet.replace("@" + key, colors[key])
    app.setStyleSheet(stylesheet)


PATHS = {
    "library": [[(3, 4), (3, 16), (6, 16), (6, 4), (3, 4)], [(9, 4), (9, 16)],
                [(12, 5), (15, 4), (18, 15), (15, 16), (12, 5)]],
    "reader": [[(10, 6), (7, 4), (3, 4), (3, 15), (7, 15), (10, 17), (13, 15), (17, 15), (17, 4), (13, 4), (10, 6), (10, 17)]],
    "graph": [[(5, 5), (10, 10), (16, 5)], [(10, 10), (16, 16)], [(10, 10), (5, 16)]],
    "discover": [[(12, 4), (17, 3), (16, 8), (12, 12), (8, 13), (9, 8), (12, 4)], [(8, 13), (4, 17)], [(5, 12), (3, 15)]],
    "notes": [[(5, 3), (12, 3), (16, 7), (16, 17), (5, 17), (5, 3)],
              [(12, 3), (12, 7), (16, 7)], [(8, 10), (13, 10)], [(8, 13), (13, 13)]],
    "review": [[(3, 5), (17, 5), (17, 16), (3, 16), (3, 5)], [(3, 9), (17, 9)], [(8, 5), (8, 16)], [(12, 9), (12, 16)]],
    "stats": [[(3, 16), (17, 16)], [(5, 13), (5, 9)], [(10, 13), (10, 5)], [(15, 13), (15, 7)]],
    "settings": [[(3, 5), (17, 5)], [(3, 10), (17, 10)], [(3, 15), (17, 15)]],
    "plus": [[(5, 10), (15, 10)], [(10, 5), (10, 15)]],
    "folder": [[(3, 16), (3, 5), (8, 5), (10, 7), (17, 7), (17, 16), (3, 16)]],
    "menu": [[(4, 5), (16, 5)], [(4, 10), (16, 10)], [(4, 15), (16, 15)]],
    "filter": [[(3, 5), (17, 5)], [(6, 10), (14, 10)], [(8, 15), (12, 15)]],
    "back": [[(12, 5), (7, 10), (12, 15)]],
    "next": [[(8, 5), (13, 10), (8, 15)]],
    "close": [[(5, 5), (15, 15)], [(15, 5), (5, 15)]],
    "external": [[(10, 4), (16, 4), (16, 10)], [(16, 4), (8, 12)], [(8, 5), (4, 5), (4, 16), (15, 16), (15, 12)]],
    "local": [[(5, 9), (15, 9), (15, 16), (5, 16), (5, 9)], [(7, 9), (7, 6), (9, 4), (11, 4), (13, 6), (13, 9)]],
    "star": [[(10, 3), (12, 8), (17, 8), (13, 12), (15, 17), (10, 14), (5, 17), (7, 12), (3, 8), (8, 8), (10, 3)]],
    "pdf": [[(5, 3), (12, 3), (16, 7), (16, 17), (5, 17), (5, 3)], [(12, 3), (12, 7), (16, 7)],
            [(8, 10), (13, 10)], [(8, 13), (11, 13)]],
    "search": [[(12, 12), (17, 17)]],
    "more": [],
}


def icon(name: str, color: str, size: int = 20) -> QIcon:
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.setDevicePixelRatio(2.0)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / 20, size / 20)
    pen = QPen(QColor(color), 1.55, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    if name == "brand":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(0, 0, 20, 20), 5, 5)
        paper = QColor("#18142b")
        painter.setPen(QPen(paper, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPolyline(QPolygonF([QPointF(*p) for p in [(5, 5), (10, 5), (15, 10), (15, 15), (5, 15), (5, 5)]]))
        painter.drawLine(QPointF(5, 15), QPointF(11, 9))
        painter.setBrush(paper)
        for x, y in ((5, 15), (11, 9), (15, 10)):
            painter.drawEllipse(QPointF(x, y), 1.15, 1.15)
    else:
        for points in PATHS.get(name, ()):
            painter.drawPolyline(QPolygonF([QPointF(*point) for point in points]))
        if name == "search":
            painter.drawEllipse(QPointF(8, 8), 5, 5)
        if name in {"graph", "settings", "more"}:
            coordinates = {"graph": ((5, 5), (16, 5), (10, 10), (5, 16), (16, 16)),
                           "settings": ((7, 5), (13, 10), (9, 15)), "more": ((5, 10), (10, 10), (15, 10))}
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            for x, y in coordinates[name]:
                painter.drawEllipse(QPointF(x, y), 1.85 if name == "graph" else 1.55, 1.85 if name == "graph" else 1.55)
    painter.end()
    return QIcon(pixmap)
