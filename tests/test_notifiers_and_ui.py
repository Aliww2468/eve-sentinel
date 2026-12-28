"""Tests for all 8 notification providers and offscreen PySide6 GUI smoke test."""

from __future__ import annotations

import json
import os

import httpx

from eve_sentinel.config import (
    AppConfig,
    BarkConfig,
    DingTalkConfig,
    DiscordConfig,
    FeishuConfig,
    PushPlusConfig,
    QQOneBotConfig,
    TelegramConfig,
    WeComConfig,
)
from eve_sentinel.models import AlertEvent, AlertSeverity, AlertSource
from eve_sentinel.notifiers.providers import (
    send_bark,
    send_dingtalk,
    send_discord,
    send_feishu,
    send_pushplus,
    send_qq_onebot,
    send_telegram,
    send_wecom,
)


def _sample_event(sev: AlertSeverity = AlertSeverity.CRITICAL) -> AlertEvent:
    return AlertEvent(
        severity=sev,
        source=AlertSource.LOCAL_VISION,
        title="[本地视觉] 主号本地：白名中立 1 人",
        message="当前星系：TDP-T3\n标题人数：2",
        system_name="TDP-T3",
        jumps=0,
    )


def test_all_eight_notification_providers_payloads() -> None:
    captured: list[tuple[str, dict, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), dict(request.headers), body))
        url = str(request.url)
        if "day.app" in url or "pushplus" in url:
            return httpx.Response(200, json={"code": 200, "message": "success"})
        if "telegram" in url:
            return httpx.Response(200, json={"ok": True})
        if "feishu" in url:
            return httpx.Response(200, json={"code": 0})
        if "dingtalk" in url or "weixin" in url:
            return httpx.Response(200, json={"errcode": 0})
        if "send_private_msg" in url or "send_group_msg" in url:
            return httpx.Response(200, json={"status": "ok", "retcode": 0})
        return httpx.Response(204)

    transport = httpx.MockTransport(handler)
    ev = _sample_event(AlertSeverity.CRITICAL)

    with httpx.Client(transport=transport) as client:
        r_bark = send_bark(BarkConfig(enabled=True, device_key="TESTKEY"), ev, client)
        assert r_bark.ok

        r_dc = send_discord(
            DiscordConfig(enabled=True, webhook_url="https://discord.com/api/webhooks/1/abc", mention="@here"),
            ev,
            client,
        )
        assert r_dc.ok

        r_tg = send_telegram(
            TelegramConfig(enabled=True, bot_token="123:tok", chat_id="999"),
            ev,
            client,
        )
        assert r_tg.ok

        r_pp = send_pushplus(PushPlusConfig(enabled=True, token="pptok"), ev, client)
        assert r_pp.ok

        r_fs = send_feishu(
            FeishuConfig(enabled=True, webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/x", secret="mysec"),
            ev,
            client,
        )
        assert r_fs.ok

        r_dt = send_dingtalk(
            DingTalkConfig(enabled=True, webhook_url="https://oapi.dingtalk.com/robot/send?access_token=abc", secret="SEC123"),
            ev,
            client,
        )
        assert r_dt.ok

        r_wc = send_wecom(
            WeComConfig(enabled=True, webhook_url="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"),
            ev,
            client,
        )
        assert r_wc.ok

        r_qq = send_qq_onebot(
            QQOneBotConfig(
                enabled=True,
                api_base="http://127.0.0.1:3001",
                access_token="tok",
                target_type="private",
                target_id="123456",
            ),
            ev,
            client,
        )
        assert r_qq.ok

    assert len(captured) == 8
    # Verify Bark used critical level & volume
    assert captured[0][2]["level"] == "critical"
    assert captured[0][2]["volume"] == 10
    # Verify Feishu included HMAC signature
    assert "sign" in captured[4][2] and "timestamp" in captured[4][2]
    # Verify DingTalk appended timestamp & sign query params
    assert "timestamp=" in captured[5][0] and "sign=" in captured[5][0]
    # Verify QQ OneBot sent bearer auth header
    assert captured[7][1].get("authorization") == "Bearer tok"


def test_gui_offscreen_smoke(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig(log_dir=str(tmp_path))
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=tmp_path / "config.json")
    win = MainWindow(controller)
    try:
        assert win.tabs.count() == 6
        assert controller.config.minimize_to_tray is False
        assert win.chk_min_tray.isChecked() is False
        assert win.starmap_view._hud_threats_expanded is False
        win.act_hide_hud.setChecked(True)
        assert win.starmap_view._hud_hidden_all is True
        win.act_hide_hud.setChecked(False)
        assert win.starmap_view._hud_hidden_all is False
        # Simulate an alert through controller into table
        controller.trigger_simulated_alert(critical=False)
        app.processEvents()
        assert win.alert_table.rowCount() >= 1
    finally:
        win.close()
        assert not controller.is_running
        controller.shutdown()


def test_tactical_starmap_threats_routes_and_render(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from datetime import datetime

    from PySide6.QtWidgets import QApplication
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.models import CharacterLocation
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig(log_dir=str(tmp_path))
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=tmp_path / "config.json")
    win = MainWindow(controller)
    try:
        sm = controller.starmap
        tdp, ojt = sm.resolve_name("TDP-T3"), sm.resolve_name("OJT-J3")
        assert sm.shortest_path(tdp.system_id, ojt.system_id) == [tdp.system_id, ojt.system_id]
        assert sm.search_systems("吉他")[0].name == "Jita"

        loc = CharacterLocation("MainPilot", "1001", "TDP-T3", datetime.now())
        controller.alert_engine.record_location(loc, is_initial=True)
        controller.locations_updated.emit([loc])
        app.processEvents()

        view = win.starmap_view
        assert view.own_system_ids() == [tdp.system_id]
        assert tdp.system_id in view._world_pos

        # Simulated intel picks a real system exactly 2 jumps away and draws a 3-node route
        controller.trigger_simulated_alert(critical=False)
        app.processEvents()
        threats = view.active_threats()
        assert len(threats) == 1
        assert threats[0].jumps == 2 and len(threats[0].route) == 3
        assert threats[0].ships == ["短剑级"] and threats[0].count == 3

        # Clear message turns marker into cleared state (no longer active)
        from eve_sentinel.models import AlertEvent, AlertSeverity, AlertSource
        view.add_alert(AlertEvent(
            severity=AlertSeverity.INFO, source=AlertSource.INTEL_LOG, title="clr",
            message="", system_name=threats[0].system_name, is_clear=True,
        ))
        assert view.active_threats() == []

        # Critical local alert + active 2-jump intel route + selected system card, then offscreen render
        assert len(sm.list_layout_regions()) >= 60
        assert view.mode == "smt"
        controller.trigger_simulated_alert(critical=False)
        controller.trigger_simulated_alert(critical=True)
        assert view.focus_system("Jita") and view._manual_focus_id is not None
        assert view.active_region_id == sm.resolve_name("Jita").region_id
        view.focus_self()
        assert view.active_region_id == tdp.region_id
        view._selected_id = ojt.system_id
        win.resize(1280, 820)
        win.show()
        app.processEvents()
        # Verify focus_self truly centers own system (TDP-T3) in the viewport, not region midpoint
        tdp_sp = view._screen_pos(tdp.system_id)
        map_center = view._map_rect().center()
        assert tdp_sp is not None
        assert abs(tdp_sp.x() - map_center.x()) < 2.0
        assert abs(tdp_sp.y() - map_center.y()) < 2.0
        assert view._zoom >= 1.5
        pix = win.grab()
        assert not pix.isNull() and pix.width() > 0
        out = os.environ.get("EVE_SENTINEL_SCREENSHOT")
        if out:
            pix.save(out)

        # Verify switching to original local mode and back works cleanly
        win._switch_map_mode("local")
        app.processEvents()
        assert view.mode == "local"
        assert not win.combo_region.isVisible()
        assert win.spin_map_range.isVisible()
        win._switch_map_mode("smt")
        app.processEvents()
        assert view.mode == "smt"
        assert win.combo_region.isVisible()
        # Verify multi-character focus selector switches regions & centers on chosen pilot
        from datetime import timedelta
        now = datetime.now()
        jita = sm.resolve_name("Jita")
        loc_main = CharacterLocation("MainPilot", "1001", "TDP-T3", now - timedelta(seconds=30))
        loc_alt = CharacterLocation("alww2444", "1002", "Jita", now)
        controller.locations_updated.emit([loc_main, loc_alt])
        app.processEvents()
        # Auto-follow picks most recently updated character (alww2444 @ Jita -> The Forge)
        assert view.active_region_id == jita.region_id
        # Switch explicitly via toolbar combo to MainPilot @ TDP-T3 -> switches back to Perrigen Falls
        idx_main = win.combo_focus_char.findData("MainPilot")
        assert idx_main > 0
        win.combo_focus_char.setCurrentIndex(idx_main)
        app.processEvents()
        assert view.active_region_id == tdp.region_id
        assert view.primary_system_id() == tdp.system_id
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_guard_mode_gates_mobile_push_notifications(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg = AppConfig(log_dir=str(tmp_path))
    cfg.audio.enabled = False
    cfg.notifiers.bark = BarkConfig(enabled=True, device_key="TESTKEY")
    controller = SentinelController(config=cfg, config_path=tmp_path / "config.json")

    dispatched: list[AlertEvent] = []
    controller.dispatcher.dispatch = dispatched.append  # type: ignore[method-assign]

    win = MainWindow(controller)
    try:
        # Default: guard mode is OFF (at computer) -> desktop UI receives alert, mobile push is blocked
        assert controller.is_guard_mode is False
        assert win.btn_guard.isChecked() is False
        controller.trigger_simulated_alert(critical=True)
        app.processEvents()
        assert win.alert_table.rowCount() == 1
        assert len(dispatched) == 0

        # Toggle guard mode ON via console button -> mobile push is now allowed
        win.btn_guard.setChecked(True)
        app.processEvents()
        assert controller.is_guard_mode is True
        assert win.act_tray_guard.isChecked() is True
        assert win.btn_guard.property("accent") == "guard"

        controller.trigger_simulated_alert(critical=False)
        app.processEvents()
        assert win.alert_table.rowCount() == 2
        assert len(dispatched) == 1

        out = os.environ.get("EVE_SENTINEL_GUARD_SCREENSHOT")
        if out:
            win.resize(1280, 820)
            win.show()
            app.processEvents()
            win.grab().save(out)

        # Toggle guard mode OFF again -> blocks mobile push again
        win.btn_guard.setChecked(False)
        app.processEvents()
        assert controller.is_guard_mode is False
        controller.trigger_simulated_alert(critical=True)
        app.processEvents()
        assert len(dispatched) == 1
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_window_capture_mode_switching_and_crop(tmp_path, monkeypatch) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import cv2
    import numpy as np
    from PySide6.QtWidgets import QApplication

    import eve_sentinel.core.local_vision as lv_mod
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.core.window_capture import (
        WindowInfo,
        crop_window_region,
        extract_eve_character_from_title,
    )
    from eve_sentinel.models import LocalWatchZone, RectRegion
    from eve_sentinel.ui.main_window import MainWindow

    # 1. Config persistence & helper checks
    z_legacy = LocalWatchZone.from_dict({"name": "OldZone"})
    assert z_legacy.capture_mode == "desktop" and z_legacy.window_title == ""

    z_win = LocalWatchZone(
        name="主号窗口",
        capture_mode="window",
        window_title="EVE - MainPilot",
        member_list_region=RectRegion(left=40, top=60, width=180, height=80),
    )
    z_round = LocalWatchZone.from_dict(z_win.to_dict())
    assert z_round.capture_mode == "window" and z_round.window_title == "EVE - MainPilot"
    assert extract_eve_character_from_title("EVE - MainPilot") == "MainPilot"

    # 2. Synthetic window frame -> window-relative crop -> LocalVisionMonitor analysis
    win_img = np.full((240, 320, 3), (18, 16, 15), dtype=np.uint8)
    # Put 1 friendly + 1 red hostile inside (40..220, 60..140)
    cv2.rectangle(win_img, (48, 72), (58, 82), (220, 120, 20), -1)
    cv2.putText(win_img, "Ally", (66, 82), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)
    cv2.rectangle(win_img, (48, 102), (58, 112), (25, 25, 225), -1)
    cv2.putText(win_img, "Hostile", (66, 112), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (215, 215, 215), 1)

    cropped = crop_window_region(win_img, z_win.member_list_region)
    assert cropped is not None and cropped.shape == (80, 180, 3)

    monkeypatch.setattr(
        lv_mod,
        "find_window_by_title",
        lambda title, fallback_char="": WindowInfo(hwnd=12345, title="EVE - MainPilot", width=320, height=240),
    )
    def capture_regions(self, hwnd, regions):
        assert hwnd == 12345
        assert regions == [z_win.member_list_region, None]
        return [crop_window_region(win_img, r) if r else None for r in regions], ""

    monkeypatch.setattr(lv_mod.WindowCaptureSession, "capture_regions", capture_regions)

    monitor = lv_mod.LocalVisionMonitor(get_zones=lambda: [z_win], on_snapshot=lambda z, s: None)
    snap, prev_img, _ = monitor.inspect_zone_once(z_win)
    assert snap.error == ""
    assert snap.red_rows == 1 and snap.friendly_rows == 1
    assert prev_img is not None

    # 3. UI switching between desktop & window capture modes
    app = QApplication.instance() or QApplication([])
    cfg = AppConfig(log_dir=str(tmp_path), local_zones=[LocalWatchZone(name="ZoneA")])
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=tmp_path / "config.json")
    win = MainWindow(controller)
    try:
        tab = win.vision_tab
        win.tabs.setCurrentWidget(tab)
        win.show()
        app.processEvents()

        assert tab.combo_capture_mode.currentData() == "desktop"
        assert not tab.window_row_widget.isVisible()

        tab.combo_capture_mode.setCurrentIndex(1)  # switch to window mode
        app.processEvents()
        assert tab.window_row_widget.isVisible()
        tab.edit_char.clear()
        tab.combo_window.setEditText("EVE - MainPilot")
        app.processEvents()
        assert tab.edit_char.text() == "MainPilot"
        zones = tab.get_zones()
        assert zones[0].capture_mode == "window"
        assert zones[0].window_title == "EVE - MainPilot"

        # Switch back to desktop mode
        tab.combo_capture_mode.setCurrentIndex(0)
        app.processEvents()
        assert not tab.window_row_widget.isVisible()
        assert tab.get_zones()[0].capture_mode == "desktop"
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_general_default_settings_tab_persistence_and_effects(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(
        log_dir=str(tmp_path),
        minimize_to_tray=False,
        auto_start_monitoring=False,
        default_guard_mode=True,
        default_map_mode="local",
        default_map_zoom=2.2,
        default_map_jump_range=7,
        threat_ttl_minutes=10,
        default_capture_mode="window",
        default_self_neutral_offset=2,
        default_confirm_frames=4,
    )
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=cfg_file)
    win = MainWindow(controller)
    try:
        # Startup defaults applied cleanly
        assert controller.is_running is False
        assert controller.is_guard_mode is True
        assert win.starmap_view.mode == "local"
        assert win.starmap_view.focus_zoom == 2.2
        assert win.spin_map_range.value() == 7
        assert win.spin_threat_ttl.value() == 10

        # Newly created Local watch zone inherits defaults from General Settings
        win.vision_tab._add_zone()
        zones = win.vision_tab.get_zones()
        assert len(zones) == 1
        assert zones[0].capture_mode == "window"
        assert zones[0].self_neutral_offset == 2
        assert zones[0].confirm_frames == 4

        # Modify in UI, save to isolated tmp config, and verify reload
        win.chk_min_tray.setChecked(True)
        win.spin_def_zoom.setValue(2.5)
        win.combo_ui_theme.setCurrentIndex(win.combo_ui_theme.findData("amarr_gold"))
        win.spin_ui_font_size.setValue(14)
        app.processEvents()
        assert win.starmap_view._ui_theme == "amarr_gold"
        assert win.starmap_view._ui_font_size == 14
        from PySide6.QtGui import QFont
        assert app.font().hintingPreference() == QFont.HintingPreference.PreferNoHinting
        assert bool(app.font().styleStrategy() & QFont.StyleStrategy.PreferAntialias)

        # All 3 obsidian themes apply cleanly
        for obs_key in ("obsidian_white", "obsidian_cyan", "obsidian_gold"):
            idx = win.combo_ui_theme.findData(obs_key)
            assert idx >= 0
            win.combo_ui_theme.setCurrentIndex(idx)
            app.processEvents()
            assert win.starmap_view._ui_theme == obs_key

        # Light theme also applies cleanly and persists
        win.combo_ui_theme.setCurrentIndex(win.combo_ui_theme.findData("dawn_light"))
        app.processEvents()
        assert win.starmap_view._ui_theme == "dawn_light"
        win._save_all_settings()
        reloaded = load_config(path=cfg_file)
        assert reloaded.minimize_to_tray is True
        assert reloaded.default_map_zoom == 2.5
        assert reloaded.ui_theme == "dawn_light"
        assert reloaded.ui_font_size == 14
        assert reloaded.default_capture_mode == "window"

        # Legacy theme names ("glass"/"modern"/"photon") transparently migrate to "obsidian_white"
        legacy_raw = cfg_file.read_text(encoding="utf-8").replace('"dawn_light"', '"glass"')
        cfg_file.write_text(legacy_raw, encoding="utf-8")
        assert load_config(path=cfg_file).ui_theme == "obsidian_white"

        # Reset button restores recommended defaults (minimize_to_tray=False, zoom=1.85, obsidian_white)
        win._reset_general_defaults()
        assert win.chk_min_tray.isChecked() is False
        assert win.spin_def_zoom.value() == 1.85
        assert win.combo_ui_theme.currentData() == "obsidian_white"
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_starmap_idle_timer_and_static_cache() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.core.starmap import StarMap
    from eve_sentinel.ui.starmap_widget import TacticalStarmapWidget

    app = QApplication.instance() or QApplication([])
    sm = StarMap.load()
    view = TacticalStarmapWidget(sm)
    view.set_mode("smt")
    try:
        view.resize(960, 600)
        view.show()
        app.processEvents()

        # When idle with no threats, animation timer must stay stopped (0 FPS)
        assert not view._anim_timer.isActive()

        # First paint populates static SMT layer cache; consecutive paint reuses same pixmap
        view.grab()
        assert view._static_smt_cache is not None
        first_cache = view._static_smt_cache
        view.grab()
        assert view._static_smt_cache is first_cache

        # Adding a fresh threat starts the 30 FPS timer. Hiding releases all pixmaps.
        ev = AlertEvent(
            severity=AlertSeverity.HIGH,
            source=AlertSource.INTEL_LOG,
            title="[TMD Intel] 1跳 · OJT-J3",
            message="OJT-J3 Sabre",
            system_name="OJT-J3",
            jumps=1,
        )
        view.add_alert(ev)
        assert view._anim_timer.isActive()
        assert view._anim_timer.interval() == 33

        view.hide()
        app.processEvents()
        assert not view._anim_timer.isActive()
        assert view._static_smt_cache is None and view._bg_cache is None
        assert view._hud_status_cache is None and view._legend_cache is None

        view.clear_threats()
        view.show()
        app.processEvents()
        assert not view._anim_timer.isActive()
        assert view._static_smt_cache is not None and view._bg_cache is None
    finally:
        view.close()


def test_system_name_chinese_default_and_toggle(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(log_dir=str(tmp_path), auto_start_monitoring=False)
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=cfg_file)

    # Official CCP Chinese translations loaded
    jita = controller.starmap.resolve_name("Jita")
    assert jita is not None
    assert jita.display_name("zh") == "吉他"
    assert jita.display_name("en") == "Jita"
    assert jita.display_region("zh") == "伏尔戈"
    assert jita.display_region("en") == "The Forge"
    assert controller.starmap.resolve_name("吉他") == jita

    win = MainWindow(controller)
    try:
        # Default is Chinese
        assert win.starmap_view.name_lang == "zh"
        assert "中文" in win.act_name_lang.text()
        assert win.combo_name_lang.currentData() == "zh"
        forge_idx = win.combo_region.findData(jita.region_id)
        assert forge_idx >= 0
        assert win.combo_region.itemText(forge_idx) == "伏尔戈"

        # Alert table formats system name in Chinese by default
        ev = AlertEvent(
            severity=AlertSeverity.HIGH,
            source=AlertSource.INTEL_LOG,
            title="[Test] 1跳 · 吉他",
            message="Jita +3",
            system_name="Jita",
            jumps=1,
        )
        win._on_alert_received(ev)
        app.processEvents()
        assert win.alert_table.item(0, 3).text() == "吉他 (1跳)"

        # Click toolbar toggle -> switches to English everywhere and persists
        win.act_name_lang.trigger()
        app.processEvents()
        assert win.starmap_view.name_lang == "en"
        assert "EN" in win.act_name_lang.text()
        assert win.combo_name_lang.currentData() == "en"
        assert win.combo_region.itemText(win.combo_region.findData(jita.region_id)) == "The Forge"
        assert win.alert_table.item(0, 3).text() == "Jita (1跳)"
        assert load_config(path=cfg_file).system_name_lang == "en"

        # Click again -> switches back to Chinese
        win.act_name_lang.trigger()
        app.processEvents()
        assert win.starmap_view.name_lang == "zh"
        assert win.alert_table.item(0, 3).text() == "吉他 (1跳)"
        assert load_config(path=cfg_file).system_name_lang == "zh"
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_notifier_survives_windows_bare_ipv6_no_proxy(monkeypatch) -> None:
    """Regression: Windows Clash/proxy sets NO_PROXY containing bare `::1` which crashed httpx.Client."""
    from eve_sentinel.config import NotifiersConfig
    from eve_sentinel.notifiers.providers import _build_http_client, dispatch_single_provider

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1,::1,[::1]")

    client, using_proxy = _build_http_client(timeout=5.0, use_proxy=True)
    client.close()
    assert using_proxy is True

    # Missing key returns a clean NotifyResult instead of crashing inside httpx.Client()
    ev = AlertEvent(severity=AlertSeverity.HIGH, source=AlertSource.SYSTEM, title="t", message="m")
    res = dispatch_single_provider("bark", NotifiersConfig(bark=BarkConfig(enabled=True, device_key="")), ev)
    assert res.ok is False
    assert "Device Key" in res.detail


def test_ntfy_android_provider_position_and_taskbar_icon(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QGroupBox
    from eve_sentinel.app import _set_windows_app_id
    from eve_sentinel.config import NtfyConfig, load_config, save_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.notifiers.providers import send_ntfy
    from eve_sentinel.ui.main_window import MainWindow, create_sentinel_icon

    # 1. Verify ntfy HTTP payload & auth headers
    captured: list[tuple[str, dict, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((str(request.url), dict(request.headers), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(200, json={"id": "abc"})

    ev = _sample_event(AlertSeverity.CRITICAL)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = send_ntfy(
            NtfyConfig(enabled=True, server_url="https://ntfy.sh", topic="eve-test-room", token="tk_secret", priority_critical=5),
            ev,
            client,
        )
        assert res.ok is True
    assert len(captured) == 1
    url, hdrs, body = captured[0]
    assert url == "https://ntfy.sh"
    assert hdrs.get("authorization") == "Bearer tk_secret"
    assert body["topic"] == "eve-test-room"
    assert body["priority"] == 5
    assert "rotating_light" in body["tags"]

    # 2. Verify Windows AppUserModelID helper + multi-resolution taskbar icon
    _set_windows_app_id()
    app = QApplication.instance() or QApplication([])
    icon = create_sentinel_icon()
    sizes = {(s.width(), s.height()) for s in icon.availableSizes()}
    assert (16, 16) in sizes and (32, 32) in sizes and (48, 48) in sizes and (256, 256) in sizes

    # 3. Verify ntfy card is placed at position #2 (index 1, right below Bark) and persists cleanly
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(log_dir=str(tmp_path), auto_start_monitoring=False)
    cfg.audio.enabled = False
    controller = SentinelController(config=cfg, config_path=cfg_file)
    win = MainWindow(controller)
    try:
        cards = win.notifiers_tab.findChildren(QGroupBox)
        assert len(cards) >= 9
        assert "Bark" in cards[0].title()
        assert "ntfy" in cards[1].title()

        win.notifiers_tab.ntfy_en.setChecked(True)
        win.notifiers_tab.ntfy_topic.setText("my-eve-android")
        win._save_all_settings()
        reloaded = load_config(path=cfg_file)
        assert reloaded.notifiers.ntfy.enabled is True
        assert reloaded.notifiers.ntfy.topic == "my-eve-android"
    finally:
        win._really_quit = True
        win.close()
        controller.shutdown()


def test_github_auto_updater_version_compare_asset_pick_and_dialog(tmp_path, monkeypatch) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import eve_sentinel.core.updater as upd_mod
    from eve_sentinel.core.updater import (
        check_latest_release,
        download_release_asset,
        is_newer_version,
        parse_version_tuple,
    )
    from eve_sentinel.ui.update_dialog import UpdateDialog

    assert parse_version_tuple("v1.2.3") == (1, 2, 3)
    assert is_newer_version("v1.1.0", "1.0.0") is True
    assert is_newer_version("1.0.0", "1.0.0") is False
    assert is_newer_version("0.9.9", "1.0.0") is False

    # Mock GitHub /releases/latest response with Setup EXE asset
    fake_release = {
        "tag_name": "v1.2.0",
        "name": "EVE-Sentinel v1.2.0",
        "body": "- 新增超低功耗模式\n- 优化安卓推送",
        "html_url": "https://github.com/Aliww2468/eve-sentinel/releases/tag/v1.2.0",
        "published_at": "2026-12-18T14:00:00Z",
        "assets": [
            {
                "name": "EVE-Sentinel-Portable.zip",
                "browser_download_url": "https://example.invalid/portable.zip",
                "size": 100000,
            },
            {
                "name": "EVE-Sentinel-Setup-v1.2.0.exe",
                "browser_download_url": "https://example.invalid/EVE-Sentinel-Setup-v1.2.0.exe",
                "size": 52428800,
            },
        ],
    }

    def fake_get_json(url: str, timeout: float = 12.0) -> httpx.Response:
        return httpx.Response(200, json=fake_release)

    monkeypatch.setattr(upd_mod, "_http_get_json_with_fallback", fake_get_json)

    res = check_latest_release("Aliww2468/eve-sentinel", "1.0.0")
    assert res.ok is True
    assert res.has_update is True
    assert res.release is not None
    assert res.release.version == "1.2.0"
    assert res.release.installer_name == "EVE-Sentinel-Setup-v1.2.0.exe"

    # Already on latest version -> has_update=False
    res_same = check_latest_release("Aliww2468/eve-sentinel", "1.2.0")
    assert res_same.ok is True
    assert res_same.has_update is False

    # Download streaming helper writes exact bytes cleanly
    payload_bytes = b"MZ" + b"0123456789" * 100
    monkeypatch.setattr(
        upd_mod,
        "_build_http_client",
        lambda timeout=30.0, use_proxy=True: (
            httpx.Client(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(
                        200, content=payload_bytes, headers={"Content-Length": str(len(payload_bytes))}
                    )
                )
            ),
            False,
        ),
    )
    prog: list[tuple[int, int]] = []
    out_file = download_release_asset(
        "https://example.invalid/EVE-Sentinel-Setup-v1.2.0.exe",
        "test-setup.exe",
        on_progress=lambda dl, tot: prog.append((dl, tot)),
    )
    assert out_file.exists()
    assert out_file.read_bytes() == payload_bytes
    assert prog and prog[-1][0] == len(payload_bytes)
    out_file.unlink(missing_ok=True)

    # UpdateDialog renders cleanly and skip callback fires
    app = QApplication.instance() or QApplication([])
    skipped: list[str] = []
    dlg = UpdateDialog(
        current_version="1.0.0",
        release=res.release,
        on_skip_version=skipped.append,
    )
    try:
        assert "1.2.0" in dlg.windowTitle()
        assert dlg.btn_update.isEnabled() is True
        dlg.btn_skip.click()
        assert skipped == ["1.2.0"]
    finally:
        dlg.close()



def test_github_announcement_feed_cache_unread_badge_and_dialog(monkeypatch, tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import eve_sentinel.core.updater as upd
    from eve_sentinel.config import load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.announcement_dialog import AnnouncementDialog
    from eve_sentinel.ui.main_window import MainWindow

    class _FakeResp:
        def __init__(self, status_code: int, json_data=None, text: str = ""):
            self.status_code = status_code
            self._json = json_data
            self.text = text

        def json(self):
            return self._json

    fake_releases = [
        {
            "tag_name": "v1.1.0",
            "name": "EVE-Sentinel v1.1.0 · Mod扩展与6套主题",
            "body": "### 本次更新\n- 新增 Mod 扩展中心\n- 新增 6 套配色主题",
            "html_url": "https://github.com/owner/repo/releases/tag/v1.1.0",
            "published_at": "2026-12-19T00:10:00Z",
            "assets": [
                {
                    "name": "EVE-Sentinel-Setup-v1.1.0.exe",
                    "browser_download_url": "https://example.invalid/v1.1.0.exe",
                    "size": 1000,
                }
            ],
        },
        {
            "tag_name": "v1.0.0",
            "name": "EVE-Sentinel v1.0.0",
            "body": "首个正式中文安装版",
            "html_url": "https://github.com/owner/repo/releases/tag/v1.0.0",
            "published_at": "2026-12-18T14:30:00Z",
            "assets": [],
        },
    ]

    monkeypatch.setattr(upd, "_http_get_json_with_fallback", lambda url, timeout=10.0: _FakeResp(200, fake_releases))
    monkeypatch.setattr(upd, "_http_get_text_with_fallback", lambda url, timeout=6.0: "# 置顶公告\n欢迎更新！")

    cache_file = tmp_path / "ann_cache.json"
    feed = upd.fetch_announcement_feed("owner/repo", cache_path=cache_file)
    assert feed.ok is True and feed.from_cache is False
    assert len(feed.releases) == 2
    assert feed.releases[0].version == "1.1.0"
    assert "置顶公告" in feed.pinned_markdown
    assert cache_file.exists()

    # Offline fallback returns cached releases seamlessly
    monkeypatch.setattr(upd, "_http_get_json_with_fallback", lambda url, timeout=10.0: (_ for _ in ()).throw(RuntimeError("offline")))
    offline_feed = upd.fetch_announcement_feed("owner/repo", cache_path=cache_file)
    assert offline_feed.from_cache is True
    assert len(offline_feed.releases) == 2

    # MainWindow unread badge lights up and clears when marked read
    app = QApplication.instance() or QApplication([])
    cfg_file = tmp_path / "config.json"
    cfg = AppConfig(log_dir=str(tmp_path), auto_start_monitoring=False, update_repo="owner/repo")
    cfg.audio.enabled = False
    ctrl = SentinelController(config=cfg, config_path=cfg_file, mods_dir=tmp_path / "mods", mod_configs_dir=tmp_path / "mcfg")
    win = MainWindow(ctrl)
    try:
        win._on_announcement_feed_done(feed)
        assert "新" in win.act_announcements.text()
        assert "新" in win.btn_more.text()
        assert win.btn_more.property("accent") == "guard"

        win._mark_announcement_read(feed)
        assert "新" not in win.act_announcements.text()
        assert "新" not in win.btn_more.text()
        assert load_config(path=cfg_file).last_read_announcement_id == feed.fingerprint

        # AnnouncementDialog renders pinned notice + 2 releases, upgrade button visible for newer v1.1.0
        upgraded: list[str] = []
        dlg = AnnouncementDialog(
            repo="owner/repo",
            current_version="1.0.0",
            initial_feed=feed,
            on_request_upgrade=lambda rel: upgraded.append(rel.version),
            parent=win,
        )
        try:
            assert dlg.entry_list.count() == 3  # 1 pinned + 2 releases
            dlg.entry_list.setCurrentRow(1)  # v1.1.0 (newer than 1.0.0)
            app.processEvents()
            assert dlg.btn_upgrade.isVisibleTo(dlg) is True
            dlg.btn_upgrade.click()
            assert upgraded == ["1.1.0"]
        finally:
            dlg.close()
    finally:
        win._really_quit = True
        win.close()
        ctrl.shutdown()



def test_download_release_asset_resumes_after_mid_stream_disconnect(monkeypatch) -> None:
    """Regression: mid-stream peer disconnect resumes via HTTP Range instead of failing from 0."""
    import httpx
    import eve_sentinel.core.updater as upd

    full_payload = b"ABCD" * 2048  # 8192 bytes
    split_at = 3000
    seen_ranges: list[str] = []
    calls = {"n": 0}

    class _FakeStreamResp:
        def __init__(self, status_code: int, headers: dict[str, str], chunks: list[bytes], fail_after: bool):
            self.status_code = status_code
            self.headers = headers
            self._chunks = chunks
            self._fail_after = fail_after

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def iter_bytes(self, chunk_size=65536):
            for c in self._chunks:
                yield c
            if self._fail_after:
                raise httpx.RemoteProtocolError(
                    "peer closed connection without sending complete message body"
                )

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def stream(self, method, url, headers=None):
            calls["n"] += 1
            rng = (headers or {}).get("Range", "")
            seen_ranges.append(rng)
            if calls["n"] == 1:
                return _FakeStreamResp(
                    200,
                    {"Content-Length": str(len(full_payload))},
                    [full_payload[:split_at]],
                    fail_after=True,
                )
            assert rng == f"bytes={split_at}-"
            rem = full_payload[split_at:]
            return _FakeStreamResp(
                206,
                {
                    "Content-Length": str(len(rem)),
                    "Content-Range": f"bytes {split_at}-{len(full_payload) - 1}/{len(full_payload)}",
                },
                [rem],
                fail_after=False,
            )

    monkeypatch.setattr(upd, "_build_http_client", lambda timeout=30.0, use_proxy=True: (_FakeClient(), False))

    statuses: list[str] = []
    dest = upd.download_release_asset(
        "https://example.invalid/EVE-Sentinel-Setup-v1.1.0.exe",
        "resume-test-setup.exe",
        expected_size=len(full_payload),
        on_status=statuses.append,
        retry_delay=0.0,
    )
    try:
        assert calls["n"] == 2
        assert seen_ranges == ["", f"bytes={split_at}-"]
        assert any("断点续传" in s for s in statuses)
        assert dest.exists() and dest.read_bytes() == full_payload
    finally:
        dest.unlink(missing_ok=True)



def test_close_event_quits_loop_single_instance_wakes_and_iss_taskkill(tmp_path) -> None:
    """Regression: closing window with minimize_to_tray=False quits app.exec() (no invisible zombie)."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from pathlib import Path
    import uuid
    from PySide6.QtCore import QTimer
    from PySide6.QtNetwork import QLocalServer
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.app import _start_instance_server, _try_wake_existing_instance
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    prev_quit_last = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)

    cfg = AppConfig(log_dir=str(tmp_path), minimize_to_tray=False, auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mcfg",
    )
    win = MainWindow(ctrl)
    try:
        win.show()
        # Safety fallback timer in case closeEvent fails to quit event loop
        timed_out = {"hit": False}

        def _timeout_fail() -> None:
            timed_out["hit"] = True
            app.quit()

        safety = QTimer()
        safety.setSingleShot(True)
        safety.timeout.connect(_timeout_fail)
        safety.start(2000)

        QTimer.singleShot(50, win.close)
        app.exec()
        safety.stop()
        assert timed_out["hit"] is False
        assert win._shutdown_done is True

        # Single-instance QLocalServer wake test on isolated pipe name
        pipe_name = f"EVE_Sentinel_Test_{uuid.uuid4().hex[:8]}"
        woke = {"count": 0}
        srv = _start_instance_server(lambda: woke.__setitem__("count", woke["count"] + 1), server_name=pipe_name, force=True)
        assert srv is not None
        try:
            assert _try_wake_existing_instance(server_name=pipe_name, force=True) is True
            for _ in range(20):
                app.processEvents()
                if woke["count"] >= 1:
                    break
            assert woke["count"] == 1
        finally:
            srv.close()
            QLocalServer.removeServer(pipe_name)

        # Verify Inno Setup installer kills running/lingering EVE-Sentinel.exe on install/uninstall
        iss_path = Path(__file__).resolve().parent.parent / "packaging" / "installer.iss"
        iss_text = iss_path.read_text(encoding="utf-8-sig")
        assert "taskkill.exe" in iss_text
        assert "EVE-Sentinel.exe" in iss_text
        assert "PrepareToInstall" in iss_text
        assert "InitializeUninstall" in iss_text
    finally:
        app.setQuitOnLastWindowClosed(prev_quit_last)
        ctrl.shutdown()


def test_global_wheel_guard_blocks_combo_and_spinbox() -> None:
    import os
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QSpinBox
    from eve_sentinel.ui.styles import install_wheel_guard

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    flt = install_wheel_guard(app)
    assert install_wheel_guard(app) is flt

    combo = QComboBox()
    combo.addItems(["A", "B", "C"])
    combo.setCurrentIndex(1)
    spin = QSpinBox()
    spin.setRange(0, 100)
    spin.setValue(42)
    dspin = QDoubleSpinBox()
    dspin.setRange(0.0, 10.0)
    dspin.setValue(2.5)

    def _send_wheel(w) -> None:
        ev = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        app.sendEvent(w, ev)

    _send_wheel(combo)
    _send_wheel(spin)
    _send_wheel(dspin)

    assert combo.currentIndex() == 1
    assert spin.value() == 42
    assert dspin.value() == 2.5


def test_paused_monitoring_visual_warnings_and_optional_reminder(tmp_path: Path) -> None:
    import os
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import AppConfig, load_config, save_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    cfg = AppConfig(log_dir=str(tmp_path))
    assert cfg.pause_reminder_enabled is False
    cfg.pause_reminder_enabled = True
    cfg_path = tmp_path / "config.json"
    save_config(cfg, path=cfg_path)
    loaded = load_config(path=cfg_path)
    assert loaded.pause_reminder_enabled is True
    assert loaded.pause_reminder_minutes == 5

    loaded.audio.enabled = False
    ctrl = SentinelController(
        config=loaded,
        config_path=cfg_path,
        mods_dir=tmp_path / "mods",
        mod_configs_dir=tmp_path / "mod_configs",
    )
    win = MainWindow(ctrl)
    try:
        win.resize(1100, 720)
        win._on_running_changed(False)
        app.processEvents()
        assert not win.paused_banner.isHidden()
        assert "【监控已暂停】" in win.windowTitle()
        assert win.starmap_view._running is False
        assert win.chk_pause_reminder.isChecked() is True
        pix = win.starmap_view.grab()
        assert not pix.isNull() and pix.width() > 0

        win._on_running_changed(True)
        app.processEvents()
        assert win.paused_banner.isHidden()
        assert "【监控已暂停】" not in win.windowTitle()
        assert win.starmap_view._running is True
    finally:
        win.close()
        ctrl.shutdown()



def test_movable_tabs_persistence_with_mod_tab_and_reset(tmp_path: Path) -> None:
    import os
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.config import AppConfig, load_config
    from eve_sentinel.core.controller import SentinelController
    from eve_sentinel.ui.main_window import MainWindow

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    mods_dir = tmp_path / "mods"
    mods_dir.mkdir()
    (mods_dir / "order_tab_mod.py").write_text(
        '''
from PySide6.QtWidgets import QLabel
from eve_sentinel.mods import ModContext, SentinelMod

MOD_META = {"id": "order_tab_mod", "name": "顺序测试", "version": "1.0.0"}

class OrderTabMod(SentinelMod):
    def create_tab_widget(self, ctx: ModContext, parent=None):
        return QLabel("mod tab", parent)
''',
        encoding="utf-8",
    )
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(log_dir=str(tmp_path / "Chatlogs"), auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg, config_path=cfg_path, mods_dir=mods_dir, mod_configs_dir=tmp_path / "mc"
    )
    win = MainWindow(ctrl)
    try:
        assert win.tabs.isMovable() is True
        ok, msg = ctrl.set_mod_enabled("order_tab_mod", True)
        assert ok, msg
        app.processEvents()

        # Move mod tab to index 1 and intel tab to index 0
        bar = win.tabs.tabBar()
        mod_idx = win._current_tab_keys().index("mod:order_tab_mod")
        bar.moveTab(mod_idx, 1)
        intel_idx = win._current_tab_keys().index("intel")
        bar.moveTab(intel_idx, 0)
        app.processEvents()

        expected = win._current_tab_keys()
        assert expected[0] == "intel"
        assert expected[1] == "dashboard"
        assert expected[2] == "mod:order_tab_mod"
        # Save full settings must preserve tab_order
        win._save_all_settings()
        reloaded_cfg = load_config(path=cfg_path)
        assert reloaded_cfg.tab_order == expected
    finally:
        win._really_quit = True
        win.close()
        ctrl.shutdown()

    # Reopen MainWindow -> order (including Mod tab) restores automatically
    reloaded_cfg.audio.enabled = False
    ctrl2 = SentinelController(
        config=reloaded_cfg, config_path=cfg_path, mods_dir=mods_dir, mod_configs_dir=tmp_path / "mc"
    )
    win2 = MainWindow(ctrl2)
    try:
        app.processEvents()
        assert win2._current_tab_keys() == expected
        # Reset restores default order
        win2._reset_default_tab_order()
        app.processEvents()
        assert win2._current_tab_keys()[:6] == [
            "dashboard", "vision", "intel", "notifiers", "general", "mods"
        ]
        assert load_config(path=cfg_path).tab_order == []
    finally:
        win2._really_quit = True
        win2.close()
        ctrl2.shutdown()
