"""Interactive spotlight overlay tour for key MainWindow controls."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Sequence, Union

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .icons import refresh_icons, set_icon
from .styles import get_theme_palette


@dataclass
class TourStep:
    """One highlighted step during the main-window spotlight tour."""

    target_getter: Callable[[], Union[Optional[QWidget], Sequence[Optional[QWidget]]]]
    title: str
    description: str
    before_show: Optional[Callable[[], None]] = None


def paint_spotlight_backdrop(
    painter: QPainter,
    canvas_rect: QRect,
    spotlight_rects: list[QRect],
    card_rect: Optional[QRect] = None,
    card_placement: str = "center",
) -> None:
    """Render shared neutral cinema-black backdrop + warm-white spotlight glow."""
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.OddEvenFill)
    path.addRect(QRectF(canvas_rect))
    for sr in spotlight_rects:
        if sr.isValid():
            path.addRoundedRect(QRectF(sr), 10.0, 10.0)

    painter.fillPath(path, QColor(3, 5, 9, 206))

    for sr in spotlight_rects:
        if not sr.isValid():
            continue
        tr = QRectF(sr)
        rad = max(tr.width(), tr.height()) * 0.65
        grad = QRadialGradient(tr.center(), max(24.0, rad))
        grad.setColorAt(0.0, QColor(255, 252, 240, 20))
        grad.setColorAt(0.65, QColor(255, 255, 255, 9))
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRoundedRect(tr, 10.0, 10.0)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 252, 240, 14), 9.0))
        painter.drawRoundedRect(tr, 10.0, 10.0)
        painter.setPen(QPen(QColor(255, 252, 240, 36), 4.5))
        painter.drawRoundedRect(tr, 10.0, 10.0)
        painter.setPen(QPen(QColor(228, 232, 242, 165), 1.4))
        painter.drawRoundedRect(tr, 10.0, 10.0)

    if card_rect is not None and card_rect.isValid():
        cr = QRectF(card_rect)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 252, 240, 14), 9.0))
        painter.drawRoundedRect(cr, 14.0, 14.0)

        if spotlight_rects and card_placement in ("below", "above"):
            target0 = spotlight_rects[0]
            ax = max(card_rect.left() + 18, min(card_rect.right() - 18, target0.center().x()))
            painter.setBrush(QColor("#13161d"))
            painter.setPen(QPen(QColor(255, 255, 255, 105), 1.2))
            if card_placement == "below":
                by = float(card_rect.top()) + 0.5
                painter.drawPolygon(QPolygonF([QPointF(ax - 7, by), QPointF(ax + 7, by), QPointF(ax, by - 7.5)]))
            else:
                by = float(card_rect.bottom()) + 0.5
                painter.drawPolygon(QPolygonF([QPointF(ax - 7, by), QPointF(ax + 7, by), QPointF(ax, by + 7.5)]))


class SpotlightTourOverlay(QWidget):
    """Full-window semi-transparent spotlight mask with floating guide card."""

    def __init__(
        self,
        host_window: QMainWindow,
        steps: list[TourStep],
        theme_key: str = "caldari_blue",
        on_finished: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(host_window)
        self._host = host_window
        self._steps = list(steps)
        self._theme_key = theme_key
        self._on_finished = on_finished
        self._index = 0
        self._closed = False
        self._target_rect = QRect()
        self._card_placement = "center"

        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._host.installEventFilter(self)

        self._build_card()
        self.setGeometry(self._host.rect())
        self.show()
        self.raise_()
        self._show_step(0)

    @property
    def current_index(self) -> int:
        return self._index

    @property
    def target_rect(self) -> QRect:
        return QRect(self._target_rect)

    def _build_card(self) -> None:
        card_bg = "#13161d"
        card_border = "rgba(255, 255, 255, 0.16)"
        badge_bg = "rgba(255, 255, 255, 0.10)"
        badge_fg = "#e2e6ef"
        text = "#e8ecf4"
        desc_color = "#c4c9d4"
        muted = "#7c8294"
        sec_bg = "#202531"
        sec_hover = "#2b3242"
        sec_border = "rgba(255, 255, 255, 0.14)"
        pri_bg = "#293040"
        pri_fg = "#edf1f7"
        pri_hover = "#353f54"

        self.card = QFrame(self)
        self.card.setObjectName("SpotlightTourCard")
        self.card.setStyleSheet(
            f"QFrame#SpotlightTourCard {{"
            f"background-color: {card_bg};"
            f"border: 1px solid {card_border};"
            f"border-radius: 12px;"
            f"}}"
        )
        self.card.setFixedWidth(410)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        self.lbl_badge = QLabel("1 / 5")
        self.lbl_badge.setStyleSheet(
            f"background-color: {badge_bg}; color: {badge_fg}; "
            f"border-radius: 8px; padding: 2px 9px; font-weight: 700;"
        )
        self.lbl_title = QLabel("")
        self.lbl_title.setStyleSheet(
            f"color: {text}; font-size: 15px; font-weight: 700; background: transparent;"
        )
        self.lbl_title.setWordWrap(True)
        head.addWidget(self.lbl_badge)
        head.addWidget(self.lbl_title, 1)
        lay.addLayout(head)

        self.lbl_desc = QLabel("")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setStyleSheet(
            f"color: {desc_color}; font-size: 13px; line-height: 1.48; background: transparent;"
        )
        lay.addWidget(self.lbl_desc)

        self.lbl_hint = QLabel("快捷键：Enter / → 下一步 · ← 上一步 · ESC 结束导览")
        self.lbl_hint.setStyleSheet(f"color: {muted}; font-size: 11px; background: transparent;")
        lay.addWidget(self.lbl_hint)

        sec_btn_ss = (
            f"QPushButton {{ background-color: {sec_bg}; color: {text}; border: 1px solid {sec_border}; "
            f"border-radius: 8px; padding: 6px 12px; }}"
            f"QPushButton:hover {{ background-color: {sec_hover}; }}"
            f"QPushButton:disabled {{ opacity: 0.45; }}"
        )
        pri_btn_ss = (
            f"QPushButton {{ background-color: {pri_bg}; color: {pri_fg}; border: 1px solid #7a8499; "
            f"border-radius: 8px; padding: 6px 14px; font-weight: 700; }}"
            f"QPushButton:hover {{ background-color: {pri_hover}; border-color: #9aa3b5; }}"
        )

        btns = QHBoxLayout()
        btns.setSpacing(8)
        self.btn_skip = QPushButton("跳过导览")
        self.btn_skip.setStyleSheet(sec_btn_ss)
        self.btn_skip.clicked.connect(self.finish_tour)

        self.btn_prev = QPushButton("上一步")
        self.btn_prev.setStyleSheet(sec_btn_ss)
        set_icon(self.btn_prev, "arrow-left")
        self.btn_prev.clicked.connect(self.prev_step)

        self.btn_next = QPushButton("下一步")
        self.btn_next.setStyleSheet(pri_btn_ss)
        set_icon(self.btn_next, "arrow-right", trailing=True)
        self.btn_next.clicked.connect(self.next_step)

        btns.addWidget(self.btn_skip)
        btns.addStretch()
        btns.addWidget(self.btn_prev)
        btns.addWidget(self.btn_next)
        lay.addLayout(btns)
        refresh_icons(self.card)

    def _show_step(self, index: int) -> None:
        if not self._steps:
            self.finish_tour()
            return
        self._index = max(0, min(len(self._steps) - 1, index))
        step = self._steps[self._index]
        if step.before_show is not None:
            try:
                step.before_show()
            except Exception:
                pass

        self.lbl_badge.setText(f"{self._index + 1} / {len(self._steps)}")
        self.lbl_title.setText(step.title)
        self.lbl_desc.setText(step.description)
        self.btn_prev.setEnabled(self._index > 0)
        is_last = self._index == len(self._steps) - 1
        self.btn_next.setText("完成导览" if is_last else "下一步")
        set_icon(self.btn_next, "check" if is_last else "arrow-right", trailing=True)

        self._recompute_layout()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _recompute_layout(self) -> None:
        self.setGeometry(self._host.rect())
        self._target_rect = QRect()
        if 0 <= self._index < len(self._steps):
            raw_res = None
            try:
                raw_res = self._steps[self._index].target_getter()
            except Exception:
                raw_res = None
            widgets = (
                list(raw_res)
                if isinstance(raw_res, (list, tuple))
                else ([raw_res] if raw_res is not None else [])
            )
            union_rect = QRect()
            for w in widgets:
                if w is not None and w.isVisible():
                    tl = self.mapFromGlobal(w.mapToGlobal(QPoint(0, 0)))
                    r = QRect(tl, w.size())
                    union_rect = r if not union_rect.isValid() else union_rect.united(r)
            if union_rect.isValid():
                self._target_rect = union_rect.adjusted(-6, -6, 6, 6).intersected(
                    self.rect().adjusted(4, 4, -4, -4)
                )

        self.card.adjustSize()
        cw = self.card.width()
        ch = self.card.height()
        margin = 16

        if self._target_rect.isValid():
            cx = self._target_rect.center().x() - cw // 2
            cx = max(margin, min(self.width() - cw - margin, cx))
            below_y = self._target_rect.bottom() + 14
            above_y = self._target_rect.top() - ch - 14
            if below_y + ch <= self.height() - margin:
                cy = below_y
                self._card_placement = "below"
            elif above_y >= margin:
                cy = above_y
                self._card_placement = "above"
            else:
                cy = max(
                    margin,
                    min(self.height() - ch - margin, self._target_rect.bottom() - ch - 22),
                )
                self._card_placement = "inside_bottom"
        else:
            cx = max(margin, (self.width() - cw) // 2)
            cy = max(margin, (self.height() - ch) // 2)
            self._card_placement = "center"

        self.card.move(cx, cy)
        self.update()

    def next_step(self) -> None:
        if self._index + 1 >= len(self._steps):
            self.finish_tour()
        else:
            self._show_step(self._index + 1)

    def prev_step(self) -> None:
        if self._index > 0:
            self._show_step(self._index - 1)

    def finish_tour(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._host.removeEventFilter(self)
        except Exception:
            pass
        self.hide()
        if self._on_finished is not None:
            try:
                self._on_finished()
            except Exception:
                pass
        self.deleteLater()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._host and not self._closed:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.LayoutRequest):
                self._recompute_layout()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.finish_tour()
            return
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.next_step()
            return
        if key == Qt.Key.Key_Left:
            self.prev_step()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        # Absorb clicks outside the floating card so underlying buttons aren't accidentally triggered
        if not self.card.geometry().contains(event.pos()):
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        targets = [self._target_rect] if self._target_rect.isValid() else []
        paint_spotlight_backdrop(
            painter=p,
            canvas_rect=self.rect(),
            spotlight_rects=targets,
            card_rect=self.card.geometry(),
            card_placement=self._card_placement,
        )
        p.end()
