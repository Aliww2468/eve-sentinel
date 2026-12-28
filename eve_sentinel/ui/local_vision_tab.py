"""Desktop Local vision configuration and live calibration preview tab."""

from __future__ import annotations

from typing import Callable, Optional

import cv2
import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.controller import SentinelController
from ..core.window_capture import (
    capture_window_bgr,
    extract_eve_character_from_title,
    find_window_by_title,
    list_capture_windows,
)
from ..models import LocalWatchZone, RectRegion
from .region_selector import RegionSelectorOverlay, WindowRegionPickerDialog
from .icons import set_item_icon
from .styles import set_tone


def _bgr_to_full_pixmap(bgr: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w, _ = rgb.shape
    qimg = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


def _format_rect(r: Optional[RectRegion], mode: str = "desktop") -> str:
    if not r or not r.is_valid():
        return "未框选"
    prefix = "窗口相对 " if mode == "window" else "桌面 "
    return f"{prefix}({r.left}, {r.top}) · {r.width}×{r.height} px"


class FullPreviewDialog(QDialog):
    """Pop-out scrollable dialog displaying the uncropped 1:1 / 2x calibration preview."""

    def __init__(
        self,
        title: str,
        summary: str,
        member_pix: Optional[QPixmap],
        header_pix: Optional[QPixmap],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"完整校准预览 · {title}")
        self.resize(620, 760)
        self._member_pix = member_pix
        self._header_pix = header_pix
        self._scale = 1.5

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        lbl_sum = QLabel(summary)
        lbl_sum.setWordWrap(True)
        set_tone(lbl_sum, "info", strong=True)
        top.addWidget(lbl_sum, 1)

        btn_1x = QPushButton("100%")
        btn_15x = QPushButton("150%")
        btn_2x = QPushButton("200%")
        btn_1x.clicked.connect(lambda: self._set_scale(1.0))
        btn_15x.clicked.connect(lambda: self._set_scale(1.5))
        btn_2x.clicked.connect(lambda: self._set_scale(2.0))
        top.addWidget(btn_1x)
        top.addWidget(btn_15x)
        top.addWidget(btn_2x)
        layout.addLayout(top)

        if header_pix is not None and not header_pix.isNull():
            hdr_box = QGroupBox("标题人数区域")
            hb = QVBoxLayout(hdr_box)
            self.lbl_hdr = QLabel()
            self.lbl_hdr.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            hb.addWidget(self.lbl_hdr)
            layout.addWidget(hdr_box)
        else:
            self.lbl_hdr = None

        mem_box = QGroupBox("成员列表完整标注图（可上下滚动）")
        mb = QVBoxLayout(mem_box)
        scroll = QScrollArea()
        scroll.setWidgetResizable(False)
        scroll.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.lbl_mem = QLabel("无成员列表截图")
        self.lbl_mem.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(self.lbl_mem)
        mb.addWidget(scroll, 1)
        layout.addWidget(mem_box, 1)

        self._render()

    def _set_scale(self, scale: float) -> None:
        self._scale = scale
        self._render()

    def _render(self) -> None:
        if self._member_pix is not None and not self._member_pix.isNull():
            scaled = self._member_pix.scaled(
                max(1, int(self._member_pix.width() * self._scale)),
                max(1, int(self._member_pix.height() * self._scale)),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self.lbl_mem.setPixmap(scaled)
            self.lbl_mem.resize(scaled.size())
        if self.lbl_hdr is not None and self._header_pix is not None and not self._header_pix.isNull():
            scaled_h = self._header_pix.scaled(
                max(1, int(self._header_pix.width() * self._scale)),
                max(1, int(self._header_pix.height() * self._scale)),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self.lbl_hdr.setPixmap(scaled_h)


class LocalVisionTab(QWidget):
    """Multi-box Local zone management, screen box selection, and calibration preview."""

    zones_changed = Signal(list)  # list[LocalWatchZone]

    def __init__(
        self,
        controller: SentinelController,
        hide_parent_window: Callable[[], None],
        show_parent_window: Callable[[], None],
    ) -> None:
        super().__init__()
        self._controller = controller
        self._hide_parent = hide_parent_window
        self._show_parent = show_parent_window
        self._zones: list[LocalWatchZone] = [
            LocalWatchZone.from_dict(z.to_dict()) for z in controller.config.local_zones
        ]
        self._loading_form = False
        self._overlay: Optional[RegionSelectorOverlay] = None
        self._last_member_pix: Optional[QPixmap] = None
        self._last_header_pix: Optional[QPixmap] = None
        self._last_summary: str = ""

        self._build_ui()
        self._refresh_zone_list()

    def get_zones(self) -> list[LocalWatchZone]:
        return [LocalWatchZone.from_dict(z.to_dict()) for z in self._zones]

    def set_zones(self, zones: list[LocalWatchZone]) -> None:
        """Replace displayed zones from an external config update (e.g., onboarding wizard)."""
        self._zones = [LocalWatchZone.from_dict(z.to_dict()) for z in zones]
        self._refresh_zone_list(select_idx=0 if self._zones else -1)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(12)

        # Left panel: multi-box zone list
        left_box = QGroupBox("多开 Local 监控区列表")
        left_layout = QVBoxLayout(left_box)

        self.zone_list = QListWidget()
        self.zone_list.currentRowChanged.connect(self._on_zone_selected)
        left_layout.addWidget(self.zone_list)

        btn_row = QHBoxLayout()
        self.btn_add = QPushButton("+ 新增监控区")
        self.btn_add.setProperty("accent", "primary")
        self.btn_add.clicked.connect(self._add_zone)
        self.btn_del = QPushButton("删除")
        self.btn_del.setProperty("accent", "danger")
        self.btn_del.clicked.connect(self._delete_zone)
        btn_row.addWidget(self.btn_add)
        btn_row.addWidget(self.btn_del)
        left_layout.addLayout(btn_row)

        tip = QLabel(
            "提示：建议在 EVE 本地频道右上角齿轮勾选\n"
            "「显示紧凑成员列表」，白名与声望识别最稳。\n"
            "因 EVE 列表中自己名字旁没有蓝绿标，默认开启"
            "「自身无标抵消 = 1」，全友军星系不会误报白名。"
        )
        tip.setWordWrap(True)
        set_tone(tip, "muted")
        tip.setStyleSheet("font-size: 12px; padding-top: 4px;")
        left_layout.addWidget(tip)
        left_box.setFixedWidth(250)
        root.addWidget(left_box)

        # Right panel: scrollable editor + calibration preview
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.editor_container = QWidget()
        right_layout = QVBoxLayout(self.editor_container)
        right_layout.setContentsMargins(0, 0, 6, 0)
        right_layout.setSpacing(10)

        # Basic & region settings
        basic_box = QGroupBox("监控区基础配置与屏幕框选")
        form = QFormLayout(basic_box)

        self.chk_enabled = QCheckBox("启用此监控区")
        self.chk_enabled.toggled.connect(self._save_current_form)
        form.addRow("状态：", self.chk_enabled)

        self.edit_name = QLineEdit()
        self.edit_name.setPlaceholderText("例如：主号-刷怪船 / 小号-哨兵")
        self.edit_name.textEdited.connect(self._save_current_form)
        form.addRow("监控区名称：", self.edit_name)

        self.edit_char = QLineEdit()
        self.edit_char.setPlaceholderText("选填：绑定角色名，过星门切本地时自动静默缓冲")
        self.edit_char.textEdited.connect(self._save_current_form)
        form.addRow("绑定角色名：", self.edit_char)

        # Capture mode switch: Desktop (mss) vs Per-Window (PrintWindow)
        self.combo_capture_mode = QComboBox()
        self.combo_capture_mode.addItem("桌面捕捉（按屏幕固定坐标 · mss）", "desktop")
        self.combo_capture_mode.addItem("窗口捕捉（绑定 EVE 窗口 · 移动跟随 & 遮挡可抓）", "window")
        self.combo_capture_mode.currentIndexChanged.connect(self._on_capture_mode_changed)
        form.addRow("捕捉方式：", self.combo_capture_mode)

        # Target window selector (visible in window capture mode)
        self.window_row_widget = QWidget()
        win_row = QHBoxLayout(self.window_row_widget)
        win_row.setContentsMargins(0, 0, 0, 0)
        win_row.setSpacing(6)
        self.combo_window = QComboBox()
        self.combo_window.setEditable(True)
        self.combo_window.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if self.combo_window.lineEdit():
            self.combo_window.lineEdit().setPlaceholderText("选择或输入目标窗口标题（如 EVE - 角色名）")
        self.combo_window.currentTextChanged.connect(self._on_window_text_changed)
        self.btn_refresh_windows = QPushButton("刷新窗口")
        self.btn_refresh_windows.clicked.connect(self._refresh_window_candidates)
        win_row.addWidget(self.combo_window, 1)
        win_row.addWidget(self.btn_refresh_windows)
        self.lbl_window_row = QLabel("目标窗口：")
        form.addRow(self.lbl_window_row, self.window_row_widget)

        # Member list region row
        member_row = QHBoxLayout()
        self.lbl_member_rect = QLabel("未框选")
        set_tone(self.lbl_member_rect, "info")
        self.btn_pick_member = QPushButton("框选成员列表区")
        self.btn_pick_member.setProperty("accent", "primary")
        self.btn_pick_member.clicked.connect(lambda: self._start_pick("member"))
        self.btn_clear_member = QPushButton("清除")
        self.btn_clear_member.clicked.connect(lambda: self._clear_region("member"))
        member_row.addWidget(self.lbl_member_rect, 1)
        member_row.addWidget(self.btn_pick_member)
        member_row.addWidget(self.btn_clear_member)
        form.addRow("成员列表区域：", member_row)

        # Header count region row
        header_row = QHBoxLayout()
        self.lbl_header_rect = QLabel("未框选")
        set_tone(self.lbl_header_rect, "info")
        self.btn_pick_header = QPushButton("框选顶部人数栏")
        self.btn_pick_header.setProperty("accent", "primary")
        self.btn_pick_header.clicked.connect(lambda: self._start_pick("header"))
        self.btn_clear_header = QPushButton("清除")
        self.btn_clear_header.clicked.connect(lambda: self._clear_region("header"))
        header_row.addWidget(self.lbl_header_rect, 1)
        header_row.addWidget(self.btn_pick_header)
        header_row.addWidget(self.btn_clear_header)
        form.addRow("标题人数区域：", header_row)

        right_layout.addWidget(basic_box)

        # Detection switches & tuning
        detect_box = QGroupBox("混合识别策略与灵敏度微调")
        d_layout = QVBoxLayout(detect_box)

        checks_row = QHBoxLayout()
        self.chk_red = QCheckBox("红名敌对 (-10/-5)")
        self.chk_orange = QCheckBox("橙名可疑")
        self.chk_neutral = QCheckBox("白名中立 (无友军标)")
        self.chk_count = QCheckBox("顶部人数上升触发")
        for chk in (self.chk_red, self.chk_orange, self.chk_neutral, self.chk_count):
            chk.toggled.connect(self._save_current_form)
            checks_row.addWidget(chk)
        d_layout.addLayout(checks_row)

        tune_form = QFormLayout()
        row1 = QHBoxLayout()
        self.spin_standing_px = QSpinBox()
        self.spin_standing_px.setRange(4, 200)
        self.spin_standing_px.valueChanged.connect(self._save_current_form)
        self.spin_neutral_px = QSpinBox()
        self.spin_neutral_px.setRange(6, 300)
        self.spin_neutral_px.valueChanged.connect(self._save_current_form)
        self.spin_self_offset = QSpinBox()
        self.spin_self_offset.setRange(0, 5)
        self.spin_self_offset.setToolTip(
            "EVE 本地列表里自己的角色旁没有蓝绿声望标，默认抵消 1 人；\n"
            "当无标行总数超过该值时，才判定出现了外来白名中立。"
        )
        self.spin_self_offset.valueChanged.connect(self._save_current_form)

        row1.addWidget(QLabel("声望标最小像素:"))
        row1.addWidget(self.spin_standing_px)
        row1.addSpacing(10)
        row1.addWidget(QLabel("白名文字最小像素:"))
        row1.addWidget(self.spin_neutral_px)
        row1.addSpacing(10)
        row1.addWidget(QLabel("自身无标抵消人数:"))
        row1.addWidget(self.spin_self_offset)
        row1.addStretch()
        tune_form.addRow(row1)

        row2 = QHBoxLayout()
        self.spin_row_h = QSpinBox()
        self.spin_row_h.setRange(12, 48)
        self.spin_row_h.valueChanged.connect(self._save_current_form)
        self.spin_exclude_top = QSpinBox()
        self.spin_exclude_top.setRange(0, 5)
        self.spin_exclude_top.valueChanged.connect(self._save_current_form)
        self.spin_confirm = QSpinBox()
        self.spin_confirm.setRange(1, 6)
        self.spin_confirm.valueChanged.connect(self._save_current_form)
        self.spin_min_confidence = QSpinBox()
        self.spin_min_confidence.setRange(30, 95)
        self.spin_min_confidence.setSuffix(" %")
        self.spin_min_confidence.setToolTip(
            "综合评估色块紧凑度、饱和度、右侧角色名笔画锐度与行高匹配度（0–100%）。\n"
            "调高（如 75%）更防半透明太空星云/光斑误报；调低（如 50%）更灵敏。"
        )
        self.spin_min_confidence.valueChanged.connect(self._save_current_form)
        row2.addWidget(QLabel("预估行高(px):"))
        row2.addWidget(self.spin_row_h)
        row2.addSpacing(10)
        row2.addWidget(QLabel("忽略顶部行数:"))
        row2.addWidget(self.spin_exclude_top)
        row2.addSpacing(10)
        row2.addWidget(QLabel("连续命中帧数:"))
        row2.addWidget(self.spin_confirm)
        row2.addSpacing(10)
        row2.addWidget(QLabel("最小可信度:"))
        row2.addWidget(self.spin_min_confidence)
        row2.addStretch()
        tune_form.addRow(row2)
        d_layout.addLayout(tune_form)
        right_layout.addWidget(detect_box)

        # Calibration live preview (scrollable uncropped 1:1 + pop-out full viewer)
        prev_box = QGroupBox("实时截图校准预览（绿框=友军 / 黄框=无标[含自身或白名] / 红橙框=敌对）")
        p_layout = QVBoxLayout(prev_box)

        p_btn_row = QHBoxLayout()
        self.btn_preview = QPushButton("立即截图检测预览")
        self.btn_preview.setProperty("accent", "success")
        self.btn_preview.clicked.connect(self._run_preview)

        self.btn_popout = QPushButton("放大完整预览")
        self.btn_popout.setEnabled(False)
        self.btn_popout.clicked.connect(self._open_full_preview_dialog)

        self.lbl_preview_summary = QLabel("点击左侧按钮对当前监控区抓屏一次，核对标注框与人数识别是否准确。")
        self.lbl_preview_summary.setWordWrap(True)

        p_btn_row.addWidget(self.btn_preview)
        p_btn_row.addWidget(self.btn_popout)
        p_btn_row.addWidget(self.lbl_preview_summary, 1)
        p_layout.addLayout(p_btn_row)

        img_row = QHBoxLayout()
        img_row.setSpacing(10)

        # Scrollable uncropped member list preview so top rows are never clipped
        self.member_scroll = QScrollArea()
        self.member_scroll.setWidgetResizable(False)
        self.member_scroll.setMinimumHeight(320)
        self.member_scroll.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        self.member_scroll.setProperty("surface", "preview")
        self.lbl_member_preview = QLabel("成员列表标注预览（抓屏后可上下滚动查看全部行）")
        self.lbl_member_preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter)
        set_tone(self.lbl_member_preview, "muted")
        self.lbl_member_preview.setStyleSheet("background-color: transparent; padding: 8px;")
        self.member_scroll.setWidget(self.lbl_member_preview)

        # Right side: header count preview
        header_panel = QVBoxLayout()
        hdr_title = QLabel("标题人数区域预览")
        set_tone(hdr_title, "muted")
        hdr_title.setStyleSheet("font-size: 12px;")
        self.lbl_header_preview = QLabel("尚未抓屏")
        self.lbl_header_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_header_preview.setMinimumSize(180, 110)
        self.lbl_header_preview.setProperty("surface", "preview")
        header_panel.addWidget(hdr_title)
        header_panel.addWidget(self.lbl_header_preview)
        header_panel.addStretch()

        img_row.addWidget(self.member_scroll, 3)
        img_row.addLayout(header_panel, 2)
        p_layout.addLayout(img_row)
        right_layout.addWidget(prev_box)
        right_layout.addStretch()

        scroll.setWidget(self.editor_container)
        root.addWidget(scroll, 1)

    def _current_zone(self) -> Optional[LocalWatchZone]:
        idx = self.zone_list.currentRow()
        if 0 <= idx < len(self._zones):
            return self._zones[idx]
        return None

    @staticmethod
    def _show_zone_state(item: QListWidgetItem, zone: LocalWatchZone) -> None:
        if zone.enabled:
            set_item_icon(item, "check-circle", "success")
        else:
            set_item_icon(item, "ring", "muted")
        item.setToolTip("已启用" if zone.enabled else "未启用")

    def _refresh_zone_list(self, select_idx: int = 0) -> None:
        self.zone_list.blockSignals(True)
        self.zone_list.clear()
        for z in self._zones:
            tag = "[窗口] " if z.capture_mode == "window" else "[桌面] "
            item = QListWidgetItem(f"{tag}{z.name}")
            self._show_zone_state(item, z)
            self.zone_list.addItem(item)
        self.zone_list.blockSignals(False)

        if self._zones:
            idx = max(0, min(select_idx, len(self._zones) - 1))
            self.zone_list.setCurrentRow(idx)
            self._load_zone_into_form(self._zones[idx])
            self.editor_container.setEnabled(True)
        else:
            self.editor_container.setEnabled(False)

    def _on_zone_selected(self, row: int) -> None:
        if 0 <= row < len(self._zones):
            self._load_zone_into_form(self._zones[row])
            self.editor_container.setEnabled(True)
        else:
            self.editor_container.setEnabled(False)

    def _load_zone_into_form(self, z: LocalWatchZone) -> None:
        self._loading_form = True
        try:
            self.chk_enabled.setChecked(z.enabled)
            self.edit_name.setText(z.name)
            self.edit_char.setText(z.character_name)
            mode_idx = 1 if z.capture_mode == "window" else 0
            self.combo_capture_mode.setCurrentIndex(mode_idx)
            self._refresh_window_candidates(keep_text=z.window_title)
            self._apply_capture_mode_ui(z.capture_mode)
            self.lbl_member_rect.setText(_format_rect(z.member_list_region, z.capture_mode))
            self.lbl_header_rect.setText(_format_rect(z.header_count_region, z.capture_mode))
            self.chk_red.setChecked(z.detect_red)
            self.chk_orange.setChecked(z.detect_orange)
            self.chk_neutral.setChecked(z.detect_neutral)
            self.chk_count.setChecked(z.detect_count_increase)
            self.spin_standing_px.setValue(z.min_standing_pixels)
            self.spin_neutral_px.setValue(z.neutral_min_text_pixels)
            self.spin_self_offset.setValue(z.self_neutral_offset)
            self.spin_row_h.setValue(z.neutral_row_height)
            self.spin_exclude_top.setValue(z.neutral_exclude_top_rows)
            self.spin_confirm.setValue(z.confirm_frames)
            self.spin_min_confidence.setValue(z.min_confidence)
        finally:
            self._loading_form = False

    def _apply_capture_mode_ui(self, mode: str) -> None:
        is_win = mode == "window"
        self.lbl_window_row.setVisible(is_win)
        self.window_row_widget.setVisible(is_win)
        self.btn_pick_member.setText("在窗口内框选成员列表" if is_win else "框选成员列表区")
        self.btn_pick_header.setText("在窗口内框选顶部人数" if is_win else "框选顶部人数栏")

    def _refresh_window_candidates(self, keep_text: Optional[str] = None) -> None:
        current = keep_text if keep_text is not None else self.combo_window.currentText().strip()
        self.combo_window.blockSignals(True)
        self.combo_window.clear()
        for win in list_capture_windows():
            self.combo_window.addItem(win.title)
        if current:
            idx = self.combo_window.findText(current)
            if idx >= 0:
                self.combo_window.setCurrentIndex(idx)
            else:
                self.combo_window.setEditText(current)
        self.combo_window.blockSignals(False)

    def _on_capture_mode_changed(self) -> None:
        if self._loading_form:
            return
        mode = str(self.combo_capture_mode.currentData() or "desktop")
        self._apply_capture_mode_ui(mode)
        if mode == "window":
            self._refresh_window_candidates()
            if not self.edit_char.text().strip():
                pilot = extract_eve_character_from_title(self.combo_window.currentText())
                if pilot:
                    self._loading_form = True
                    self.edit_char.setText(pilot)
                    self._loading_form = False
        self._save_current_form()
        z = self._current_zone()
        if z:
            self.lbl_member_rect.setText(_format_rect(z.member_list_region, z.capture_mode))
            self.lbl_header_rect.setText(_format_rect(z.header_count_region, z.capture_mode))

    def _on_window_text_changed(self, text: str) -> None:
        if self._loading_form:
            return
        # Auto-fill bound character name from `EVE - PilotName` when empty
        if not self.edit_char.text().strip():
            pilot = extract_eve_character_from_title(text)
            if pilot:
                self._loading_form = True
                self.edit_char.setText(pilot)
                self._loading_form = False
        self._save_current_form()

    def _save_current_form(self) -> None:
        if self._loading_form:
            return
        z = self._current_zone()
        if not z:
            return
        z.enabled = self.chk_enabled.isChecked()
        z.name = self.edit_name.text().strip() or "未命名监控区"
        z.character_name = self.edit_char.text().strip()
        z.capture_mode = str(self.combo_capture_mode.currentData() or "desktop")
        z.window_title = self.combo_window.currentText().strip()
        z.detect_red = self.chk_red.isChecked()
        z.detect_orange = self.chk_orange.isChecked()
        z.detect_neutral = self.chk_neutral.isChecked()
        z.detect_count_increase = self.chk_count.isChecked()
        z.min_standing_pixels = self.spin_standing_px.value()
        z.neutral_min_text_pixels = self.spin_neutral_px.value()
        z.self_neutral_offset = self.spin_self_offset.value()
        z.neutral_row_height = self.spin_row_h.value()
        z.neutral_exclude_top_rows = self.spin_exclude_top.value()
        z.confirm_frames = self.spin_confirm.value()
        z.min_confidence = self.spin_min_confidence.value()

        idx = self.zone_list.currentRow()
        if 0 <= idx < self.zone_list.count():
            tag = "[窗口] " if z.capture_mode == "window" else "[桌面] "
            self.zone_list.item(idx).setText(f"{tag}{z.name}")
            self._show_zone_state(self.zone_list.item(idx), z)
        self.zones_changed.emit(self.get_zones())

    def _add_zone(self) -> None:
        idx = len(self._zones) + 1
        cfg = self._controller.config
        zone = LocalWatchZone(
            name=f"本地监控-{idx}",
            capture_mode=cfg.default_capture_mode,
            self_neutral_offset=cfg.default_self_neutral_offset,
            confirm_frames=cfg.default_confirm_frames,
        )
        self._zones.append(zone)
        self._refresh_zone_list(select_idx=len(self._zones) - 1)
        self.zones_changed.emit(self.get_zones())

    def _delete_zone(self) -> None:
        idx = self.zone_list.currentRow()
        if idx < 0 or idx >= len(self._zones):
            return
        z = self._zones[idx]
        ans = QMessageBox.question(
            self,
            "删除监控区",
            f"确定删除本地监控区「{z.name}」吗？",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self._zones.pop(idx)
        self._refresh_zone_list(select_idx=max(0, idx - 1))
        self.zones_changed.emit(self.get_zones())

    def _clear_region(self, kind: str) -> None:
        z = self._current_zone()
        if not z:
            return
        if kind == "member":
            z.member_list_region = None
            self.lbl_member_rect.setText("未框选")
        else:
            z.header_count_region = None
            self.lbl_header_rect.setText("未框选")
        self.zones_changed.emit(self.get_zones())

    def _start_pick(self, kind: str) -> None:
        z = self._current_zone()
        if not z:
            return
        hint = (
            f"请左键拖动框选【{z.name}】的 Local 成员列表区（仅框住名字与声望图标） · ESC/右键取消"
            if kind == "member"
            else f"请左键拖动框选【{z.name}】的顶部人数栏（例如 本地 / 人头图标+数字） · ESC/右键取消"
        )
        if z.capture_mode == "window":
            win = find_window_by_title(z.window_title, fallback_char=z.character_name)
            if win is None:
                QMessageBox.warning(
                    self,
                    "未找到目标窗口",
                    f"未找到标题匹配「{z.window_title or z.character_name or '未填写'}」的窗口。\n"
                    "请先点「刷新窗口」从下拉框选择正在运行的 EVE 客户端窗口。",
                )
                return
            bgr, err = capture_window_bgr(win.hwnd)
            if bgr is None:
                QMessageBox.warning(
                    self,
                    "窗口抓图失败",
                    err or f"无法抓取窗口「{win.title}」，请确认窗口未最小化且非独占全屏。",
                )
                return
            dlg = WindowRegionPickerDialog(bgr, win.title, hint, parent=self)
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_region is not None:
                self._apply_picked_region(kind, dlg.selected_region)
            return

        self._hide_parent()
        # Brief delay so the main window is completely hidden before mss snaps the screen
        QTimer.singleShot(260, lambda: self._launch_overlay(kind, hint))

    def _launch_overlay(self, kind: str, hint: str) -> None:
        self._overlay = RegionSelectorOverlay(hint_text=hint)
        self._overlay.region_selected.connect(lambda rect: self._on_region_picked(kind, rect))
        self._overlay.cancelled.connect(self._on_region_cancelled)
        self._overlay.start_selection()

    def _on_region_picked(self, kind: str, rect: RectRegion) -> None:
        self._show_parent()
        self._apply_picked_region(kind, rect)

    def _apply_picked_region(self, kind: str, rect: RectRegion) -> None:
        z = self._current_zone()
        if not z:
            return
        if kind == "member":
            z.member_list_region = rect
            self.lbl_member_rect.setText(_format_rect(rect, z.capture_mode))
        else:
            z.header_count_region = rect
            self.lbl_header_rect.setText(_format_rect(rect, z.capture_mode))
        self.zones_changed.emit(self.get_zones())
        self._run_preview()

    def _on_region_cancelled(self) -> None:
        self._show_parent()

    def _run_preview(self) -> None:
        z = self._current_zone()
        if not z:
            return
        snap, member_img, header_img = self._controller.inspect_zone_preview(z)
        if snap.error:
            self.lbl_preview_summary.setText(f"预览失败：{snap.error}")
            return

        eff_neutral = max(0, snap.neutral_rows - max(0, z.self_neutral_offset))
        parts: list[str] = []
        if z.member_list_region and z.member_list_region.is_valid():
            filtered_tip = (
                f"（已过滤低可信噪点 {snap.filtered_low_conf_rows} 处）"
                if snap.filtered_low_conf_rows > 0
                else ""
            )
            parts.append(
                f"成员行：红 {snap.red_rows} / 橙 {snap.orange_rows} / "
                f"外来白名 {eff_neutral}（无标 {snap.neutral_rows} - 自身抵消 {z.self_neutral_offset}）/ "
                f"友军 {snap.friendly_rows} | 可信度 {snap.confidence}%{filtered_tip}"
            )
        if z.header_count_region and z.header_count_region.is_valid():
            cnt_txt = str(snap.header_count) if snap.header_count is not None else "未识别到数字"
            parts.append(f"标题人数：{cnt_txt}（OCR原文：{snap.header_raw_text or '空'}）")

        summary = " | ".join(parts) if parts else "尚未框选任何区域。"
        self._last_summary = summary
        self.lbl_preview_summary.setText(summary)

        if member_img is not None:
            full_pix = _bgr_to_full_pixmap(member_img)
            self._last_member_pix = full_pix
            # Render uncropped at 1:1 (or gentle 1.25x if narrow) inside scrollable container
            display_pix = (
                full_pix.scaled(
                    int(full_pix.width() * 1.25),
                    int(full_pix.height() * 1.25),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
                if full_pix.width() < 260
                else full_pix
            )
            self.lbl_member_preview.setStyleSheet("background-color: transparent; padding: 4px;")
            self.lbl_member_preview.setPixmap(display_pix)
            self.lbl_member_preview.adjustSize()
            # Ensure scroll position starts at the top where pilot names are!
            self.member_scroll.verticalScrollBar().setValue(0)
        else:
            self._last_member_pix = None
            self.lbl_member_preview.setPixmap(QPixmap())
            self.lbl_member_preview.setText("成员列表区未框选")
            self.lbl_member_preview.adjustSize()

        if header_img is not None:
            hdr_pix = _bgr_to_full_pixmap(header_img)
            self._last_header_pix = hdr_pix
            scaled_hdr = hdr_pix.scaled(
                240,
                100,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
            self.lbl_header_preview.setPixmap(scaled_hdr)
        else:
            self._last_header_pix = None
            self.lbl_header_preview.setPixmap(QPixmap())
            self.lbl_header_preview.setText("标题人数区未框选")

        self.btn_popout.setEnabled(
            self._last_member_pix is not None or self._last_header_pix is not None
        )

    def _open_full_preview_dialog(self) -> None:
        z = self._current_zone()
        title = z.name if z else "本地监控区"
        dlg = FullPreviewDialog(
            title=title,
            summary=self._last_summary,
            member_pix=self._last_member_pix,
            header_pix=self._last_header_pix,
            parent=self,
        )
        dlg.exec()
