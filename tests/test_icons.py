"""Icons follow the live theme, and short tab names keep the full name reachable."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QIcon, QImage
from PySide6.QtWidgets import QAbstractButton, QApplication, QListWidget

from eve_sentinel.config import AppConfig
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.ui import icons
from eve_sentinel.ui.main_window import MainWindow, short_mod_name
from eve_sentinel.ui.styles import THEME_PRESETS, contrast_ratio, get_theme_palette

MOD_SOURCE = '''
from PySide6.QtWidgets import QLabel
from eve_sentinel.mods.sdk import ModContext, SentinelMod

MOD_META = {"id": "long_name", "name": "赏金统计（多角色 · ESS）", "version": "1.0.0"}

class LongNameMod(SentinelMod):
    def create_tab_widget(self, ctx: ModContext, parent=None):
        return QLabel("mod tab", parent)
'''


@pytest.fixture
def win(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    (tmp_path / "mods").mkdir()
    (tmp_path / "mods" / "long_name.py").write_text(MOD_SOURCE, encoding="utf-8")
    cfg = AppConfig(
        log_dir=str(tmp_path), auto_start_monitoring=False, onboarding_completed=True
    )
    cfg.audio.enabled = False
    controller = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    window = MainWindow(controller)
    window.resize(980, 700)
    window.show()
    app.processEvents()
    yield window
    window._really_quit = True
    window.close()
    controller.shutdown()


def _ink(icon: QIcon, state: QIcon.State = QIcon.State.Off, mode=QIcon.Mode.Normal) -> str:
    """Color of the most opaque pixel, i.e. the color the icon is drawn in."""
    img = icon.pixmap(QSize(16, 16), 3.0, mode, state).toImage()
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    pixels = (img.pixelColor(x, y) for x in range(img.width()) for y in range(img.height()))
    best = max(pixels, key=QColor.alpha)
    assert best.alpha() > 200
    return best.name()


def _close(a: str, b: str) -> bool:
    x, y = QColor(a), QColor(b)
    return max(abs(x.red() - y.red()), abs(x.green() - y.green()), abs(x.blue() - y.blue())) <= 3


@pytest.mark.parametrize("name", icons.ICONS)
def test_every_icon_draws_inside_its_canvas_at_every_scale(win, name: str) -> None:
    icon = icons.make_icon(name, "#ff0000", "#00ff00", "#0000ff")
    assert _ink(icon) == "#ff0000"
    assert _ink(icon, QIcon.State.On) == "#00ff00"
    assert _ink(icon, mode=QIcon.Mode.Disabled) == "#0000ff"
    for scale in icons.SCALES:
        pix = icon.pixmap(QSize(16, 16), scale)
        assert pix.width() == round(16 * scale)
        img = pix.toImage()
        last = img.width() - 1
        corners = [img.pixelColor(x, y).alpha() for x in (0, last) for y in (0, last)]
        assert corners == [0, 0, 0, 0]


@pytest.mark.parametrize("theme", THEME_PRESETS)
def test_icons_redraw_on_theme_switch(win, theme: str) -> None:
    win.combo_ui_theme.setCurrentIndex(win.combo_ui_theme.findData(theme))
    QApplication.processEvents()
    pal = get_theme_palette(theme)
    for i in range(win.tabs.count()):
        icon = win.tabs.tabIcon(i)
        assert _close(_ink(icon), pal["text_muted"])
        assert _close(_ink(icon, QIcon.State.On), pal["text_bright"])
    named = [b for b in win.findChildren(QAbstractButton) if b.property("_icon_name")]
    assert len(named) >= 9
    for button in named:
        text = button.palette().color(button.foregroundRole()).name()
        assert _close(_ink(button.icon()), text), button.text()
    for menu in (win.btn_more.menu(), win.btn_map_options.menu()):
        for action in menu.actions():
            if action.property("_icon_name") and action.isEnabled():
                assert _close(_ink(action.icon()), pal["text"]), action.text()
    rows = win.mods_tab.findChild(QListWidget)
    assert _close(_ink(rows.item(0).icon()), pal["text_muted"])
    for fg, bg in (("text_muted", "tab_tray_bg"), ("text_bright", "accent_bg"), ("text", "btn_bg")):
        assert contrast_ratio(str(pal[fg]), str(pal[bg])) >= 3.0


def test_default_tabs_are_short_and_fit_without_scrolling(win) -> None:
    bar = win.tabs.tabBar()
    assert [bar.tabText(i) for i in range(6)] == [
        "星图", "本地识别", "日志与声音", "推送", "设置", "扩展",
    ]
    assert [bar.tabToolTip(i) for i in range(6)] == [
        "战术星图（主界面）", "桌面 Local 识别（多开）", "联盟日志与声音规则",
        "手机与 IM 推送中心", "通用与默认设置", "Mod 扩展中心",
    ]
    assert bar.tabRect(5).right() < win.tabs.width()


def test_mod_tab_uses_short_name_with_full_tooltip(win) -> None:
    assert win._controller.set_mod_enabled("long_name", True)[0]
    QApplication.processEvents()
    idx = win.tabs.count() - 1
    assert win.tabs.tabText(idx) == "赏金统计"
    assert win.tabs.tabToolTip(idx) == "赏金统计（多角色 · ESS）"
    assert not win.tabs.tabIcon(idx).isNull()
    assert short_mod_name("Bounty (ESS)") == "Bounty"
    assert short_mod_name("（测试）监控") == "（测试）监控"
    assert short_mod_name("异常清场监控") == "异常清场监控"


def test_state_buttons_swap_icons_and_pause_hints_stay(win) -> None:
    assert win.btn_mute.property("_icon_name") == "speaker"
    win.btn_mute.setChecked(True)
    assert win.btn_mute.property("_icon_name") == "speaker-off"
    assert "恢复" in win.btn_mute.toolTip()
    win.btn_guard.setChecked(True)
    assert win.btn_guard.property("_icon_name") == "phone-active"

    # Monitoring is stopped in this fixture, so every paused reminder must be showing
    assert win.lbl_run_badge.text() == "监控已暂停" and win.lbl_run_badge.icon_name == "pause"
    assert win.paused_banner.isVisible() and win.lbl_paused_banner.icon_name == "alert"
    assert "已暂停" in win.lbl_paused_banner.text() and "秒" in win.lbl_paused_banner.text()
    assert win.btn_resume_banner.isVisible() and not win.btn_resume_banner.icon().isNull()
    assert win.windowTitle().startswith("【监控已暂停】")
    assert "已暂停" in win.tray.toolTip()
    assert win.act_tray_toggle_run.text() == "恢复监控"
    assert win.act_tray_toggle_run.property("_icon_name") == "play"
