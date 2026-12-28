"""Every page follows the active theme live, and body / hint text stays readable (WCAG 4.5:1)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QLabel

from eve_sentinel.config import AppConfig
from eve_sentinel.core.controller import SentinelController
from eve_sentinel.models import AlertSeverity
from eve_sentinel.ui.main_window import MainWindow
from eve_sentinel.ui.starmap_widget import SEVERITY_COLORS
from eve_sentinel.ui.styles import (
    THEME_PRESETS,
    TONE_KEYS,
    contrast_ratio,
    ensure_contrast,
    get_theme_palette,
    set_tone,
)

MIN_CONTRAST = 4.5
SURFACES = (
    "bg", "pane_bg", "card_bg", "input_bg", "tab_tray_bg",
    "table_alt", "header_bg", "btn_bg", "accent_bg", "btn_hover",
)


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
    window.show()
    app.processEvents()
    yield window
    window._really_quit = True
    window.close()
    controller.shutdown()


def _switch(win: MainWindow, theme: str) -> None:
    win.combo_ui_theme.setCurrentIndex(win.combo_ui_theme.findData(theme))
    QApplication.processEvents()


def _text_color(label: QLabel) -> str:
    label.ensurePolished()
    return label.palette().color(label.foregroundRole()).name()


@pytest.mark.parametrize("theme", THEME_PRESETS)
def test_palette_text_is_readable(theme: str) -> None:
    pal = get_theme_palette(theme)
    for key in ("text", "text_bright", *TONE_KEYS.values()):
        for surface in SURFACES:
            ratio = contrast_ratio(str(pal[key]), str(pal[surface]))
            assert ratio >= MIN_CONTRAST, f"{key} on {surface}: {ratio:.2f}"
    for key in ("badge_run", "badge_paused", "alert_critical", "alert_high", "alert_medium", "alert_info"):
        colors = pal[key]
        assert contrast_ratio(colors[1], colors[0]) >= MIN_CONTRAST, key
    for name in ("danger", "success", "guard"):
        assert contrast_ratio(str(pal[f"{name}_fg"]), str(pal[f"{name}_bg"])) >= MIN_CONTRAST, name
    primary_fg = str(pal.get("primary_fg") or "#ffffff")
    for bg in ("accent_strong", "accent_hover"):
        assert contrast_ratio(primary_fg, str(pal[bg])) >= MIN_CONTRAST, bg


def test_every_label_follows_live_theme_switch(win: MainWindow) -> None:
    # The badge and paused banner paint their own background, covered by the palette test above
    own_bg = {win.lbl_run_badge, win.lbl_paused_banner}
    for theme in THEME_PRESETS:
        _switch(win, theme)
        pal = get_theme_palette(theme)
        for label in win.findChildren(QLabel):
            if label in own_bg:
                continue
            color, tone = _text_color(label), label.property("tone")
            if tone:
                assert color == str(pal[TONE_KEYS[tone]]), f"{theme}: {label.text()[:30]}"
            for surface in ("bg", "pane_bg", "card_bg", "input_bg"):
                assert contrast_ratio(color, str(pal[surface])) >= MIN_CONTRAST, (
                    f"{theme}: {label.text()[:30]!r} {color} on {surface}"
                )
        assert _text_color(win.lbl_run_badge) == pal["badge_paused"][1]


def test_runtime_status_colors_survive_theme_switch(win: MainWindow) -> None:
    label = win.lbl_notify_receipt
    for tone in ("success", "warning", "danger", "info", "muted"):
        set_tone(label, tone)
        for theme in ("dawn_light", "obsidian_white"):
            _switch(win, theme)
            assert _text_color(label) == str(get_theme_palette(theme)[TONE_KEYS[tone]])
    with pytest.raises(ValueError):
        set_tone(label, "pink")


def test_starmap_hud_text_is_readable(win: MainWindow) -> None:
    # Tone names, threat severities, and arbitrary hex values passed by mods
    colors = [*TONE_KEYS, *SEVERITY_COLORS.values(), "#38bdf8", "#a78bfa", "#ffffff", "#000000"]
    for theme in THEME_PRESETS:
        _switch(win, theme)
        r, g, b, _ = get_theme_palette(theme)["map_hud_bg"]
        hud_bg = QColor(r, g, b).name()
        for color in colors:
            shown = win.starmap_view._adapt_hud_color(color)
            assert contrast_ratio(shown, hud_bg) >= MIN_CONTRAST, f"{theme}: {color} -> {shown}"


def test_alert_rows_recolor_on_theme_switch(win: MainWindow) -> None:
    win._controller.trigger_simulated_alert(critical=True)
    QApplication.processEvents()
    assert win.alert_table.rowCount() >= 1
    severity = win.alert_table.item(0, 0).data(256).severity
    assert severity in AlertSeverity
    for theme in ("dawn_light", "caldari_blue"):
        _switch(win, theme)
        bg, fg = get_theme_palette(theme)[f"alert_{severity.name.lower()}"]
        item = win.alert_table.item(0, 0)
        assert (item.background().color().name(), item.foreground().color().name()) == (bg, fg)


def test_ensure_contrast_keeps_readable_colors_untouched() -> None:
    assert ensure_contrast("#4ade80", "#0b0c10") == "#4ade80"
    assert contrast_ratio(ensure_contrast("#4ade80", "#ffffff"), "#ffffff") >= MIN_CONTRAST
