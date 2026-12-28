"""One save button, an accurate unsaved hint, and no code path that saves edits behind the user's back."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QGroupBox, QMessageBox, QPushButton

from eve_sentinel.config import AppConfig, load_config, save_config
from eve_sentinel.core import audio as audio_mod
from eve_sentinel.core.updater import AnnouncementFeed
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.ui.main_window import MainWindow


@pytest.fixture
def make_win(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    opened: list[MainWindow] = []

    def _make(**overrides) -> MainWindow:
        path = tmp_path / "config.json"
        cfg = AppConfig(
            log_dir=str(tmp_path), auto_start_monitoring=False, onboarding_completed=True
        )
        for key, value in overrides.items():
            setattr(cfg, key, value)
        cfg.audio.enabled = False
        save_config(cfg, path=path)
        controller = SentinelController(
            config=load_config(path),
            config_path=path,
            mods_dir=tmp_path / "mods",
            mod_configs_dir=tmp_path / "mod_configs",
        )
        window = MainWindow(controller)
        opened.append(window)
        window.show()
        app.processEvents()
        return window

    yield _make
    for window in opened:
        window._really_quit = True
        window.close()
        window._controller.shutdown()


@pytest.fixture
def win(make_win) -> MainWindow:
    return make_win()


def _dirty(win: MainWindow) -> bool:
    return not win.lbl_unsaved.isHidden()


def _on_disk(win: MainWindow) -> dict:
    return json.loads(win._controller._config_path.read_text(encoding="utf-8"))


# --- unsaved hint -----------------------------------------------------------------------------


def test_opening_the_window_is_never_dirty(make_win) -> None:
    assert not _dirty(make_win())
    # Hand-edited / legacy values the widgets cannot represent get clamped, not reported as edits
    legacy = make_win(
        ui_font_size=18,
        ui_font_family="Some Removed Font",
        default_region_id=1,
        vision_interval_ms=200,
        intel_channels=["Zeta Intel", "alpha"],
        update_repo="someone/fork",
    )
    assert legacy.spin_ui_font_size.value() == 16
    assert not _dirty(legacy)
    legacy._scan_channels_to_list()
    assert not _dirty(legacy)


EDITS = {
    "general": lambda w, on: w.chk_min_tray.setChecked(on),
    "general-theme": lambda w, on: w.combo_ui_theme.setCurrentIndex(4 if on else 0),
    "general-lang": lambda w, on: w.combo_name_lang.setCurrentIndex(int(on)),
    "general-zoom": lambda w, on: w.spin_def_zoom.setValue(3.0 if on else 1.85),
    "intel": lambda w, on: w.spin_jumps_high.setValue(9 if on else 3),
    "intel-text": lambda w, on: w.edit_whitelist.setPlainText("Someone" if on else ""),
    "intel-channel": lambda w, on: w.channel_list.item(0).setCheckState(
        Qt.CheckState.Unchecked if on else Qt.CheckState.Checked
    ),
    "audio": lambda w, on: w.spin_tts_rate.setValue(5 if on else 1),
    "notifiers": lambda w, on: w.notifiers_tab.bark_key.setText("key" if on else ""),
    "notifiers-combo": lambda w, on: w.notifiers_tab.dc_min.setCurrentIndex(0 if on else 1),
}


@pytest.mark.parametrize("edit", EDITS.values(), ids=EDITS)
def test_hint_follows_edit_revert_and_save(make_win, edit) -> None:
    win = make_win(intel_channels=["Alpha Intel"])
    edit(win, True)
    assert _dirty(win)
    edit(win, False)
    assert not _dirty(win)
    edit(win, True)
    before = _on_disk(win)
    win.btn_save_all.click()
    assert not _dirty(win)
    assert _on_disk(win) != before
    edit(win, False)
    assert _dirty(win)


def test_failed_save_keeps_hint_and_explains(win, monkeypatch) -> None:
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, text, *a: shown.append(text))
    running = win._controller.config
    before = _on_disk(win)

    def _fail(*_a, **_k):
        raise PermissionError("disk is read-only")

    with monkeypatch.context() as m:
        m.setattr("eve_sentinel.core.controller.save_config", _fail)
        win.chk_min_tray.setChecked(True)
        win.btn_save_all.click()
    assert _dirty(win)
    assert len(shown) == 1 and "disk is read-only" in shown[0]
    assert "disk is read-only" in win.lbl_unsaved.toolTip()
    assert win._controller.config is running and _on_disk(win) == before

    win.btn_save_all.click()
    assert not _dirty(win) and win.lbl_unsaved.toolTip() == ""
    assert _on_disk(win)["minimize_to_tray"] is True


# --- actions that persist only their own field ------------------------------------------------


def _feed() -> AnnouncementFeed:
    return AnnouncementFeed(ok=True, repo="o/r", releases=[], fingerprint="feed-1")


AUTO_SAVES = {
    "zones": (lambda w: w.vision_tab._add_zone(), "local_zones"),
    "language": (lambda w: w._toggle_system_name_lang(), "system_name_lang"),
    "skip-version": (lambda w: w._skip_update_version("9.9.9"), "skipped_update_version"),
    "announcement": (lambda w: w._mark_announcement_read(_feed()), "last_read_announcement_id"),
}


@pytest.mark.parametrize("action,key", AUTO_SAVES.values(), ids=AUTO_SAVES)
def test_auto_saved_action_writes_only_its_own_field(win, action, key) -> None:
    before = _on_disk(win)
    action(win)
    assert not _dirty(win)  # nothing pending: the action itself is already on disk

    win.chk_min_tray.setChecked(True)
    win.notifiers_tab.bark_key.setText("pending")
    win.spin_tts_rate.setValue(7)
    action(win)
    after = _on_disk(win)
    assert {k for k in after if after[k] != before[k]} <= {key}
    assert _dirty(win)
    assert win.chk_min_tray.isChecked() and win.notifiers_tab.bark_key.text() == "pending"

    win.btn_save_all.click()
    saved = _on_disk(win)
    assert saved["minimize_to_tray"] is True and saved["audio"]["tts_rate"] == 7
    assert saved[key] == after[key]
    assert not _dirty(win)


def test_auto_save_failure_still_applies_and_is_reported(win, monkeypatch) -> None:
    def _fail(*_a, **_k):
        raise PermissionError("locked")

    monkeypatch.setattr("eve_sentinel.core.controller.save_config", _fail)
    win.vision_tab._add_zone()
    assert len(win._controller.config.local_zones) == 1
    assert "locked" in win.statusBar().currentMessage()
    # The language is covered by the save button too, so it stays visibly pending
    win._toggle_system_name_lang()
    assert _dirty(win)


def test_wizard_result_reaches_main_window_and_keeps_other_edits(make_win) -> None:
    win = make_win(intel_channels=["Old Intel"])
    win.chk_min_tray.setChecked(True)
    updated = AppConfig.from_dict(win._controller.config.to_dict())
    updated.intel_channels = ["New Intel"]
    updated.alert_jumps_high = 5
    updated.notifiers.ntfy.topic = "my-topic"
    win._controller.apply_config(updated, save=True)
    win._sync_ui_after_onboarding()
    assert win._get_checked_channels() == ["New Intel"]
    assert _dirty(win)  # only the pre-existing edit
    win.chk_min_tray.setChecked(False)
    assert not _dirty(win)
    win.btn_save_all.click()
    saved = _on_disk(win)
    assert saved["intel_channels"] == ["New Intel"] and saved["alert_jumps_high"] == 5
    assert saved["notifiers"]["ntfy"]["topic"] == "my-topic"


# --- sound test -------------------------------------------------------------------------------


@pytest.fixture
def played(win, monkeypatch) -> list[tuple]:
    """Record what would be played / spoken; nothing reaches the sound device."""
    calls: list[tuple] = []
    audio = win._controller.audio
    monkeypatch.setattr(
        audio, "play_sound", lambda severity, config=None: calls.append(("sound", config))
    )
    monkeypatch.setattr(
        audio, "speak", lambda text, urgent=False, config=None: calls.append(("tts", config))
    )
    return calls


def test_sound_test_uses_shown_values_without_saving(win, played) -> None:
    before, running = _on_disk(win), win._controller.config
    win.chk_audio_en.setChecked(True)
    win.spin_tts_rate.setValue(6)
    win.edit_high_wav.setText("C:/x.wav")
    win._test_audio_live()
    assert [kind for kind, _ in played] == ["sound", "tts"]
    for _, cfg in played:
        assert (cfg.tts_rate, cfg.custom_high_wav) == (6, "C:/x.wav")
    assert _on_disk(win) == before
    assert win._controller.config is running and win._controller.audio._config is running.audio
    assert running.audio.tts_rate == 1
    assert _dirty(win)


def test_sound_test_respects_switches_and_mute(win, played) -> None:
    win._test_audio_live()  # sound reminders are off
    assert played == [] and "已关闭" in win.statusBar().currentMessage()
    win.chk_audio_en.setChecked(True)
    win.chk_tts_en.setChecked(False)
    win._test_audio_live()
    assert [kind for kind, _ in played] == ["sound"]
    win.btn_mute.setChecked(True)
    win._test_audio_live()
    assert len(played) == 1 and "静音" in win.statusBar().currentMessage()


def test_wizard_sound_test_uses_running_config(win, played) -> None:
    win._open_onboarding_wizard(manual=True)
    win._wizard_overlay.btn_test_audio.click()
    win._wizard_overlay.close_overlay()
    assert played == [("sound", None), ("tts", None)]


def test_tts_worker_applies_per_item_settings(monkeypatch) -> None:
    import sys
    import types

    spoken: list[tuple[int, int]] = []
    done = audio_mod.threading.Event()

    class _Voice:
        Rate = Volume = 0

        def Speak(self, _text, _flags) -> None:
            spoken.append((self.Rate, self.Volume))
            if len(spoken) == 2:
                done.set()

    com = types.ModuleType("pythoncom")
    com.CoInitialize = com.CoUninitialize = lambda: None
    client = types.ModuleType("win32com.client")
    client.Dispatch = lambda _name: _Voice()
    pkg = types.ModuleType("win32com")
    pkg.client = client
    for name, mod in (("pythoncom", com), ("win32com", pkg), ("win32com.client", client)):
        monkeypatch.setitem(sys.modules, name, mod)

    live = audio_mod.AudioConfig(tts_rate=1, tts_volume=90)
    manager = audio_mod.AudioManager(live)
    manager.speak("a", config=audio_mod.AudioConfig(tts_rate=6, tts_volume=30))
    manager.speak("b")
    manager.start()
    try:
        assert done.wait(5)
    finally:
        manager.stop()
    assert spoken == [(6, 30), (1, 90)]


# --- general settings page --------------------------------------------------------------------

GENERAL_KEYS = {
    "ui_theme": "dawn_light", "ui_font_family": "DengXian", "code_font_family": "Consolas",
    "ui_font_size": 15, "system_name_lang": "en",
    "minimize_to_tray": True, "auto_start_monitoring": False, "default_guard_mode": True,
    "show_tray_toast": False, "pause_reminder_enabled": True,
    "default_map_mode": "local", "default_region_id": 10000002, "default_map_zoom": 2.5,
    "default_map_jump_range": 9, "threat_ttl_minutes": 20, "show_hud_status": False,
    "show_hud_threats": True,
    "default_capture_mode": "window", "default_self_neutral_offset": 3, "default_confirm_frames": 5,
    "auto_check_updates": False, "update_repo": "someone/fork",
}


def test_reset_restores_every_general_setting_without_saving(make_win) -> None:
    assert len(GENERAL_KEYS) == 22
    defaults = AppConfig().to_dict()
    assert all(defaults[k] != v for k, v in GENERAL_KEYS.items())
    win = make_win(**GENERAL_KEYS, pause_reminder_minutes=8)
    before = _on_disk(win)
    shown = win._collect_full_config().to_dict()
    assert {k: shown[k] for k in GENERAL_KEYS} == GENERAL_KEYS

    win._reset_general_defaults()
    shown = win._collect_full_config().to_dict()
    assert {k: shown[k] for k in GENERAL_KEYS} == {k: defaults[k] for k in GENERAL_KEYS}
    assert shown["pause_reminder_minutes"] == 8
    assert _on_disk(win) == before and _dirty(win)


def test_page_has_five_groups_and_one_save_button(win) -> None:
    page = win.general_settings_tab
    titles = [box.title() for box in page.findChildren(QGroupBox)]
    assert [t.split("（")[0] for t in titles] == [
        "外观", "启动与后台提醒", "星图", "监控默认值", "更新",
    ]
    # The Mod center has its own button for per-Mod files, which are not part of config.json
    saves = [
        b for b in win.findChildren(QPushButton)
        if "保存" in b.text() and b is not win.mods_tab.btn_save_mod_cfg
    ]
    assert saves == [win.btn_save_all]


def test_hint_fits_the_top_bar_at_minimum_width(win) -> None:
    win.resize(win.minimumSize())
    win.btn_mute.setChecked(True)
    win.btn_guard.setChecked(True)
    QApplication.processEvents()
    buttons = (win.btn_toggle_run, win.btn_mute, win.btn_guard, win.btn_save_all, win.btn_more)
    anchored = [b.geometry() for b in buttons[-2:]]
    win.chk_min_tray.setChecked(True)
    QApplication.processEvents()
    assert _dirty(win)
    assert [b.geometry() for b in buttons[-2:]] == anchored
    assert win.width() == win.minimumWidth()
    for widget in (win.lbl_run_badge, win.lbl_unsaved, *buttons):
        assert widget.width() >= widget.sizeHint().width()
    assert win.lbl_unsaved.geometry().right() < win.btn_save_all.geometry().left()
