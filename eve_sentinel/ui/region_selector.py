"""DPI-safe multi-monitor fullscreen region selector using mss physical desktop snapshot."""

from __future__ import annotations

from typing import Optional

import cv2
import mss
import numpy as np
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QVBoxLayout, QWidget

from ..models import RectRegion
from .styles import set_tone


class RegionSelectorOverlay(QWidget):
    """Captures the full virtual desktop with mss and lets the user drag a box.

    Mapping widget ratios back onto mss.monitors[0] physical pixel coordinates
    eliminates Windows mixed-DPI scaling offsets across multi-monitor setups.
    """

    region_selected = Signal(object)  # RectRegion
    cancelled = Signal()

    def __init__(self, hint_text: str = "左键拖动框选目标区域 · 右键或 ESC 取消") -> None:
        super().__init__(None)
        self._hint_text = hint_text
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self._phys_monitor: dict[str, int] = {"left": 0, "top": 0, "width": 1920, "height": 1080}
        self._bg_pixmap: Optional[QPixmap] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def start_selection(self) -> None:
        # 1. Capture entire physical virtual desktop via mss
        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            mon = dict(sct.monitors[0])
            self._phys_monitor = mon
            shot = sct.grab(mon)
            bgra = np.asarray(shot, dtype=np.uint8)
            rgb = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB)
            h, w, _ = rgb.shape
            qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
            self._bg_pixmap = QPixmap.fromImage(qimg)

        # 2. Cover entire Qt virtual desktop geometry
        screens = QGuiApplication.screens()
        if screens:
            virtual_rect = screens[0].geometry()
            for scr in screens[1:]:
                virtual_rect = virtual_rect.united(scr.geometry())
        else:
            virtual_rect = QRect(0, 0, 1920, 1080)

        self.setGeometry(virtual_rect)
        self.show()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        if self._bg_pixmap is not None:
            painter.drawPixmap(self.rect(), self._bg_pixmap)

        # Dark translucent veil
        painter.fillRect(self.rect(), QColor(5, 10, 18, 130))

        # Draw active selection cutout
        sel_rect = self._selection_rect()
        if sel_rect is not None and sel_rect.width() > 2 and sel_rect.height() > 2:
            if self._bg_pixmap is not None:
                # Re-draw crisp un-dimmed region inside selection
                sx = sel_rect.x() * self._bg_pixmap.width() / max(1, self.width())
                sy = sel_rect.y() * self._bg_pixmap.height() / max(1, self.height())
                sw = sel_rect.width() * self._bg_pixmap.width() / max(1, self.width())
                sh = sel_rect.height() * self._bg_pixmap.height() / max(1, self.height())
                painter.drawPixmap(sel_rect, self._bg_pixmap, QRect(int(sx), int(sy), int(sw), int(sh)))

            pen = QPen(QColor("#38bdf8"), 2)
            painter.setPen(pen)
            painter.drawRect(sel_rect)

            phys = self._to_physical_region(sel_rect)
            badge = f"{phys.width} x {phys.height}  ({phys.left}, {phys.top})"
            label_y = max(24, sel_rect.top() - 8)
            painter.fillRect(sel_rect.left(), label_y - 20, 210, 22, QColor(10, 18, 28, 220))
            painter.setPen(QColor("#7dd3fc"))
            painter.drawText(sel_rect.left() + 6, label_y - 4, badge)

        # Instruction banner at top-center of primary screen
        primary_geo = QGuiApplication.primaryScreen().geometry()
        banner_w = 520
        banner_h = 38
        local_center_x = (primary_geo.x() - self.geometry().x()) + primary_geo.width() // 2
        banner_rect = QRect(local_center_x - banner_w // 2, 24, banner_w, banner_h)
        painter.fillRect(banner_rect, QColor(11, 20, 34, 235))
        painter.setPen(QPen(QColor("#38bdf8"), 1))
        painter.drawRect(banner_rect)
        painter.setPen(QColor("#f8fafc"))
        painter.drawText(banner_rect, Qt.AlignmentFlag.AlignCenter, self._hint_text)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.close()
            self.cancelled.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            self._current = event.position().toPoint()
            sel = self._selection_rect()
            self._origin = None
            self._current = None
            self.close()
            if sel is not None:
                phys = self._to_physical_region(sel)
                if phys.is_valid():
                    self.region_selected.emit(phys)
                    return
            self.cancelled.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            self.cancelled.emit()

    def _selection_rect(self) -> Optional[QRect]:
        if self._origin is None or self._current is None:
            return None
        return QRect(self._origin, self._current).normalized()

    def _to_physical_region(self, rect: QRect) -> RectRegion:
        w_widget = max(1, self.width())
        h_widget = max(1, self.height())
        phys_w = self._phys_monitor["width"]
        phys_h = self._phys_monitor["height"]
        left = self._phys_monitor["left"] + int(round(rect.left() * phys_w / w_widget))
        top = self._phys_monitor["top"] + int(round(rect.top() * phys_h / h_widget))
        width = int(round(rect.width() * phys_w / w_widget))
        height = int(round(rect.height() * phys_h / h_widget))
        return RectRegion(left=left, top=top, width=width, height=height)


class _WindowCropCanvas(QWidget):
    """Interactive image canvas mapping mouse drags back to exact window-relative pixel coords."""

    region_selected = Signal(object)  # RectRegion
    cancelled = Signal()

    def __init__(self, pixmap: QPixmap, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._pixmap = pixmap
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)

    def _target_rect(self) -> QRect:
        pw, ph = max(1, self._pixmap.width()), max(1, self._pixmap.height())
        scale = min(self.width() / pw, self.height() / ph)
        dw, dh = max(1, int(pw * scale)), max(1, int(ph * scale))
        ox = (self.width() - dw) // 2
        oy = (self.height() - dh) // 2
        return QRect(ox, oy, dw, dh)

    def _selection_rect(self) -> Optional[QRect]:
        if self._origin is None or self._current is None:
            return None
        tr = self._target_rect()
        return QRect(self._origin, self._current).normalized().intersected(tr)

    def _to_window_region(self, sel: QRect) -> RectRegion:
        tr = self._target_rect()
        pw, ph = self._pixmap.width(), self._pixmap.height()
        left = int(round((sel.left() - tr.left()) * pw / max(1, tr.width())))
        top = int(round((sel.top() - tr.top()) * ph / max(1, tr.height())))
        width = int(round(sel.width() * pw / max(1, tr.width())))
        height = int(round(sel.height() * ph / max(1, tr.height())))
        return RectRegion(left=max(0, left), top=max(0, top), width=width, height=height)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#060a10"))
        tr = self._target_rect()
        p.drawPixmap(tr, self._pixmap)
        p.fillRect(tr, QColor(5, 10, 18, 120))

        sel = self._selection_rect()
        if sel is not None and sel.width() > 2 and sel.height() > 2:
            reg = self._to_window_region(sel)
            src = QRect(reg.left, reg.top, reg.width, reg.height)
            p.drawPixmap(sel, self._pixmap, src)
            p.setPen(QPen(QColor("#38bdf8"), 2))
            p.drawRect(sel)
            badge = f"窗口相对: ({reg.left}, {reg.top}) · {reg.width}×{reg.height} px"
            ly = max(22, sel.top() - 6)
            p.fillRect(sel.left(), ly - 18, 250, 20, QColor(10, 18, 28, 230))
            p.setPen(QColor("#7dd3fc"))
            p.drawText(sel.left() + 6, ly - 4, badge)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            self._current = event.position().toPoint()
            sel = self._selection_rect()
            self._origin = None
            self._current = None
            if sel is not None:
                reg = self._to_window_region(sel)
                if reg.is_valid():
                    self.region_selected.emit(reg)
                    return
            self.cancelled.emit()


class WindowRegionPickerDialog(QDialog):
    """Modal picker displaying a captured target window so the user drags window-relative coords."""

    def __init__(
        self,
        window_bgr: np.ndarray,
        window_title: str,
        hint_text: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.selected_region: Optional[RectRegion] = None
        self.setWindowTitle(f"窗口内框选 · {window_title}")

        rgb = cv2.cvtColor(window_bgr, cv2.COLOR_BGR2RGB)
        h, w, _ = rgb.shape
        qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg)

        scr = QGuiApplication.primaryScreen()
        avail = scr.availableGeometry() if scr else QRect(0, 0, 1600, 900)
        self.resize(
            min(int(avail.width() * 0.88), max(840, w)),
            min(int(avail.height() * 0.88), max(560, h + 46)),
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        lbl = QLabel(f"{hint_text}  （目标窗口：{window_title} · {w}×{h} px）")
        set_tone(lbl, "info", strong=True)
        lbl.setStyleSheet("padding: 2px 4px;")
        layout.addWidget(lbl)

        self._canvas = _WindowCropCanvas(pix, self)
        self._canvas.region_selected.connect(self._on_selected)
        self._canvas.cancelled.connect(self.reject)
        layout.addWidget(self._canvas, 1)

    def _on_selected(self, reg: RectRegion) -> None:
        self.selected_region = reg
        self.accept()
