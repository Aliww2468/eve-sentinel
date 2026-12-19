"""Unit and UI integration tests for onboarding wizard and spotlight tour."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication

from eve_sentinel.config import (
    AppConfig,
    BarkConfig,
    default_eve_chatlog_dir,
    diagnose_eve_chatlog_dir,
    load_config,
    normalize_eve_chatlog_dir,
    save_config,
)
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.models import LocalWatchZone, RectRegion
from eve_sentinel.ui.main_window import MainWindow
from eve_sentinel.ui.onboarding_tour import SpotlightTourOverlay, TourStep
from eve_sentinel.ui.onboarding_wizard import OnboardingWizard


def test_app_config_onboarding_completed_roundtrip(tmp_path: Path) -> None:
    cfg = AppConfig()
    assert cfg.onboarding_completed is False
    cfg.onboarding_completed = True
    cfg_path = tmp_path / "config.json"
    save_config(cfg, path=cfg_path)
    loaded = load_config(path=cfg_path)
    assert loaded.onboarding_completed is True


def test_onboarding_wizard_preserves_existing_user_config_on_skip(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    zone = LocalWatchZone(
        name="老用户主号",
        capture_mode="window",
        window_title="EVE - OldPilot",
        member_list_region=RectRegion(10, 20, 180, 300),
    )
    cfg = AppConfig(
        log_dir=str(tmp_path),
        intel_channels=["TMD Intel"],
        local_zones=[zone],
        onboarding_completed=False,
    )
    cfg.audio.enabled = False
    cfg.notifiers.bark = BarkConfig(enabled=True, device_key="OLD_BARK_KEY")

    cfg_path = tmp_path / "config.json"
    controller = SentinelController(
        config=cfg,
        config_path=cfg_path,
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    try:
        wiz = OnboardingWizard(controller)
        assert wiz.w_bark_key.text() == "OLD_BARK_KEY"
        assert wiz.combo_push_type.currentData() == "bark"
        assert not wiz.mode_row_widget.isHidden()
        assert wiz.radio_keep_zones.isChecked()
        assert wiz.new_zone_panel.isHidden()

        wiz._on_skip_clicked()
        app.processEvents()

        saved = load_config(path=cfg_path)
        assert saved.onboarding_completed is True
        assert saved.intel_channels == ["TMD Intel"]
        assert len(saved.local_zones) == 1
        assert saved.local_zones[0].name == "老用户主号"
        assert saved.notifiers.bark.device_key == "OLD_BARK_KEY"
        assert wiz.start_tour_requested is False
    finally:
        controller.shutdown()


def test_onboarding_wizard_complete_flow_and_main_window_sync(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    cfg = AppConfig(log_dir=str(tmp_path), onboarding_completed=False)
    cfg.audio.enabled = False
    cfg_path = tmp_path / "config.json"
    controller = SentinelController(
        config=cfg,
        config_path=cfg_path,
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    win = MainWindow(controller)
    win.resize(1280, 820)
    win.move(220, 140)
    win.show()
    app.processEvents()
    try:
        win._open_onboarding_wizard(manual=True)
        app.processEvents()
        wiz = win._wizard_overlay
        assert isinstance(wiz, OnboardingWizard)
        assert win.tabs.currentIndex() == 0
        assert len(wiz.spotlight_rects) == 1

        # Step 1 -> Step 2: switches main tab to Intel (2) & spotlights tab 2
        wiz._go_to_step(1)
        app.processEvents()
        assert win.tabs.currentIndex() == 2
        assert len(wiz.spotlight_rects) == 1
        wiz.edit_custom_ch.setText("Corp Intel Test")
        wiz._add_custom_channel()
        wiz.spin_jumps_high.setValue(4)

        # Step 3: switches main tab to Local (1) & spotlights tab 1
        wiz._go_to_step(2)
        app.processEvents()
        assert win.tabs.currentIndex() == 1
        wiz._draft_zone.member_list_region = RectRegion(15, 25, 200, 320)

        # Step 4: switches main tab to Notifiers (3) & spotlights tab 3 + Guard button
        wiz._go_to_step(3)
        app.processEvents()
        assert win.tabs.currentIndex() == 3
        assert len(wiz.spotlight_rects) == 2
        wiz.combo_push_type.setCurrentIndex(2)
        wiz.w_ntfy_topic.setText("eve-sentinel-test-topic")
        wiz._finish_and_apply(start_tour=False)
        app.processEvents()

        assert win._wizard_overlay is None
        assert win.tabs.currentIndex() == 0
        assert controller.config.onboarding_completed is True
        assert "Corp Intel Test" in controller.config.intel_channels
        assert controller.config.alert_jumps_high == 4
        assert len(controller.config.local_zones) == 1
        assert controller.config.notifiers.ntfy.enabled is True
        assert controller.config.notifiers.ntfy.topic == "eve-sentinel-test-topic"

        # MainWindow tabs must reflect synced state and preserve onboarding_completed
        assert len(win.vision_tab.get_zones()) == 1
        assert win.notifiers_tab.ntfy_en.isChecked() is True
        assert win.notifiers_tab.ntfy_topic.text() == "eve-sentinel-test-topic"
        collected = win._collect_full_config()
        assert collected.onboarding_completed is True
        assert "Corp Intel Test" in collected.intel_channels
    finally:
        win.close()
        controller.shutdown()


def test_spotlight_tour_overlay_steps_and_dawn_light_render(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    cfg = AppConfig(log_dir=str(tmp_path), ui_theme="dawn_light", onboarding_completed=True)
    cfg.audio.enabled = False
    controller = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    win = MainWindow(controller)
    win.resize(1100, 720)
    win.move(260, 150)
    win.show()
    app.processEvents()
    try:
        win._start_spotlight_tour()
        app.processEvents()
        tour = win._tour_overlay
        assert isinstance(tour, SpotlightTourOverlay)
        assert tour.current_index == 0
        assert tour.target_rect.isValid()

        expected_targets = [
            [win.btn_guard],
            [win.starmap_view],
            [win.btn_sim_intel, win.btn_sim_local],
            [win.tabs.tabBar()],
            [win.btn_announcements, win.btn_onboarding],
        ]
        for idx, widgets in enumerate(expected_targets):
            assert tour.current_index == idx
            tr = tour.target_rect
            assert tr.isValid()
            for w in widgets:
                tl = tour.mapFromGlobal(w.mapToGlobal(QPoint(0, 0)))
                assert tr.left() <= tl.x() + 1
                assert tr.top() <= tl.y() + 1
                assert tr.right() >= tl.x() + w.width() - 1
                assert tr.bottom() >= tl.y() + w.height() - 1
            if idx == 0:
                pix = win.grab()
                assert not pix.isNull() and pix.width() > 0
            tour.next_step()
            app.processEvents()

        assert win._tour_overlay is None
    finally:
        win.close()
        controller.shutdown()


def test_chatlog_dir_normalize_and_diagnose(tmp_path: Path) -> None:
    eve_root = tmp_path / "EVE"
    logs_dir = eve_root / "logs"
    chatlogs_dir = logs_dir / "Chatlogs"
    chatlogs_dir.mkdir(parents=True)

    norm_eve, drilled_eve = normalize_eve_chatlog_dir(str(eve_root))
    assert drilled_eve is True and Path(norm_eve) == chatlogs_dir

    norm_logs, drilled_logs = normalize_eve_chatlog_dir(str(logs_dir))
    assert drilled_logs is True and Path(norm_logs) == chatlogs_dir

    level_empty, msg_empty, cnt_empty = diagnose_eve_chatlog_dir(str(chatlogs_dir))
    assert level_empty == "empty" and cnt_empty == 0 and "暂未发现" in msg_empty

    (chatlogs_dir / "Local_20260101_000000.txt").write_text("ok", encoding="utf-8")
    level_ok, msg_ok, cnt_ok = diagnose_eve_chatlog_dir(str(chatlogs_dir))
    assert level_ok == "ok" and cnt_ok == 1 and "✓ 目录有效" in msg_ok

    launcher_dir = tmp_path / "AppData" / "Local" / "eve-online"
    launcher_dir.mkdir(parents=True)
    level_wrong, msg_wrong, cnt_wrong = diagnose_eve_chatlog_dir(str(launcher_dir))
    assert level_wrong == "wrong_dir" and cnt_wrong == 0 and "启动器" in msg_wrong

    launcher_logs_dir = tmp_path / "AppData" / "Roaming" / "EVE Online" / "logs"
    launcher_logs_dir.mkdir(parents=True)
    (launcher_logs_dir / ".log-audit.json").write_text("{}", encoding="utf-8")
    (launcher_logs_dir / "eve-online-launcher-2026.12.19.log").write_text("log", encoding="utf-8")
    level_ll, msg_ll, cnt_ll = diagnose_eve_chatlog_dir(str(launcher_logs_dir))
    assert level_ll == "wrong_dir" and cnt_ll == 0 and "启动器调试日志" in msg_ll

    level_miss, msg_miss, cnt_miss = diagnose_eve_chatlog_dir(str(tmp_path / "does-not-exist"))
    assert level_miss == "missing" and cnt_miss == 0 and "不存在" in msg_miss


def test_default_eve_chatlog_dir_uses_windows_documents_redirect(
    tmp_path: Path, monkeypatch
) -> None:
    import eve_sentinel.config as cfg_mod

    docs = tmp_path / "D_Docs"
    chatlogs = docs / "EVE" / "logs" / "Chatlogs"
    chatlogs.mkdir(parents=True)
    (chatlogs / "Local_20260101.txt").write_text("ok", encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "_get_windows_documents_dir", lambda: docs)

    assert Path(default_eve_chatlog_dir()) == chatlogs


def test_onboarding_wizard_recheck_recovers_from_wrong_launcher_dir(
    tmp_path: Path, monkeypatch
) -> None:
    import eve_sentinel.ui.onboarding_wizard as wiz_mod

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    launcher_dir = tmp_path / "AppData" / "Local" / "eve-online"
    launcher_dir.mkdir(parents=True)
    good_dir = tmp_path / "Docs" / "EVE" / "logs" / "Chatlogs"
    good_dir.mkdir(parents=True)
    (good_dir / "Local_20260101.txt").write_text("ok", encoding="utf-8")

    cfg = AppConfig(log_dir=str(launcher_dir), onboarding_completed=False)
    cfg.audio.enabled = False
    controller = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    try:
        wiz = OnboardingWizard(controller)
        assert "启动器" in wiz.lbl_log_status.text()

        monkeypatch.setattr(wiz_mod, "default_eve_chatlog_dir", lambda: str(good_dir))
        wiz._recheck_log_dir()
        app.processEvents()

        assert Path(wiz.edit_log_dir.text().strip()) == good_dir
        assert "✓ 目录有效" in wiz.lbl_log_status.text()
    finally:
        controller.shutdown()


def test_main_window_auto_detect_log_dir(tmp_path: Path, monkeypatch) -> None:
    import eve_sentinel.ui.main_window as mw_mod

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    launcher_dir = tmp_path / "AppData" / "Local" / "eve-online"
    launcher_dir.mkdir(parents=True)
    good_dir = tmp_path / "Docs" / "EVE" / "logs" / "Chatlogs"
    good_dir.mkdir(parents=True)
    (good_dir / "Local_20260101.txt").write_text("ok", encoding="utf-8")

    cfg = AppConfig(log_dir=str(launcher_dir), onboarding_completed=True)
    cfg.audio.enabled = False
    controller = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    win = MainWindow(controller)
    try:
        assert "启动器" in win.lbl_log_dir_status.text()
        monkeypatch.setattr(mw_mod, "default_eve_chatlog_dir", lambda: str(good_dir))
        win._auto_detect_log_dir()
        app.processEvents()

        assert Path(win.edit_log_dir.text().strip()) == good_dir
        assert "✓ 目录有效" in win.lbl_log_dir_status.text()
    finally:
        win.close()
        controller.shutdown()
