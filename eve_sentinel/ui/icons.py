"""Line icons drawn with QPainter: one 24x24 grid, one stroke width, round caps and joins.

Colors are never fixed here. Buttons and menus use their own text color, tabs and list
rows read the active theme, and `refresh_icons` redraws everything after a theme switch.
QtSvg is avoided on purpose: packaged builds do not ship it, so a hot patch would break them.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QTabWidget,
    QWidget,
)

from .styles import DEFAULT_THEME_KEY, TONE_KEYS, get_theme_palette, normalize_theme_key

GRID = 24.0
STROKE = 2.0
ICON_SIZE = 16
SCALES = (1.0, 1.25, 1.5, 2.0, 3.0)

# Shapes, in grid units:
#   ("line", x, y, x, y, ...)      open polyline        ("poly", x, y, ...)  closed polyline
#   ("circle", cx, cy, r)          outlined circle      ("dot", cx, cy, r)   filled circle
#   ("rect", x, y, w, h, radius)   rounded rectangle
#   ("arc", cx, cy, r, start, span)  degrees, counter-clockwise from 3 o'clock
#   ("curve", x, y, c1x, c1y, c2x, c2y, x, y, ...)  cubic segments
_PHONE = (("rect", 7, 2.5, 10, 19, 2.5), ("line", 11, 18, 13, 18))
_SPEAKER = (("poly", 3.5, 9.5, 7, 9.5, 11.5, 5.5, 11.5, 18.5, 7, 14.5, 3.5, 14.5),)
ICONS: dict[str, tuple[tuple, ...]] = {
    # Tabs
    "starmap": (
        ("circle", 5.5, 17.5, 2.5), ("circle", 11, 6, 2.5), ("circle", 18.5, 14.5, 2.5),
        ("line", 6.7, 15.2, 9.9, 8.3), ("line", 12.8, 7.9, 16.7, 12.6), ("line", 8, 17.1, 16, 15),
    ),
    "eye": (
        ("curve", 2.5, 12, 6, 3.8, 18, 3.8, 21.5, 12, 18, 20.2, 6, 20.2, 2.5, 12),
        ("circle", 12, 12, 3),
    ),
    "document": (
        ("poly", 5, 2.5, 14, 2.5, 19, 7.5, 19, 21.5, 5, 21.5),
        ("line", 9, 11, 15, 11), ("line", 9, 16, 15, 16),
    ),
    "phone": _PHONE,
    "sliders": (
        ("line", 3, 7, 12, 7), ("circle", 15, 7, 2.5), ("line", 18, 7, 21, 7),
        ("line", 3, 17, 6, 17), ("circle", 9, 17, 2.5), ("line", 12, 17, 21, 17),
    ),
    "puzzle": (
        ("line", 9, 7, 4, 7, 4, 20.5, 17, 20.5, 17, 15.5),
        ("line", 14, 7, 17, 7, 17, 10.5),
        ("arc", 11.5, 5, 2.8, -40, 260), ("arc", 19, 13, 2.8, -130, 260),
    ),
}
ICONS.update({
    # Monitoring state
    "dot": (("dot", 12, 12, 6),),
    "ring": (("circle", 12, 12, 6),),
    "play": (("poly", 7, 4.5, 19, 12, 7, 19.5),),
    "pause": (("line", 8, 5, 8, 19), ("line", 16, 5, 16, 19)),
    "alert": (
        ("poly", 12, 3.5, 21.5, 20, 2.5, 20), ("line", 12, 10, 12, 14), ("dot", 12, 17, 1.2),
    ),
    "speaker": _SPEAKER + (("arc", 12, 12, 4.5, -45, 90), ("arc", 12, 12, 8.5, -45, 90)),
    "speaker-off": _SPEAKER + (("line", 15.5, 9.5, 20.5, 14.5), ("line", 20.5, 9.5, 15.5, 14.5)),
    "phone-active": _PHONE + (("arc", 12, 12, 9.5, -35, 70), ("arc", 12, 12, 9.5, 145, 70)),
    # Actions
    "megaphone": (
        ("poly", 3.5, 9.5, 8, 9.5, 17, 5, 17, 18, 8, 13.5, 3.5, 13.5),
        ("line", 7, 13.5, 8.5, 20), ("line", 20.5, 9.5, 20.5, 13.5),
    ),
    "compass": (("circle", 12, 12, 9.2), ("poly", 16, 8, 13.6, 13.6, 8, 16, 10.4, 10.4)),
    "bulb": (
        ("arc", 12, 9.5, 6.5, -55, 290), ("line", 9.5, 17.5, 14.5, 17.5), ("line", 10.5, 21, 13.5, 21),
        ("line", 8.3, 14.8, 9.5, 17.5), ("line", 15.7, 14.8, 14.5, 17.5),
    ),
    "crosshair": (
        ("circle", 12, 12, 6.5), ("dot", 12, 12, 1.6), ("line", 12, 2, 12, 6), ("line", 12, 18, 12, 22),
        ("line", 2, 12, 6, 12), ("line", 18, 12, 22, 12),
    ),
    "folder": (("poly", 3, 5, 9, 5, 11.5, 8, 21, 8, 21, 19.5, 3, 19.5),),
    "refresh": (("arc", 12, 12, 8, 40, 290), ("line", 18.8, 3, 18.8, 7.5, 14.3, 7.5)),
    "download": (
        ("line", 12, 3, 12, 15), ("line", 7, 10.5, 12, 15.5, 17, 10.5), ("line", 4, 20.5, 20, 20.5),
    ),
    "bolt": (("poly", 13.5, 2.5, 5, 13.5, 11, 13.5, 10, 21.5, 19, 10, 13, 10),),
    "close": (("line", 6, 6, 18, 18), ("line", 18, 6, 6, 18)),
    "check": (("line", 4.5, 12.5, 10, 18, 19.5, 7),),
    "arrow-left": (("line", 20, 12, 4, 12), ("line", 10, 6, 4, 12, 10, 18)),
    "arrow-right": (("line", 4, 12, 20, 12), ("line", 14, 6, 20, 12, 14, 18)),
    "expand": (
        ("line", 9, 3.5, 3.5, 3.5, 3.5, 9), ("line", 15, 3.5, 20.5, 3.5, 20.5, 9),
        ("line", 9, 20.5, 3.5, 20.5, 3.5, 15), ("line", 15, 20.5, 20.5, 20.5, 20.5, 15),
    ),
    "compact": (
        ("line", 3.5, 9, 9, 9, 9, 3.5), ("line", 20.5, 9, 15, 9, 15, 3.5),
        ("line", 3.5, 15, 9, 15, 9, 20.5), ("line", 20.5, 15, 15, 15, 15, 20.5),
    ),
    "globe": (
        ("circle", 12, 12, 9.2), ("line", 3, 12, 21, 12),
        ("curve", 12, 2.8, 6.5, 7.5, 6.5, 16.5, 12, 21.2, 17.5, 16.5, 17.5, 7.5, 12, 2.8),
    ),
    "trash": (
        ("line", 4, 6.5, 20, 6.5), ("line", 9, 6, 9, 3, 15, 3, 15, 6),
        ("line", 6, 7, 7, 21, 17, 21, 18, 7),
    ),
    # List rows
    "check-circle": (("circle", 12, 12, 9.2), ("line", 7.5, 12.3, 10.8, 15.5, 16.5, 9)),
    "clock": (("circle", 12, 12, 9.2), ("line", 12, 6.5, 12, 12, 16, 14)),
    "pin": (
        ("poly", 8, 3, 16, 3, 15, 10, 18, 14, 6, 14, 9, 10), ("line", 12, 14, 12, 21.5),
    ),
    "star": (
        ("poly", 12, 2.8, 14.8, 8.9, 21.3, 9.6, 16.5, 14, 17.8, 20.6, 12, 17.3,
         6.2, 20.6, 7.5, 14, 2.7, 9.6, 9.2, 8.9),
    ),
})

_NAME = "_icon_name"
_ITEM_ROLE = Qt.ItemDataRole.UserRole + 50  # (icon name, tone) on list rows
_theme = DEFAULT_THEME_KEY


def paint_icon(painter: QPainter, name: str, rect: QRectF, color: QColor) -> None:
    """Draw icon `name` scaled into `rect`; raises KeyError for an unknown name."""
    shapes = ICONS[name]
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(rect.topLeft())
    painter.scale(rect.width() / GRID, rect.height() / GRID)
    pen = QPen(
        color, STROKE, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
    )
    for kind, *n in shapes:
        if kind == "dot":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(QPointF(n[0], n[1]), n[2], n[2])
            continue
        path = QPainterPath()
        if kind in ("line", "poly"):
            path.moveTo(n[0], n[1])
            for i in range(2, len(n), 2):
                path.lineTo(n[i], n[i + 1])
            if kind == "poly":
                path.closeSubpath()
        elif kind == "circle":
            path.addEllipse(QPointF(n[0], n[1]), n[2], n[2])
        elif kind == "rect":
            path.addRoundedRect(QRectF(*n[:4]), n[4], n[4])
        elif kind == "arc":
            box = QRectF(n[0] - n[2], n[1] - n[2], n[2] * 2, n[2] * 2)
            path.arcMoveTo(box, n[3])
            path.arcTo(box, n[3], n[4])
        else:
            path.moveTo(n[0], n[1])
            for i in range(2, len(n), 6):
                path.cubicTo(*n[i:i + 6])
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(pen)
        painter.drawPath(path)
    painter.restore()


def make_icon(name: str, normal: str, selected: str, disabled: str) -> QIcon:
    """Build a crisp icon at every common display scale, one color per state."""
    icon = QIcon()
    states = (
        (normal, QIcon.Mode.Normal, QIcon.State.Off),
        (selected, QIcon.Mode.Normal, QIcon.State.On),
        (disabled, QIcon.Mode.Disabled, QIcon.State.Off),
    )
    for color, mode, state in states:
        for scale in SCALES:
            px = round(ICON_SIZE * scale)
            pix = QPixmap(px, px)
            pix.setDevicePixelRatio(scale)
            pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pix)
            paint_icon(painter, name, QRectF(0, 0, ICON_SIZE, ICON_SIZE), QColor(color))
            painter.end()
            icon.addPixmap(pix, mode, state)
    return icon


def _color(key: str) -> str:
    return str(get_theme_palette(_theme)[key])


def _text_color(widget: QWidget) -> str:
    return widget.palette().color(widget.foregroundRole()).name()


def _draw_button(button: QAbstractButton) -> None:
    text = _text_color(button)
    # Accent colors outrank :checked in the stylesheet, so accented buttons keep one color
    checked = text if button.property("accent") else _color("text_bright")
    button.setIcon(make_icon(button.property(_NAME), text, checked, _color("text_muted")))


def set_icon(button: QAbstractButton, name: str, trailing: bool = False) -> None:
    """Give a button an icon in its own text color. Call again after changing `accent`."""
    button.setProperty(_NAME, name)
    button.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
    if trailing:
        button.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    _draw_button(button)


def set_action_icon(action: QAction, name: str) -> None:
    """Give a menu entry an icon; the menu's own text color applies on `refresh_icons`."""
    action.setProperty(_NAME, name)
    action.setIcon(make_icon(name, _color("text"), _color("text"), _color("text_muted")))


def set_tab_icon(tabs: QTabWidget, page: QWidget, name: str) -> None:
    page.setProperty(_NAME, name)
    tabs.setTabIcon(
        tabs.indexOf(page),
        make_icon(name, _color("text_muted"), _color("text_bright"), _color("text_muted")),
    )


def set_item_icon(item: QListWidgetItem, name: str, tone: str = "muted") -> None:
    """Give a list row a status icon colored by meaning (see `styles.TONE_KEYS`)."""
    item.setData(_ITEM_ROLE, (name, tone))
    color = _color(TONE_KEYS[tone])
    item.setIcon(make_icon(name, color, color, _color("text_muted")))


def refresh_icons(root: QWidget, theme: str | None = None, menus: tuple[QMenu, ...] = ()) -> None:
    """Redraw every icon below `root`. Pass `theme` on a switch; `menus` adds parentless menus."""
    global _theme
    if theme is not None:
        _theme = normalize_theme_key(theme)
    for button in root.findChildren(QAbstractButton):
        if button.property(_NAME):
            button.ensurePolished()
            _draw_button(button)
    for tabs in root.findChildren(QTabWidget):
        for i in range(tabs.count()):
            if tabs.widget(i).property(_NAME):
                set_tab_icon(tabs, tabs.widget(i), tabs.widget(i).property(_NAME))
    for rows in root.findChildren(QListWidget):
        for i in range(rows.count()):
            data = rows.item(i).data(_ITEM_ROLE)
            if data:
                set_item_icon(rows.item(i), *data)
    for menu in (*root.findChildren(QMenu), *menus):
        menu.ensurePolished()
        text = _text_color(menu)
        for action in menu.actions():
            name = action.property(_NAME)
            if name:
                action.setIcon(make_icon(name, text, text, _color("text_muted")))


class IconLabel(QLabel):
    """Label with a leading icon, painted live in the label's current text color."""

    GAP = 6

    def __init__(self, icon: str, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._icon = icon
        self.setIndent(ICON_SIZE + self.GAP)

    @property
    def icon_name(self) -> str:
        return self._icon

    def set_icon(self, name: str) -> None:
        self._icon = name
        self.update()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        area = self.contentsRect()
        top = area.top() + (area.height() - ICON_SIZE) / 2
        painter = QPainter(self)
        paint_icon(
            painter, self._icon, QRectF(area.left(), top, ICON_SIZE, ICON_SIZE),
            self.palette().color(self.foregroundRole()),
        )
        painter.end()
