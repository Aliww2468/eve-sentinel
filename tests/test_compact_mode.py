"""Tests for Mini Tactical Mode: compact shell, alert border, pin, opacity, and sync."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import QApplication

from eve_sentinel.config import AppConfig, load_config, save_config
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.models import AlertEvent, AlertSeverity, AlertSource
from eve_sentinel.ui.main_window import MainWindow


@pytest.fixture
def win(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(
        log_dir=str(tmp_path),
        auto_start_monitoring=True,
        onboarding_completed=True,
    )
    cfg.audio.enabled = False
    save_config(cfg, path=cfg_path)
    controller = SentinelController(
        config=load_config(cfg_path),
        config_path=cfg_path,
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    window = MainWindow(controller)
    window.resize(1100, 760)
    window.show()
    app.processEvents()
    yield window
    window._really_quit = True
    window.close()
    controller.shutdown()


def test_compact_config_roundtrip_and_clamping(tmp_path: Path) -> None:
    cfg = AppConfig(
        compact_geometry=[100, 120, 420, 340],
        compact_always_on_top=False,
        compact_border_min_severity="critical",
        compact_unfocused_opacity=0.2,  # clamped to 0.4 on load
    )
    p = tmp_path / "cfg.json"
    save_config(cfg, path=p)
    loaded = load_config(path=p)
    assert loaded.compact_geometry == [100, 120, 420, 340]
    assert loaded.compact_always_on_top is False
    assert loaded.compact_border_min_severity == "critical"
    assert loaded.compact_unfocused_opacity == pytest.approx(0.4)


def test_enter_and_restore_compact_mode_without_saving_drafts(win: MainWindow) -> None:
    # Make an unsaved edit on the general settings page and stay on that tab
    win.tabs.setCurrentWidget(win.general_settings_tab)
    orig_cooldown = win._controller.config.cooldown_seconds
    win.spin_cooldown.setValue(orig_cooldown + 15)
    assert not win.lbl_unsaved.isHidden()

    win.set_compact_mode(True)
    QApplication.processEvents()
    assert win.compact_mode is True
    assert win.starmap_view.compact_mode is True
    assert win.starmap_view.mode == "smt"
    assert not win.top_bar_widget.isVisible()
    assert not win.map_toolbar_widget.isVisible()
    assert not win.feed_box.isVisible()
    assert win.compact_bar.isVisible()
    assert win.compact_alert_strip.isVisible()
    assert win.minimumWidth() == 320 and win.minimumHeight() == 240
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)

    win.set_compact_mode(False)
    QApplication.processEvents()
    assert win.compact_mode is False
    assert win.starmap_view.compact_mode is False
    assert win.top_bar_widget.isVisible()
    assert win.tabs.currentWidget() is win.general_settings_tab
    assert not bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert win.windowOpacity() == pytest.approx(1.0, abs=0.02)
    assert win.minimumWidth() == 980 and win.minimumHeight() == 660

    on_disk = json.loads(win._controller._config_path.read_text(encoding="utf-8"))
    assert len(on_disk["compact_geometry"]) == 4
    assert on_disk["cooldown_seconds"] == orig_cooldown
    assert not win.lbl_unsaved.isHidden()


def test_compact_pause_and_mute_sync_and_opacity(win: MainWindow) -> None:
    win.set_compact_mode(True)
    QApplication.processEvents()
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)

    # Pause from compact bar -> opacity jumps to 1.0 and strip shows paused warning
    win.btn_compact_run.click()
    QApplication.processEvents()
    assert win._controller.is_running is False
    assert win.windowOpacity() == pytest.approx(1.0, abs=0.02)
    assert "暂停" in win.compact_alert_strip.text()

    # Clicking paused alert strip resumes monitoring and restores unfocused opacity
    win.compact_alert_strip.click()
    QApplication.processEvents()
    assert win._controller.is_running is True
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)

    # Toggle mute from compact bar -> synced with main mute button & audio manager
    win.btn_compact_mute.click()
    QApplication.processEvents()
    assert win.btn_mute.isChecked() is True
    assert win._controller.audio.is_muted() is True
    assert "已静音" in win.compact_alert_strip.text()


def test_compact_alert_border_severity_ring_region_and_ack(win: MainWindow) -> None:
    win.set_compact_mode(True)
    win.btn_compact_mute.click()  # muted: border must still light up!
    QApplication.processEvents()

    # HIGH intel report lights up orange border and forces 100% opacity
    high_ev = AlertEvent(
        timestamp=datetime.now(),
        severity=AlertSeverity.HIGH,
        source=AlertSource.INTEL_LOG,
        title="TDP-T3 · 2人 Sabre",
        message="1 jump",
        system_name="TDP-T3",
        jumps=1,
    )
    win._on_alert_received(high_ev)
    QApplication.processEvents()
    assert win.starmap_view.has_active_alert_border() is True
    assert win.starmap_view._alert_border_severity == AlertSeverity.HIGH
    assert win.windowOpacity() == pytest.approx(1.0, abs=0.02)
    assert "近邻" in win.compact_alert_strip.text()

    # Partial animation region stays ring-shaped (border only, center untouched if no node there)
    region = win.starmap_view._animation_region(win.starmap_view._alert_border_mono + 0.1)
    assert not region.isEmpty()
    assert region.contains(win.starmap_view.rect().topLeft())

    # System-less Local Vision CRITICAL upgrades border to CRITICAL
    crit_ev = AlertEvent(
        timestamp=datetime.now(),
        severity=AlertSeverity.CRITICAL,
        source=AlertSource.LOCAL_VISION,
        title="本地红名进场：HostilePilot",
        message="red=1",
        system_name="",
        red_count=1,
    )
    win._on_alert_received(crit_ev)
    QApplication.processEvents()
    assert win.starmap_view._alert_border_severity == AlertSeverity.CRITICAL
    assert "紧急" in win.compact_alert_strip.text()

    # Clicking alert strip acknowledges and clears border -> opacity returns to 0.85
    win.compact_alert_strip.click()
    QApplication.processEvents()
    assert win.starmap_view.has_active_alert_border() is False
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)


def test_compact_hover_opacity_and_pin_toggle(win: MainWindow) -> None:
    win.set_compact_mode(True)
    QApplication.processEvents()
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)

    enter_ev = QEnterEvent(QPointF(10, 10), QPointF(10, 10), QPointF(10, 10))
    win.enterEvent(enter_ev)
    assert win.windowOpacity() == pytest.approx(1.0, abs=0.02)

    win.leaveEvent(QEvent(QEvent.Type.Leave))
    assert win.windowOpacity() == pytest.approx(0.85, abs=0.02)

    # Toggle pin off -> clears AlwaysOnTop and persists only compact_always_on_top
    win.btn_compact_pin.click()
    QApplication.processEvents()
    assert not bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert load_config(path=win._controller._config_path).compact_always_on_top is False


def test_compact_offscreen_threat_edge_badge(win: MainWindow) -> None:
    from eve_sentinel.models import CharacterLocation

    win.starmap_view.set_locations(
        [CharacterLocation(character_id="1", character_name="PilotA", system_name="TDP-T3", updated_at=datetime.now())]
    )
    win.set_compact_mode(True)
    QApplication.processEvents()
    assert win.starmap_view._zoom > win.starmap_view.focus_zoom

    # Report a threat in another region (guaranteed off-screen) -> directional/external edge badge
    far_ev = AlertEvent(
        timestamp=datetime.now(),
        severity=AlertSeverity.HIGH,
        source=AlertSource.INTEL_LOG,
        title="Jita · 5人",
        message="far threat",
        system_name="Jita",
        jumps=12,
    )
    win._on_alert_received(far_ev)
    win.starmap_view.repaint()
    QApplication.processEvents()
    assert len(win.starmap_view._offscreen_badge_rects) >= 1
