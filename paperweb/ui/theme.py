from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPen, QPixmap, QPolygonF

from paperweb.config import ASSETS


DARK = {
    "base": "#10131c", "rail": "#151925", "panel": "#191e2c", "raised": "#222938",
    "hover": "#293347", "line": "#303849", "ink": "#f2f4fb", "muted": "#b6bfd3",
    "subtle": "#919db7", "accent": "#b0a2ff", "accentBg": "#302c4d",
    "onAccent": "#17142b", "green": "#6cdec2", "blue": "#8cbcff",
    "amber": "#f7c872", "rose": "#ffa3ae", "graph": "#121723",
}
LIGHT = {
    "base": "#f6f7fb", "rail": "#eff1f8", "panel": "#ffffff", "raised": "#f1f3f9",
    "hover": "#e6eaf5", "line": "#dce0eb", "ink": "#192039", "muted": "#4f5b76",
    "subtle": "#606d86", "accent": "#5b46bd", "accentBg": "#eae6fc",
    "onAccent": "#ffffff", "green": "#106e58", "blue": "#235fa8",
    "amber": "#925808", "rose": "#ac384c", "graph": "#f6f7fc",
}


def blend(first, second, weight):
    a, b = QColor(first), QColor(second)
    return QColor.fromRgbF(*(x + (y - x) * weight for x, y in zip(a.getRgbF()[:3], b.getRgbF()[:3]))).name()


def palette(theme: str, accent: str = "") -> dict:
    values = dict(LIGHT if theme == "Light" else DARK)
    if accent and QColor(accent).isValid():
        values["accent"] = accent
        c = QColor(accent)
        luminance = 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()
        values["onAccent"] = "#171323" if luminance >= 0.57 else "#ffffff"
        values["accentBg"] = blend(values["panel"], accent, .16)
    values["accentHover"] = blend(values["accent"], values["ink"], .13)
    values["outline"] = blend(values["line"], values["muted"], .25)
    values["stripe"] = blend(values["panel"], values["rail"], .38)
    return values


STYLE = """
* { color: @ink; }
QMainWindow, QWidget#surface { background: @base; }
QWidget#top, QWidget#rail, QStatusBar { background: @rail; }
QWidget#top { border-bottom: 1px solid @line; }
QWidget#rail { border-right: 1px solid @line; }
QFrame#panel, QWidget#inspector, QFrame#tile { background: @panel; border: 1px solid @line; border-radius: 11px; }
QWidget#inspector { border: 0; border-radius: 0; }
QFrame#banner { background: @accentBg; border-radius: 10px; }
QFrame#segments { background: @rail; border: 1px solid @line; border-radius: 10px; }
QLabel#brand { font-size: 20px; font-weight: 700; }
QLabel#title { font-size: 29px; font-weight: 700; }
QLabel#headline { font-size: 22px; font-weight: 700; }
QLabel#inspectorTitle { font-size: 19px; font-weight: 650; }
QLabel#section, QLabel#eyebrow { color: @subtle; font-size: 11px; font-weight: 650; letter-spacing: 1.1px; }
QLabel#eyebrow { color: @accent; }
QLabel#strong { font-weight: 600; }
QLabel#muted { color: @muted; }
QLabel#subtle { color: @subtle; }
QLabel#metric { font-size: 30px; font-weight: 700; }
QLabel#badge { color: @accent; background: @accentBg; padding: 4px 9px; border-radius: 9px; font-weight: 600; }
QLabel#keycap { color: @subtle; background: @raised; border: 1px solid @line; border-radius: 4px; padding: 2px 5px; }
QLabel#link { color: @accent; }
QLabel#divider { background: @line; min-height: 1px; max-height: 1px; }
QPushButton, QToolButton, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit {
    background: @raised; border: 1px solid @line; border-radius: 8px;
    padding: 6px 11px; min-height: 22px; font-weight: 550;
}
QPushButton[iconOnly="true"], QToolButton { padding: 6px; }
QPushButton:hover, QToolButton:hover, QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {
    background: @hover; border-color: @outline;
}
QPushButton:pressed, QToolButton:pressed, QComboBox:on { background: @line; }
QPushButton:disabled, QToolButton:disabled, QComboBox:disabled { color: @subtle; background: @rail; }
QPushButton#primary, QPushButton#splitMain, QPushButton#splitMenu, QToolButton#primary {
    background: @accent; color: @onAccent; border-color: @accent; font-weight: 650;
}
QPushButton#splitMain { border-top-right-radius: 0; border-bottom-right-radius: 0; padding: 7px 13px; }
QPushButton#splitMenu { border-top-left-radius: 0; border-bottom-left-radius: 0; border-left: 1px solid @accentBg; padding: 7px; }
QPushButton#primary:hover, QPushButton#splitMain:hover, QPushButton#splitMenu:hover, QToolButton#primary:hover {
    background: @accentHover; border-color: @accentHover;
}
QPushButton#primary:pressed, QPushButton#splitMain:pressed, QPushButton#splitMenu:pressed { background: @accent; }
QPushButton#primary:disabled, QToolButton#primary:disabled { background: @accentBg; color: @muted; border-color: @line; }
QPushButton#quiet, QToolButton#quiet, QPushButton#nav, QPushButton#segment, QComboBox#moreViews {
    background: transparent; color: @muted; border-color: transparent;
}
QPushButton#nav { padding: 7px 12px; text-align: left; font-weight: 550; min-height: 25px; }
QPushButton#nav:checked, QPushButton#quiet:checked, QPushButton#active {
    background: @accentBg; color: @accent; border-color: transparent; font-weight: 600;
}
QPushButton#segment { padding: 3px 10px; border-radius: 6px; }
QPushButton#segment:checked { background: @raised; color: @ink; border-color: @outline; }
QPushButton#quiet:hover, QToolButton#quiet:hover, QPushButton#nav:!checked:hover, QPushButton#segment:!checked:hover,
QComboBox#moreViews:hover { background: @hover; color: @ink; }
QPushButton#quiet:pressed, QPushButton#nav:pressed, QPushButton#segment:pressed { background: @line; }
QPushButton#quiet:disabled { color: @subtle; }
QPushButton#example { text-align: left; padding: 9px 14px; color: @accent; background: @base; }
QPushButton#example:hover, QPushButton#example:pressed { background: @accentBg; border-color: @accent; }
QPushButton#example:pressed { background: @hover; }
QComboBox { padding: 6px 5px 6px 10px; }
QComboBox#moreViews { padding: 3px 3px 3px 9px; border-radius: 6px; }
QComboBox#moreViews[active="true"] { color: @accent; background: @accentBg; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: center right; width: 26px; border: none; }
QComboBox::down-arrow, QSpinBox::down-arrow, QDoubleSpinBox::down-arrow, QPushButton::menu-indicator {
    image: url("@assets/down.svg"); width: 14px; height: 14px;
}
QPushButton::menu-indicator { subcontrol-origin: padding; subcontrol-position: center right; right: 7px; }
QPushButton:has-menu { padding-right: 25px; }
QPushButton[iconOnly="true"]::menu-indicator, QPushButton#workspace::menu-indicator { image: none; width: 0; }
QPushButton[iconOnly="true"]:has-menu { padding-right: 6px; }
QPushButton#workspace { background: transparent; color: @muted; border-color: transparent; padding: 5px 8px; }
QPushButton#workspace:hover { background: @hover; }
QPushButton#primary::menu-indicator { image: url("@assets/down-@mark.svg"); }
QWidget#inspector QPushButton#quiet { text-align: left; }
QWidget#inspector QPushButton[iconOnly="true"] { text-align: center; }
QSpinBox, QDoubleSpinBox { padding-right: 23px; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; border: none; width: 22px; height: 18px;
}
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-position: top right; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-position: bottom right; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url("@assets/up.svg"); width: 14px; height: 14px; }
QPushButton:focus, QToolButton:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QPushButton#quiet:focus, QPushButton#nav:focus, QPushButton#segment:focus, QPushButton#workspace:focus,
QComboBox#moreViews:focus, QPushButton#example:focus { border-color: @accent; }
QPushButton#primary:focus, QPushButton#splitMenu:focus, QPushButton#splitMain:focus { border-color: @ink; }
QLineEdit, QPlainTextEdit, QTextEdit, QDateEdit {
    background: @base; border: 1px solid @line; border-radius: 8px; padding: 7px 10px;
    selection-background-color: @accent; selection-color: @onAccent;
}
QLineEdit { min-height: 20px; }
QLineEdit#noteTitle { font-size: 18px; font-weight: 600; padding: 9px 12px; }
QListWidget#cards { background: transparent; border: 0; }
QListWidget#cards::item { border: 0; padding: 0; }
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover { border-color: @outline; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: @accent; }
QLineEdit#globalSearch { background: @base; min-height: 24px; border-radius: 10px; }
QLineEdit QToolButton { background: transparent; padding: 0; margin: 0; border: 0; min-height: 0; }
QTextBrowser#preview { background: @panel; border: 1px solid @line; padding: 14px; }
QTextBrowser#flat { background: transparent; border: none; padding: 0px; }
QDialog, QMessageBox, QFileDialog, QMenu { background: @panel; }
QDialogButtonBox QPushButton { min-width: 72px; }
QMenu { border: 1px solid @line; padding: 5px; }
QMenu::item { padding: 8px 25px 8px 12px; border-radius: 5px; }
QMenu::item:selected { background: @accentBg; color: @accent; }
QMenu::separator { height: 1px; background: @line; margin: 5px; }
QToolTip { background: @raised; color: @ink; border: 1px solid @line; padding: 5px; }
QTableView, QTableWidget, QTreeView, QListView {
    background: @panel; alternate-background-color: @stripe; border: 1px solid @line;
    border-radius: 9px; outline: none; gridline-color: @line;
    selection-background-color: @accentBg; selection-color: @ink;
}
QTableView::item, QTableWidget::item { padding: 4px 8px; border-bottom: 1px solid @line; }
QTableView::item:hover, QTreeView::item:hover, QListView::item:hover { background: @hover; }
QTableView::item:selected, QTreeView::item:selected, QListView::item:selected { background: @accentBg; color: @ink; }
QHeaderView { background: @raised; border-radius: 7px; }
QHeaderView::section { color: @muted; background: @raised; font-weight: 600;
    padding: 10px 8px; border: 0; border-bottom: 1px solid @line; }
QTreeWidget#collections { background: transparent; border: 0; }
QTreeWidget#collections::item { padding: 7px 1px; border-radius: 6px; }
QListWidget::item { padding: 9px 8px; border-bottom: 1px solid @line; }
QComboBox QAbstractItemView { border: 1px solid @line; padding: 4px; border-radius: 0; }
QComboBox QAbstractItemView::item { padding: 6px 10px; min-height: 20px; border-radius: 5px; }
QScrollArea, QScrollArea QWidget#surface { border: none; }
QScrollArea#detailsScroll, QScrollArea#detailsScroll QWidget#transparent { background: @panel; }
QScrollBar:vertical { background: transparent; width: 11px; margin: 2px; }
QScrollBar:horizontal { background: transparent; height: 11px; margin: 2px; }
QScrollBar::handle { background: @outline; border-radius: 3px; min-height: 23px; min-width: 23px; }
QScrollBar::handle:hover { background: @subtle; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }
QSplitter::handle { background: @line; }
QSplitter::handle:hover { background: @accent; }
QGraphicsView#graphCanvas { background: @graph; border: 1px solid @line; border-radius: 9px; }
QTabWidget::pane { border: 0; background: transparent; }
QTabBar::tab { color: @muted; border: 0; border-bottom: 2px solid @line; padding: 9px 13px; font-weight: 550; }
QTabBar::tab:hover { background: @hover; color: @ink; }
QTabBar::tab:selected { color: @accent; border-bottom-color: @accent; font-weight: 600; }
QTabWidget#paperTabs QTabBar::tab { padding: 9px 11px; }
QTabBar::close-button { image: url("@assets/close.svg"); width: 15px; height: 15px; border-radius: 4px; }
QTabBar::close-button:hover { background: @hover; }
QProgressBar { background: @base; border: 1px solid @line; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: @accent; border-radius: 3px; }
QGroupBox { background: @panel; border: 1px solid @line; border-radius: 10px; margin-top: 14px; padding-top: 14px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; color: @muted; }
QCheckBox, QRadioButton { spacing: 8px; }
QCheckBox::indicator { width: 16px; height: 16px; border: 1px solid @outline; border-radius: 5px; background: @base; }
QCheckBox::indicator:hover, QCheckBox:focus::indicator { border-color: @accent; }
QCheckBox::indicator:checked { image: url("@assets/check-@mark.svg"); border-color: @accent; background: @accent; }
QCheckBox::indicator:disabled { border-color: @line; background: @raised; }
QCheckBox::indicator:checked:disabled { background: @subtle; }
QCheckBox:disabled { color: @subtle; }
QStatusBar::item { border: 0; }
"""


def apply_theme(app, colors: dict, font_size: int):
    font = QFont("Segoe UI" if "Segoe UI" in QFontDatabase.families() else app.font().family())
    font.setPixelSize(font_size)
    app.setFont(font)
    pal = app.palette()
    for role, key in (("Link", "accent"), ("PlaceholderText", "subtle"), ("Text", "ink"), ("WindowText", "ink"),
                      ("Window", "panel"), ("Base", "base"), ("Button", "raised"),
                      ("ButtonText", "ink"), ("Highlight", "accentBg"), ("HighlightedText", "ink")):
        pal.setColor(getattr(QPalette.ColorRole, role), QColor(colors[key]))
    app.setPalette(pal)
    mark = "dark" if QColor(colors["onAccent"]).lightnessF() < .5 else "light"
    stylesheet = STYLE.replace("@mark", mark).replace("@assets", ASSETS.as_posix())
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
    "down": [[(5, 8), (10, 13), (15, 8)]],
    "edit": [[(4, 12), (13, 3), (17, 7), (8, 16), (3, 17), (4, 12)], [(11, 5), (15, 9)]],
    "details": [[(3, 4), (17, 4), (17, 16), (3, 16), (3, 4)], [(12, 4), (12, 16)]],
    "sort": [[(4, 5), (12, 5)], [(4, 9), (10, 9)], [(4, 13), (8, 13)],
             [(15, 5), (15, 16)], [(12, 13), (15, 16), (18, 13)]],
    "table": [[(3, 4), (17, 4), (17, 16), (3, 16), (3, 4)], [(3, 8), (17, 8)], [(3, 12), (17, 12)]],
    "cards": [[(x, y), (x+5, y), (x+5, y+5), (x, y+5), (x, y)] for x in (3, 12) for y in (3, 12)],
    "compact": [[(3, y), (17, y)] for y in (4, 8, 12, 16)],
    "quote": [[(x, 14), (x+5, 14), (x+5, 9), (x+1, 9), (x+4, 5), (x+2, 5), (x, 9), (x, 14)] for x in (3, 12)],
    "export": [[(4, 12), (4, 16), (16, 16), (16, 12)], [(10, 3), (10, 12)], [(6, 8), (10, 12), (14, 8)]],
    "keyboard": [[(2, 5), (18, 5), (18, 15), (2, 15), (2, 5)], [(7, 12), (13, 12)]]
                + [[(x, 8), (x + .2, 8)] for x in (5, 8, 11, 14)],
    "help": [[(7.8, 7.6), (8.5, 6.5), (10, 6), (11.6, 6.5), (12, 8), (11.5, 9.2), (10, 10.2), (10, 11)],
             [(10, 13.8), (10, 14)]],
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
        paper = QColor("#18142b" if QColor(color).lightnessF() >= .57 else "#ffffff")
        painter.setPen(QPen(paper, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawPolyline(QPolygonF([QPointF(*p) for p in [(5, 5), (10, 5), (15, 10), (15, 15), (5, 15), (5, 5)]]))
        painter.drawLine(QPointF(5, 15), QPointF(11, 9))
        painter.setBrush(paper)
        for x, y in ((5, 15), (11, 9), (15, 10)):
            painter.drawEllipse(QPointF(x, y), 1.15, 1.15)
    else:
        if name == "favorite":
            painter.setBrush(QColor(color))
            painter.drawPolygon(QPolygonF([QPointF(*point) for point in PATHS["star"][0]]))
        if name == "help":
            painter.drawEllipse(QPointF(10, 10), 8, 8)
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
