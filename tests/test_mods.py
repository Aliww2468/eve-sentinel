"""Comprehensive tests for the EVE-Sentinel Mod SDK, loader, Gamelogs, and Mod Center UI."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import time
import zipfile

import numpy as np

from eve_sentinel.config import AppConfig, load_config
from eve_sentinel.core.chatlog import ChatMessage
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.core.gamelog import GamelogEntry, GamelogWatcher, parse_gamelog_line
from eve_sentinel.models import AlertEvent, AlertSeverity, AlertSource
from eve_sentinel.mods.sdk import ModVisionToolkit


def test_gamelog_parser_and_incremental_watcher(tmp_path) -> None:
    gdir = tmp_path / "Gamelogs"
    gdir.mkdir()
    log_file = gdir / "20260501_120000_90001.txt"
    log_file.write_text(
        "---------------------------------------------------------------\n"
        "  Gamelog\n"
        "  Listener: MainPilot\n"
        "  Session Started: 2026.05.01 12:00:00\n"
        "---------------------------------------------------------------\n"
        "[ 2026.05.01 12:00:05 ] (combat) Old line before start\n",
        encoding="utf-8",
    )

    single = parse_gamelog_line(
        "[ 2026.05.01 12:01:02 ] (combat) <color=0xffcc0000><b>跃迁扰断</b></color> from Guristas",
        "MainPilot",
        "90001",
        str(log_file),
    )
    assert single is not None
    assert single.category == "combat"
    assert single.clean_text == "跃迁扰断 from Guristas"

    received: list[GamelogEntry] = []
    watcher = GamelogWatcher(gdir, on_entry=received.append, poll_interval=0.1, rescan_interval=1.0)
    watcher.start()
    try:
        with log_file.open("a", encoding="utf-8") as f:
            f.write("[ 2026.05.01 12:02:10 ] (bounty) 12,500,000 ISK 赏金入账\n")
        deadline = time.monotonic() + 2.0
        while not received and time.monotonic() < deadline:
            time.sleep(0.05)
        assert len(received) == 1
        assert received[0].category == "bounty"
        assert received[0].character_name == "MainPilot"
        assert "12,500,000 ISK" in received[0].clean_text
    finally:
        watcher.stop()


def test_mod_lifecycle_hooks_timers_isolation_and_zip_import(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    _ = QApplication.instance() or QApplication([])

    mods_dir = tmp_path / "mods"
    cfg_dir = tmp_path / "mod_configs"
    cfg_path = tmp_path / "config.json"
    cfg = AppConfig(log_dir=str(tmp_path / "Chatlogs"), auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg, config_path=cfg_path, mods_dir=mods_dir, mod_configs_dir=cfg_dir
    )
    try:
        # 1. Create a starter folder Mod via template API
        ok, created = ctrl.mod_manager.create_mod_template("demo_mod", "示例测试Mod", "Tester")
        assert ok is True and isinstance(created, Path)
        assert (created / "mod.json").exists() and (created / "main.py").exists()

        # 2. Drop a single-file Mod with alert suppression, timer, HUD, and deliberate error test
        (mods_dir / "interceptor.py").write_text(
            '''
from eve_sentinel.mods import AlertSeverity, ModContext, SentinelMod, SettingField

MOD_META = {"id": "interceptor", "name": "拦截与定时测试", "version": "1.2.0", "author": "QA"}

class InterceptorMod(SentinelMod):
    SETTINGS_SCHEMA = [SettingField("block_word", "屏蔽词", "str", "IGNORE_ME")]

    def on_load(self, ctx: ModContext) -> None:
        self.ticks = 0
        ctx.set_hud_line("tick", "🧩 ticks=0", "#38bdf8")
        ctx.add_timer(120, lambda: self._tick(ctx), only_when_running=False)

    def _tick(self, ctx: ModContext) -> None:
        self.ticks += 1
        ctx.set_hud_line("tick", f"🧩 ticks={self.ticks}", "#38bdf8")

    def on_alert(self, ctx: ModContext, event) -> bool | None:
        blk = str(ctx.get_settings().get("block_word") or "")
        if blk and blk in event.title:
            return False
        if "BOOM_MOD" in event.title:
            raise RuntimeError("simulated mod bug")
        return None

    def on_gamelog(self, ctx: ModContext, entry) -> None:
        if "SCRAM" in entry.clean_text:
            ctx.emit_alert("Mod反跳警报", entry.clean_text, severity=AlertSeverity.CRITICAL, system_name="Jita")
''',
            encoding="utf-8",
        )

        ctrl.mod_manager.discover_mods()
        ok, msg = ctrl.set_mod_enabled("interceptor", True)
        assert ok is True, msg
        assert ctrl.mod_manager.has_gamelog_subscribers() is True
        assert load_config(path=cfg_path).enabled_mods == ["interceptor"]

        # Wait briefly for timer to fire
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            if any("ticks=" in t and "ticks=0" not in t for t, _ in ctrl.mod_manager.get_hud_lines()):
                break
            time.sleep(0.05)
        assert any("ticks=" in t and "ticks=0" not in t for t, _ in ctrl.mod_manager.get_hud_lines())

        # Alert interception + exception isolation + mod-emitted alert
        seen_alerts: list[AlertEvent] = []
        ctrl.alert_received.connect(seen_alerts.append)

        # Suppressed alert should NOT reach alert_received
        ctrl._emit_alert(AlertEvent(AlertSeverity.HIGH, AlertSource.INTEL_LOG, "IGNORE_ME test", "m"))
        assert len(seen_alerts) == 0

        # Crashing Mod callback must be isolated; alert still passes through!
        ctrl._emit_alert(AlertEvent(AlertSeverity.HIGH, AlertSource.INTEL_LOG, "BOOM_MOD test", "m"))
        assert len(seen_alerts) == 1
        assert "RuntimeError" in ctrl.mod_manager.get_mod("interceptor").last_error

        # Gamelog dispatch triggers Mod alert with resolved Jita system
        ctrl.mod_manager.dispatch_gamelog(
            GamelogEntry(datetime.now(), "combat", "SCRAM detected", "SCRAM detected", "Pilot", "1", "")
        )
        assert len(seen_alerts) == 2
        assert seen_alerts[-1].source == AlertSource.MOD
        assert seen_alerts[-1].system_name == "Jita"

        # Disabling cleans up timers, HUD lines, and gamelog subscription
        ctrl.set_mod_enabled("interceptor", False)
        assert ctrl.mod_manager.get_hud_lines() == []
        assert ctrl.mod_manager.has_gamelog_subscribers() is False

        # Safe zip import + path-traversal rejection
        good_zip = tmp_path / "good_mod.zip"
        with zipfile.ZipFile(good_zip, "w") as zf:
            zf.writestr("zipped_sample.py", 'MOD_META={"id":"zipped_sample","name":"Zip示例"}\ndef setup(ctx): pass\n')
        ok_z, _ = ctrl.mod_manager.import_zip(good_zip)
        assert ok_z is True and ctrl.mod_manager.get_mod("zipped_sample") is not None

        evil_zip = tmp_path / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as zf:
            zf.writestr("../escape.py", "print('bad')")
        ok_bad, _ = ctrl.mod_manager.import_zip(evil_zip)
        assert ok_bad is False
    finally:
        ctrl.shutdown()


def test_builtin_example_mods_vision_toolkit_and_mods_tab_ui(tmp_path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from eve_sentinel.ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])

    # Vision toolkit helpers (color_ratio + match_template)
    img = np.zeros((40, 40, 3), dtype=np.uint8)
    img[10:20, 10:20] = (0, 0, 255)  # pure BGR red patch
    ratio = ModVisionToolkit.color_ratio(img, (0, 150, 150), (10, 255, 255))
    assert 0.05 < ratio < 0.08
    img[12:18, 12:18] = (255, 255, 0)  # distinct inner pattern for normalized correlation
    score, loc = ModVisionToolkit.match_template(img, img[10:20, 10:20].copy())
    assert score > 0.99 and loc == (10, 10)

    # Copy bundled official examples + a custom-tab Mod into isolated tmp mods dir
    mods_dir = tmp_path / "mods"
    mods_dir.mkdir()
    proj_mods = Path(__file__).resolve().parent.parent / "mods"
    import shutil
    shutil.copytree(proj_mods / "combat_guard", mods_dir / "combat_guard")
    shutil.copy2(proj_mods / "keyword_watch.py", mods_dir / "keyword_watch.py")
    (mods_dir / "ui_tab_mod.py").write_text(
        '''
from PySide6.QtWidgets import QLabel
from eve_sentinel.mods import ModContext, SentinelMod

MOD_META = {"id": "ui_tab_mod", "name": "独立面板测试", "version": "1.0.0"}

class UITabMod(SentinelMod):
    def create_tab_widget(self, ctx: ModContext, parent=None):
        return QLabel("Mod自定义独立工作区", parent)
''',
        encoding="utf-8",
    )

    cfg = AppConfig(log_dir=str(tmp_path / "Chatlogs"), auto_start_monitoring=False)
    cfg.audio.enabled = False
    ctrl = SentinelController(
        config=cfg,
        config_path=tmp_path / "config.json",
        mods_dir=mods_dir,
        mod_configs_dir=tmp_path / "mod_configs",
    )
    win = MainWindow(ctrl)
    try:
        assert win.mods_tab.mod_list.count() >= 4
        discovered_ids = {m.manifest.id for m in ctrl.mod_manager.list_mods()}
        assert {"combat_guard", "keyword_watch", "bounty_tracker", "ui_tab_mod"}.issubset(discovered_ids)
        base_tab_count = win.tabs.count()

        # Enable combat_guard -> HUD bounty line appears & gamelog triggers alert
        ok, msg = ctrl.set_mod_enabled("combat_guard", True)
        assert ok is True, msg
        app.processEvents()
        assert any("刷怪赏金" in t for t, _ in win.starmap_view._mod_hud_lines)

        ctrl.mod_manager.dispatch_gamelog(
            GamelogEntry(datetime.now(), "bounty", "15,000,000 ISK 赏金", "", "Pilot", "1", "")
        )
        ctrl.mod_manager.dispatch_gamelog(
            GamelogEntry(datetime.now(), "combat", "敌方对你施加跃迁扰频", "", "Pilot", "1", "")
        )
        app.processEvents()
        assert any("15.0M ISK" in t for t, _ in win.starmap_view._mod_hud_lines)
        assert win.alert_table.rowCount() >= 1
        assert win.alert_table.item(0, 2).text() == "Mod扩展"

        # Enable keyword_watch -> chat message triggers Mod alert
        ok2, _ = ctrl.set_mod_enabled("keyword_watch", True)
        assert ok2 is True
        ctrl.mod_manager.dispatch_chat(
            ChatMessage(
                channel_name="Intel",
                listener="MainPilot",
                character_id="1001",
                timestamp_str="2026.05.01 12:00:00",
                speaker="Scout",
                text="发现敌方诱导船",
                file_path="Intel.txt",
            )
        )
        app.processEvents()
        assert "关键词监控" in win.alert_table.item(0, 4).text()

        # Enable custom-tab Mod -> mounts new top-level tab; disabling removes it cleanly
        ok3, _ = ctrl.set_mod_enabled("ui_tab_mod", True)
        assert ok3 is True
        app.processEvents()
        assert win.tabs.count() == base_tab_count + 1
        ctrl.set_mod_enabled("ui_tab_mod", False)
        app.processEvents()
        assert win.tabs.count() == base_tab_count
    finally:
        win._really_quit = True
        win.close()
        ctrl.shutdown()
