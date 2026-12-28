"""The slimmed top bar and starmap toolbar keep every feature reachable at the minimum window width."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QSpinBox

from eve_sentinel.config import AppConfig
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.ui.main_window import MainWindow


@pytest.fixture
def win(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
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


def test_more_menu_runs_moved_top_bar_actions(win, monkeypatch) -> None:
    fired: list[bool] = []
    monkeypatch.setattr(
        win._controller, "trigger_simulated_alert", lambda critical=False: fired.append(critical)
    )
    win.act_sim_intel.trigger()
    win.act_sim_local.trigger()
    assert fired == [False, True]

    win.act_onboarding_tour.trigger()
    assert win._tour_overlay is not None
    win._tour_overlay.finish_tour()
    win.act_onboarding_wizard.trigger()
    assert win._wizard_overlay is not None
    win._wizard_overlay.close_overlay()

    entries = win.btn_more.menu().actions()
    for act in (win.act_announcements, win.menu_onboarding.menuAction(), win.act_starmap_info):
        assert act in entries


def test_map_options_menu_runs_moved_options(win, monkeypatch) -> None:
    resets: list[int] = []
    monkeypatch.setattr(win.starmap_view, "reset_view", lambda: resets.append(1))
    win.act_fit_all.trigger()
    assert resets == [1]

    win.spin_threat_ttl.setValue(9)
    assert win.starmap_view.threat_ttl_seconds == 9 * 60

    win._controller.trigger_simulated_alert(critical=True)
    QApplication.processEvents()
    assert win.starmap_view._threats
    win.act_clear_marks.trigger()
    assert not win.starmap_view._threats

    win.act_hide_hud.trigger()
    assert win.act_hide_hud.isChecked() and win.starmap_view._hud_hidden_all is True
    win.act_hide_hud.trigger()
    assert win.starmap_view._hud_hidden_all is False


@pytest.mark.parametrize("mode", ["smt", "local"])
@pytest.mark.parametrize("busy", [False, True])
def test_toolbars_fit_at_minimum_width(win, mode: str, busy: bool) -> None:
    win._switch_map_mode(mode)
    if busy:
        win.btn_mute.setChecked(True)
        win.btn_guard.setChecked(True)
    for _ in range(3):
        QApplication.processEvents()
    assert win.width() == 980

    for anchor in (win.btn_save_all, win.btn_map_options):
        parent = anchor.parentWidget()
        mid = anchor.geometry().center().y()
        row = [
            w
            for kind in (QPushButton, QComboBox, QSpinBox, QLineEdit)
            for w in parent.findChildren(kind)
            if w.parentWidget() is parent and w.isVisible() and abs(w.geometry().center().y() - mid) < 6
        ]
        row.sort(key=lambda w: w.x())
        assert len(row) >= 5
        for w in row:
            left = w.mapTo(win, QPoint(0, 0)).x()
            assert left >= 0 and left + w.width() <= win.width()
            if isinstance(w, QPushButton):
                assert w.width() >= w.sizeHint().width(), w.text()
        for a, b in zip(row, row[1:]):
            assert a.geometry().right() < b.geometry().left()
