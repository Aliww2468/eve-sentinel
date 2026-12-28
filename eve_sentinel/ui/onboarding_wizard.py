"""4-step interactive onboarding overlay embedded directly onto MainWindow."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..config import (
    AppConfig,
    default_eve_chatlog_dir,
    diagnose_eve_chatlog_dir,
    normalize_eve_chatlog_dir,
)
from ..core.controller import SentinelController
from ..core.window_capture import (
    capture_window_bgr,
    extract_eve_character_from_title,
    find_window_by_title,
    list_capture_windows,
)
from ..models import LocalWatchZone, RectRegion
from ..notifiers.providers import NotifyResult
from .local_vision_tab import _bgr_to_full_pixmap, _format_rect
from .icons import refresh_icons, set_icon
from .onboarding_tour import paint_spotlight_backdrop
from .region_selector import RegionSelectorOverlay, WindowRegionPickerDialog
from .styles import _ensure_ui_icons


STEP_TITLES = [
    "① 欢迎与准备",
    "② 联盟频道",
    "③ 本地视觉",
    "④ 声音与推送",
]

StepHook = tuple[Optional[Callable[[], None]], Optional[Callable[[], list[QRect]]]]


def _build_onboarding_dark_qss() -> str:
    """Dedicated neutral black + warm-white spotlight styling isolated to OnboardingCard."""
    icons = _ensure_ui_icons("#ffffff", "#0f172a")
    return f"""
QFrame#OnboardingCard {{
    background-color: #13161d;
    border: 1.2px solid rgba(255, 255, 255, 0.25);
    border-radius: 14px;
    color: #f1f5f9;
}}
QFrame#OnboardingCard QLabel {{
    background: transparent;
    color: #e2e8f0;
}}
QFrame#OnboardingCard QScrollArea,
QFrame#OnboardingCard QScrollArea > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QFrame#OnboardingCard QGroupBox {{
    background-color: #1a1e28;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 12px 10px 12px;
    color: #f8fafc;
    font-weight: 700;
}}
QFrame#OnboardingCard QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    top: 2px;
    padding: 1px 8px;
    color: #f8fafc;
    background-color: #202634;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 6px;
}}
"""
_QSS_CONTROLS = """
QFrame#OnboardingCard QLineEdit,
QFrame#OnboardingCard QComboBox,
QFrame#OnboardingCard QSpinBox,
QFrame#OnboardingCard QListWidget {
    background-color: #0d1016;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 8px;
    padding: 5px 9px;
    color: #f8fafc;
}
QFrame#OnboardingCard QLineEdit {
    placeholder-text-color: #94a3b8;
}
QFrame#OnboardingCard QLineEdit:focus,
QFrame#OnboardingCard QComboBox:focus,
QFrame#OnboardingCard QSpinBox:focus,
QFrame#OnboardingCard QListWidget:focus {
    border: 1.5px solid #ffffff;
}
QFrame#OnboardingCard QComboBox::drop-down {
    border: none;
    width: 24px;
}
QFrame#OnboardingCard QComboBox::down-arrow {
    image: url({down});
    width: 12px;
    height: 12px;
}
QFrame#OnboardingCard QComboBox QAbstractItemView {
    background-color: #13161d;
    border: 1px solid rgba(255, 255, 255, 0.22);
    color: #f8fafc;
    selection-background-color: rgba(255, 255, 255, 0.18);
    selection-color: #ffffff;
}
QFrame#OnboardingCard QSpinBox::up-button,
QFrame#OnboardingCard QSpinBox::down-button {
    width: 18px;
    border: none;
    background: transparent;
}
QFrame#OnboardingCard QSpinBox::up-arrow { image: url({up}); width: 10px; height: 10px; }
QFrame#OnboardingCard QSpinBox::down-arrow { image: url({down}); width: 10px; height: 10px; }
QFrame#OnboardingCard QPushButton {
    background-color: #202531;
    color: #f1f5f9;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 8px;
    padding: 6px 13px;
    font-weight: 600;
}
QFrame#OnboardingCard QPushButton:hover {
    background-color: #2c3344;
    border-color: rgba(255, 255, 255, 0.34);
}
QFrame#OnboardingCard QPushButton[accent="primary"] {
    background-color: #293040;
    color: #edf1f7;
    border: 1px solid #7a8499;
    font-weight: 700;
}
QFrame#OnboardingCard QPushButton[accent="primary"]:hover {
    background-color: #353f54;
    border-color: #9aa3b5;
}
QFrame#OnboardingCard QRadioButton {
    color: #e2e8f0;
    spacing: 6px;
}
QFrame#OnboardingCard QRadioButton::indicator {
    width: 15px;
    height: 15px;
    border-radius: 8px;
    border: 1.5px solid rgba(255, 255, 255, 0.38);
    background-color: #0d1016;
}
QFrame#OnboardingCard QRadioButton::indicator:checked {
    border-color: #ffffff;
    background-color: #ffffff;
}
QFrame#OnboardingCard QListWidget::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1.5px solid rgba(255, 255, 255, 0.34);
    background-color: #0d1016;
}
QFrame#OnboardingCard QListWidget::indicator:checked {
    border-color: #8f98ab;
    background-color: #5d677d;
    image: url({check});
}
"""


def _full_dark_card_qss() -> str:
    icons = _ensure_ui_icons("#a6adbd", "#eef1f6")
    ctrl = (
        _QSS_CONTROLS.replace("{up}", icons["up"])
        .replace("{down}", icons["down"])
        .replace("{check}", icons["check"])
    )
    return _build_onboarding_dark_qss() + ctrl


class OnboardingWizard(QWidget):
    """4-step setup wizard rendered directly over MainWindow with black + warm-white spotlight."""

    test_notify_finished = Signal(str, object)  # provider_key, NotifyResult

    def __init__(
        self,
        controller: SentinelController,
        host_window: Optional[QMainWindow] = None,
        hide_main_window: Optional[Callable[[], None]] = None,
        show_main_window: Optional[Callable[[], None]] = None,
        step_hooks: Optional[list[StepHook]] = None,
        on_finished: Optional[Callable[[bool, bool], None]] = None,
    ) -> None:
        super().__init__(host_window)
        self._controller = controller
        self._host = host_window
        self._hide_main_window = hide_main_window
        self._show_main_window = show_main_window
        self._step_hooks = list(step_hooks or [])
        self._on_finished = on_finished
        self._overlay: Optional[RegionSelectorOverlay] = None
        self._spotlight_rects: list[QRect] = []
        self._closed = False

        self.start_tour_requested = False
        self.config_applied = False
        self.result_config: Optional[AppConfig] = None

        cfg = controller.config
        self._draft_zone = LocalWatchZone(
            name=f"本地监控-{len(cfg.local_zones) + 1}",
            capture_mode="window",
            self_neutral_offset=cfg.default_self_neutral_offset,
            confirm_frames=cfg.default_confirm_frames,
        )

        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        if self._host is not None:
            self._host.installEventFilter(self)

        self.test_notify_finished.connect(self._on_notify_test_ui)
        self._build_ui()
        self._load_from_existing_config(cfg)
        self._go_to_step(0)

        if self._host is not None:
            self.setGeometry(self._host.rect())
            self.show()
            self.raise_()
        else:
            self.resize(900, 680)
        self._recompute_geometry()

    @property
    def spotlight_rects(self) -> list[QRect]:
        return [QRect(r) for r in self._spotlight_rects]

    def _build_ui(self) -> None:
        self.card = QFrame(self)
        self.card.setObjectName("OnboardingCard")
        self.card.setStyleSheet(_full_dark_card_qss())

        root = QVBoxLayout(self.card)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(10)

        # Header title + close X
        title_row = QHBoxLayout()
        lbl_hdr = QLabel(f"EVE-Sentinel v{__version__} · 新手快速上手引导")
        lbl_hdr.setStyleSheet("font-size: 14px; font-weight: 700; color: #f8fafc;")
        self.btn_close_x = QPushButton()
        set_icon(self.btn_close_x, "close")
        self.btn_close_x.setAccessibleName("关闭引导")
        self.btn_close_x.setFixedSize(28, 28)
        self.btn_close_x.setStyleSheet(
            "padding: 0; border-radius: 14px; background: rgba(255,255,255,0.08); border: none;"
        )
        self.btn_close_x.setToolTip("关闭引导（保持当前设置）")
        self.btn_close_x.clicked.connect(self._on_skip_clicked)
        title_row.addWidget(lbl_hdr)
        title_row.addStretch()
        title_row.addWidget(self.btn_close_x)
        root.addLayout(title_row)

        # Step pills
        step_bar = QHBoxLayout()
        step_bar.setSpacing(8)
        self._step_pills: list[QLabel] = []
        for title in STEP_TITLES:
            pill = QLabel(title)
            pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pill.setMinimumHeight(30)
            self._step_pills.append(pill)
            step_bar.addWidget(pill, 1)
        root.addLayout(step_bar)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("background: transparent;")
        self.stack.addWidget(self._wrap_scroll(self._build_step1_welcome()))
        self.stack.addWidget(self._wrap_scroll(self._build_step2_channels()))
        self.stack.addWidget(self._wrap_scroll(self._build_step3_local_vision()))
        self.stack.addWidget(self._wrap_scroll(self._build_step4_audio_push()))
        root.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.btn_skip = QPushButton("跳过引导（保持当前设置）")
        self.btn_skip.clicked.connect(self._on_skip_clicked)
        footer.addWidget(self.btn_skip)
        footer.addStretch()

        self.btn_prev = QPushButton("上一步")
        set_icon(self.btn_prev, "arrow-left")
        self.btn_prev.clicked.connect(lambda: self._go_to_step(self.stack.currentIndex() - 1))
        footer.addWidget(self.btn_prev)

        self.btn_next = QPushButton("下一步")
        set_icon(self.btn_next, "arrow-right", trailing=True)
        self.btn_next.setProperty("accent", "primary")
        self.btn_next.clicked.connect(lambda: self._go_to_step(self.stack.currentIndex() + 1))
        footer.addWidget(self.btn_next)

        self.btn_finish_only = QPushButton("保存并完成")
        self.btn_finish_only.clicked.connect(lambda: self._finish_and_apply(start_tour=False))
        footer.addWidget(self.btn_finish_only)

        self.btn_finish_tour = QPushButton("保存并开启按键亮点导览（推荐）")
        self.btn_finish_tour.setProperty("accent", "primary")
        self.btn_finish_tour.clicked.connect(lambda: self._finish_and_apply(start_tour=True))
        footer.addWidget(self.btn_finish_tour)
        root.addLayout(footer)
        refresh_icons(self.card)

    @staticmethod
    def _wrap_scroll(inner: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setWidget(inner)
        return sa

    def _build_step1_welcome(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(8)

        intro = QGroupBox("双通道自动预警简介")
        il = QVBoxLayout(intro)
        lbl_intro = QLabel(
            "只需跟着 4 步走完基础设置，即可在主窗口开启自动防护：\n"
            "  • 联盟报点通道：实时读取 EVE 聊天日志，在战术星图上标出红名位置与跳数。\n"
            "  • 本地 Local 视觉：捕捉游戏本地列表红/橙/白名变化（支持多开与窗口遮挡抓图）。\n"
            "  • 离席驻守推送：电脑前语音播报，离开电脑打开「开启驻守」自动强提醒手机。"
        )
        lbl_intro.setWordWrap(True)
        il.addWidget(lbl_intro)
        lay.addWidget(intro)

        prep = QGroupBox("开始前，请在 EVE 游戏内检查这 2 项设置（最重要）")
        pl = QVBoxLayout(prep)
        lbl_prep = QLabel(
            "1. 按 ESC →「聊天」→ 勾选「记录聊天到文件（Log chat to file）」，确保游戏产生日志。\n"
            "2. 打开游戏内「本地（Local）」频道右上角齿轮 → 勾选「显示紧凑成员列表（Show Compact Member List）」，"
            "可大幅提升白名与声望识别准确率。"
        )
        lbl_prep.setWordWrap(True)
        lbl_prep.setStyleSheet("color: #f8fafc; font-weight: 600;")
        pl.addWidget(lbl_prep)
        lay.addWidget(prep)

        dir_box = QGroupBox("EVE 聊天日志目录 (Chatlogs) 自动检测")
        df = QVBoxLayout(dir_box)
        row = QHBoxLayout()
        self.edit_log_dir = QLineEdit()
        self.edit_log_dir.setPlaceholderText("例如：C:\\Users\\你的用户名\\Documents\\EVE\\logs\\Chatlogs")
        self.edit_log_dir.textChanged.connect(self._update_log_dir_status)
        btn_browse = QPushButton("浏览更换目录...")
        btn_browse.clicked.connect(self._browse_log_dir)
        btn_recheck = QPushButton("重新检测")
        btn_recheck.clicked.connect(self._recheck_log_dir)
        row.addWidget(self.edit_log_dir, 1)
        row.addWidget(btn_browse)
        row.addWidget(btn_recheck)
        df.addLayout(row)

        self.lbl_log_status = QLabel("")
        self.lbl_log_status.setWordWrap(True)
        df.addWidget(self.lbl_log_status)
        lay.addWidget(dir_box)
        lay.addStretch()
        return page

    def _build_step2_channels(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(8)

        box = QGroupBox("选择要监听的联盟/军团预警频道（对应上方「日志与声音」页签）")
        bl = QVBoxLayout(box)

        hint = QLabel(
            "软件已自动扫描最近聊天日志，把包含 intel / 预警 的频道排在最前。勾选你的联盟报点频道即可（暂不需要可不勾选直接点下一步）。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #94a3b8;")
        bl.addWidget(hint)

        self.channel_list = QListWidget()
        self.channel_list.setMinimumHeight(130)
        bl.addWidget(self.channel_list, 1)

        add_row = QHBoxLayout()
        self.edit_custom_ch = QLineEdit()
        self.edit_custom_ch.setPlaceholderText("没找到？手动输入游戏内频道名（如 TMD Intel）后点添加")
        btn_add = QPushButton("添加并勾选")
        btn_add.clicked.connect(self._add_custom_channel)
        btn_rescan = QPushButton("重新扫描")
        btn_rescan.clicked.connect(self._scan_channels)
        btn_clear = QPushButton("全不选")
        btn_clear.clicked.connect(self._clear_channels)
        add_row.addWidget(self.edit_custom_ch, 1)
        add_row.addWidget(btn_add)
        add_row.addWidget(btn_rescan)
        add_row.addWidget(btn_clear)
        bl.addLayout(add_row)
        lay.addWidget(box, 1)

        jump_box = QGroupBox("星门跳数警戒线（与「本方所在星系」的距离）")
        jf = QFormLayout(jump_box)
        self.spin_jumps_high = QSpinBox()
        self.spin_jumps_high.setRange(0, 15)
        self.spin_jumps_high.setSuffix(" 跳以内高危播报")
        jf.addRow("高危警戒跳数：", self.spin_jumps_high)
        lay.addWidget(jump_box)
        return page
    def _build_step3_local_vision(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(8)

        self.lbl_existing_zones = QLabel("")
        self.lbl_existing_zones.setWordWrap(True)
        self.lbl_existing_zones.setStyleSheet(
            "background-color: #1a1e28; border: 1px solid rgba(255,255,255,0.14); "
            "border-radius: 8px; padding: 8px 10px; color: #e2e8f0;"
        )
        lay.addWidget(self.lbl_existing_zones)

        mode_row = QHBoxLayout()
        self._zone_mode_group = QButtonGroup(self)
        self.radio_keep_zones = QRadioButton("保留现有监控区配置，跳过本步")
        self.radio_add_zone = QRadioButton("新增一个本地监控区（框选 EVE Local 列表）")
        self._zone_mode_group.addButton(self.radio_keep_zones)
        self._zone_mode_group.addButton(self.radio_add_zone)
        self.radio_keep_zones.toggled.connect(self._sync_step3_mode_visibility)
        mode_row.addWidget(self.radio_keep_zones)
        mode_row.addWidget(self.radio_add_zone)
        mode_row.addStretch()
        self.mode_row_widget = QWidget()
        self.mode_row_widget.setStyleSheet("background: transparent;")
        self.mode_row_widget.setLayout(mode_row)
        lay.addWidget(self.mode_row_widget)

        self.new_zone_panel = QGroupBox("快速绑定一个 EVE 本地（Local）列表（对应上方「本地识别」页签）")
        nf = QFormLayout(self.new_zone_panel)
        nf.setSpacing(8)

        self.combo_cap_mode = QComboBox()
        self.combo_cap_mode.addItem("窗口捕捉（推荐 · 绑定 EVE 窗口，遮挡可抓且移动跟随）", "window")
        self.combo_cap_mode.addItem("桌面固定坐标捕捉（按屏幕固定区域 · mss）", "desktop")
        self.combo_cap_mode.currentIndexChanged.connect(self._on_wizard_cap_mode_changed)
        nf.addRow("捕捉方式：", self.combo_cap_mode)

        win_row = QHBoxLayout()
        self.combo_eve_win = QComboBox()
        self.combo_eve_win.setEditable(True)
        self.combo_eve_win.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        if self.combo_eve_win.lineEdit():
            self.combo_eve_win.lineEdit().setPlaceholderText("点击右侧刷新后选择 EVE 客户端窗口")
        self.combo_eve_win.currentTextChanged.connect(self._on_wizard_win_changed)
        btn_refresh_win = QPushButton("刷新 EVE 窗口")
        btn_refresh_win.clicked.connect(self._refresh_wizard_windows)
        win_row.addWidget(self.combo_eve_win, 1)
        win_row.addWidget(btn_refresh_win)
        self.lbl_win_row = QLabel("EVE 窗口：")
        self.win_row_widget = QWidget()
        self.win_row_widget.setStyleSheet("background: transparent;")
        self.win_row_widget.setLayout(win_row)
        nf.addRow(self.lbl_win_row, self.win_row_widget)

        pick_row = QHBoxLayout()
        self.btn_pick_member = QPushButton("① 框选成员列表区（必选）")
        self.btn_pick_member.setStyleSheet(
            "QPushButton { background-color: #293040; color: #edf1f7; border: 1px solid #7a8499; "
            "border-radius: 8px; padding: 6px 13px; font-weight: 700; }"
            "QPushButton:hover { background-color: #353f54; border-color: #9aa3b5; }"
        )
        self.btn_pick_member.clicked.connect(lambda: self._start_wizard_pick("member"))
        self.lbl_member_rect = QLabel("未框选")
        self.lbl_member_rect.setStyleSheet("color: #f8fafc;")

        self.btn_pick_header = QPushButton("② 框选标题人数区（可选）")
        self.btn_pick_header.clicked.connect(lambda: self._start_wizard_pick("header"))
        self.lbl_header_rect = QLabel("未框选")
        self.lbl_header_rect.setStyleSheet("color: #94a3b8;")

        pick_row.addWidget(self.btn_pick_member)
        pick_row.addWidget(self.lbl_member_rect)
        pick_row.addSpacing(10)
        pick_row.addWidget(self.btn_pick_header)
        pick_row.addWidget(self.lbl_header_rect)
        pick_row.addStretch()
        nf.addRow("屏幕框选：", pick_row)

        tune_row = QHBoxLayout()
        self.spin_self_offset = QSpinBox()
        self.spin_self_offset.setRange(0, 5)
        self.spin_self_offset.setToolTip("EVE 列表里你自己旁没有蓝绿标，默认抵消 1 人避免误报")
        self.btn_test_vision = QPushButton("立即测试识别预览")
        self.btn_test_vision.clicked.connect(self._run_wizard_preview)
        tune_row.addWidget(QLabel("自身无标抵消:"))
        tune_row.addWidget(self.spin_self_offset)
        tune_row.addSpacing(12)
        tune_row.addWidget(self.btn_test_vision)
        tune_row.addStretch()
        nf.addRow("识别调试：", tune_row)

        self.lbl_vision_summary = QLabel("框选「成员列表区」后会自动生成标注预览（绿框=友军 / 黄框=无标 / 红橙=敌对）。")
        self.lbl_vision_summary.setWordWrap(True)
        self.lbl_vision_summary.setStyleSheet("color: #94a3b8;")
        nf.addRow("识别结果：", self.lbl_vision_summary)

        self.lbl_vision_preview = QLabel("暂无预览图")
        self.lbl_vision_preview.setMinimumHeight(82)
        self.lbl_vision_preview.setMaximumHeight(115)
        self.lbl_vision_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_vision_preview.setStyleSheet(
            "background-color: #0d1016; border: 1px dashed rgba(255,255,255,0.18); border-radius: 6px; color: #94a3b8;"
        )
        nf.addRow("实时预览：", self.lbl_vision_preview)

        lay.addWidget(self.new_zone_panel, 1)
        return page
    def _build_step4_audio_push(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(4, 2, 4, 2)
        lay.setSpacing(8)

        audio_box = QGroupBox("1. 电脑端声音与语音播报试听")
        al = QHBoxLayout(audio_box)
        lbl_a = QLabel("平时你在电脑前时，敌情会直接通过桌面音效 + 中文语音播报，并在战术星图高亮跳数。")
        lbl_a.setWordWrap(True)
        self.btn_test_audio = QPushButton("试听警报音效与中文播报")
        set_icon(self.btn_test_audio, "speaker")
        self.btn_test_audio.clicked.connect(self._controller.test_audio)
        al.addWidget(lbl_a, 1)
        al.addWidget(self.btn_test_audio)
        lay.addWidget(audio_box)

        guard_box = QGroupBox("2. 「开启驻守」才推手机（已为你点亮上方对应按钮）")
        gl = QVBoxLayout(guard_box)
        lbl_g = QLabel(
            "• 未开驻守 = 我在电脑前：只看星图与听语音，不会往手机乱发推送。\n"
            "• 开启驻守 = 我暂时离开电脑：一旦发现同星系或近距离敌情，立刻向手机发送强提醒通知！"
        )
        lbl_g.setWordWrap(True)
        lbl_g.setStyleSheet("color: #f8fafc; font-weight: 600;")
        gl.addWidget(lbl_g)
        lay.addWidget(guard_box)

        push_box = QGroupBox("3. 手机推送快速绑定（对应上方「推送」页签）")
        pf = QVBoxLayout(push_box)
        top_p = QHBoxLayout()
        top_p.addWidget(QLabel("推送方式："))
        self.combo_push_type = QComboBox()
        self.combo_push_type.addItem("暂不配置（仅使用电脑星图与声音）", "none")
        self.combo_push_type.addItem("iPhone · Bark（支持穿透静音强提醒）", "bark")
        self.combo_push_type.addItem("Android · ntfy（免注册 / 无谷歌服务可用）", "ntfy")
        self.combo_push_type.currentIndexChanged.connect(self._on_push_type_changed)
        top_p.addWidget(self.combo_push_type, 1)
        pf.addLayout(top_p)

        self.push_stack = QStackedWidget()
        self.push_stack.setStyleSheet("background: transparent;")
        lbl_none = QLabel("已选择暂不配置手机推送，可随时打开「推送」页签启用 Bark / ntfy / QQ / 微信等渠道。")
        lbl_none.setWordWrap(True)
        lbl_none.setStyleSheet("color: #94a3b8; padding: 4px 2px;")
        self.push_stack.addWidget(lbl_none)

        bark_w = QWidget()
        bark_w.setStyleSheet("background: transparent;")
        bf = QFormLayout(bark_w)
        self.w_bark_server = QLineEdit()
        self.w_bark_key = QLineEdit()
        self.w_bark_key.setPlaceholderText("从 iOS Bark App 复制 Device Key（仅填写 Key 部分）")
        bf.addRow("Bark 服务器：", self.w_bark_server)
        bf.addRow("Device Key：", self.w_bark_key)
        self.push_stack.addWidget(bark_w)

        ntfy_w = QWidget()
        ntfy_w.setStyleSheet("background: transparent;")
        nf = QFormLayout(ntfy_w)
        self.w_ntfy_server = QLineEdit()
        self.w_ntfy_topic = QLineEdit()
        self.w_ntfy_topic.setPlaceholderText("自定义私密订阅主题名，手机 ntfy App 订阅同名主题")
        self.w_ntfy_token = QLineEdit()
        self.w_ntfy_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.w_ntfy_token.setPlaceholderText("可选：公开 ntfy.sh 留空即可")
        nf.addRow("ntfy 服务器：", self.w_ntfy_server)
        nf.addRow("订阅主题 (Topic)：", self.w_ntfy_topic)
        nf.addRow("访问令牌 (可选)：", self.w_ntfy_token)
        self.push_stack.addWidget(ntfy_w)
        pf.addWidget(self.push_stack)

        test_row = QHBoxLayout()
        self.btn_test_push = QPushButton("发送手机测试通知")
        self.btn_test_push.clicked.connect(self._send_wizard_push_test)
        self.lbl_push_test = QLabel("")
        self.lbl_push_test.setStyleSheet("color: #94a3b8;")
        self.lbl_push_test.setWordWrap(True)
        test_row.addWidget(self.btn_test_push)
        test_row.addWidget(self.lbl_push_test, 1)
        pf.addLayout(test_row)

        lay.addWidget(push_box, 1)
        return page

    def _load_from_existing_config(self, cfg: AppConfig) -> None:
        log_dir = cfg.log_dir
        if not (log_dir and Path(log_dir).is_dir()):
            detected = default_eve_chatlog_dir()
            if detected and Path(detected).is_dir():
                log_dir = detected
        self.edit_log_dir.setText(log_dir)
        self._update_log_dir_status()
        self._scan_channels()
        self.spin_jumps_high.setValue(cfg.alert_jumps_high)

        existing_zones = cfg.local_zones
        if existing_zones:
            names = "、".join(z.name for z in existing_zones[:4])
            more = f" 等 {len(existing_zones)} 个" if len(existing_zones) > 4 else f"（共 {len(existing_zones)} 个）"
            self.lbl_existing_zones.setText(
                f"检测到你已有本地监控区：{names}{more}。老用户升级可直接保留现有监控区，也可以额外新建一个。"
            )
            self.mode_row_widget.setVisible(True)
            self.radio_keep_zones.setChecked(True)
        else:
            self.lbl_existing_zones.setText(
                "尚未添加本地 Local 视觉监控区。建议现在绑定一个正在运行的 EVE 客户端；若暂时不方便打开游戏，直接点「下一步」跳过即可。"
            )
            self.mode_row_widget.setVisible(False)
            self.radio_add_zone.setChecked(True)

        self.combo_cap_mode.setCurrentIndex(0 if self._draft_zone.capture_mode == "window" else 1)
        self.spin_self_offset.setValue(self._draft_zone.self_neutral_offset)
        self._on_wizard_cap_mode_changed()
        self._sync_step3_mode_visibility()

        self.w_bark_server.setText(cfg.notifiers.bark.server_url or "https://api.day.app")
        self.w_bark_key.setText(cfg.notifiers.bark.device_key)
        self.w_ntfy_server.setText(cfg.notifiers.ntfy.server_url or "https://ntfy.sh")
        self.w_ntfy_topic.setText(cfg.notifiers.ntfy.topic)
        self.w_ntfy_token.setText(cfg.notifiers.ntfy.token)

        if cfg.notifiers.bark.enabled or cfg.notifiers.bark.device_key.strip():
            self.combo_push_type.setCurrentIndex(1)
        elif cfg.notifiers.ntfy.enabled or cfg.notifiers.ntfy.topic.strip():
            self.combo_push_type.setCurrentIndex(2)
        else:
            self.combo_push_type.setCurrentIndex(0)
        self._on_push_type_changed()

    def _go_to_step(self, index: int) -> None:
        idx = max(0, min(self.stack.count() - 1, index))
        self.stack.setCurrentIndex(idx)
        for i, pill in enumerate(self._step_pills):
            if i == idx:
                pill.setStyleSheet(
                    "background-color: rgba(255, 255, 255, 0.08); color: #e8ecf4; "
                    "border: 1px solid rgba(255, 255, 255, 0.42); border-radius: 8px; font-weight: 700;"
                )
            elif i < idx:
                pill.setStyleSheet(
                    "background-color: #1a1e28; color: #cbd5e1; "
                    "border: 1px solid rgba(255, 255, 255, 0.22); border-radius: 8px;"
                )
            else:
                pill.setStyleSheet(
                    "background-color: #0d1016; color: #94a3b8; "
                    "border: 1px solid rgba(255, 255, 255, 0.08); border-radius: 8px;"
                )

        is_first = idx == 0
        is_last = idx == self.stack.count() - 1
        self.btn_prev.setVisible(not is_first)
        self.btn_next.setVisible(not is_last)
        self.btn_finish_only.setVisible(is_last)
        self.btn_finish_tour.setVisible(is_last)
        if idx == 1:
            self._scan_channels()
        elif idx == 2 and self.combo_cap_mode.currentData() == "window" and self.combo_eve_win.count() == 0:
            self._refresh_wizard_windows()

        if 0 <= idx < len(self._step_hooks):
            before_cb, _ = self._step_hooks[idx]
            if before_cb is not None:
                try:
                    before_cb()
                except Exception:
                    pass

        self._recompute_geometry()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

    def _recompute_geometry(self) -> None:
        if self._host is not None:
            self.setGeometry(self._host.rect())
        idx = self.stack.currentIndex()
        self._spotlight_rects = []
        if 0 <= idx < len(self._step_hooks):
            _, rects_getter = self._step_hooks[idx]
            if rects_getter is not None:
                try:
                    raw_rects = rects_getter()
                except Exception:
                    raw_rects = []
                for r in raw_rects:
                    if r is not None and r.isValid():
                        self._spotlight_rects.append(
                            r.adjusted(-5, -4, 5, 4).intersected(self.rect().adjusted(2, 2, -2, -2))
                        )

        w, h = self.width(), self.height()
        top_clear = max((r.bottom() for r in self._spotlight_rects), default=88)
        top_clear = min(top_clear, max(92, h // 3))
        cw = max(560, min(820, w - 48))
        max_h = max(360, h - top_clear - 24)
        ch = min(635, max_h)
        cx = max(20, (w - cw) // 2)
        cy = max(top_clear + 12, min(h - ch - 14, (h - ch + top_clear) // 2 - 4))
        self.card.setGeometry(cx, cy, cw, ch)
        self.update()

    def _update_log_dir_status(self) -> None:
        level, msg, _ = diagnose_eve_chatlog_dir(self.edit_log_dir.text().strip())
        styles = {
            "ok": "color: #4ade80; font-weight: 600;",
            "wrong_dir": "color: #f87171; font-weight: 600;",
            "empty": "color: #fbbf24;",
            "missing": "color: #f87171;",
        }
        self.lbl_log_status.setStyleSheet(styles.get(level, "color: #f87171;"))
        self.lbl_log_status.setText(msg)

    def _browse_log_dir(self) -> None:
        raw = self.edit_log_dir.text().strip()
        start_dir = ""
        if raw:
            p = Path(raw)
            if p.is_dir():
                start_dir = str(p)
            else:
                for parent in p.parents:
                    if parent.is_dir():
                        start_dir = str(parent)
                        break
        if not start_dir:
            start_dir = str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, "选择 EVE Chatlogs 目录", start_dir)
        if chosen:
            normalized, _ = normalize_eve_chatlog_dir(chosen)
            self.edit_log_dir.setText(normalized)
            self._scan_channels()

    def _recheck_log_dir(self) -> None:
        raw = self.edit_log_dir.text().strip()
        level, _, _ = diagnose_eve_chatlog_dir(raw)
        if level != "ok":
            detected = default_eve_chatlog_dir()
            if detected and detected != raw and Path(detected).is_dir():
                det_level, _, _ = diagnose_eve_chatlog_dir(detected)
                if level in ("wrong_dir", "missing") or det_level == "ok":
                    self.edit_log_dir.setText(detected)
        self._update_log_dir_status()
        self._scan_channels()

    def _scan_channels(self) -> None:
        selected = {c.lower() for c in self._get_checked_channels()}
        if not selected:
            selected = {c.lower() for c in self._controller.config.intel_channels}
        log_dir = self.edit_log_dir.text().strip()
        found = self._controller.discover_available_channels(log_dir)

        ordered: list[str] = []
        seen: set[str] = set()
        for ch in list(self._controller.config.intel_channels) + found:
            key = ch.lower()
            if key not in seen:
                seen.add(key)
                ordered.append(ch)
        ordered.sort(
            key=lambda n: 0 if ("intel" in n.lower() or "预警" in n or "警戒" in n) else 1
        )

        self.channel_list.clear()
        for ch in ordered:
            item = QListWidgetItem(ch)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if ch.lower() in selected else Qt.CheckState.Unchecked
            )
            self.channel_list.addItem(item)

    def _get_checked_channels(self) -> list[str]:
        res: list[str] = []
        for i in range(self.channel_list.count()):
            it = self.channel_list.item(i)
            if it.checkState() == Qt.CheckState.Checked:
                res.append(it.text().strip())
        return res

    def _add_custom_channel(self) -> None:
        name = self.edit_custom_ch.text().strip()
        if not name:
            return
        for i in range(self.channel_list.count()):
            if self.channel_list.item(i).text().lower() == name.lower():
                self.channel_list.item(i).setCheckState(Qt.CheckState.Checked)
                self.edit_custom_ch.clear()
                return
        item = QListWidgetItem(name)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(Qt.CheckState.Checked)
        self.channel_list.insertItem(0, item)
        self.edit_custom_ch.clear()

    def _clear_channels(self) -> None:
        for i in range(self.channel_list.count()):
            self.channel_list.item(i).setCheckState(Qt.CheckState.Unchecked)

    def _sync_step3_mode_visibility(self) -> None:
        adding = self.radio_add_zone.isChecked() or self.mode_row_widget.isHidden()
        self.new_zone_panel.setVisible(adding)

    def _on_wizard_cap_mode_changed(self) -> None:
        mode = str(self.combo_cap_mode.currentData() or "desktop")
        self._draft_zone.capture_mode = mode
        is_win = mode == "window"
        self.lbl_win_row.setVisible(is_win)
        self.win_row_widget.setVisible(is_win)
        self.btn_pick_member.setText("① 在窗口内框选成员列表" if is_win else "① 框选桌面成员列表区")
        self.btn_pick_header.setText("② 在窗口内框选标题人数" if is_win else "② 框选桌面标题人数区")
        self.lbl_member_rect.setText(_format_rect(self._draft_zone.member_list_region, mode))
        self.lbl_header_rect.setText(_format_rect(self._draft_zone.header_count_region, mode))
        if is_win and self.combo_eve_win.count() == 0:
            self._refresh_wizard_windows()

    def _refresh_wizard_windows(self) -> None:
        cur = self.combo_eve_win.currentText().strip()
        self.combo_eve_win.blockSignals(True)
        self.combo_eve_win.clear()
        wins = list_capture_windows()
        wins.sort(key=lambda w: 0 if w.title.upper().startswith("EVE") else 1)
        for w in wins:
            self.combo_eve_win.addItem(w.title)
        if cur:
            idx = self.combo_eve_win.findText(cur)
            if idx >= 0:
                self.combo_eve_win.setCurrentIndex(idx)
            else:
                self.combo_eve_win.setEditText(cur)
        self.combo_eve_win.blockSignals(False)
        self._on_wizard_win_changed(self.combo_eve_win.currentText())

    def _on_wizard_win_changed(self, title: str) -> None:
        self._draft_zone.window_title = title.strip()
        pilot = extract_eve_character_from_title(title)
        if pilot:
            self._draft_zone.character_name = pilot
            self._draft_zone.name = f"{pilot}-本地"

    def _start_wizard_pick(self, kind: str) -> None:
        mode = str(self.combo_cap_mode.currentData() or "desktop")
        self._draft_zone.capture_mode = mode
        self._draft_zone.window_title = self.combo_eve_win.currentText().strip()
        hint = (
            "请左键拖动框选 EVE Local 成员列表区（仅框住名字与声望图标）· ESC/右键取消"
            if kind == "member"
            else "请左键拖动框选 EVE Local 顶部人数栏（人头图标+数字）· ESC/右键取消"
        )
        if mode == "window":
            win = find_window_by_title(self._draft_zone.window_title, fallback_char=self._draft_zone.character_name)
            if win is None:
                QMessageBox.warning(
                    self,
                    "未找到目标窗口",
                    "请先点击「刷新 EVE 窗口」并选择正在运行的 EVE 客户端窗口。\n"
                    "若暂时不便运行游戏，可直接点「下一步」跳过本步。",
                )
                return
            bgr, err = capture_window_bgr(win.hwnd)
            if bgr is None:
                QMessageBox.warning(self, "窗口抓图失败", err or "无法抓取目标窗口，请确认窗口未最小化。")
                return
            dlg = WindowRegionPickerDialog(bgr, win.title, hint, parent=self._host or self)
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_region is not None:
                self._apply_wizard_rect(kind, dlg.selected_region)
            return

        if self._hide_main_window is not None:
            self._hide_main_window()
        else:
            self.hide()
        QTimer.singleShot(260, lambda: self._launch_desktop_overlay(kind, hint))

    def _launch_desktop_overlay(self, kind: str, hint: str) -> None:
        self._overlay = RegionSelectorOverlay(hint_text=hint)
        self._overlay.region_selected.connect(lambda r: self._on_desktop_picked(kind, r))
        self._overlay.cancelled.connect(self._on_desktop_cancelled)
        self._overlay.start_selection()

    def _on_desktop_picked(self, kind: str, rect: RectRegion) -> None:
        if self._show_main_window is not None:
            self._show_main_window()
        else:
            self.show()
        self.raise_()
        self._apply_wizard_rect(kind, rect)

    def _on_desktop_cancelled(self) -> None:
        if self._show_main_window is not None:
            self._show_main_window()
        else:
            self.show()
        self.raise_()

    def _apply_wizard_rect(self, kind: str, rect: RectRegion) -> None:
        if kind == "member":
            self._draft_zone.member_list_region = rect
            self.lbl_member_rect.setText(_format_rect(rect, self._draft_zone.capture_mode))
        else:
            self._draft_zone.header_count_region = rect
            self.lbl_header_rect.setText(_format_rect(rect, self._draft_zone.capture_mode))
        self._run_wizard_preview()

    def _run_wizard_preview(self) -> None:
        self._draft_zone.self_neutral_offset = self.spin_self_offset.value()
        has_mem = bool(self._draft_zone.member_list_region and self._draft_zone.member_list_region.is_valid())
        has_hdr = bool(self._draft_zone.header_count_region and self._draft_zone.header_count_region.is_valid())
        if not has_mem and not has_hdr:
            self.lbl_vision_summary.setText("请先至少框选「成员列表区」或「标题人数区」后再测试。")
            return
        snap, member_img, _ = self._controller.inspect_zone_preview(self._draft_zone)
        if snap.error:
            self.lbl_vision_summary.setStyleSheet("color: #f87171;")
            self.lbl_vision_summary.setText(f"预览失败：{snap.error}")
            return
        eff_neutral = max(0, snap.neutral_rows - max(0, self._draft_zone.self_neutral_offset))
        self.lbl_vision_summary.setStyleSheet("color: #4ade80; font-weight: 600;")
        hdr_txt = str(snap.header_count) if snap.header_count is not None else "--"
        self.lbl_vision_summary.setText(
            f"✓ 红 {snap.red_rows} / 橙 {snap.orange_rows} / 外来白 {eff_neutral} / 友军 {snap.friendly_rows}"
            f" ｜ 标题人数：{hdr_txt}"
        )
        if member_img is not None:
            pix = _bgr_to_full_pixmap(member_img)
            scaled = pix.scaled(
                360, 110,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            self.lbl_vision_preview.setPixmap(scaled)

    def _on_push_type_changed(self) -> None:
        idx = self.combo_push_type.currentIndex()
        self.push_stack.setCurrentIndex(max(0, min(2, idx)))
        self.btn_test_push.setEnabled(idx in (1, 2))
        self.lbl_push_test.setText("")

    def _send_wizard_push_test(self) -> None:
        mode = str(self.combo_push_type.currentData() or "none")
        if mode not in ("bark", "ntfy"):
            return
        updated = self._build_updated_config(mark_completed=False)
        self.lbl_push_test.setStyleSheet("color: #f8fafc;")
        self.lbl_push_test.setText("正在发送测试通知...")
        self._controller.test_notifier(
            mode,
            cfg_override=updated.notifiers,
            callback=lambda res: self.test_notify_finished.emit(mode, res),
        )

    def _on_notify_test_ui(self, _provider: str, res: NotifyResult) -> None:
        if res.ok:
            self.lbl_push_test.setStyleSheet("color: #4ade80; font-weight: 600;")
            self.lbl_push_test.setText(f"✓ 推送成功：{res.detail}")
        else:
            self.lbl_push_test.setStyleSheet("color: #f87171;")
            self.lbl_push_test.setText(f"✗ 推送失败：{res.detail}")

    def _build_updated_config(self, mark_completed: bool = True) -> AppConfig:
        updated = AppConfig.from_dict(self._controller.config.to_dict())
        updated.log_dir = self.edit_log_dir.text().strip() or updated.log_dir
        updated.intel_channels = self._get_checked_channels()
        updated.alert_jumps_high = self.spin_jumps_high.value()

        adding_zone = self.radio_add_zone.isChecked() or self.mode_row_widget.isHidden()
        if adding_zone:
            has_mem = bool(self._draft_zone.member_list_region and self._draft_zone.member_list_region.is_valid())
            has_hdr = bool(self._draft_zone.header_count_region and self._draft_zone.header_count_region.is_valid())
            if has_mem or has_hdr:
                self._draft_zone.self_neutral_offset = self.spin_self_offset.value()
                updated.local_zones.append(LocalWatchZone.from_dict(self._draft_zone.to_dict()))

        push_mode = str(self.combo_push_type.currentData() or "none")
        if push_mode == "bark":
            updated.notifiers.bark.server_url = self.w_bark_server.text().strip() or "https://api.day.app"
            updated.notifiers.bark.device_key = self.w_bark_key.text().strip()
            updated.notifiers.bark.enabled = bool(updated.notifiers.bark.device_key)
        elif push_mode == "ntfy":
            updated.notifiers.ntfy.server_url = self.w_ntfy_server.text().strip() or "https://ntfy.sh"
            updated.notifiers.ntfy.topic = self.w_ntfy_topic.text().strip()
            updated.notifiers.ntfy.token = self.w_ntfy_token.text().strip()
            updated.notifiers.ntfy.enabled = bool(updated.notifiers.ntfy.topic)

        if mark_completed:
            updated.onboarding_completed = True
        return updated

    def _finish_and_apply(self, start_tour: bool) -> None:
        updated = self._build_updated_config(mark_completed=True)
        self._controller.apply_config(updated, save=True)
        self.result_config = updated
        self.config_applied = True
        self.start_tour_requested = start_tour
        self.close_overlay()

    def _on_skip_clicked(self) -> None:
        updated = AppConfig.from_dict(self._controller.config.to_dict())
        updated.onboarding_completed = True
        self._controller.apply_config(updated, save=True)
        self.result_config = updated
        self.config_applied = False
        self.start_tour_requested = False
        self.close_overlay()

    def close_overlay(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._host is not None:
            try:
                self._host.removeEventFilter(self)
            except Exception:
                pass
        self.hide()
        if self._on_finished is not None:
            try:
                self._on_finished(self.config_applied, self.start_tour_requested)
            except Exception:
                pass
        self.deleteLater()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._host and not self._closed:
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.LayoutRequest):
                self._recompute_geometry()
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self._on_skip_clicked()
            return
        super().keyPressEvent(event)

    def mousePressEvent(self, event) -> None:
        if not self.card.geometry().contains(event.pos()):
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint_spotlight_backdrop(
            painter=p,
            canvas_rect=self.rect(),
            spotlight_rects=self._spotlight_rects,
            card_rect=self.card.geometry(),
            card_placement="center",
        )
        p.end()
