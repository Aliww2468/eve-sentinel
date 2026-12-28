"""Main PySide6 window for EVE-Sentinel."""

from __future__ import annotations

from dataclasses import replace
import os
from pathlib import Path
import re
import threading
import time
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QIcon,
    QKeySequence,
    QPainter,
    QPalette,
    QPen,
    QPixmap,
    QRadialGradient,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import RUNTIME_COMPAT, __version__
from ..config import (
    AppConfig,
    AudioConfig,
    default_eve_chatlog_dir,
    diagnose_eve_chatlog_dir,
    get_config_path,
    normalize_eve_chatlog_dir,
    save_config,
)
from ..core.controller import SentinelController
from ..core.updater import (
    AnnouncementFeed,
    ReleaseInfo,
    UpdateCheckResult,
    apply_patch_archive,
    check_latest_release,
    fetch_announcement_feed,
    launch_installer_and_upgrade,
    load_cached_announcement_feed,
    relaunch_current_app,
)
from ..models import (
    AlertEvent,
    AlertSeverity,
    AlertSource,
    CharacterLocation,
    LocalVisionSnapshot,
)
from ..notifiers.providers import NotifyResult
from .announcement_dialog import AnnouncementDialog
from .icons import (
    IconLabel,
    refresh_icons,
    set_action_icon,
    set_icon,
    set_tab_icon,
)
from .local_vision_tab import LocalVisionTab
from .mods_tab import ModsTab
from .notifiers_tab import NotifiersTab
from .onboarding_tour import SpotlightTourOverlay, TourStep
from .onboarding_wizard import OnboardingWizard
from .starmap_widget import TacticalStarmapWidget
from .styles import (
    APP_STYLESHEET,
    DEFAULT_THEME_KEY,
    THEME_PRESETS,
    build_stylesheet,
    get_theme_palette,
    install_wheel_guard,
    make_smooth_font,
    normalize_theme_key,
    repolish,
    set_tone,
)
from .update_dialog import UpdateDialog

# Written on their own as soon as they change (zone editor, tab bar, Mod center, dialogs),
# so they never count as unsaved edits
AUTO_SAVED_CONFIG_KEYS = (
    "local_zones",
    "tab_order",
    "enabled_mods",
    "skipped_update_version",
    "last_read_announcement_id",
    "onboarding_completed",
)


def create_sentinel_icon() -> QIcon:
    """Draw a crisp multi-resolution tactical radar icon (16..256px) for Windows taskbar & tray."""
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        pix = QPixmap(sz, sz)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(sz)
        c = QPointF(s / 2.0, s / 2.0)

        # Deep space circular emblem with subtle radial glow
        grad = QRadialGradient(c, s * 0.48)
        grad.setColorAt(0.0, QColor("#12263f"))
        grad.setColorAt(0.75, QColor("#091322"))
        grad.setColorAt(1.0, QColor("#050a12"))
        p.setBrush(QBrush(grad))
        p.setPen(QPen(QColor("#38bdf8"), max(1.2, s * 0.055)))
        m = max(1.0, s * 0.06)
        p.drawEllipse(QRectF(m, m, s - 2 * m, s - 2 * m))

        # Inner tactical radar ring & crosshair
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(56, 189, 248, 175), max(1.0, s * 0.032)))
        m2 = s * 0.25
        p.drawEllipse(QRectF(m2, m2, s - 2 * m2, s - 2 * m2))
        if sz >= 24:
            p.setPen(QPen(QColor(56, 189, 248, 95), max(1.0, s * 0.022)))
            p.drawLine(QPointF(c.x(), m * 2.0), QPointF(c.x(), s - m * 2.0))
            p.drawLine(QPointF(m * 2.0, c.y()), QPointF(s - m * 2.0, c.y()))

        # Crimson alert core + cyan scan blip
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(244, 63, 94, 90))
        p.drawEllipse(c, s * 0.16, s * 0.16)
        p.setBrush(QColor("#f43f5e"))
        p.drawEllipse(c, s * 0.10, s * 0.10)
        if sz >= 24:
            p.setBrush(QColor("#38bdf8"))
            p.drawEllipse(QPointF(s * 0.69, s * 0.31), s * 0.055, s * 0.055)
        p.end()
        icon.addPixmap(pix)
    return icon


_create_sentinel_icon = create_sentinel_icon


def short_mod_name(name: str) -> str:
    """Tab label for a Mod: the part before the first bracket, or the full name if that is empty."""
    return re.split(r"[（(]", name, maxsplit=1)[0].strip() or name


def create_paused_sentinel_icon() -> QIcon:
    """Draw the sentinel radar icon with a prominent red pause badge overlay."""
    base = create_sentinel_icon()
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        pix = base.pixmap(sz, sz)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = float(sz)
        d = s * 0.48
        bx, by = s - d - max(0.5, s * 0.02), s - d - max(0.5, s * 0.02)
        p.setBrush(QColor("#dc2626"))
        p.setPen(QPen(QColor("#fef2f2"), max(1.0, s * 0.045)))
        p.drawEllipse(QRectF(bx, by, d, d))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        bw = max(1.2, d * 0.17)
        bh = d * 0.48
        by_bar = by + (d - bh) / 2.0
        gap = d * 0.14
        cx = bx + d / 2.0
        p.drawRoundedRect(QRectF(cx - gap / 2.0 - bw, by_bar, bw, bh), bw * 0.3, bw * 0.3)
        p.drawRoundedRect(QRectF(cx + gap / 2.0, by_bar, bw, bh), bw * 0.3, bw * 0.3)
        p.end()
        icon.addPixmap(pix)
    return icon


class MainWindow(QMainWindow):
    """Primary desktop interface with live dashboard, Local vision, Intel rules, and push center."""

    MAX_ALERT_ROWS = 200
    update_check_done = Signal(object, bool)  # UpdateCheckResult, is_manual
    announcement_feed_done = Signal(object)   # AnnouncementFeed

    def __init__(self, controller: SentinelController) -> None:
        super().__init__()
        self._controller = controller
        self._really_quit = False
        self._shutdown_done = False
        self._vision_latest: dict[str, LocalVisionSnapshot] = {}
        self._checking_update = False
        self._latest_release = None
        self._announcement_feed: Optional[AnnouncementFeed] = None
        self._active_theme = normalize_theme_key(controller.config.ui_theme)
        self._mod_tabs: dict[str, QWidget] = {}
        self._mod_tab_instances: dict[str, object] = {}
        self._applying_tab_order = False
        self._tour_overlay: Optional[SpotlightTourOverlay] = None
        self._wizard_overlay: Optional[OnboardingWizard] = None
        # Settings as shown right after load / save; None until the window is fully built
        self._saved_ui_state: Optional[dict[str, object]] = None
        self._paused_since: Optional[float] = None
        self._last_pause_remind_ts: float = 0.0
        self._paused_timer = QTimer(self)
        self._paused_timer.timeout.connect(self._on_paused_tick)
        self._compact_mode = False
        self._compact_hovered = False
        self._compact_always_on_top = bool(self._controller.config.compact_always_on_top)
        self._normal_geometry: Optional[QRect] = None
        self._normal_tab_index = 0
        self._normal_splitter_sizes: list[int] = [520, 170]
        self._switching_window_flags = False
        self._last_compact_alert: Optional[AlertEvent] = None

        self._base_window_title = f"EVE-Sentinel v{__version__} · 欧服宁静双通道预警终端"
        self.setWindowTitle(self._base_window_title)
        self.resize(1280, 820)
        self.setMinimumSize(980, 660)
        self._icon = create_sentinel_icon()
        self._icon_paused = create_paused_sentinel_icon()
        self.setWindowIcon(self._icon)
        app_inst = QApplication.instance()
        if app_inst is not None:
            install_wheel_guard(app_inst)
            if app_inst.windowIcon().isNull():
                app_inst.setWindowIcon(self._icon)
        self.setStyleSheet(APP_STYLESHEET)

        self._build_ui()
        self._setup_tray()
        self._connect_signals()
        self._shortcut_compact = QShortcut(QKeySequence("Ctrl+Shift+M"), self)
        self._shortcut_compact.activated.connect(self.toggle_compact_mode)
        self._scan_channels_to_list()

        # Apply startup preferences from config
        cfg = self._controller.config
        self._apply_general_prefs_to_runtime(cfg, apply_view_defaults=True)
        if cfg.default_guard_mode:
            self._controller.set_guard_mode(True)
        if cfg.auto_start_monitoring:
            self._controller.start_monitoring()
        else:
            self._on_running_changed(False)
        self._sync_hud_from_config()
        self._connect_unsaved_tracking()
        self._mark_ui_saved()
        self.update_check_done.connect(self._on_update_check_done)
        self.announcement_feed_done.connect(self._on_announcement_feed_done)

        # Load cached announcement feed immediately (zero network cost) & silently sync from GitHub
        cached_feed = load_cached_announcement_feed(cfg.update_repo)
        if cached_feed is not None:
            self._announcement_feed = cached_feed
            self._update_announcement_badge()

        # Silent startup update & announcement check (disabled in offscreen automated test runs)
        is_offscreen = os.environ.get("QT_QPA_PLATFORM") == "offscreen"
        if cfg.auto_check_updates and not is_offscreen:
            QTimer.singleShot(3000, lambda: self._start_update_check(manual=False))
            QTimer.singleShot(3800, self._start_silent_announcement_fetch)
        if not cfg.onboarding_completed and not is_offscreen:
            QTimer.singleShot(450, lambda: self._open_onboarding_wizard(manual=False))

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        self._main_layout = QVBoxLayout(central)
        self._main_layout.setContentsMargins(12, 10, 12, 10)
        self._main_layout.setSpacing(10)

        # Top control bar (hidden in compact tactical mode)
        self.top_bar_widget = QWidget()
        top_bar = QHBoxLayout(self.top_bar_widget)
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(8)

        self.lbl_run_badge = IconLabel("dot", "监控运行中")
        self.lbl_run_badge.setProperty("badge", "run")
        top_bar.addWidget(self.lbl_run_badge)

        top_bar.addStretch()

        self.btn_toggle_run = QPushButton("暂停监控")
        set_icon(self.btn_toggle_run, "pause")
        self.btn_toggle_run.clicked.connect(self._toggle_running)
        top_bar.addWidget(self.btn_toggle_run)

        self.btn_mute = QPushButton("静音声音")
        self.btn_mute.setCheckable(True)
        self.btn_mute.setToolTip("点击关闭电脑端警报音与语音播报")
        set_icon(self.btn_mute, "speaker")
        self.btn_mute.toggled.connect(self._on_mute_toggled)
        top_bar.addWidget(self.btn_mute)

        self.btn_guard = QPushButton("开启驻守 (推手机)")
        self.btn_guard.setCheckable(True)
        set_icon(self.btn_guard, "phone")
        self.btn_guard.setToolTip(
            "未开启 = 你在电脑前，仅电脑端星图与声音告警，不打扰手机；\n"
            "开启驻守 = 离开电脑值守，触发预警时自动向手机推送通知。"
        )
        self.btn_guard.toggled.connect(self._on_guard_toggled)
        top_bar.addWidget(self.btn_guard)

        self.lbl_unsaved = QLabel("有未保存的更改")
        set_tone(self.lbl_unsaved, "warning", strong=True)
        self.lbl_unsaved.setStyleSheet("font-size: 12px;")
        self.lbl_unsaved.setVisible(False)
        top_bar.addWidget(self.lbl_unsaved)

        self.btn_save_all = QPushButton("保存并应用全部设置")
        self.btn_save_all.setProperty("accent", "primary")
        self.btn_save_all.clicked.connect(self._save_all_settings)
        top_bar.addWidget(self.btn_save_all)

        self.btn_more = QPushButton("更多")
        self.btn_more.setToolTip("公告栏、新手引导与模拟预警演练")
        self.btn_more.setMenu(self._build_more_menu())
        top_bar.addWidget(self.btn_more)

        self.btn_compact = QPushButton()
        self.btn_compact.setStyleSheet("padding: 4px 8px;")
        self.btn_compact.setAccessibleName("精简小窗")
        self.btn_compact.setToolTip("切换到精简战术小窗 (Ctrl+Shift+M)")
        set_icon(self.btn_compact, "compact")
        self.btn_compact.clicked.connect(lambda: self.set_compact_mode(True))
        top_bar.addWidget(self.btn_compact)

        self._main_layout.addWidget(self.top_bar_widget)
        self._main_layout.addWidget(self._build_compact_bar())

        # Prominent warning banner shown whenever monitoring is paused
        self.paused_banner = QFrame()
        self.paused_banner.setObjectName("pausedWarningBanner")
        pb_row = QHBoxLayout(self.paused_banner)
        pb_row.setContentsMargins(14, 8, 12, 8)
        pb_row.setSpacing(12)
        self.lbl_paused_banner = IconLabel(
            "alert", "监控已暂停 — 当前不会检测红名、联盟报点与本地视觉进敌！"
        )
        self.lbl_paused_banner.setWordWrap(True)
        self.btn_resume_banner = QPushButton("立即恢复监控")
        set_icon(self.btn_resume_banner, "play")
        self.btn_resume_banner.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_resume_banner.clicked.connect(self._resume_monitoring)
        pb_row.addWidget(self.lbl_paused_banner, 1)
        pb_row.addWidget(self.btn_resume_banner)
        self.paused_banner.setVisible(False)
        self._main_layout.addWidget(self.paused_banner)

        # Tabs
        self.tabs = QTabWidget()
        self.tabs.setMovable(True)
        self.dashboard_tab = self._build_dashboard_tab()
        self.dashboard_tab.setProperty("_tab_key", "dashboard")
        self._add_main_tab(self.dashboard_tab, "starmap", "星图", "战术星图（主界面）")

        self.vision_tab = LocalVisionTab(
            controller=self._controller,
            hide_parent_window=self.hide,
            show_parent_window=self._restore_from_pick,
        )
        self.vision_tab.zones_changed.connect(self._on_zones_changed)
        self.vision_tab.setProperty("_tab_key", "vision")
        self._add_main_tab(self.vision_tab, "eye", "本地识别", "桌面 Local 识别（多开）")

        self.intel_rules_tab = self._build_intel_rules_tab()
        self.intel_rules_tab.setProperty("_tab_key", "intel")
        self._add_main_tab(self.intel_rules_tab, "document", "日志与声音", "联盟日志与声音规则")

        self.notifiers_tab = NotifiersTab(self._controller)
        self.notifiers_tab.setProperty("_tab_key", "notifiers")
        self._add_main_tab(self.notifiers_tab, "phone", "推送", "手机与 IM 推送中心")

        self.general_settings_tab = self._build_general_settings_tab()
        self.general_settings_tab.setProperty("_tab_key", "general")
        self._add_main_tab(self.general_settings_tab, "sliders", "设置", "通用与默认设置")

        self.mods_tab = ModsTab(
            controller=self._controller,
            hide_parent_window=self.hide,
            show_parent_window=self._restore_from_pick,
        )
        self.mods_tab.setProperty("_tab_key", "mods")
        self._add_main_tab(self.mods_tab, "puzzle", "扩展", "Mod 扩展中心")

        tab_bar = self.tabs.tabBar()
        tab_bar.tabMoved.connect(self._on_tab_moved)
        tab_bar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tab_bar.customContextMenuRequested.connect(self._on_tab_bar_context_menu)
        self._apply_saved_tab_order()

        self._main_layout.addWidget(self.tabs, 1)
        self._main_layout.addWidget(self._build_compact_alert_strip())

        self.statusBar().showMessage("EVE-Sentinel 已就绪")
        self.btn_status_update = QPushButton(f"v{__version__} · 检查更新")
        self.btn_status_update.setFlat(True)
        self.btn_status_update.setProperty("accent", "status")
        self.btn_status_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_status_update.clicked.connect(lambda: self._start_update_check(manual=True))
        self.statusBar().addPermanentWidget(self.btn_status_update)

    def _build_compact_bar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("compactTopBar")
        bar.setFixedHeight(30)
        row = QHBoxLayout(bar)
        row.setContentsMargins(4, 2, 4, 2)
        row.setSpacing(6)

        self.lbl_compact_status = IconLabel("dot", "监控中")
        self.lbl_compact_status.setStyleSheet("font-size: 12px; font-weight: 600;")
        row.addWidget(self.lbl_compact_status, 1)

        def _mini_btn(icon: str, tip: str, name: str, checkable: bool = False) -> QPushButton:
            b = QPushButton()
            b.setFixedSize(28, 24)
            b.setCheckable(checkable)
            b.setToolTip(tip)
            b.setAccessibleName(name)
            b.setStyleSheet("padding: 0;")
            set_icon(b, icon)
            return b

        self.btn_compact_self = _mini_btn("crosshair", "回到我的位置", "回到我的位置")
        self.btn_compact_self.clicked.connect(self._on_map_focus_self)
        self.btn_compact_run = _mini_btn("pause", "暂停/恢复监控", "暂停监控")
        self.btn_compact_run.clicked.connect(self._toggle_running)
        self.btn_compact_mute = _mini_btn("speaker", "静音/恢复声音", "静音声音", checkable=True)
        self.btn_compact_mute.clicked.connect(lambda checked: self.btn_mute.setChecked(checked))
        self.btn_compact_pin = _mini_btn("pin", "切换窗口置顶", "窗口置顶", checkable=True)
        self.btn_compact_pin.setChecked(self._compact_always_on_top)
        self.btn_compact_pin.clicked.connect(self._toggle_compact_pin)
        self.btn_compact_expand = _mini_btn("expand", "还原完整窗口 (Ctrl+Shift+M)", "还原完整窗口")
        self.btn_compact_expand.clicked.connect(lambda: self.set_compact_mode(False))

        for btn in (
            self.btn_compact_self,
            self.btn_compact_run,
            self.btn_compact_mute,
            self.btn_compact_pin,
            self.btn_compact_expand,
        ):
            row.addWidget(btn)
        bar.setVisible(False)
        self.compact_bar = bar
        return bar

    def _build_compact_alert_strip(self) -> QPushButton:
        strip = QPushButton("监控中 · 周边安全")
        strip.setObjectName("compactAlertStrip")
        strip.setFixedHeight(26)
        strip.setCursor(Qt.CursorShape.PointingHandCursor)
        strip.setToolTip("单击确认并熄灭预警边框；暂停时点击立即恢复监控")
        strip.clicked.connect(self._on_compact_alert_strip_clicked)
        strip.setVisible(False)
        self.compact_alert_strip = strip
        return strip

    def _add_main_tab(self, page: QWidget, icon: str, label: str, full_name: str) -> None:
        """Append a tab with a short label; the full name goes to its tooltip."""
        # A bare "&" would be swallowed as a keyboard mnemonic
        idx = self.tabs.addTab(page, label.replace("&", "&&"))
        self.tabs.setTabToolTip(idx, full_name)
        set_tab_icon(self.tabs, page, icon)

    def _build_more_menu(self) -> QMenu:
        """Low-frequency top bar actions, collected behind the「更多」button."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        self.act_announcements = menu.addAction("公告栏")
        set_action_icon(self.act_announcements, "megaphone")
        self.act_announcements.setToolTip("查看来自 GitHub 的置顶公告与历次版本更新日志")
        self.act_announcements.triggered.connect(self._open_announcement_dialog)

        self.menu_onboarding = menu.addMenu("新手引导")
        set_action_icon(self.menu_onboarding.menuAction(), "compass")
        self.act_onboarding_wizard = self.menu_onboarding.addAction("快速配置向导（4 步）")
        set_action_icon(self.act_onboarding_wizard, "compass")
        self.act_onboarding_wizard.triggered.connect(
            lambda: self._open_onboarding_wizard(manual=True)
        )
        self.act_onboarding_tour = self.menu_onboarding.addAction("主界面高亮导览（20 秒）")
        set_action_icon(self.act_onboarding_tour, "bulb")
        self.act_onboarding_tour.triggered.connect(self._start_spotlight_tour)

        menu.addSeparator()
        self.act_sim_intel = menu.addAction("模拟联盟预警")
        set_action_icon(self.act_sim_intel, "document")
        self.act_sim_intel.triggered.connect(
            lambda: self._controller.trigger_simulated_alert(critical=False)
        )
        self.act_sim_local = menu.addAction("模拟本地进敌")
        set_action_icon(self.act_sim_local, "eye")
        self.act_sim_local.triggered.connect(
            lambda: self._controller.trigger_simulated_alert(critical=True)
        )

        menu.addSeparator()
        self.act_starmap_info = menu.addAction(
            f"星图库：{self._controller.starmap.system_count} 星系"
        )
        set_action_icon(self.act_starmap_info, "starmap")
        self.act_starmap_info.setEnabled(False)
        return menu

    def _build_dashboard_tab(self) -> QWidget:
        page = QWidget()
        self._dash_layout = QVBoxLayout(page)
        self._dash_layout.setContentsMargins(8, 8, 8, 8)
        self._dash_layout.setSpacing(6)

        # Tactical starmap: all live info (position, threats, Local vision, push) is overlaid here
        self.starmap_view = TacticalStarmapWidget(self._controller.starmap)
        self.starmap_view.system_selected.connect(self._on_map_system_selected)
        self.starmap_view.region_changed.connect(self._on_map_region_changed)

        self.map_toolbar_widget = QWidget()
        tb_lay = self._build_map_toolbar()
        tb_lay.setContentsMargins(0, 0, 0, 0)
        self.map_toolbar_widget.setLayout(tb_lay)
        self._dash_layout.addWidget(self.map_toolbar_widget)
        self._apply_map_mode_ui(self.starmap_view.mode)
        if self.starmap_view.active_region_id is not None:
            self._on_map_region_changed(self.starmap_view.active_region_id)

        # Collapsible alert timeline under the map
        self.feed_box = QGroupBox("预警时间线（最新置顶 · 单击行在星图定位 · 双击看详情）")
        feed_layout = QVBoxLayout(self.feed_box)
        feed_layout.setContentsMargins(6, 4, 6, 6)

        feed_tools = QHBoxLayout()
        self.lbl_notify_receipt = QLabel("手机推送状态：尚无发送记录")
        set_tone(self.lbl_notify_receipt, "muted")
        btn_clear_feed = QPushButton("清空记录")
        btn_clear_feed.clicked.connect(self._clear_alert_table)
        feed_tools.addWidget(self.lbl_notify_receipt, 1)
        feed_tools.addWidget(btn_clear_feed)
        feed_layout.addLayout(feed_tools)

        self.alert_table = QTableWidget(0, 6)
        self.alert_table.setHorizontalHeaderLabels(
            ["时间", "级别", "来源", "星系 / 跳数", "预警标题", "详情摘要"]
        )
        self.alert_table.setAlternatingRowColors(True)
        self.alert_table.setShowGrid(False)
        self.alert_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.alert_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.alert_table.verticalHeader().setVisible(False)
        self.alert_table.verticalHeader().setDefaultSectionSize(32)
        hdr = self.alert_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        hdr.resizeSection(4, 290)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.alert_table.cellDoubleClicked.connect(self._on_alert_double_clicked)
        self.alert_table.cellClicked.connect(self._on_alert_clicked)
        feed_layout.addWidget(self.alert_table, 1)

        self.dash_splitter = QSplitter(Qt.Orientation.Vertical)
        self.dash_splitter.addWidget(self.starmap_view)
        self.dash_splitter.addWidget(self.feed_box)
        self.dash_splitter.setStretchFactor(0, 4)
        self.dash_splitter.setStretchFactor(1, 1)
        self.dash_splitter.setCollapsible(0, False)
        self.dash_splitter.setSizes([520, 170])
        self._dash_layout.addWidget(self.dash_splitter, 1)
        return page

    def _build_map_toolbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.btn_mode_smt = QPushButton("规整星域图")
        self.btn_mode_smt.setToolTip("SMT / DOTLAN 风格规整星域网格图（圆角星系方框）")
        self.btn_mode_smt.clicked.connect(lambda: self._switch_map_mode("smt"))
        self.btn_mode_local = QPushButton("周边星门图")
        self.btn_mode_local.setToolTip("原版：以我为中心的周边 N 跳星门图")
        self.btn_mode_local.clicked.connect(lambda: self._switch_map_mode("local"))
        bar.addWidget(self.btn_mode_smt)
        bar.addWidget(self.btn_mode_local)

        self.lbl_region = QLabel("星域:")
        self.combo_region = QComboBox()
        self.combo_region.setMinimumWidth(145)
        init_lang = self._controller.config.system_name_lang
        for rid, rname in self._controller.starmap.list_layout_regions(lang=init_lang):
            self.combo_region.addItem(rname, rid)
        self.combo_region.currentIndexChanged.connect(self._on_region_combo_changed)
        bar.addWidget(self.lbl_region)
        bar.addWidget(self.combo_region)

        self.lbl_map_range = QLabel("视野:")
        self.spin_map_range = QSpinBox()
        self.spin_map_range.setRange(1, 12)
        self.spin_map_range.setValue(5)
        self.spin_map_range.setSuffix(" 跳")
        self.spin_map_range.setMinimumWidth(68)
        self.spin_map_range.valueChanged.connect(lambda v: self.starmap_view.set_jump_range(v))
        bar.addWidget(self.lbl_map_range)
        bar.addWidget(self.spin_map_range)

        self.edit_map_search = QLineEdit()
        self.edit_map_search.setPlaceholderText("搜索星系…")
        self.edit_map_search.setToolTip("搜索星系（中/英均可，如 吉他、TDP-T3），回车定位")
        self.edit_map_search.setMinimumWidth(120)
        self.edit_map_search.setClearButtonEnabled(True)
        self._map_completer = QCompleter(
            self._controller.starmap.all_completion_labels(lang=init_lang), self
        )
        self._map_completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._map_completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._map_completer.setMaxVisibleItems(12)
        self._map_completer.activated.connect(self._on_map_search_activated)
        self.edit_map_search.setCompleter(self._map_completer)
        self.edit_map_search.returnPressed.connect(
            lambda: self._on_map_search_activated(self.edit_map_search.text())
        )
        bar.addWidget(self.edit_map_search, 1)

        btn_locate = QPushButton("定位")
        btn_locate.clicked.connect(
            lambda: self._on_map_search_activated(self.edit_map_search.text())
        )
        bar.addWidget(btn_locate)

        self.combo_focus_char = QComboBox()
        self.combo_focus_char.setMinimumWidth(145)
        self.combo_focus_char.setToolTip(
            "选择星图居中与跟随的主视角角色（预警跳数始终对全部在线角色同时生效）"
        )
        self.combo_focus_char.addItem("视角: 自动跟随", "")
        self.combo_focus_char.currentIndexChanged.connect(self._on_focus_char_changed)
        bar.addWidget(self.combo_focus_char)

        btn_self = QPushButton("回到位置")
        set_icon(btn_self, "crosshair")
        btn_self.setProperty("accent", "outline")
        btn_self.setToolTip("将当前选定视角角色所在星系居中并放大到清晰战术视野")
        btn_self.clicked.connect(self._on_map_focus_self)
        bar.addWidget(btn_self)

        self.btn_map_options = QPushButton("显示选项")
        self.btn_map_options.setToolTip("全图、名称语言、浮层、标记保留时间与清除标记")
        self.btn_map_options.setMenu(self._build_map_options_menu(init_lang))
        bar.addWidget(self.btn_map_options)
        return bar

    def _build_map_options_menu(self, init_lang: str) -> QMenu:
        """Low-frequency starmap options, collected behind the「显示选项」button."""
        menu = QMenu(self)
        menu.setToolTipsVisible(True)

        self.act_fit_all = menu.addAction("全图")
        set_action_icon(self.act_fit_all, "expand")
        self.act_fit_all.setToolTip("缩放适应当前整个星域总览")
        self.act_fit_all.triggered.connect(lambda: self.starmap_view.reset_view())

        self.act_name_lang = menu.addAction("中/英: 中文" if init_lang == "zh" else "中/英: EN")
        set_action_icon(self.act_name_lang, "globe")
        self.act_name_lang.setToolTip("一键切换星系与星域名显示语言（中文优先 ⇄ 英文原名）")
        self.act_name_lang.triggered.connect(self._toggle_system_name_lang)

        self.act_hide_hud = menu.addAction("隐藏浮层")
        self.act_hide_hud.setCheckable(True)
        self.act_hide_hud.setToolTip("一键彻底隐藏/显示星图左上与右上浮层卡片（也可直接点击浮层标题单独收起）")
        self.act_hide_hud.toggled.connect(self._on_hide_hud_toggled)

        menu.addSeparator()
        ttl_row = QWidget(menu)
        ttl_row.setProperty("surface", "menu")
        ttl_layout = QHBoxLayout(ttl_row)
        ttl_layout.setContentsMargins(18, 4, 18, 4)
        ttl_layout.addWidget(QLabel("标记保留:"))
        self.spin_threat_ttl = QSpinBox()
        self.spin_threat_ttl.setRange(1, 60)
        self.spin_threat_ttl.setValue(5)
        self.spin_threat_ttl.setSuffix(" 分")
        self.spin_threat_ttl.setMinimumWidth(64)
        self.spin_threat_ttl.valueChanged.connect(
            lambda v: self.starmap_view.set_threat_ttl(v * 60)
        )
        ttl_layout.addWidget(self.spin_threat_ttl, 1)
        ttl_action = QWidgetAction(menu)
        ttl_action.setDefaultWidget(ttl_row)
        menu.addAction(ttl_action)

        self.act_clear_marks = menu.addAction("清除星图标记")
        set_action_icon(self.act_clear_marks, "trash")
        self.act_clear_marks.triggered.connect(lambda: self.starmap_view.clear_threats())
        return menu

    def _build_intel_rules_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        cfg = self._controller.config

        # Log directory & channel selection
        log_box = QGroupBox("EVE 聊天日志目录与联盟预警频道")
        log_layout = QVBoxLayout(log_box)

        dir_row = QHBoxLayout()
        self.edit_log_dir = QLineEdit(cfg.log_dir)
        self.edit_log_dir.textChanged.connect(self._update_log_dir_status)
        btn_browse_dir = QPushButton("浏览...")
        btn_browse_dir.clicked.connect(self._browse_log_dir)
        self.btn_auto_detect_log_dir = QPushButton("自动检测")
        self.btn_auto_detect_log_dir.clicked.connect(self._auto_detect_log_dir)
        btn_rescan = QPushButton("扫描可用频道")
        btn_rescan.setProperty("accent", "primary")
        btn_rescan.clicked.connect(self._scan_channels_to_list)
        dir_row.addWidget(QLabel("Chatlogs 路径:"))
        dir_row.addWidget(self.edit_log_dir, 1)
        dir_row.addWidget(btn_browse_dir)
        dir_row.addWidget(self.btn_auto_detect_log_dir)
        dir_row.addWidget(btn_rescan)
        log_layout.addLayout(dir_row)

        self.lbl_log_dir_status = QLabel("")
        self.lbl_log_dir_status.setWordWrap(True)
        log_layout.addWidget(self.lbl_log_dir_status)
        self._update_log_dir_status()

        ch_tip = QLabel(
            "勾选你要监控的联盟 Intel / 预警频道（支持同时勾选多个；若新加入频道，点「扫描可用频道」刷新）："
        )
        set_tone(ch_tip, "muted")
        log_layout.addWidget(ch_tip)

        self.channel_list = QListWidget()
        self.channel_list.setMinimumHeight(140)
        self.channel_list.setMaximumHeight(200)
        log_layout.addWidget(self.channel_list)

        custom_ch_row = QHBoxLayout()
        self.edit_custom_ch = QLineEdit()
        self.edit_custom_ch.setPlaceholderText("也可手动输入频道名添加，例如：Alliance Intel")
        btn_add_ch = QPushButton("添加频道")
        btn_add_ch.clicked.connect(self._add_custom_channel)
        custom_ch_row.addWidget(self.edit_custom_ch, 1)
        custom_ch_row.addWidget(btn_add_ch)
        log_layout.addLayout(custom_ch_row)

        layout.addWidget(log_box)

        # Jump & cooldown rules
        rule_box = QGroupBox("跳数警戒与防刷屏策略")
        rf = QFormLayout(rule_box)

        jump_row = QHBoxLayout()
        self.spin_jumps_high = QSpinBox()
        self.spin_jumps_high.setRange(0, 30)
        self.spin_jumps_high.setValue(cfg.alert_jumps_high)
        self.spin_jumps_med = QSpinBox()
        self.spin_jumps_med.setRange(0, 50)
        self.spin_jumps_med.setValue(cfg.alert_jumps_medium)
        jump_row.addWidget(QLabel("高危推送跳数 ≤"))
        jump_row.addWidget(self.spin_jumps_high)
        jump_row.addSpacing(14)
        jump_row.addWidget(QLabel("关注高亮跳数 ≤"))
        jump_row.addWidget(self.spin_jumps_med)
        jump_row.addStretch()
        rf.addRow("跳数阈值：", jump_row)

        time_row = QHBoxLayout()
        self.spin_cooldown = QSpinBox()
        self.spin_cooldown.setRange(0, 600)
        self.spin_cooldown.setValue(cfg.cooldown_seconds)
        self.spin_grace = QSpinBox()
        self.spin_grace.setRange(0, 30)
        self.spin_grace.setValue(cfg.gate_jump_grace_seconds)
        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(250, 5000)
        self.spin_interval.setSingleStep(50)
        self.spin_interval.setValue(cfg.vision_interval_ms)
        time_row.addWidget(QLabel("防刷屏冷却(秒):"))
        time_row.addWidget(self.spin_cooldown)
        time_row.addSpacing(12)
        time_row.addWidget(QLabel("过门静默宽限(秒):"))
        time_row.addWidget(self.spin_grace)
        time_row.addSpacing(12)
        time_row.addWidget(QLabel("视觉检测间隔(ms):"))
        time_row.addWidget(self.spin_interval)
        time_row.addStretch()
        rf.addRow("防误报与频率：", time_row)

        opt_row = QHBoxLayout()
        self.chk_alert_no_loc = QCheckBox("未定位到角色星系时仍触发高危报警")
        self.chk_alert_no_loc.setChecked(cfg.alert_without_location)
        self.chk_alert_clear = QCheckBox("清场 (clr) 也语音/手机通知")
        self.chk_alert_clear.setChecked(cfg.alert_on_clear)
        self.chk_alert_kill = QCheckBox("击杀报告也按普通预警升级")
        self.chk_alert_kill.setChecked(cfg.alert_on_kill)
        self.chk_dedup_hostile_once = QCheckBox("同红名只响应一次")
        self.chk_dedup_hostile_once.setChecked(cfg.dedup_hostile_once)
        self.chk_dedup_hostile_once.setToolTip(
            "开启后：\n"
            "• 本地视觉：同一批红名留在本地不重复警报，直到人数增加或连续消失后再进场；\n"
            "• 联盟报点：同一星系未清场（clr）且未超 TTL 前，重复报点仅静默记录不重复警报（人数/级别升级仍会提醒）。"
        )
        opt_row.addWidget(self.chk_alert_no_loc)
        opt_row.addWidget(self.chk_alert_clear)
        opt_row.addWidget(self.chk_alert_kill)
        opt_row.addWidget(self.chk_dedup_hostile_once)
        opt_row.addStretch()
        rf.addRow("附加选项：", opt_row)

        self.edit_ignored_kw = QPlainTextEdit("\n".join(cfg.ignored_keywords))
        self.edit_ignored_kw.setMaximumHeight(68)
        self.edit_ignored_kw.setPlaceholderText("每行一个忽略关键词（命中不报警）")
        rf.addRow("忽略关键词：", self.edit_ignored_kw)

        self.edit_whitelist = QPlainTextEdit("\n".join(cfg.whitelist_speakers))
        self.edit_whitelist.setMaximumHeight(60)
        self.edit_whitelist.setPlaceholderText("每行一个忽略的发言人角色名")
        rf.addRow("忽略发言人：", self.edit_whitelist)

        layout.addWidget(rule_box)

        # Local Audio & TTS settings
        audio_box = QGroupBox("电脑本地警报音与语音播报（Windows SAPI）")
        af = QFormLayout(audio_box)
        acfg = cfg.audio

        a_row1 = QHBoxLayout()
        self.chk_audio_en = QCheckBox("启用电脑声音提醒")
        self.chk_audio_en.setChecked(acfg.enabled)
        self.chk_sound_en = QCheckBox("播放警报提示音")
        self.chk_sound_en.setChecked(acfg.sound_enabled)
        self.chk_tts_en = QCheckBox("启用中文语音播报 (TTS)")
        self.chk_tts_en.setChecked(acfg.tts_enabled)
        self.chk_speak_med = QCheckBox("关注跳数也语音播报")
        self.chk_speak_med.setChecked(acfg.speak_medium)
        a_row1.addWidget(self.chk_audio_en)
        a_row1.addWidget(self.chk_sound_en)
        a_row1.addWidget(self.chk_tts_en)
        a_row1.addWidget(self.chk_speak_med)
        a_row1.addStretch()
        af.addRow("开关：", a_row1)

        a_row2 = QHBoxLayout()
        self.spin_tts_rate = QSpinBox()
        self.spin_tts_rate.setRange(-8, 8)
        self.spin_tts_rate.setValue(acfg.tts_rate)
        self.spin_tts_vol = QSpinBox()
        self.spin_tts_vol.setRange(0, 100)
        self.spin_tts_vol.setValue(acfg.tts_volume)
        btn_test_audio = QPushButton("测试警报音与语音")
        btn_test_audio.setProperty("accent", "success")
        btn_test_audio.clicked.connect(self._test_audio_live)
        a_row2.addWidget(QLabel("TTS 语速 (-8~8):"))
        a_row2.addWidget(self.spin_tts_rate)
        a_row2.addSpacing(12)
        a_row2.addWidget(QLabel("TTS 音量 (0~100):"))
        a_row2.addWidget(self.spin_tts_vol)
        a_row2.addSpacing(16)
        a_row2.addWidget(btn_test_audio)
        a_row2.addStretch()
        af.addRow("播报参数：", a_row2)

        self.edit_crit_wav = QLineEdit(acfg.custom_critical_wav)
        self.edit_crit_wav.setPlaceholderText("留空使用内置科幻紧急警报 WAV，可填自定义 .wav 路径")
        self.edit_high_wav = QLineEdit(acfg.custom_high_wav)
        self.edit_high_wav.setPlaceholderText("留空使用内置高危提示音 WAV，可填自定义 .wav 路径")
        af.addRow("紧急警报 WAV：", self.edit_crit_wav)
        af.addRow("高危提示 WAV：", self.edit_high_wav)

        layout.addWidget(audio_box)
        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def _build_general_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)

        cfg = self._controller.config

        hint = QLabel(
            "在这里集中管理软件的默认启动行为、星图偏好与新增监控区默认模板。"
            "修改后点击右上角「保存并应用全部设置」即可永久生效。"
        )
        hint.setWordWrap(True)
        set_tone(hint, "muted")
        layout.addWidget(hint)

        # 1. Appearance: theme, typography and name language (live preview)
        theme_box = QGroupBox("外观（切换即实时预览）")
        tf = QFormLayout(theme_box)
        tf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        self.combo_ui_theme = QComboBox()
        for key, meta in THEME_PRESETS.items():
            self.combo_ui_theme.addItem(str(meta["label"]), key)
        t_idx = self.combo_ui_theme.findData(normalize_theme_key(cfg.ui_theme))
        self.combo_ui_theme.setCurrentIndex(t_idx if t_idx >= 0 else 0)
        self.combo_ui_theme.currentIndexChanged.connect(self._preview_visual_theme)
        tf.addRow("色彩主题：", self.combo_ui_theme)

        font_row = QHBoxLayout()
        self.combo_ui_font = QComboBox()
        for label, fam in (
            ("微软雅黑 UI（默认）", "Microsoft YaHei UI"),
            ("思源黑体 (Noto Sans SC)", "Noto Sans SC"),
            ("等线 (DengXian)", "DengXian"),
            ("Segoe UI", "Segoe UI"),
        ):
            self.combo_ui_font.addItem(label, fam)
        uf_idx = self.combo_ui_font.findData(cfg.ui_font_family)
        self.combo_ui_font.setCurrentIndex(uf_idx if uf_idx >= 0 else 0)
        self.combo_ui_font.currentIndexChanged.connect(self._preview_visual_theme)

        self.combo_code_font = QComboBox()
        for label, fam in (
            ("Bahnschrift（紧凑科幻体 · 默认）", "Bahnschrift"),
            ("Cascadia Mono（现代等宽）", "Cascadia Mono"),
            ("Consolas（经典等宽）", "Consolas"),
            ("微软雅黑 UI", "Microsoft YaHei UI"),
        ):
            self.combo_code_font.addItem(label, fam)
        cf_idx = self.combo_code_font.findData(cfg.code_font_family)
        self.combo_code_font.setCurrentIndex(cf_idx if cf_idx >= 0 else 0)
        self.combo_code_font.currentIndexChanged.connect(self._preview_visual_theme)

        self.spin_ui_font_size = QSpinBox()
        self.spin_ui_font_size.setRange(12, 16)
        self.spin_ui_font_size.setSuffix(" px")
        self.spin_ui_font_size.setValue(cfg.ui_font_size)
        self.spin_ui_font_size.valueChanged.connect(self._preview_visual_theme)

        font_row.addWidget(self.combo_ui_font)
        font_row.addSpacing(10)
        font_row.addWidget(QLabel("字号:"))
        font_row.addWidget(self.spin_ui_font_size)
        font_row.addStretch()
        tf.addRow("界面字体：", font_row)
        tf.addRow("星系/数字字体：", self.combo_code_font)

        self.combo_name_lang = QComboBox()
        self.combo_name_lang.addItem("中文优先（官中星系/星域名，如 吉他 · 伏尔戈）", "zh")
        self.combo_name_lang.addItem("英文原名（如 Jita · The Forge）", "en")
        self.combo_name_lang.setCurrentIndex(1 if cfg.system_name_lang == "en" else 0)
        self.combo_name_lang.currentIndexChanged.connect(self._on_settings_name_lang_changed)
        tf.addRow("星系/星域名称语言：", self.combo_name_lang)
        layout.addWidget(theme_box)

        # 2. Startup, close button & background reminders
        win_box = QGroupBox("启动与后台提醒")
        wf = QFormLayout(win_box)

        self.chk_min_tray = QCheckBox("点击窗口右上角关闭 (×) 时最小化到系统托盘（不勾选则直接退出程序）")
        self.chk_min_tray.setChecked(cfg.minimize_to_tray)
        wf.addRow("关闭按钮：", self.chk_min_tray)

        self.chk_auto_start = QCheckBox("启动软件后自动开始监控联盟日志与桌面/窗口 Local")
        self.chk_auto_start.setChecked(cfg.auto_start_monitoring)
        wf.addRow("自动监控：", self.chk_auto_start)

        self.chk_def_guard = QCheckBox("启动时默认开启【离席驻守模式】（自动允许推送手机）")
        self.chk_def_guard.setChecked(cfg.default_guard_mode)
        wf.addRow("默认驻守：", self.chk_def_guard)

        self.chk_tray_toast = QCheckBox("高危 / 紧急预警时弹出 Windows 右下角托盘横幅通知")
        self.chk_tray_toast.setChecked(cfg.show_tray_toast)
        wf.addRow("托盘横幅：", self.chk_tray_toast)

        self.chk_pause_reminder = QCheckBox(
            f"暂停监控超过 {cfg.pause_reminder_minutes} 分钟时，每 {cfg.pause_reminder_minutes} 分钟弹出一次托盘警告提醒（防忘记恢复）"
        )
        self.chk_pause_reminder.setChecked(cfg.pause_reminder_enabled)
        wf.addRow("暂停提醒：", self.chk_pause_reminder)
        layout.addWidget(win_box)

        # 3. Starmap defaults
        map_box = QGroupBox("星图")
        mf = QFormLayout(map_box)
        mf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        self.combo_def_map_mode = QComboBox()
        self.combo_def_map_mode.addItem("规整星域图（SMT / DOTLAN 方框风格）", "smt")
        self.combo_def_map_mode.addItem("周边星门图（原版 N 跳星门图）", "local")
        self.combo_def_map_mode.setCurrentIndex(1 if cfg.default_map_mode == "local" else 0)
        mf.addRow("默认星图视图：", self.combo_def_map_mode)

        self.combo_def_region = QComboBox()
        self.combo_def_region.setMinimumWidth(220)
        for rid, rname in self._controller.starmap.list_layout_regions(lang=cfg.system_name_lang):
            self.combo_def_region.addItem(rname, rid)
        r_idx = self.combo_def_region.findData(cfg.default_region_id)
        if r_idx >= 0:
            self.combo_def_region.setCurrentIndex(r_idx)
        mf.addRow("未定位角色时默认星域：", self.combo_def_region)

        zoom_row = QHBoxLayout()
        self.spin_def_zoom = QDoubleSpinBox()
        self.spin_def_zoom.setRange(1.0, 3.5)
        self.spin_def_zoom.setSingleStep(0.15)
        self.spin_def_zoom.setDecimals(2)
        self.spin_def_zoom.setSuffix(" ×")
        self.spin_def_zoom.setValue(cfg.default_map_zoom)
        self.spin_def_jump_range = QSpinBox()
        self.spin_def_jump_range.setRange(1, 12)
        self.spin_def_jump_range.setSuffix(" 跳")
        self.spin_def_jump_range.setValue(cfg.default_map_jump_range)
        self.spin_def_ttl = QSpinBox()
        self.spin_def_ttl.setRange(1, 60)
        self.spin_def_ttl.setSuffix(" 分")
        self.spin_def_ttl.setValue(cfg.threat_ttl_minutes)
        zoom_row.addWidget(QLabel("居中定位默认倍率:"))
        zoom_row.addWidget(self.spin_def_zoom)
        zoom_row.addSpacing(14)
        zoom_row.addWidget(QLabel("周边图默认视野:"))
        zoom_row.addWidget(self.spin_def_jump_range)
        zoom_row.addStretch()
        mf.addRow("视野与缩放：", zoom_row)
        mf.addRow("威胁标记保留：", self.spin_def_ttl)

        hud_row = QVBoxLayout()
        self.chk_show_hud_status = QCheckBox("默认展开左上「本方态势」卡片")
        self.chk_show_hud_status.setChecked(cfg.show_hud_status)
        self.chk_show_hud_threats = QCheckBox("默认展开右上「威胁雷达」卡片（不勾选则默认收起为小角标）")
        self.chk_show_hud_threats.setChecked(cfg.show_hud_threats)
        hud_row.addWidget(self.chk_show_hud_status)
        hud_row.addWidget(self.chk_show_hud_threats)
        mf.addRow("星图浮层：", hud_row)
        layout.addWidget(map_box)

        # 4. Default template for newly created Local watch zones
        zone_box = QGroupBox("监控默认值（用于新增的 Local 监控区）")
        zf = QFormLayout(zone_box)
        zf.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        self.combo_def_cap = QComboBox()
        self.combo_def_cap.addItem("桌面捕捉（按屏幕固定坐标 · mss）", "desktop")
        self.combo_def_cap.addItem("窗口捕捉（绑定 EVE 窗口 · 移动跟随 & 遮挡可抓）", "window")
        self.combo_def_cap.setCurrentIndex(1 if cfg.default_capture_mode == "window" else 0)
        zf.addRow("默认捕捉方式：", self.combo_def_cap)

        ztune_row = QHBoxLayout()
        self.spin_def_offset = QSpinBox()
        self.spin_def_offset.setRange(0, 5)
        self.spin_def_offset.setValue(cfg.default_self_neutral_offset)
        self.spin_def_confirm = QSpinBox()
        self.spin_def_confirm.setRange(1, 6)
        self.spin_def_confirm.setValue(cfg.default_confirm_frames)
        ztune_row.addWidget(QLabel("默认自身无标抵消人数:"))
        ztune_row.addWidget(self.spin_def_offset)
        ztune_row.addSpacing(14)
        ztune_row.addWidget(QLabel("默认连续命中确认帧数:"))
        ztune_row.addWidget(self.spin_def_confirm)
        ztune_row.addStretch()
        zf.addRow("默认识别参数：", ztune_row)
        layout.addWidget(zone_box)

        # 5. Auto-update (GitHub Releases)
        upd_box = QGroupBox("更新")
        uf = QFormLayout(upd_box)

        self.chk_auto_update = QCheckBox("启动时自动检查 GitHub 新版本并弹窗提示下载更新")
        self.chk_auto_update.setChecked(cfg.auto_check_updates)
        uf.addRow("自动检查：", self.chk_auto_update)

        repo_row = QHBoxLayout()
        self.edit_update_repo = QLineEdit(cfg.update_repo)
        self.edit_update_repo.setPlaceholderText("owner/repo，例如 Aliww2468/eve-sentinel")
        self.btn_check_update_now = QPushButton("立即检查更新")
        self.btn_check_update_now.clicked.connect(lambda: self._start_update_check(manual=True))
        btn_open_ann = QPushButton("更新公告栏")
        set_icon(btn_open_ann, "megaphone")
        btn_open_ann.clicked.connect(self._open_announcement_dialog)
        btn_local_upd = QPushButton("本地安装包/补丁")
        set_icon(btn_local_upd, "folder")
        btn_local_upd.setToolTip("支持选择群里收到的增量补丁 (.zip，仅~200KB) 或全量安装包 (.exe) 一键升级")
        btn_local_upd.clicked.connect(self._upgrade_from_local_file)
        repo_row.addWidget(self.edit_update_repo, 1)
        repo_row.addWidget(self.btn_check_update_now)
        repo_row.addWidget(btn_open_ann)
        repo_row.addWidget(btn_local_upd)
        uf.addRow("更新源仓库：", repo_row)

        self.lbl_update_status = QLabel(f"当前版本：v{__version__}（配置目录：{get_config_path().parent}）")
        set_tone(self.lbl_update_status, "muted")
        self.lbl_update_status.setWordWrap(True)
        uf.addRow("版本状态：", self.lbl_update_status)
        layout.addWidget(upd_box)

        # Utility actions
        act_row = QHBoxLayout()
        btn_reset_def = QPushButton("恢复本页默认推荐值")
        btn_reset_def.clicked.connect(self._reset_general_defaults)
        btn_open_cfg = QPushButton("打开配置文件目录 (data/)")
        btn_open_cfg.clicked.connect(self._open_config_dir)
        btn_replay_wiz = QPushButton("新手配置向导")
        set_icon(btn_replay_wiz, "compass")
        btn_replay_wiz.clicked.connect(lambda: self._open_onboarding_wizard(manual=True))
        btn_replay_tour = QPushButton("主界面高亮导览")
        set_icon(btn_replay_tour, "bulb")
        btn_replay_tour.clicked.connect(self._start_spotlight_tour)
        act_row.addWidget(btn_reset_def)
        act_row.addWidget(btn_open_cfg)
        act_row.addWidget(btn_replay_wiz)
        act_row.addWidget(btn_replay_tour)
        act_row.addStretch()
        layout.addLayout(act_row)

        layout.addStretch()
        scroll.setWidget(page)
        return scroll

    def _setup_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._icon, self)
        menu = QMenu()
        act_show = QAction("显示主界面", self)
        act_show.triggered.connect(self._restore_from_tray)
        self.act_tray_compact = QAction("精简战术小窗", self)
        self.act_tray_compact.setCheckable(True)
        set_action_icon(self.act_tray_compact, "compact")
        self.act_tray_compact.triggered.connect(self.set_compact_mode)
        self.act_tray_toggle_run = QAction("暂停监控", self)
        set_action_icon(self.act_tray_toggle_run, "pause")
        self.act_tray_toggle_run.triggered.connect(self._toggle_running)
        self.act_tray_guard = QAction("离席驻守（推送手机）", self)
        self.act_tray_guard.setCheckable(True)
        self.act_tray_guard.toggled.connect(self.btn_guard.setChecked)
        act_mute = QAction("切换声音静音", self)
        act_mute.triggered.connect(lambda: self.btn_mute.setChecked(not self.btn_mute.isChecked()))
        act_quit = QAction("彻底退出 EVE-Sentinel", self)
        act_quit.triggered.connect(self._quit_app)
        menu.addAction(act_show)
        menu.addAction(self.act_tray_compact)
        menu.addAction(self.act_tray_toggle_run)
        menu.addAction(self.act_tray_guard)
        menu.addAction(act_mute)
        menu.addSeparator()
        menu.addAction(act_quit)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("EVE-Sentinel 欧服双通道预警")
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _connect_signals(self) -> None:
        self._controller.alert_received.connect(self._on_alert_received)
        self._controller.locations_updated.connect(self._on_locations_updated)
        self._controller.vision_snapshot.connect(self._on_vision_snapshot)
        self._controller.notify_result.connect(self._on_notify_result)
        self._controller.status_message.connect(self.statusBar().showMessage)
        self._controller.running_changed.connect(self._on_running_changed)
        self._controller.guard_mode_changed.connect(self._on_guard_mode_changed)
        self._controller.mods_changed.connect(self._sync_mod_tabs)
        self._controller.mod_hud_changed.connect(self._refresh_mod_hud)
        self.starmap_view.alert_border_changed.connect(self._on_alert_border_changed)

    def _scan_channels_to_list(self, use_config_selection: bool = False) -> None:
        selected = set(c.lower() for c in self._get_checked_channels())
        if use_config_selection or not selected:
            selected = set(c.lower() for c in self._controller.config.intel_channels)

        found = self._controller.discover_available_channels(self.edit_log_dir.text().strip())
        # Keep any previously saved channels even if no recent log file
        ordered: list[str] = []
        seen: set[str] = set()
        for ch in list(self._controller.config.intel_channels) + found:
            key = ch.lower()
            if key not in seen:
                seen.add(key)
                ordered.append(ch)

        # Bubble channels containing "intel" or "预警" to the top for convenience
        ordered.sort(
            key=lambda name: (
                0 if ("intel" in name.lower() or "预警" in name or "警戒" in name) else 1
            )
        )

        self.channel_list.clear()
        for ch in ordered:
            item = QListWidgetItem(ch)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if ch.lower() in selected else Qt.CheckState.Unchecked
            )
            self.channel_list.addItem(item)
        self._refresh_unsaved_hint()

        if not selected and ordered:
            self.statusBar().showMessage(
                f"已扫描到 {len(ordered)} 个频道，请前往「日志与声音」页勾选你的联盟预警频道并保存"
            )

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
        self._refresh_unsaved_hint()
        self.edit_custom_ch.clear()

    def _get_checked_channels(self) -> list[str]:
        res: list[str] = []
        for i in range(self.channel_list.count()):
            item = self.channel_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                res.append(item.text().strip())
        return res

    def _update_log_dir_status(self) -> None:
        level, msg, _ = diagnose_eve_chatlog_dir(self.edit_log_dir.text().strip())
        tones = {
            "ok": ("success", True),
            "wrong_dir": ("danger", True),
            "empty": ("warning", False),
            "missing": ("danger", False),
        }
        tone, strong = tones.get(level, ("danger", False))
        set_tone(self.lbl_log_dir_status, tone, strong=strong)
        self.lbl_log_dir_status.setText(msg)

    def _auto_detect_log_dir(self) -> None:
        raw = self.edit_log_dir.text().strip()
        level, _, _ = diagnose_eve_chatlog_dir(raw)
        detected = default_eve_chatlog_dir()
        if detected and Path(detected).is_dir():
            det_level, _, _ = diagnose_eve_chatlog_dir(detected)
            if level != "ok" or (detected != raw and det_level == "ok"):
                self.edit_log_dir.setText(detected)
                self.statusBar().showMessage(f"已自动定位 EVE 日志目录: {detected}", 4000)
        self._update_log_dir_status()
        self._scan_channels_to_list()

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
            self._update_log_dir_status()
            self._scan_channels_to_list()

    def _collect_full_config(self) -> AppConfig:
        ignored = [
            line.strip()
            for line in self.edit_ignored_kw.toPlainText().splitlines()
            if line.strip()
        ]
        whitelist = [
            line.strip()
            for line in self.edit_whitelist.toPlainText().splitlines()
            if line.strip()
        ]
        return AppConfig(
            log_dir=self.edit_log_dir.text().strip(),
            intel_channels=self._get_checked_channels(),
            local_channel_prefixes=list(self._controller.config.local_channel_prefixes),
            alert_jumps_high=self.spin_jumps_high.value(),
            alert_jumps_medium=self.spin_jumps_med.value(),
            alert_without_location=self.chk_alert_no_loc.isChecked(),
            alert_on_clear=self.chk_alert_clear.isChecked(),
            alert_on_kill=self.chk_alert_kill.isChecked(),
            minimize_to_tray=self.chk_min_tray.isChecked(),
            auto_start_monitoring=self.chk_auto_start.isChecked(),
            default_guard_mode=self.chk_def_guard.isChecked(),
            show_tray_toast=self.chk_tray_toast.isChecked(),
            pause_reminder_enabled=self.chk_pause_reminder.isChecked(),
            pause_reminder_minutes=self._controller.config.pause_reminder_minutes,
            auto_check_updates=self.chk_auto_update.isChecked(),
            update_repo=self.edit_update_repo.text().strip() or "Aliww2468/eve-sentinel",
            skipped_update_version=self._controller.config.skipped_update_version,
            last_read_announcement_id=self._controller.config.last_read_announcement_id,
            onboarding_completed=self._controller.config.onboarding_completed,
            default_map_mode=str(self.combo_def_map_mode.currentData() or "smt"),
            system_name_lang=str(self.combo_name_lang.currentData() or "zh"),
            default_map_zoom=round(self.spin_def_zoom.value(), 2),
            default_map_jump_range=self.spin_def_jump_range.value(),
            threat_ttl_minutes=self.spin_def_ttl.value(),
            default_region_id=int(self.combo_def_region.currentData() or 10000066),
            show_hud_status=self.chk_show_hud_status.isChecked(),
            show_hud_threats=self.chk_show_hud_threats.isChecked(),
            ui_theme=normalize_theme_key(str(self.combo_ui_theme.currentData() or DEFAULT_THEME_KEY)),
            ui_font_family=str(self.combo_ui_font.currentData() or "Microsoft YaHei UI"),
            code_font_family=str(self.combo_code_font.currentData() or "Bahnschrift"),
            ui_font_size=self.spin_ui_font_size.value(),
            default_capture_mode=str(self.combo_def_cap.currentData() or "desktop"),
            default_self_neutral_offset=self.spin_def_offset.value(),
            default_confirm_frames=self.spin_def_confirm.value(),
            cooldown_seconds=self.spin_cooldown.value(),
            dedup_hostile_once=self.chk_dedup_hostile_once.isChecked(),
            gate_jump_grace_seconds=self.spin_grace.value(),
            vision_interval_ms=self.spin_interval.value(),
            ignored_keywords=ignored,
            whitelist_speakers=whitelist,
            local_zones=self.vision_tab.get_zones(),
            enabled_mods=self._controller.mod_manager.enabled_mod_ids(),
            tab_order=list(self._controller.config.tab_order),
            gamelog_dir=self._controller.config.gamelog_dir,
            audio=self._collect_audio_config(),
            notifiers=self.notifiers_tab.collect_config(),
        )

    def _collect_audio_config(self) -> AudioConfig:
        return AudioConfig(
            enabled=self.chk_audio_en.isChecked(),
            sound_enabled=self.chk_sound_en.isChecked(),
            tts_enabled=self.chk_tts_en.isChecked(),
            tts_rate=self.spin_tts_rate.value(),
            tts_volume=self.spin_tts_vol.value(),
            speak_medium=self.chk_speak_med.isChecked(),
            custom_critical_wav=self.edit_crit_wav.text().strip(),
            custom_high_wav=self.edit_high_wav.text().strip(),
        )

    def _save_all_settings(self) -> None:
        new_cfg = self._collect_full_config()
        try:
            self._controller.apply_config(new_cfg, save=True)
        except OSError as exc:
            reason = f"配置没有写入，更改仍未保存：{exc}"
            self.lbl_unsaved.setToolTip(reason)
            self.statusBar().showMessage(reason)
            QMessageBox.warning(self, "保存失败", reason)
            return
        self._apply_general_prefs_to_runtime(new_cfg, apply_view_defaults=False)
        self._sync_hud_from_config()
        self._mark_ui_saved()

    def _save_config_fields(self, **changes: object) -> bool:
        """Persist only the given fields, leaving unsaved edits on the settings pages alone."""
        new_cfg = replace(self._controller.config, **changes)
        try:
            self._controller.apply_config(new_cfg, save=True)
        except OSError as exc:
            # Still take effect for this session; the next successful save writes it
            self._controller.apply_config(new_cfg, save=False)
            self.statusBar().showMessage(f"已在本次运行中生效，但配置写入失败：{exc}")
            return False
        return True

    def _collect_ui_state(self) -> dict[str, object]:
        """Everything the save button is responsible for, in a comparable form."""
        state = self._collect_full_config().to_dict()
        for key in AUTO_SAVED_CONFIG_KEYS:
            state.pop(key, None)
        # Rescanning may reorder the channel list without changing the selection
        state["intel_channels"] = sorted(state["intel_channels"])
        return state

    def _connect_unsaved_tracking(self) -> None:
        for tab in (self.general_settings_tab, self.intel_rules_tab, self.notifiers_tab):
            for signal in (
                *(w.toggled for w in tab.findChildren(QCheckBox)),
                *(w.currentIndexChanged for w in tab.findChildren(QComboBox)),
                *(w.valueChanged for w in tab.findChildren(QSpinBox)),
                *(w.valueChanged for w in tab.findChildren(QDoubleSpinBox)),
                *(w.textChanged for w in tab.findChildren(QLineEdit)),
                *(w.textChanged for w in tab.findChildren(QPlainTextEdit)),
            ):
                signal.connect(self._refresh_unsaved_hint)
        self.channel_list.itemChanged.connect(self._refresh_unsaved_hint)

    def _mark_ui_saved(self) -> None:
        # Compare against the widgets, not the file: out-of-range legacy values are clamped on load
        self._saved_ui_state = self._collect_ui_state()
        self.lbl_unsaved.setToolTip("")
        self._refresh_unsaved_hint()

    def _refresh_unsaved_hint(self, *_args: object) -> None:
        if self._saved_ui_state is not None:
            self.lbl_unsaved.setVisible(self._collect_ui_state() != self._saved_ui_state)

    def _apply_general_prefs_to_runtime(
        self, cfg: AppConfig, apply_view_defaults: bool = False
    ) -> None:
        self._apply_visual_theme(
            cfg.ui_theme, cfg.ui_font_family, cfg.code_font_family, cfg.ui_font_size
        )
        self._apply_system_name_lang(cfg.system_name_lang, sync_settings_combo=True)
        self.starmap_view.set_focus_zoom(cfg.default_map_zoom)
        self.starmap_view.set_default_region_id(cfg.default_region_id)
        self.starmap_view.set_hud_defaults(cfg.show_hud_status, cfg.show_hud_threats)
        self.starmap_view.set_compact_border_min_severity(cfg.compact_border_min_severity)
        if apply_view_defaults:
            self._switch_map_mode(cfg.default_map_mode)
            self.spin_map_range.setValue(cfg.default_map_jump_range)
            self.spin_threat_ttl.setValue(cfg.threat_ttl_minutes)

    def _preview_visual_theme(self) -> None:
        self._apply_visual_theme(
            str(self.combo_ui_theme.currentData() or DEFAULT_THEME_KEY),
            str(self.combo_ui_font.currentData() or "Microsoft YaHei UI"),
            str(self.combo_code_font.currentData() or "Bahnschrift"),
            self.spin_ui_font_size.value(),
        )

    def _alert_row_colors(self, severity: AlertSeverity) -> tuple[QColor, QColor]:
        key = {
            AlertSeverity.CRITICAL: "alert_critical",
            AlertSeverity.HIGH: "alert_high",
            AlertSeverity.MEDIUM: "alert_medium",
            AlertSeverity.INFO: "alert_info",
        }[severity]
        bg, fg = get_theme_palette(self._active_theme)[key]  # type: ignore[misc]
        return QColor(bg), QColor(fg)

    def _apply_visual_theme(
        self, theme: str, ui_font: str, code_font: str, font_size: int
    ) -> None:
        resolved = normalize_theme_key(theme)
        self._active_theme = resolved
        pal = get_theme_palette(resolved)

        smooth_font = make_smooth_font(ui_font, font_size)
        app_inst = QApplication.instance()
        if app_inst is not None:
            app_inst.setFont(smooth_font)
            # Rich-text links are not reachable from QSS
            qpal = app_inst.palette()
            qpal.setColor(QPalette.ColorRole.Link, QColor(str(pal["info"])))
            qpal.setColor(QPalette.ColorRole.LinkVisited, QColor(str(pal["info"])))
            app_inst.setPalette(qpal)
        self.setFont(smooth_font)

        self.setStyleSheet(build_stylesheet(theme=resolved, ui_font=ui_font, font_size=font_size))
        self.starmap_view.set_visual_theme(
            theme=resolved, ui_font=ui_font, code_font=code_font, font_size=font_size
        )
        self._apply_run_badge_style(self._controller.is_running)
        self._refresh_icons()
        if hasattr(self, "compact_bar"):
            self._sync_compact_controls()
            self._sync_compact_alert_strip()

        row_h = max(28, int(font_size * 2.45))
        self.alert_table.verticalHeader().setDefaultSectionSize(row_h)
        table_code_font = make_smooth_font(code_font, font_size + 1)
        for row in range(self.alert_table.rowCount()):
            item0 = self.alert_table.item(row, 0)
            ev: Optional[AlertEvent] = item0.data(Qt.ItemDataRole.UserRole) if item0 else None
            if ev is None:
                continue
            bg, fg = self._alert_row_colors(ev.severity)
            for col in range(self.alert_table.columnCount()):
                it = self.alert_table.item(row, col)
                if it is not None:
                    it.setBackground(bg)
                    it.setForeground(fg)
                    if col in (0, 3):
                        it.setFont(table_code_font)

    def _refresh_icons(self) -> None:
        # The tray menu has no parent and keeps the system look, so it is passed separately
        menus = (self.tray.contextMenu(),) if hasattr(self, "tray") else ()
        refresh_icons(self, theme=self._active_theme, menus=menus)

    def _toggle_system_name_lang(self) -> None:
        nxt = "en" if self.starmap_view.name_lang == "zh" else "zh"
        self._apply_system_name_lang(nxt, sync_settings_combo=True)
        # Persist immediately so switching from the starmap toolbar survives restart
        if self._save_config_fields(system_name_lang=nxt):
            if self._saved_ui_state is not None:
                self._saved_ui_state["system_name_lang"] = nxt
            self.statusBar().showMessage(
                "已切换为中文星系/星域名显示" if nxt == "zh" else "已切换为英文星系/星域名显示"
            )
        self._refresh_unsaved_hint()

    def _on_settings_name_lang_changed(self) -> None:
        lang = str(self.combo_name_lang.currentData() or "zh")
        self._apply_system_name_lang(lang, sync_settings_combo=False)

    def _repopulate_region_combo(self, combo: QComboBox, lang: str) -> None:
        curr_rid = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for rid, rname in self._controller.starmap.list_layout_regions(lang=lang):
            combo.addItem(rname, rid)
        if curr_rid is not None:
            idx = combo.findData(curr_rid)
            if idx >= 0:
                combo.setCurrentIndex(idx)
        combo.blockSignals(False)

    def _apply_system_name_lang(self, lang: str, sync_settings_combo: bool = True) -> None:
        target = "en" if str(lang or "zh").lower() == "en" else "zh"
        self.starmap_view.set_name_lang(target)
        self.act_name_lang.setText("中/英: 中文" if target == "zh" else "中/英: EN")
        if sync_settings_combo and hasattr(self, "combo_name_lang"):
            self.combo_name_lang.blockSignals(True)
            self.combo_name_lang.setCurrentIndex(1 if target == "en" else 0)
            self.combo_name_lang.blockSignals(False)
        self._repopulate_region_combo(self.combo_region, target)
        if hasattr(self, "combo_def_region"):
            self._repopulate_region_combo(self.combo_def_region, target)
        # Refresh search completer labels
        if hasattr(self, "_map_completer"):
            from PySide6.QtCore import QStringListModel
            self._map_completer.setModel(
                QStringListModel(self._controller.starmap.all_completion_labels(lang=target), self._map_completer)
            )
        # Refresh character focus dropdown labels
        locs = self._controller.alert_engine.get_locations()
        if locs:
            self._refresh_focus_char_combo(locs)
        # Refresh existing alert timeline system column
        for row in range(self.alert_table.rowCount()):
            item0 = self.alert_table.item(row, 0)
            item3 = self.alert_table.item(row, 3)
            ev: Optional[AlertEvent] = item0.data(Qt.ItemDataRole.UserRole) if item0 else None
            if ev and item3:
                sys_txt = (
                    self._controller.starmap.format_system_name(ev.system_name, target)
                    if ev.system_name
                    else "-"
                )
                if ev.jumps is not None:
                    sys_txt = f"{sys_txt} ({ev.jumps}跳)"
                item3.setText(sys_txt)

    def _on_hide_hud_toggled(self, hidden: bool) -> None:
        self.starmap_view.set_hud_hidden_all(hidden)

    def _reset_general_defaults(self) -> None:
        defaults = AppConfig()
        self.chk_min_tray.setChecked(defaults.minimize_to_tray)
        self.chk_auto_start.setChecked(defaults.auto_start_monitoring)
        self.chk_def_guard.setChecked(defaults.default_guard_mode)
        self.chk_tray_toast.setChecked(defaults.show_tray_toast)
        self.chk_pause_reminder.setChecked(defaults.pause_reminder_enabled)
        self.chk_auto_update.setChecked(defaults.auto_check_updates)
        self.edit_update_repo.setText(defaults.update_repo)
        self.combo_def_map_mode.setCurrentIndex(1 if defaults.default_map_mode == "local" else 0)
        self.combo_name_lang.setCurrentIndex(1 if defaults.system_name_lang == "en" else 0)
        r_idx = self.combo_def_region.findData(defaults.default_region_id)
        if r_idx >= 0:
            self.combo_def_region.setCurrentIndex(r_idx)
        self.spin_def_zoom.setValue(defaults.default_map_zoom)
        self.spin_def_jump_range.setValue(defaults.default_map_jump_range)
        self.spin_def_ttl.setValue(defaults.threat_ttl_minutes)
        self.chk_show_hud_status.setChecked(defaults.show_hud_status)
        self.chk_show_hud_threats.setChecked(defaults.show_hud_threats)
        self.combo_ui_theme.setCurrentIndex(max(0, self.combo_ui_theme.findData(defaults.ui_theme)))
        self.combo_ui_font.setCurrentIndex(max(0, self.combo_ui_font.findData(defaults.ui_font_family)))
        self.combo_code_font.setCurrentIndex(max(0, self.combo_code_font.findData(defaults.code_font_family)))
        self.spin_ui_font_size.setValue(defaults.ui_font_size)
        self.combo_def_cap.setCurrentIndex(1 if defaults.default_capture_mode == "window" else 0)
        self.spin_def_offset.setValue(defaults.default_self_neutral_offset)
        self.spin_def_confirm.setValue(defaults.default_confirm_frames)
        self.statusBar().showMessage("已恢复「设置」页默认值（点击右上角「保存并应用全部设置」写入配置）")

    def _open_config_dir(self) -> None:
        cfg_dir = get_config_path().parent
        cfg_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(cfg_dir)))

    def _start_update_check(self, manual: bool = False) -> None:
        if self._checking_update:
            return
        self._checking_update = True
        repo = (
            self.edit_update_repo.text().strip()
            if hasattr(self, "edit_update_repo")
            else self._controller.config.update_repo
        ) or "Aliww2468/eve-sentinel"
        if manual:
            set_tone(self.lbl_update_status, "info")
            self.lbl_update_status.setText("正在检查 GitHub 新版本...")
            self.statusBar().showMessage("正在检查 GitHub 新版本...")

        def _worker() -> None:
            res = check_latest_release(repo=repo, current_version=__version__)
            self.update_check_done.emit(res, manual)

        threading.Thread(target=_worker, name="EVE-UpdateCheck", daemon=True).start()

    def _on_update_check_done(self, result: UpdateCheckResult, manual: bool) -> None:
        self._checking_update = False
        if not result.ok:
            if manual:
                set_tone(self.lbl_update_status, "danger")
                self.lbl_update_status.setText(result.message)
                QMessageBox.warning(self, "检查更新失败", result.message)
            return

        if result.has_update and result.release is not None:
            rel = result.release
            self._latest_release = rel
            self.btn_status_update.setText(f"发现新版本 v{rel.version}（点击更新）")
            self.btn_status_update.setProperty("accent", "status-new")
            repolish(self.btn_status_update)
            set_icon(self.btn_status_update, "download")
            set_tone(self.lbl_update_status, "success", strong=True)
            self.lbl_update_status.setText(result.message)
            skipped = self._controller.config.skipped_update_version
            if manual or (skipped != rel.version):
                dlg = UpdateDialog(
                    current_version=__version__,
                    release=rel,
                    on_skip_version=self._skip_update_version,
                    on_request_app_quit=self._quit_app,
                    parent=self,
                )
                dlg.exec()
        else:
            set_tone(self.lbl_update_status, "success")
            self.lbl_update_status.setText(result.message)
            if manual:
                QMessageBox.information(self, "检查更新", result.message)

    def _skip_update_version(self, ver: str) -> None:
        if self._save_config_fields(skipped_update_version=ver):
            self.statusBar().showMessage(f"已跳过 v{ver} 的自动更新提醒")

    def _start_silent_announcement_fetch(self) -> None:
        repo = (
            self.edit_update_repo.text().strip()
            if hasattr(self, "edit_update_repo")
            else self._controller.config.update_repo
        ) or "Aliww2468/eve-sentinel"

        def _worker() -> None:
            feed = fetch_announcement_feed(repo=repo)
            self.announcement_feed_done.emit(feed)

        threading.Thread(target=_worker, name="EVE-AnnouncementSync", daemon=True).start()

    def _on_announcement_feed_done(self, feed: AnnouncementFeed) -> None:
        self._announcement_feed = feed
        self._update_announcement_badge()

    def _update_announcement_badge(self) -> None:
        feed = self._announcement_feed
        has_unread = bool(
            feed
            and feed.fingerprint
            and feed.fingerprint != self._controller.config.last_read_announcement_id
            and (feed.releases or feed.pinned_markdown.strip())
        )
        self.act_announcements.setText("公告栏 · 新" if has_unread else "公告栏")
        # Mirror the badge on the visible button, since the entry itself sits inside its menu
        self.btn_more.setText("更多 · 新" if has_unread else "更多")
        self.btn_more.setProperty("accent", "guard" if has_unread else "")
        self.btn_more.style().unpolish(self.btn_more)
        self.btn_more.style().polish(self.btn_more)

    def _mark_announcement_read(self, feed: AnnouncementFeed) -> None:
        self._announcement_feed = feed
        if feed.fingerprint and feed.fingerprint != self._controller.config.last_read_announcement_id:
            self._save_config_fields(last_read_announcement_id=feed.fingerprint)
        self._update_announcement_badge()

    def _open_upgrade_for_release(self, rel: ReleaseInfo) -> None:
        dlg = UpdateDialog(
            current_version=__version__,
            release=rel,
            on_skip_version=self._skip_update_version,
            on_request_app_quit=self._quit_app,
            parent=self,
        )
        dlg.exec()

    def _upgrade_from_local_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地增量补丁 (.zip) 或安装包 (.exe)",
            "",
            "更新包 (*.exe *.zip);;增量补丁包 (*.zip);;安装程序 (*.exe)",
        )
        if not chosen:
            return
        p = Path(chosen)
        if p.suffix.lower() == ".zip":
            res = apply_patch_archive(p, expected_runtime_compat=RUNTIME_COMPAT)
            if not res.ok:
                QMessageBox.warning(self, "应用增量补丁失败", res.message)
                return
            relaunch_current_app()
            self._quit_app()
            return
        try:
            launch_installer_and_upgrade(p, silent=True)
        except Exception as exc:
            QMessageBox.warning(self, "启动安装程序失败", f"无法启动安装包：\n{exc}")
            return
        self._quit_app()

    def _open_announcement_dialog(self) -> None:
        repo = (
            self.edit_update_repo.text().strip()
            if hasattr(self, "edit_update_repo")
            else self._controller.config.update_repo
        ) or "Aliww2468/eve-sentinel"
        dlg = AnnouncementDialog(
            repo=repo,
            current_version=__version__,
            initial_feed=self._announcement_feed,
            on_feed_updated=self._mark_announcement_read,
            on_request_upgrade=self._open_upgrade_for_release,
            parent=self,
        )
        if self._announcement_feed is not None:
            self._mark_announcement_read(self._announcement_feed)
        dlg.exec()

    def _rect_of_widget(self, w: Optional[QWidget]) -> Optional[QRect]:
        if w is None or not w.isVisible():
            return None
        tl = self.mapFromGlobal(w.mapToGlobal(QPoint(0, 0)))
        return QRect(tl, w.size())

    def _rect_of_tab(self, index: int) -> Optional[QRect]:
        bar = self.tabs.tabBar()
        if not bar.isVisible() or index < 0 or index >= bar.count():
            return None
        r = bar.tabRect(index)
        tl = self.mapFromGlobal(bar.mapToGlobal(r.topLeft()))
        return QRect(tl, r.size())

    def _open_onboarding_wizard(self, manual: bool = False) -> None:
        if self._tour_overlay is not None:
            self._tour_overlay.finish_tour()
            self._tour_overlay = None
        if self._wizard_overlay is not None:
            self._wizard_overlay.close_overlay()
            self._wizard_overlay = None

        step_hooks = [
            (
                lambda: self.tabs.setCurrentWidget(self.dashboard_tab),
                lambda: [r for r in (self._rect_of_widget(self.btn_more),) if r is not None],
            ),
            (
                lambda: self.tabs.setCurrentWidget(self.intel_rules_tab),
                lambda: [r for r in (self._rect_of_tab(self.tabs.indexOf(self.intel_rules_tab)),) if r is not None],
            ),
            (
                lambda: self.tabs.setCurrentWidget(self.vision_tab),
                lambda: [r for r in (self._rect_of_tab(self.tabs.indexOf(self.vision_tab)),) if r is not None],
            ),
            (
                lambda: self.tabs.setCurrentWidget(self.notifiers_tab),
                lambda: [
                    r
                    for r in (
                        self._rect_of_tab(self.tabs.indexOf(self.notifiers_tab)),
                        self._rect_of_widget(self.btn_guard),
                    )
                    if r is not None
                ],
            ),
        ]

        def _on_done(applied: bool, start_tour: bool) -> None:
            self._wizard_overlay = None
            self.tabs.setCurrentWidget(self.dashboard_tab)
            if applied:
                self._sync_ui_after_onboarding()
            if start_tour:
                QTimer.singleShot(80, self._start_spotlight_tour)
            elif manual and applied:
                self.statusBar().showMessage("新手引导配置已保存并应用")

        self._wizard_overlay = OnboardingWizard(
            controller=self._controller,
            host_window=self,
            hide_main_window=self.hide,
            show_main_window=self._restore_from_pick,
            step_hooks=step_hooks,
            on_finished=_on_done,
        )

    def _sync_ui_after_onboarding(self) -> None:
        cfg = self._controller.config
        self.edit_log_dir.setText(cfg.log_dir)
        self._scan_channels_to_list(use_config_selection=True)
        self.spin_jumps_high.setValue(cfg.alert_jumps_high)
        self.vision_tab.set_zones(cfg.local_zones)
        self.notifiers_tab.sync_from_config(cfg.notifiers)
        self._sync_hud_from_config()
        # The wizard saved exactly these; edits to other settings are still pending
        if self._saved_ui_state is not None:
            state = self._collect_ui_state()
            for key in ("log_dir", "intel_channels", "alert_jumps_high"):
                self._saved_ui_state[key] = state[key]
            for key in ("bark", "ntfy"):
                self._saved_ui_state["notifiers"][key] = state["notifiers"][key]
        self._refresh_unsaved_hint()

    def _start_spotlight_tour(self) -> None:
        if self._wizard_overlay is not None:
            self._wizard_overlay.close_overlay()
            self._wizard_overlay = None
        if self._tour_overlay is not None:
            self._tour_overlay.finish_tour()
            self._tour_overlay = None

        ensure_dash = lambda: self.tabs.setCurrentWidget(self.dashboard_tab)
        steps = [
            TourStep(
                target_getter=lambda: self.btn_guard,
                title="① 离席驻守（手机推送开关）",
                description=(
                    "平时在电脑前保持关闭：只在电脑上看星图、听播报，不打扰手机。\n"
                    "离开电脑前点亮它：遇到危险预警会自动强提醒到你的手机。"
                ),
                before_show=ensure_dash,
            ),
            TourStep(
                target_getter=lambda: self.starmap_view,
                title="② 战术星图（一眼看清自己和红名）",
                description=(
                    "你的角色位置、联盟报点红名和星门跳数都会直接标在这张图上。\n"
                    "滚轮可缩放、左键可拖动、点星系看详情，左上/右上浮层可随时收起。"
                ),
                before_show=ensure_dash,
            ),
            TourStep(
                target_getter=lambda: self.btn_more,
                title="③ 一键模拟演练（在「更多」菜单里）",
                description=(
                    "点开「更多」，里面有「模拟联盟预警」和「模拟本地进敌」两项。\n"
                    "配好后点「模拟本地进敌」，立刻测试警报声和星图红闪；先开启驻守还能测试手机推送。"
                    "想临时安静可点左侧「静音声音」。"
                ),
                before_show=ensure_dash,
            ),
            TourStep(
                target_getter=lambda: self.tabs.tabBar(),
                title="④ 顶部 6 大功能页签",
                description=(
                    "随时切换：星图、本地识别（多开 Local 框选）、日志与声音（联盟频道和警报规则）、"
                    "推送（手机与 IM）、设置（主题与默认值）、扩展（Mod）。悬停可看完整名称。"
                ),
                before_show=ensure_dash,
            ),
            TourStep(
                target_getter=lambda: self.btn_more,
                title="⑤ 公告栏与新手引导（也在「更多」里）",
                description=(
                    "点开「更多」：「公告栏」可看每次版本更新内容，有新公告时按钮会显示「更多 · 新」；"
                    "「新手引导」可随时重新运行 4 步配置向导或再次观看本导览。"
                ),
                before_show=ensure_dash,
            ),
        ]

        def _done() -> None:
            self._tour_overlay = None
            self.statusBar().showMessage("主界面导览已完成，祝飞行安全 o7")

        self._tour_overlay = SpotlightTourOverlay(
            host_window=self,
            steps=steps,
            theme_key=self._active_theme,
            on_finished=_done,
        )

    def _sync_hud_from_config(self) -> None:
        cfg = self._controller.config
        self.starmap_view.set_intel_channels(cfg.intel_channels)
        locs = self._controller.alert_engine.get_locations()
        if locs:
            self._refresh_focus_char_combo(locs)
            self.starmap_view.set_locations(locs)
        self._refresh_vision_hud()
        self._refresh_mod_hud()
        self._sync_mod_tabs()
        self._refresh_push_status_hud()

    def _refresh_mod_hud(self) -> None:
        self.starmap_view.set_mod_hud_lines(self._controller.mod_manager.get_hud_lines())

    def _sync_mod_tabs(self) -> None:
        """Mount or remove top-level tabs created by enabled Mods via `create_tab_widget(ctx)`."""
        active_ids: set[str] = set()
        for rec in self._controller.mod_manager.list_mods():
            if not (rec.loaded and rec.instance is not None and rec.context is not None):
                continue
            mid = rec.manifest.id
            active_ids.add(mid)
            if mid in self._mod_tabs:
                if self._mod_tab_instances.get(mid) is rec.instance:
                    continue
                old_w = self._mod_tabs.pop(mid)
                self._mod_tab_instances.pop(mid, None)
                old_idx = self.tabs.indexOf(old_w)
                if old_idx >= 0:
                    self.tabs.removeTab(old_idx)
                old_w.deleteLater()
            tab_w = None
            try:
                tab_w = rec.instance.create_tab_widget(rec.context, self.tabs)
            except Exception as exc:
                self._controller.mod_manager.append_mod_log(
                    mid, f"[UI异常已隔离] create_tab_widget: {exc}"
                )
            if isinstance(tab_w, QWidget):
                tab_w.setProperty("_tab_key", f"mod:{mid}")
                self._mod_tabs[mid] = tab_w
                self._mod_tab_instances[mid] = rec.instance
                self._add_main_tab(
                    tab_w, "puzzle", short_mod_name(rec.manifest.name), rec.manifest.name
                )

        for gone_id in [mid for mid in self._mod_tabs if mid not in active_ids]:
            w = self._mod_tabs.pop(gone_id)
            self._mod_tab_instances.pop(gone_id, None)
            idx = self.tabs.indexOf(w)
            if idx >= 0:
                self.tabs.removeTab(idx)
            w.deleteLater()
        self._apply_saved_tab_order()

    def _current_tab_keys(self) -> list[str]:
        keys: list[str] = []
        for i in range(self.tabs.count()):
            w = self.tabs.widget(i)
            key = str(w.property("_tab_key") or "").strip() if w is not None else ""
            if key:
                keys.append(key)
        return keys

    def _apply_order_list(self, order: list[str]) -> None:
        if not order:
            return
        cur_w = self.tabs.currentWidget()
        self._applying_tab_order = True
        try:
            bar = self.tabs.tabBar()
            target_idx = 0
            for key in order:
                found_idx = -1
                for i in range(target_idx, self.tabs.count()):
                    w = self.tabs.widget(i)
                    if w is not None and str(w.property("_tab_key") or "") == key:
                        found_idx = i
                        break
                if found_idx < 0:
                    continue
                if found_idx != target_idx:
                    bar.moveTab(found_idx, target_idx)
                target_idx += 1
        finally:
            self._applying_tab_order = False
            if cur_w is not None:
                self.tabs.setCurrentWidget(cur_w)

    def _apply_saved_tab_order(self) -> None:
        self._apply_order_list(list(self._controller.config.tab_order or []))

    def _on_tab_moved(self, _from_idx: int, _to_idx: int) -> None:
        if self._applying_tab_order:
            return
        keys = self._current_tab_keys()
        self._controller.config.tab_order = keys
        save_config(self._controller.config, path=self._controller._config_path)
        self.statusBar().showMessage("标签页顺序已保存（右键标签栏可恢复默认顺序）", 3000)

    def _reset_default_tab_order(self) -> None:
        default_order = ["dashboard", "vision", "intel", "notifiers", "general", "mods"]
        self._controller.config.tab_order = []
        save_config(self._controller.config, path=self._controller._config_path)
        self._apply_order_list(default_order)
        self.statusBar().showMessage("已恢复默认标签页顺序", 3000)

    def _on_tab_bar_context_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        act_reset = menu.addAction("恢复默认标签页顺序")
        act_reset.triggered.connect(self._reset_default_tab_order)
        menu.exec(self.tabs.tabBar().mapToGlobal(pos))

    def _enabled_push_names(self) -> list[str]:
        cfg = self._controller.config
        return [
            label
            for label, sub in (
                ("Bark", cfg.notifiers.bark),
                ("ntfy(安卓)", cfg.notifiers.ntfy),
                ("Discord", cfg.notifiers.discord),
                ("Telegram", cfg.notifiers.telegram),
                ("PushPlus", cfg.notifiers.pushplus),
                ("飞书", cfg.notifiers.feishu),
                ("钉钉", cfg.notifiers.dingtalk),
                ("企微", cfg.notifiers.wecom),
                ("QQ", cfg.notifiers.qq_onebot),
            )
            if sub.enabled
        ]

    def _refresh_push_status_hud(self) -> None:
        enabled_push = self._enabled_push_names()
        guard = self._controller.is_guard_mode
        if not guard:
            suffix = f"（已备妥 {'、'.join(enabled_push)}）" if enabled_push else "（尚未配置渠道）"
            set_tone(self.lbl_notify_receipt, "muted")
            self.lbl_notify_receipt.setText(f"手机推送状态：在席模式 · 未开驻守不推手机{suffix}")
            self.starmap_view.set_notify_line(f"📱 驻守未开：在电脑前不推手机{suffix}", "muted")
        elif enabled_push:
            ch = "、".join(enabled_push)
            set_tone(self.lbl_notify_receipt, "warning", strong=True)
            self.lbl_notify_receipt.setText(f"手机推送状态：● 驻守值守中 · 已激活 {ch}")
            self.starmap_view.set_notify_line(f"📱 驻守推送已激活：{ch}", "success")
        else:
            set_tone(self.lbl_notify_receipt, "danger", strong=True)
            self.lbl_notify_receipt.setText("手机推送状态：⚠ 已开启驻守，但尚未启用任何推送渠道！")
            self.starmap_view.set_notify_line("⚠ 已开驻守，但尚未启用任何手机推送渠道！", "danger")

    def _on_zones_changed(self, zones: list) -> None:
        # Auto-apply vision zone changes immediately so box picking takes effect right away
        self._save_config_fields(local_zones=zones)
        self._sync_hud_from_config()

    def _test_audio_live(self) -> None:
        audio = self._collect_audio_config()
        if self._controller.audio.is_muted():
            message = "当前已静音，没有播放测试声音；请先恢复声音"
        elif not audio.enabled or not (audio.sound_enabled or audio.tts_enabled):
            message = "声音提醒已关闭，没有播放测试声音；请先勾选对应开关"
        else:
            self._controller.test_audio(config=audio)
            message = "正在按当前界面设置试听（不会保存设置）"
        self.statusBar().showMessage(message)

    def _toggle_running(self) -> None:
        if self._controller.is_running:
            self._controller.stop_monitoring()
        else:
            self._controller.start_monitoring()

    def _apply_run_badge_style(self, running: bool) -> None:
        self.lbl_run_badge.setProperty("badge", "run" if running else "paused")
        repolish(self.lbl_run_badge)

    def _resume_monitoring(self) -> None:
        if not self._controller.is_running:
            self._controller.start_monitoring()

    def _on_paused_tick(self) -> None:
        if self._paused_since is None:
            return
        now = time.monotonic()
        elapsed = max(0, int(now - self._paused_since))
        mins, secs = divmod(elapsed, 60)
        hours, mins = divmod(mins, 60)
        dur = f"{hours} 时 {mins:02d} 分 {secs:02d} 秒" if hours else f"{mins:02d} 分 {secs:02d} 秒"
        self.lbl_paused_banner.setText(
            f"监控已暂停（已暂停 {dur}）— 当前不会检测红名、联盟报点与本地视觉进敌！"
        )
        cfg = self._controller.config
        if cfg.pause_reminder_enabled:
            interval = max(60, int(cfg.pause_reminder_minutes) * 60)
            if now - self._last_pause_remind_ts >= interval and hasattr(self, "tray"):
                self._last_pause_remind_ts = now
                self.tray.showMessage(
                    "⚠ EVE-Sentinel 监控仍处于暂停状态！",
                    f"已暂停 {dur}，当前不会触发红名、联盟报点或本地视觉预警，请记得恢复监控。",
                    QSystemTrayIcon.MessageIcon.Warning,
                    6000,
                )

    def _on_running_changed(self, running: bool) -> None:
        self.lbl_run_badge.setText("监控运行中" if running else "监控已暂停")
        self.lbl_run_badge.set_icon("dot" if running else "pause")
        self._apply_run_badge_style(running)
        self.btn_toggle_run.setText("暂停监控" if running else "启动监控")
        set_icon(self.btn_toggle_run, "pause" if running else "play")
        self.paused_banner.setVisible((not running) and (not self._compact_mode))
        self.setWindowTitle(
            self._base_window_title if running else f"【监控已暂停】{self._base_window_title}"
        )
        cur_icon = self._icon if running else self._icon_paused
        self.setWindowIcon(cur_icon)
        if hasattr(self, "tray"):
            self.tray.setIcon(cur_icon)
            self.tray.setToolTip(
                "EVE-Sentinel 欧服双通道预警" if running else "EVE-Sentinel（⚠ 监控已暂停！）"
            )
        if hasattr(self, "act_tray_toggle_run"):
            self.act_tray_toggle_run.setText("暂停监控" if running else "恢复监控")
            set_action_icon(self.act_tray_toggle_run, "pause" if running else "play")
            self._refresh_icons()
        if running:
            self._paused_timer.stop()
            self._paused_since = None
        else:
            if self._paused_since is None:
                self._paused_since = time.monotonic()
                self._last_pause_remind_ts = self._paused_since
            self._on_paused_tick()
            if not self._paused_timer.isActive():
                self._paused_timer.start(1000)
        self.starmap_view.set_running(running)
        self._sync_compact_controls()
        self._sync_compact_alert_strip()
        self._sync_compact_opacity()

    def _on_mute_toggled(self, muted: bool) -> None:
        self._controller.set_muted(muted)
        self.btn_mute.setText("已静音" if muted else "静音声音")
        self.btn_mute.setToolTip(
            "电脑端声音已静音，点击恢复" if muted else "点击关闭电脑端警报音与语音播报"
        )
        set_icon(self.btn_mute, "speaker-off" if muted else "speaker")
        self.starmap_view.set_muted(muted)
        self._sync_compact_controls()
        self._sync_compact_alert_strip()

    def _on_guard_toggled(self, enabled: bool) -> None:
        self._controller.set_guard_mode(enabled)

    def _on_guard_mode_changed(self, enabled: bool) -> None:
        self.btn_guard.blockSignals(True)
        self.btn_guard.setChecked(enabled)
        self.btn_guard.blockSignals(False)
        self.btn_guard.setText("驻守中 (手机推送开启)" if enabled else "开启驻守 (推手机)")
        self.btn_guard.setProperty("accent", "guard" if enabled else "")
        self.btn_guard.style().unpolish(self.btn_guard)
        self.btn_guard.style().polish(self.btn_guard)
        set_icon(self.btn_guard, "phone-active" if enabled else "phone")
        self.act_tray_guard.blockSignals(True)
        self.act_tray_guard.setChecked(enabled)
        self.act_tray_guard.blockSignals(False)
        self.starmap_view.set_guard_mode(enabled)
        self._refresh_push_status_hud()

    def _on_locations_updated(self, locations: list[CharacterLocation]) -> None:
        self._refresh_focus_char_combo(locations)
        self.starmap_view.set_locations(locations)
        self._sync_compact_controls()

    def _refresh_focus_char_combo(self, locations: list[CharacterLocation]) -> None:
        current_char = str(self.combo_focus_char.currentData() or "")
        self.combo_focus_char.blockSignals(True)
        self.combo_focus_char.clear()
        self.combo_focus_char.addItem("视角: 自动跟随", "")
        sel_idx = 0
        lang = self.starmap_view.name_lang
        for loc in sorted(locations, key=lambda x: x.character_name.lower()):
            sys_disp = self._controller.starmap.format_system_name(loc.system_name, lang)
            self.combo_focus_char.addItem(
                f"{loc.character_name} @ {sys_disp}", loc.character_name
            )
            if current_char and loc.character_name.lower() == current_char.lower():
                sel_idx = self.combo_focus_char.count() - 1
        self.combo_focus_char.setCurrentIndex(sel_idx)
        self.combo_focus_char.blockSignals(False)

    def _on_focus_char_changed(self, idx: int) -> None:
        if idx < 0:
            return
        char_name = str(self.combo_focus_char.itemData(idx) or "")
        self.starmap_view.set_primary_character(char_name, center_now=True)

    def _on_vision_snapshot(self, snap: LocalVisionSnapshot) -> None:
        self._vision_latest[snap.zone_id] = snap
        self._refresh_vision_hud()

    def _refresh_vision_hud(self) -> None:
        lines: list[tuple[str, str]] = []
        for z in self._controller.config.local_zones:
            if not z.enabled:
                continue
            s = self._vision_latest.get(z.id)
            if not s:
                lines.append((f"◉ {z.name}：等待首帧截图…", "muted"))
                continue
            if s.error:
                lines.append((f"◉ {z.name}：错误 {s.error}", "danger"))
                continue
            cnt_txt = f"人数 {s.header_count}" if s.header_count is not None else "人数 --"
            eff_neutral = max(0, s.neutral_rows - max(0, z.self_neutral_offset))
            danger = (
                (z.detect_red and s.red_rows > 0)
                or (z.detect_orange and s.orange_rows > 0)
                or (z.detect_neutral and eff_neutral > 0)
            )
            mark = "⚠" if danger else "◉"
            lines.append((
                f"{mark} {z.name}：{cnt_txt} · 红 {s.red_rows} / 橙 {s.orange_rows} / "
                f"白 {eff_neutral} / 友 {s.friendly_rows}",
                "danger" if danger else "success",
            ))
        self.starmap_view.set_vision_lines(lines)

    def _on_alert_received(self, event: AlertEvent) -> None:
        self.starmap_view.add_alert(event)
        if not event.is_backfill:
            if event.is_clear:
                if not self.starmap_view.has_active_alert_border():
                    self._last_compact_alert = None
            elif event.severity.rank >= AlertSeverity.HIGH.rank:
                self._last_compact_alert = event
            self._sync_compact_alert_strip()
            self._sync_compact_opacity()
        self.alert_table.insertRow(0)
        src_map = {
            AlertSource.INTEL_LOG: "联盟日志",
            AlertSource.LOCAL_VISION: "本地视觉",
            AlertSource.MOD: "Mod扩展",
            AlertSource.SYSTEM: "系统",
        }
        lang = self.starmap_view.name_lang
        sys_txt = (
            self._controller.starmap.format_system_name(event.system_name, lang)
            if event.system_name
            else "-"
        )
        if event.jumps is not None:
            sys_txt = f"{sys_txt} ({event.jumps}跳)"
        summary = event.message.replace("\n", " | ")

        row_values = [
            event.format_short_time(),
            event.severity.label_zh,
            src_map.get(event.source, str(event.source)),
            sys_txt,
            event.title,
            summary,
        ]
        bg, fg = self._alert_row_colors(event.severity)

        code_font = make_smooth_font(
            self._controller.config.code_font_family, self._controller.config.ui_font_size + 1
        )
        for col, text in enumerate(row_values):
            item = QTableWidgetItem(text)
            item.setBackground(bg)
            item.setForeground(fg)
            if col in (0, 3):
                item.setFont(code_font)
            if col == 0:
                item.setData(Qt.ItemDataRole.UserRole, event)
            self.alert_table.setItem(0, col, item)

        while self.alert_table.rowCount() > self.MAX_ALERT_ROWS:
            self.alert_table.removeRow(self.alert_table.rowCount() - 1)

        # System tray toast when enabled and minimized or for critical alerts (never for backfill)
        if (
            not event.is_backfill
            and self._controller.config.show_tray_toast
            and event.severity.rank >= AlertSeverity.HIGH.rank
            and (not self.isVisible() or event.severity == AlertSeverity.CRITICAL)
        ):
            icon_type = (
                QSystemTrayIcon.MessageIcon.Critical
                if event.severity == AlertSeverity.CRITICAL
                else QSystemTrayIcon.MessageIcon.Warning
            )
            self.tray.showMessage(
                f"[EVE {event.severity.label_zh}] {event.title}",
                event.message[:180],
                icon_type,
                5000,
            )

    def _on_notify_result(self, res: NotifyResult) -> None:
        if res.ok:
            set_tone(self.lbl_notify_receipt, "success")
            self.lbl_notify_receipt.setText(f"最近手机推送：✓ {res.provider} ({res.detail})")
            self.starmap_view.set_notify_line(f"📱 推送 ✓ {res.provider}：{res.detail}", "success")
        else:
            set_tone(self.lbl_notify_receipt, "danger")
            self.lbl_notify_receipt.setText(f"最近手机推送：✗ {res.provider} ({res.detail})")
            self.starmap_view.set_notify_line(f"📱 推送 ✗ {res.provider}：{res.detail}", "danger")

    def _on_map_search_activated(self, text: str) -> None:
        raw = (text or "").strip()
        if not raw:
            return
        # Completion labels look like "吉他 (Jita) · 伏尔戈" -> take the system part
        name = raw.split(" · ")[0].split(" (")[0].strip()
        lang = self.starmap_view.name_lang
        if self.starmap_view.focus_system(name):
            disp = self._controller.starmap.format_system_name(name, lang)
            self.statusBar().showMessage(f"星图已定位到 {disp}")
            return
        hits = self._controller.starmap.search_systems(name, limit=1)
        if hits and self.starmap_view.focus_system(hits[0].name):
            self.statusBar().showMessage(f"星图已定位到 {hits[0].display_name(lang)}")
        else:
            self.statusBar().showMessage(f"未找到星系：{name}")

    def _on_map_focus_self(self) -> None:
        self.starmap_view.focus_self()
        self.edit_map_search.clear()

    def _switch_map_mode(self, mode: str) -> None:
        self.starmap_view.set_mode(mode)
        self._apply_map_mode_ui(self.starmap_view.mode)

    def _apply_map_mode_ui(self, mode: str) -> None:
        is_smt = mode == "smt"
        for btn, active in ((self.btn_mode_smt, is_smt), (self.btn_mode_local, not is_smt)):
            btn.setProperty("accent", "outline" if active else "")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self.lbl_region.setVisible(is_smt)
        self.combo_region.setVisible(is_smt)
        self.lbl_map_range.setVisible(not is_smt)
        self.spin_map_range.setVisible(not is_smt)

    def _on_region_combo_changed(self, idx: int) -> None:
        if idx < 0:
            return
        rid = self.combo_region.itemData(idx)
        if rid is not None:
            self.starmap_view.set_region(int(rid))

    def _on_map_region_changed(self, region_id: int) -> None:
        idx = self.combo_region.findData(region_id)
        if idx >= 0 and idx != self.combo_region.currentIndex():
            self.combo_region.blockSignals(True)
            self.combo_region.setCurrentIndex(idx)
            self.combo_region.blockSignals(False)

    def _on_map_system_selected(self, name: str) -> None:
        sys_obj = self._controller.starmap.resolve_name(name)
        if not sys_obj:
            return
        own = self.starmap_view.own_system_ids()
        jumps_txt = ""
        if own:
            dists = [self._controller.starmap.shortest_jumps(o, sys_obj.system_id) for o in own]
            valid = [d for d in dists if d is not None]
            if valid:
                jumps_txt = f" · 距最近角色 {min(valid)} 跳"
        self.statusBar().showMessage(
            f"选中 {sys_obj.display_name(self.starmap_view.name_lang)} · "
            f"{sys_obj.display_region(self.starmap_view.name_lang)} · 安等 {sys_obj.security:.2f}{jumps_txt}"
        )

    def _on_alert_clicked(self, row: int, _col: int) -> None:
        item = self.alert_table.item(row, 0)
        event: Optional[AlertEvent] = item.data(Qt.ItemDataRole.UserRole) if item else None
        if event and event.system_name:
            self.starmap_view.focus_system(event.system_name)

    def _on_alert_double_clicked(self, row: int, _col: int) -> None:
        item = self.alert_table.item(row, 0)
        if not item:
            return
        event: Optional[AlertEvent] = item.data(Qt.ItemDataRole.UserRole)
        if not event:
            return
        QMessageBox.information(
            self,
            f"预警详情 · {event.severity.label_zh}",
            f"标题：{event.title}\n时间：{event.timestamp.strftime('%Y-%m-%d %H:%M:%S')}\n\n{event.message}",
        )

    def _clear_alert_table(self) -> None:
        self.alert_table.setRowCount(0)

    def _restore_from_pick(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def bring_to_front(self) -> None:
        """Restore window from tray/minimized state and bring it to foreground."""
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()

    def _restore_from_tray(self) -> None:
        self.bring_to_front()

    # ------------------------------------------------------------------ compact tactical mode
    @property
    def compact_mode(self) -> bool:
        return self._compact_mode

    def toggle_compact_mode(self) -> None:
        self.set_compact_mode(not self._compact_mode)

    def _resolve_compact_geometry(self) -> QRect:
        saved = self._controller.config.compact_geometry
        default_w, default_h = 420, 340
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen is not None else QRect(0, 0, 1920, 1080)
        if isinstance(saved, list) and len(saved) == 4:
            x, y, w, h = (int(v) for v in saved)
            w = max(320, min(w, avail.width()))
            h = max(240, min(h, avail.height()))
            # Clamp inside visible screens so multi-monitor unplugs never lose the mini window
            screens = QApplication.screens() or ([screen] if screen is not None else [])
            in_any = any(
                s.availableGeometry().intersects(QRect(x, y, w, h)) for s in screens if s is not None
            )
            if in_any:
                return QRect(x, y, w, h)
        # Default to top-right corner of current window or screen
        base = self._normal_geometry if self._normal_geometry is not None else avail
        x = max(avail.left() + 16, min(base.right() - default_w, avail.right() - default_w - 24))
        y = max(avail.top() + 16, min(base.top() + 24, avail.bottom() - default_h - 24))
        return QRect(x, y, default_w, default_h)

    def _apply_window_on_top(self, on_top: bool) -> None:
        cur = bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if cur == on_top:
            return
        was_visible = self.isVisible()
        geom = self.geometry()
        self._switching_window_flags = True
        try:
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
            if was_visible:
                self.show()
                self.setGeometry(geom)
        finally:
            self._switching_window_flags = False

    def set_compact_mode(self, enabled: bool) -> None:
        target = bool(enabled)
        if target == self._compact_mode:
            return
        if target:
            if self.isMaximized():
                self.showNormal()
            self._normal_geometry = self.geometry()
            self._normal_tab_index = self.tabs.currentIndex()
            self._normal_splitter_sizes = self.dash_splitter.sizes()
            self._compact_mode = True
            self.top_bar_widget.setVisible(False)
            self.paused_banner.setVisible(False)
            self.tabs.tabBar().setVisible(False)
            self.map_toolbar_widget.setVisible(False)
            self.feed_box.setVisible(False)
            self.statusBar().setVisible(False)
            self._main_layout.setContentsMargins(4, 4, 4, 4)
            self._main_layout.setSpacing(4)
            self._dash_layout.setContentsMargins(0, 0, 0, 0)
            self._dash_layout.setSpacing(0)
            self.tabs.setCurrentWidget(self.dashboard_tab)
            self.compact_bar.setVisible(True)
            self.compact_alert_strip.setVisible(True)
            self.starmap_view.set_compact_mode(True)
            self.setMinimumSize(320, 240)
            self.setGeometry(self._resolve_compact_geometry())
            self._apply_window_on_top(self._compact_always_on_top)
            self.starmap_view.focus_self()
            QTimer.singleShot(0, self.starmap_view.focus_self)
        else:
            if self.isVisible():
                g = self.geometry()
                self._save_config_fields(compact_geometry=[g.x(), g.y(), g.width(), g.height()])
            self._compact_mode = False
            self._compact_hovered = False
            self._apply_window_on_top(False)
            self.setWindowOpacity(1.0)
            self.compact_bar.setVisible(False)
            self.compact_alert_strip.setVisible(False)
            self.starmap_view.set_compact_mode(False)
            self.setMinimumSize(980, 660)
            self._main_layout.setContentsMargins(12, 10, 12, 10)
            self._main_layout.setSpacing(10)
            self._dash_layout.setContentsMargins(8, 8, 8, 8)
            self._dash_layout.setSpacing(6)
            self.top_bar_widget.setVisible(True)
            self.paused_banner.setVisible(not self._controller.is_running)
            self.tabs.tabBar().setVisible(True)
            self.map_toolbar_widget.setVisible(True)
            self.feed_box.setVisible(True)
            self.statusBar().setVisible(True)
            if 0 <= self._normal_tab_index < self.tabs.count():
                self.tabs.setCurrentIndex(self._normal_tab_index)
            if len(self._normal_splitter_sizes) == 2:
                self.dash_splitter.setSizes(self._normal_splitter_sizes)
            if self._normal_geometry is not None:
                self.setGeometry(self._normal_geometry)
            self.starmap_view.focus_self()

        if hasattr(self, "act_tray_compact"):
            self.act_tray_compact.blockSignals(True)
            self.act_tray_compact.setChecked(self._compact_mode)
            self.act_tray_compact.blockSignals(False)
        self._sync_compact_controls()
        self._sync_compact_alert_strip()
        self._sync_compact_opacity()
        self._refresh_icons()

    def _toggle_compact_pin(self, pinned: bool) -> None:
        self._compact_always_on_top = bool(pinned)
        if self._compact_mode:
            self._apply_window_on_top(self._compact_always_on_top)
        self._save_config_fields(compact_always_on_top=self._compact_always_on_top)
        self._sync_compact_controls()

    def _sync_compact_controls(self) -> None:
        if not hasattr(self, "compact_bar"):
            return
        running = self._controller.is_running
        muted = self.btn_mute.isChecked()
        pal = get_theme_palette(self._active_theme)
        sys_id = self.starmap_view.primary_system_id()
        sys_obj = self._controller.starmap.get(sys_id) if sys_id is not None else None
        sys_label = sys_obj.display_name(self.starmap_view.name_lang) if sys_obj else "待定位"
        own_cnt = len(self.starmap_view._characters_at(sys_id)) if sys_id is not None else 0
        if own_cnt > 1:
            sys_label = f"{sys_label} ({own_cnt}人)"
        if running:
            self.lbl_compact_status.set_icon("dot")
            self.lbl_compact_status.setText(f"{sys_label}")
            self.lbl_compact_status.setStyleSheet(
                f"font-size: 12px; font-weight: 700; color: {pal['success']};"
            )
            self.btn_compact_run.setProperty("accent", "")
            set_icon(self.btn_compact_run, "pause")
            self.btn_compact_run.setToolTip("暂停监控")
        else:
            self.lbl_compact_status.set_icon("pause")
            self.lbl_compact_status.setText("已暂停")
            self.lbl_compact_status.setStyleSheet(
                f"font-size: 12px; font-weight: 700; color: {pal['danger']};"
            )
            self.btn_compact_run.setProperty("accent", "danger")
            set_icon(self.btn_compact_run, "play")
            self.btn_compact_run.setToolTip("恢复监控")
        self.btn_compact_run.style().unpolish(self.btn_compact_run)
        self.btn_compact_run.style().polish(self.btn_compact_run)
        set_icon(self.btn_compact_run, "pause" if running else "play")

        self.btn_compact_mute.blockSignals(True)
        self.btn_compact_mute.setChecked(muted)
        self.btn_compact_mute.blockSignals(False)
        self.btn_compact_mute.setProperty("accent", "guard" if muted else "")
        self.btn_compact_mute.style().unpolish(self.btn_compact_mute)
        self.btn_compact_mute.style().polish(self.btn_compact_mute)
        set_icon(self.btn_compact_mute, "speaker-off" if muted else "speaker")
        self.btn_compact_mute.setToolTip("已静音，点击恢复声音" if muted else "静音声音")

        self.btn_compact_pin.blockSignals(True)
        self.btn_compact_pin.setChecked(self._compact_always_on_top)
        self.btn_compact_pin.blockSignals(False)
        self.btn_compact_pin.setProperty("accent", "primary" if self._compact_always_on_top else "")
        self.btn_compact_pin.style().unpolish(self.btn_compact_pin)
        self.btn_compact_pin.style().polish(self.btn_compact_pin)
        set_icon(self.btn_compact_pin, "pin")
        self.btn_compact_pin.setToolTip(
            "窗口已置顶，点击取消置顶" if self._compact_always_on_top else "开启窗口置顶"
        )

    def _sync_compact_alert_strip(self) -> None:
        if not hasattr(self, "compact_alert_strip"):
            return
        pal = get_theme_palette(self._active_theme)
        if not self._controller.is_running:
            self.compact_alert_strip.setText("监控已暂停 · 点击立即恢复")
            self.compact_alert_strip.setStyleSheet(
                f"text-align: left; padding: 2px 8px; font-size: 12px; font-weight: 700; "
                f"color: {pal['danger']}; background: {pal['danger_bg']}; "
                f"border: 1px solid {pal['danger']}; border-radius: 5px;"
            )
            self.compact_alert_strip.ensurePolished()
            set_icon(self.compact_alert_strip, "alert")
            return
        if self.starmap_view.has_active_alert_border() and self._last_compact_alert is not None:
            ev = self._last_compact_alert
            sev = self.starmap_view._alert_border_severity or ev.severity
            is_crit = sev == AlertSeverity.CRITICAL
            fg = pal["danger"] if is_crit else pal["warning"]
            bg = pal["danger_bg"] if is_crit else pal["card_bg"]
            tag = "紧急" if is_crit else "近邻"
            title = ev.title.strip() or ev.system_name or "检测到敌情"
            if len(title) > 32:
                title = title[:31] + "…"
            self.compact_alert_strip.setText(f"[{tag}] {title}  (点击确认)")
            self.compact_alert_strip.setStyleSheet(
                f"text-align: left; padding: 2px 8px; font-size: 12px; font-weight: 700; "
                f"color: {fg}; background: {bg}; border: 1px solid {fg}; border-radius: 5px;"
            )
            self.compact_alert_strip.ensurePolished()
            set_icon(self.compact_alert_strip, "alert")
            return
        muted_tag = " · 已静音" if self.btn_mute.isChecked() else ""
        self.compact_alert_strip.setText(f"监控中 · 周边安全{muted_tag}")
        self.compact_alert_strip.setStyleSheet(
            f"text-align: left; padding: 2px 8px; font-size: 12px; font-weight: 500; "
            f"color: {pal['text_muted']}; background: {pal['card_bg']}; "
            f"border: 1px solid {pal['border']}; border-radius: 5px;"
        )
        self.compact_alert_strip.ensurePolished()
        set_icon(self.compact_alert_strip, "dot")

    def _sync_compact_opacity(self) -> None:
        if not self._compact_mode:
            target = 1.0
        elif (
            self._compact_hovered
            or self.starmap_view.has_active_alert_border()
            or not self._controller.is_running
        ):
            target = 1.0
        else:
            target = max(0.4, min(1.0, float(self._controller.config.compact_unfocused_opacity)))
        if abs(self.windowOpacity() - target) > 0.005:
            self.setWindowOpacity(target)

    def _on_alert_border_changed(self, _active: bool) -> None:
        self._sync_compact_alert_strip()
        self._sync_compact_opacity()

    def _on_compact_alert_strip_clicked(self) -> None:
        if not self._controller.is_running:
            self._resume_monitoring()
            return
        if self.starmap_view.has_active_alert_border():
            self.starmap_view.acknowledge_alert_border()
            self._last_compact_alert = None
            self._sync_compact_alert_strip()
            self._sync_compact_opacity()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        if self._compact_mode and not self._compact_hovered:
            self._compact_hovered = True
            self._sync_compact_opacity()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if self._compact_mode and self._compact_hovered:
            self._compact_hovered = False
            self._sync_compact_opacity()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self._restore_from_tray()

    def _perform_clean_shutdown(self) -> None:
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._controller.shutdown()
        self.tray.hide()

    def _quit_app(self) -> None:
        self._really_quit = True
        self._perform_clean_shutdown()
        self.close()
        QApplication.quit()

    def closeEvent(self, event) -> None:
        if self._switching_window_flags:
            event.ignore()
            return
        if self._compact_mode and self.isVisible():
            g = self.geometry()
            self._save_config_fields(compact_geometry=[g.x(), g.y(), g.width(), g.height()])
        if self._really_quit or not self._controller.config.minimize_to_tray:
            self._really_quit = True
            self._perform_clean_shutdown()
            event.accept()
            QApplication.quit()
            return
        event.ignore()
        self.hide()
        if self._controller.is_running:
            self.tray.showMessage(
                "EVE-Sentinel 已最小化到托盘",
                "仍在后台持续守护你的本地和联盟频道预警，双击托盘图标可恢复窗口。",
                QSystemTrayIcon.MessageIcon.Information,
                3000,
            )
        else:
            self.tray.showMessage(
                "⚠ 监控当前处于暂停状态！",
                "软件已最小化到托盘，但预警监控未开启，请及时恢复以免漏报！",
                QSystemTrayIcon.MessageIcon.Warning,
                6000,
            )
