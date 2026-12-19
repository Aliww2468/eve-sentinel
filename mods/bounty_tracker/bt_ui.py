"""Qt widgets for bounty_tracker: floating overlay, sparkline, and main-window tab."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from bt_store import BountyStore, fmt_isk, split_ess


class Sparkline(QWidget):
    """Tiny cumulative-ISK trend line."""

    def __init__(self, parent: Optional[QWidget] = None, color: str = "#fbbf24") -> None:
        super().__init__(parent)
        self._pts: list[tuple[float, float]] = []
        self._color = QColor(color)
        self.setMinimumHeight(36)

    def set_points(self, pts: list[tuple[float, float]]) -> None:
        self._pts = pts
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width() - 4, self.height() - 6
        if len(self._pts) < 2 or w <= 0 or h <= 0:
            p.setPen(QColor("#64748b"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "等待赏金数据…")
            return
        xs = [t for t, _ in self._pts]
        ys = [v for _, v in self._pts]
        x0, x1 = xs[0], xs[-1]
        y0, y1 = min(ys), max(ys)
        dx = (x1 - x0) or 1.0
        dy = (y1 - y0) or 1.0
        poly = QPolygonF([
            QPointF(2 + (x - x0) / dx * w, 3 + h - (y - y0) / dy * h) for x, y in self._pts
        ])
        p.setPen(QPen(self._color, 1.6))
        p.drawPolyline(poly)


class BountyOverlay(QWidget):
    """Frameless, always-on-top, draggable translucent bounty HUD."""

    def __init__(
        self,
        store: BountyStore,
        get_cfg: Callable[[], dict],
        on_moved: Callable[[int, int], None],
    ) -> None:
        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        super().__init__(None, flags)
        self._store = store
        self._get_cfg = get_cfg
        self._on_moved = on_moved
        self._drag: Optional[QPointF] = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)
        self.lbl = QLabel("")
        self.lbl.setTextFormat(Qt.TextFormat.RichText)
        self.lbl.setStyleSheet("color:#e2e8f0; font-size:12px;")
        self.spark = Sparkline(self)
        lay.addWidget(self.lbl)
        lay.addWidget(self.spark)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(1000)
        self.refresh()

    def paintEvent(self, _ev) -> None:  # noqa: N802
        p = QPainter(self)
        alpha = int(max(0.2, min(1.0, float(self._get_cfg().get("overlay_opacity", 0.82)))) * 255)
        p.setBrush(QColor(15, 23, 42, alpha))
        p.setPen(QPen(QColor(251, 191, 36, 140), 1))
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 9, 9)

    def refresh(self) -> None:
        cfg = self._get_cfg()
        ratio = float(cfg.get("ess_ratio", 30)) / 100.0
        rows = self._store.session_rows()
        head = (
            "<tr style='color:#94a3b8'><td>角色</td><td align=right>跳</td>"
            "<td align=right>到手</td><td align=right>ESS暂存</td>"
            "<td align=right>/h</td></tr>"
        )
        body, tot_r, tot_e, tot_t = "", 0.0, 0.0, 0
        for r in rows:
            _, ess = split_ess(r["isk"], ratio)
            tot_r, tot_e, tot_t = tot_r + r["isk"], tot_e + ess, tot_t + r["ticks"]
            body += (
                f"<tr><td>{r['name']}</td><td align=right>{r['ticks']}</td>"
                f"<td align=right style='color:#fbbf24'>{fmt_isk(r['isk'])}</td>"
                f"<td align=right style='color:#a78bfa'>{fmt_isk(ess)}</td>"
                f"<td align=right>{fmt_isk(r['rate'])}</td></tr>"
            )
        if not rows:
            body = "<tr><td colspan=5 style='color:#64748b'>暂无赏金记录</td></tr>"
        rate = sum(r["rate"] for r in rows)
        foot = (
            f"<tr style='color:#34d399'><td>合计</td><td align=right>{tot_t}</td>"
            f"<td align=right>{fmt_isk(tot_r)}</td><td align=right>{fmt_isk(tot_e)}</td>"
            f"<td align=right>{fmt_isk(rate)}</td></tr>"
        ) if rows else ""
        self.lbl.setText(f"<table cellspacing=3>{head}{body}{foot}</table>")
        self.spark.set_points(self._store.trend_points())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, bool(cfg.get("click_through", False)))
        self.adjustSize()

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == Qt.MouseButton.LeftButton:
            self._drag = ev.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        if self._drag is not None:
            self.move((ev.globalPosition() - self._drag).toPoint())

    def mouseReleaseEvent(self, _ev) -> None:  # noqa: N802
        if self._drag is not None:
            self._drag = None
            self._on_moved(self.x(), self.y())

    def shutdown(self) -> None:
        self._timer.stop()
        self.close()
        self.deleteLater()


class BountyTab(QWidget):
    """Main-window tab: day / week / all-time totals per character + session reset."""

    def __init__(self, store: BountyStore, get_cfg: Callable[[], dict], parent=None) -> None:
        from PySide6.QtWidgets import (
            QHBoxLayout, QHeaderView, QMessageBox, QPushButton, QTableWidget,
        )

        super().__init__(parent)
        self._store, self._get_cfg = store, get_cfg
        self._QTableWidgetItem = None
        root = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.lbl_sum = QLabel("")
        self.lbl_sum.setStyleSheet("font-weight:700; font-size:14px;")
        btn_sess = QPushButton("重置本次会话")
        btn_sess.clicked.connect(lambda: (self._store.reset_session(), self.refresh()))
        btn_all = QPushButton("清空全部历史")
        btn_all.clicked.connect(self._confirm_clear_all)
        bar.addWidget(self.lbl_sum, 1)
        bar.addWidget(btn_sess)
        bar.addWidget(btn_all)
        root.addLayout(bar)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["角色", "今日到手", "本周到手", "累计到手", "累计 ESS 暂存", "累计总赏金", "累计跳数"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.table, 1)
        self._msgbox = QMessageBox
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(2000)
        self.refresh()

    def _confirm_clear_all(self) -> None:
        r = self._msgbox.question(self, "清空赏金历史", "确定清空所有角色的赏金历史？此操作不可恢复。")
        if r == self._msgbox.StandardButton.Yes:
            self._store.reset_all()
            self.refresh()

    def refresh(self) -> None:
        from PySide6.QtWidgets import QTableWidgetItem

        ratio = float(self._get_cfg().get("ess_ratio", 30)) / 100.0
        day = self._store.period_totals("day")
        week = self._store.period_totals("week")
        allt = self._store.period_totals("all")
        ids = sorted(allt, key=lambda c: allt[c]["isk"], reverse=True)
        self.table.setRowCount(len(ids))
        g_sum = r_sum = 0.0
        for i, cid in enumerate(ids):
            recv = allt[cid]["isk"]
            gross, ess = split_ess(recv, ratio)
            g_sum, r_sum = g_sum + gross, r_sum + recv
            cells = [
                self._store.names.get(cid, cid),
                fmt_isk(day.get(cid, {}).get("isk", 0.0)),
                fmt_isk(week.get(cid, {}).get("isk", 0.0)),
                fmt_isk(recv), fmt_isk(ess), fmt_isk(gross), str(allt[cid]["ticks"]),
            ]
            for j, txt in enumerate(cells):
                self.table.setItem(i, j, QTableWidgetItem(txt))
        self.lbl_sum.setText(
            f"累计到手 {fmt_isk(r_sum)} ISK · 含 ESS 总赏金 {fmt_isk(g_sum)} ISK（ESS 比例 {ratio * 100:.0f}%）"
        )

    def shutdown(self) -> None:
        self._timer.stop()
