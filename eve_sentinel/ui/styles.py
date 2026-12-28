"""Unified soft-modern rounded layout with 6 rich EVE-inspired color themes & smooth font helpers."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
import tempfile

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QComboBox, QSlider, QWidget

LEGACY_THEME_ALIASES: dict[str, str] = {
    "modern": "obsidian_white",
    "glass": "obsidian_white",
    "photon": "obsidian_white",
}

DEFAULT_THEME_KEY = "obsidian_white"

# Unified soft-modern rounded geometry paired with pure obsidian & faction dark palettes
THEME_PRESETS: dict[str, dict[str, object]] = {
    "obsidian_white": {
        "label": "曜石月白（极简黑白微光 · 推荐）",
        "is_light": False,
        "bg": "#08090c",
        "pane_bg": "#0c0d11",
        "card_bg": "#121318",
        "input_bg": "#0a0b0f",
        "tab_tray_bg": "#0d0e13",
        "border": "#22252e",
        "border_soft": "#181a22",
        "btn_bg": "#15171e",
        "btn_hover": "#1f222c",
        "btn_pressed": "#0d0e13",
        "btn_border": "#282c38",
        "accent": "#9aa3b5",
        "accent_strong": "#262b38",
        "accent_hover": "#32394a",
        "accent_soft": "#b8c0cf",
        "accent_bg": "#171a22",
        "primary_fg": "#e8ecf4",
        "primary_border": "#7a8499",
        "check_bg": "#5d677d",
        "check_icon": "#eef1f6",
        "text": "#c4c9d4",
        "text_bright": "#e2e6ef",
        "text_muted": "#858a9a",
        "table_alt": "#0e1015",
        "header_bg": "#111319",
        "map_bg_inner": "#0d0f14",
        "map_bg_outer": "#050608",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#2a2f3c",
        "map_card_bg": "#13151c",
        "map_card_border": "#262a36",
        "map_card_near": "#5a6275",
        "map_card_text": "#c4c9d4",
        "map_hud_bg": (11, 12, 16, 232),
        "map_hud_border": (255, 255, 255, 26),
        "map_self_bg": "#1f2430",
        "map_self_accent": "#aeb7c9",
    },
    "obsidian_cyan": {
        "label": "曜石冰青（极夜雷达微光）",
        "is_light": False,
        "bg": "#08090c",
        "pane_bg": "#0c0d11",
        "card_bg": "#121318",
        "input_bg": "#0a0b0f",
        "tab_tray_bg": "#0d0e13",
        "border": "#22252e",
        "border_soft": "#181a22",
        "btn_bg": "#15171e",
        "btn_hover": "#1f222c",
        "btn_pressed": "#0d0e13",
        "btn_border": "#282c38",
        "accent": "#52b8c9",
        "accent_strong": "#17323b",
        "accent_hover": "#1e424e",
        "accent_soft": "#85c7d4",
        "accent_bg": "#121a20",
        "primary_fg": "#d7f4f8",
        "primary_border": "#489fb0",
        "check_bg": "#2c7c8c",
        "check_icon": "#eef8fa",
        "text": "#c4c9d4",
        "text_bright": "#e2e6ef",
        "text_muted": "#858a9a",
        "table_alt": "#0e1015",
        "header_bg": "#111319",
        "map_bg_inner": "#0d0f14",
        "map_bg_outer": "#050608",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#2a2f3c",
        "map_card_bg": "#13151c",
        "map_card_border": "#262a36",
        "map_card_near": "#3a7f8c",
        "map_card_text": "#c4c9d4",
        "map_hud_bg": (11, 12, 16, 232),
        "map_hud_border": (255, 255, 255, 26),
        "map_self_bg": "#112831",
        "map_self_accent": "#5cc2d1",
    },
    "obsidian_gold": {
        "label": "曜石星辉（黑金仪表微光）",
        "is_light": False,
        "bg": "#08090c",
        "pane_bg": "#0c0d11",
        "card_bg": "#121318",
        "input_bg": "#0a0b0f",
        "tab_tray_bg": "#0d0e13",
        "border": "#22252e",
        "border_soft": "#181a22",
        "btn_bg": "#15171e",
        "btn_hover": "#1f222c",
        "btn_pressed": "#0d0e13",
        "btn_border": "#282c38",
        "accent": "#c29b4a",
        "accent_strong": "#302615",
        "accent_hover": "#3f321c",
        "accent_soft": "#cfb786",
        "accent_bg": "#1c170d",
        "primary_fg": "#f5e8cc",
        "primary_border": "#a8843c",
        "check_bg": "#8c6e32",
        "check_icon": "#f8f1e1",
        "text": "#c4c9d4",
        "text_bright": "#e2e6ef",
        "text_muted": "#858a9a",
        "table_alt": "#0e1015",
        "header_bg": "#111319",
        "map_bg_inner": "#0d0f14",
        "map_bg_outer": "#050608",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#2a2f3c",
        "map_card_bg": "#13151c",
        "map_card_border": "#262a36",
        "map_card_near": "#7d6431",
        "map_card_text": "#c4c9d4",
        "map_hud_bg": (11, 12, 16, 232),
        "map_hud_border": (255, 255, 255, 26),
        "map_self_bg": "#261e10",
        "map_self_accent": "#c9a353",
    },
    "caldari_blue": {
        "label": "深空舰桥蓝",
        "is_light": False,
        "bg": "#080a0e",
        "pane_bg": "#0c0f15",
        "card_bg": "#11151d",
        "input_bg": "#090c11",
        "tab_tray_bg": "#0c0f15",
        "border": "#1e2736",
        "border_soft": "#161d29",
        "btn_bg": "#141923",
        "btn_hover": "#1d2433",
        "btn_pressed": "#0d1118",
        "btn_border": "#283347",
        "accent": "#4aa3d8",
        "accent_strong": "#173145",
        "accent_hover": "#1f425c",
        "accent_soft": "#a8b8cc",
        "accent_bg": "#111c28",
        "primary_fg": "#dfeaf5",
        "primary_border": "#428cb8",
        "check_bg": "#2b6b94",
        "text": "#c4ccd8",
        "text_bright": "#e2e8f0",
        "text_muted": "#828d9e",
        "table_alt": "#0d1118",
        "header_bg": "#111620",
        "map_bg_inner": "#0c1017",
        "map_bg_outer": "#050609",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#2a3344",
        "map_card_bg": "#12161f",
        "map_card_border": "#263042",
        "map_card_near": "#3a7ca6",
        "map_card_text": "#c6cedb",
        "map_hud_bg": (10, 13, 18, 232),
        "map_hud_border": (74, 163, 216, 40),
        "map_self_bg": "#102838",
        "map_self_accent": "#57a9db",
    },
    "amarr_gold": {
        "label": "艾玛鎏金殿堂",
        "is_light": False,
        "bg": "#0b0907",
        "pane_bg": "#100d0a",
        "card_bg": "#16120e",
        "input_bg": "#0d0a08",
        "tab_tray_bg": "#0f0c09",
        "border": "#2d2418",
        "border_soft": "#221b12",
        "btn_bg": "#1a150f",
        "btn_hover": "#251e15",
        "btn_pressed": "#120e0a",
        "btn_border": "#3b2f1f",
        "accent": "#cfa042",
        "accent_strong": "#332612",
        "accent_hover": "#443318",
        "accent_soft": "#cfc2ad",
        "accent_bg": "#1f180d",
        "primary_fg": "#f2e5cb",
        "primary_border": "#a68035",
        "check_bg": "#8c6925",
        "text": "#cfc6b6",
        "text_bright": "#efe6d5",
        "text_muted": "#938672",
        "table_alt": "#120f0b",
        "header_bg": "#16120d",
        "map_bg_inner": "#110e0a",
        "map_bg_outer": "#060504",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#3d3120",
        "map_card_bg": "#17130e",
        "map_card_border": "#362b1b",
        "map_card_near": "#87692e",
        "map_card_text": "#d4cab8",
        "map_hud_bg": (14, 11, 8, 232),
        "map_hud_border": (207, 160, 66, 42),
        "map_self_bg": "#291e0b",
        "map_self_accent": "#cfa042",
    },
    "gallente_emerald": {
        "label": "盖伦特翡翠星云",
        "is_light": False,
        "bg": "#070b0b",
        "pane_bg": "#0b1112",
        "card_bg": "#0f1718",
        "input_bg": "#080d0e",
        "tab_tray_bg": "#0a1011",
        "border": "#192d2f",
        "border_soft": "#132224",
        "btn_bg": "#121d1f",
        "btn_hover": "#18282b",
        "btn_pressed": "#0c1415",
        "btn_border": "#223b3e",
        "accent": "#43ad86",
        "accent_strong": "#123028",
        "accent_hover": "#194035",
        "accent_soft": "#b6d4cc",
        "accent_bg": "#0f201d",
        "primary_fg": "#d7f0e9",
        "primary_border": "#399171",
        "check_bg": "#267358",
        "text": "#c1d6d0",
        "text_bright": "#dff0eb",
        "text_muted": "#77938d",
        "table_alt": "#0c1314",
        "header_bg": "#10191a",
        "map_bg_inner": "#0b1213",
        "map_bg_outer": "#040707",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#213a39",
        "map_card_bg": "#10191a",
        "map_card_border": "#213638",
        "map_card_near": "#307a60",
        "map_card_text": "#c3d9d3",
        "map_hud_bg": (9, 14, 15, 232),
        "map_hud_border": (67, 173, 134, 42),
        "map_self_bg": "#0e2925",
        "map_self_accent": "#4ab890",
    },
    "minmatar_crimson": {
        "label": "米玛塔尔赤铜战舰",
        "is_light": False,
        "bg": "#0b0808",
        "pane_bg": "#110c0c",
        "card_bg": "#171111",
        "input_bg": "#0d0909",
        "tab_tray_bg": "#0f0b0b",
        "border": "#301f1e",
        "border_soft": "#241716",
        "btn_bg": "#1c1413",
        "btn_hover": "#281b1a",
        "btn_pressed": "#130d0c",
        "btn_border": "#402927",
        "accent": "#cc7d43",
        "accent_strong": "#361e14",
        "accent_hover": "#47271a",
        "accent_soft": "#d4bfba",
        "accent_bg": "#241510",
        "primary_fg": "#f2dfd8",
        "primary_border": "#a66435",
        "check_bg": "#874e26",
        "text": "#d4c5c1",
        "text_bright": "#ede2df",
        "text_muted": "#97837f",
        "table_alt": "#130e0e",
        "header_bg": "#181111",
        "map_bg_inner": "#130c0c",
        "map_bg_outer": "#060404",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#3e2926",
        "map_card_bg": "#181111",
        "map_card_border": "#382523",
        "map_card_near": "#8a5630",
        "map_card_text": "#d6c8c5",
        "map_hud_bg": (15, 10, 10, 232),
        "map_hud_border": (204, 125, 67, 42),
        "map_self_bg": "#29180f",
        "map_self_accent": "#cc7d43",
    },
    "triglavian_violet": {
        "label": "三神裔星渊紫",
        "is_light": False,
        "bg": "#08070c",
        "pane_bg": "#0c0a14",
        "card_bg": "#110e1b",
        "input_bg": "#09080f",
        "tab_tray_bg": "#0b0912",
        "border": "#241e3a",
        "border_soft": "#1b162b",
        "btn_bg": "#161224",
        "btn_hover": "#1f1933",
        "btn_pressed": "#0f0c18",
        "btn_border": "#30274d",
        "accent": "#a474d6",
        "accent_strong": "#281b3d",
        "accent_hover": "#352452",
        "accent_soft": "#ccc1df",
        "accent_bg": "#1b132b",
        "primary_fg": "#e8dff5",
        "primary_border": "#875eb3",
        "check_bg": "#684491",
        "text": "#cec7de",
        "text_bright": "#e9e2f5",
        "text_muted": "#8b81a0",
        "table_alt": "#0e0b17",
        "header_bg": "#120f1e",
        "map_bg_inner": "#0f0c19",
        "map_bg_outer": "#050408",
        "map_grid": (255, 255, 255, 7),
        "map_edge": "#33294d",
        "map_card_bg": "#13101f",
        "map_card_border": "#2e2545",
        "map_card_near": "#75529c",
        "map_card_text": "#d2cbe0",
        "map_hud_bg": (12, 9, 19, 232),
        "map_hud_border": (164, 116, 214, 42),
        "map_self_bg": "#201638",
        "map_self_accent": "#a474d6",
    },
    "dawn_light": {
        "label": "晨曦明净浅色",
        "is_light": True,
        "bg": "#eef3f9",
        "pane_bg": "#f7fafe",
        "card_bg": "#ffffff",
        "input_bg": "#f3f7fc",
        "tab_tray_bg": "#e4ecf5",
        "border": "#cbd5e1",
        "border_soft": "#dbe4f0",
        "btn_bg": "#e8eff8",
        "btn_hover": "#dce7f5",
        "btn_pressed": "#cfddee",
        "btn_border": "#b8c8dc",
        "accent": "#0284c7",
        "accent_strong": "#0369a1",
        "accent_hover": "#075985",
        "accent_soft": "#0369a1",
        "accent_bg": "#dbeafe",
        "text": "#1e293b",
        "text_bright": "#0f172a",
        "text_muted": "#58667a",
        "table_alt": "#f1f5f9",
        "header_bg": "#e2ecf7",
        "map_bg_inner": "#f8fbff",
        "map_bg_outer": "#e6eef8",
        "map_grid": (2, 132, 199, 18),
        "map_edge": "#94a3b8",
        "map_card_bg": "#ffffff",
        "map_card_border": "#94a3b8",
        "map_card_near": "#0284c7",
        "map_card_text": "#0f172a",
        "map_hud_bg": (255, 255, 255, 236),
        "map_hud_border": (2, 132, 199, 110),
        "map_self_bg": "#e0f2fe",
        "map_self_accent": "#0284c7",
        "primary_fg": "#ffffff",
    },
}

# Semantic colors shared by every dark / light preset. Pages refer to these by meaning
# (see `set_tone`) instead of hard-coding hex values; a preset may override any key.
_SEMANTIC_DARK: dict[str, object] = {
    "success": "#4ade80",
    "warning": "#fbbf24",
    "danger": "#f87171",
    "external": "#c4b5fd",
    "danger_bg": "#181216",
    "danger_hover": "#26171c",
    "danger_fg": "#e5a3a8",
    "danger_border": "#9f353d",
    "success_bg": "#0f1512",
    "success_fg": "#75c997",
    "success_border": "#266e46",
    "guard_bg": "#1a1610",
    "guard_hover": "#282013",
    "guard_fg": "#e6cb93",
    "guard_border": "#9e7024",
    "badge_run": ("#0f1512", "#69c98c", "#1b4d30"),
    "badge_paused": ("#1a140d", "#d9b061", "#63481c"),
    "alert_critical": ("#450a0a", "#fecaca"),
    "alert_high": ("#431407", "#fed7aa"),
    "alert_medium": ("#3b2f0b", "#fef08a"),
    "alert_info": ("#0f172a", "#cbd5e1"),
}
_SEMANTIC_LIGHT: dict[str, object] = {
    "success": "#137538",
    "warning": "#92400e",
    "danger": "#b91c1c",
    "external": "#6d28d9",
    "danger_bg": "#fee2e2",
    "danger_hover": "#fecaca",
    "danger_fg": "#991b1b",
    "danger_border": "#ef4444",
    "success_bg": "#dcfce7",
    "success_fg": "#166534",
    "success_border": "#22c55e",
    "guard_bg": "#fef3c7",
    "guard_hover": "#fde68a",
    "guard_fg": "#92400e",
    "guard_border": "#f59e0b",
    "badge_run": ("#dcfce7", "#166534", "#16a34a"),
    "badge_paused": ("#fef3c7", "#92400e", "#d97706"),
    "alert_critical": ("#fee2e2", "#991b1b"),
    "alert_high": ("#ffedd5", "#9a3412"),
    "alert_medium": ("#fef9c3", "#854d0e"),
    "alert_info": ("#f8fafc", "#334155"),
}
for _preset in THEME_PRESETS.values():
    for _key, _value in (_SEMANTIC_LIGHT if _preset["is_light"] else _SEMANTIC_DARK).items():
        _preset.setdefault(_key, _value)
    _preset.setdefault("info", _preset["accent_soft"])

# tone name -> palette key, usable with `set_tone` and as starmap HUD line colors
TONE_KEYS: dict[str, str] = {
    "text": "text",
    "muted": "text_muted",
    "info": "info",
    "success": "success",
    "warning": "warning",
    "danger": "danger",
    "external": "external",
}


def repolish(widget: QWidget) -> None:
    """Re-evaluate QSS property selectors after a dynamic property changed."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


def set_tone(widget: QWidget, tone: str, strong: bool = False) -> None:
    """Color a label by meaning; the active stylesheet resolves it, so theme switches apply live."""
    if tone not in TONE_KEYS:
        raise ValueError(f"unknown tone: {tone}")
    widget.setProperty("tone", tone)
    widget.setProperty("strong", strong)
    repolish(widget)


def contrast_ratio(fg: str, bg: str) -> float:
    """WCAG 2 contrast ratio between two opaque colors."""
    def _lum(color: str) -> float:
        c = QColor(color)
        chans = (
            v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
            for v in (c.redF(), c.greenF(), c.blueF())
        )
        return sum(k * v for k, v in zip((0.2126, 0.7152, 0.0722), chans))

    hi, lo = sorted((_lum(fg), _lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@lru_cache(maxsize=256)
def ensure_contrast(color: str, bg: str, minimum: float = 4.5) -> str:
    """Return `color`, lightened or darkened (same hue) until it is readable on `bg`."""
    if contrast_ratio(color, bg) >= minimum:
        return color
    h, sat, light, _ = QColor(color).getHslF()
    step = 0.02 if QColor(bg).lightnessF() < 0.5 else -0.02
    while 0.0 < light < 1.0:
        light = max(0.0, min(1.0, light + step))
        adjusted = QColor.fromHslF(max(0.0, h), sat, light).name()
        if contrast_ratio(adjusted, bg) >= minimum:
            return adjusted
    return "#ffffff" if step > 0 else "#000000"


def normalize_theme_key(theme: str | None) -> str:
    raw = str(theme or DEFAULT_THEME_KEY).strip().lower()
    mapped = LEGACY_THEME_ALIASES.get(raw, raw)
    return mapped if mapped in THEME_PRESETS else DEFAULT_THEME_KEY


def get_theme_palette(theme: str | None) -> dict[str, object]:
    return THEME_PRESETS[normalize_theme_key(theme)]


def _ensure_ui_icons(arrow_color: str, check_color: str = "#ffffff") -> dict[str, str]:
    """Render crisp anti-aliased chevron/checkmark PNGs to temp cache for QSS url()."""
    icon_dir = Path(tempfile.gettempdir()) / "eve_sentinel_ui_icons_v1"
    icon_dir.mkdir(parents=True, exist_ok=True)
    tag_a = arrow_color.lstrip("#").lower()
    tag_c = check_color.lstrip("#").lower()
    paths = {
        "up": icon_dir / f"up_{tag_a}.png",
        "down": icon_dir / f"down_{tag_a}.png",
        "check": icon_dir / f"check_{tag_c}.png",
    }
    specs = (
        ("up", arrow_color, [(7.0, 17.5), (14.0, 10.5), (21.0, 17.5)], 2.8),
        ("down", arrow_color, [(7.0, 10.5), (14.0, 17.5), (21.0, 10.5)], 2.8),
        ("check", check_color, [(6.5, 14.5), (11.8, 19.8), (21.5, 8.8)], 3.2),
    )
    for key, color, pts, stroke in specs:
        p_out = paths[key]
        if p_out.exists():
            continue
        img = QImage(28, 28, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(
            QColor(color),
            stroke,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        path = QPainterPath(QPointF(*pts[0]))
        for x, y in pts[1:]:
            path.lineTo(QPointF(x, y))
        painter.drawPath(path)
        painter.end()
        img.save(str(p_out))
    return {k: v.as_posix() for k, v in paths.items()}


def make_smooth_font(family: str = "Microsoft YaHei UI", pixel_size: int = 13, bold: bool = False) -> QFont:
    """Create a smooth anti-aliased DirectWrite font (avoids jagged Windows GDI hinting at 12-15px)."""
    f = QFont(family or "Microsoft YaHei UI")
    f.setPixelSize(max(9, int(pixel_size)))
    f.setBold(bold)
    f.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.PreferQuality)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


def build_stylesheet(
    theme: str = DEFAULT_THEME_KEY,
    ui_font: str = "Microsoft YaHei UI",
    font_size: int = 13,
) -> str:
    """Build complete QSS for the unified soft-modern layout and selected color theme.

    Note: Deliberately avoids overriding global `font-family` / `font-size` on `QWidget` so
    `QApplication.setFont(make_smooth_font(...))` preserves DirectWrite `PreferNoHinting`
    anti-aliasing across every widget without QSS reverting to jagged Windows GDI hinting.
    """
    t = get_theme_palette(theme)
    is_light = bool(t["is_light"])
    _ = ui_font, font_size  # applied via QApplication.setFont(make_smooth_font(...))

    # Unified soft-modern rounded geometry (柔和现代战术风)
    r_card = 10
    r_btn = 8
    r_input = 8
    r_tab = 8
    r_pane = 10

    tooltip_bg = "#ffffff" if is_light else str(t["pane_bg"])
    check_bg = str(t.get("check_bg") or t["accent_strong"])
    check_icon = str(t.get("check_icon") or "#ffffff")
    primary_fg = str(t.get("primary_fg") or "#ffffff")
    primary_bd = str(t.get("primary_border") or t["accent"])
    spin_btn_bg = str(t["btn_bg"])
    icons = _ensure_ui_icons(str(t["text_muted"]), check_icon)
    run_bg, run_fg, run_bd = t["badge_run"]  # type: ignore[misc]
    pause_bg, pause_fg, pause_bd = t["badge_paused"]  # type: ignore[misc]
    tone_rules = "\n".join(
        f'QLabel[tone="{tone}"] {{ color: {t[key]}; }}' for tone, key in TONE_KEYS.items()
    )
    tab_sel_border = (
        f"border: 1px solid {t['accent']};"
        if is_light
        else f"border: none; border-bottom: 2px solid {t['accent']};"
    )

    return f"""
QMainWindow, QDialog, QWidget {{
    background-color: {t["bg"]};
    color: {t["text"]};
}}

QLabel, QCheckBox, QRadioButton {{
    background-color: transparent;
}}

QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: transparent;
}}

{tone_rules}

QLabel[strong="true"] {{
    font-weight: 600;
}}

QLabel[badge] {{
    border-radius: 12px;
    padding: 4px 12px;
    font-weight: 700;
}}

QLabel[badge="run"] {{
    background-color: {run_bg};
    color: {run_fg};
    border: 1px solid {run_bd};
}}

QLabel[badge="paused"] {{
    background-color: {pause_bg};
    color: {pause_fg};
    border: 1px solid {pause_bd};
}}

QScrollArea[surface="preview"], QLabel[surface="preview"] {{
    background-color: {t["input_bg"]};
    color: {t["text_muted"]};
    border: 1px dashed {t["btn_border"]};
}}

QWidget[surface="menu"] {{
    background-color: {t["pane_bg"]};
}}

/* Paused warning: deliberately the same alarming red in every theme */
QFrame#pausedWarningBanner {{
    background-color: #991b1b;
    border: 1px solid #f87171;
    border-radius: 8px;
}}

QFrame#pausedWarningBanner QLabel {{
    color: #fef2f2;
    font-weight: 700;
    font-size: 13px;
    border: none;
}}

QFrame#pausedWarningBanner QPushButton {{
    background-color: #15803d;
    color: #ffffff;
    border: 1px solid #4ade80;
    border-radius: 6px;
    padding: 5px 14px;
    font-weight: 700;
}}

QFrame#pausedWarningBanner QPushButton:hover {{
    background-color: #166534;
}}

QTabWidget::pane {{
    border: 1px solid {t["border"]};
    background-color: {t["pane_bg"]};
    border-radius: {r_pane}px;
    margin-top: 6px;
}}

QTabWidget::tab-bar {{
    alignment: left;
}}

QTabBar {{
    background-color: {t["tab_tray_bg"]};
    border: 1px solid {t["border_soft"]};
    border-radius: {r_tab + 2}px;
    padding: 3px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: {t["text_muted"]};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 7px 18px;
    margin: 2px 3px;
    border-radius: {r_tab}px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {t["accent_bg"]};
    color: {t["text_bright"]};
    {tab_sel_border}
}}

QTabBar::tab:hover:!selected {{
    background-color: {t["btn_bg"]};
    color: {t["text"]};
}}

QGroupBox {{
    border: 1px solid {t["border"]};
    border-radius: {r_card}px;
    margin-top: 13px;
    padding: 15px 12px 11px 12px;
    background-color: {t["card_bg"]};
    font-weight: 600;
    color: {t["accent_soft"]};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 8px;
    background-color: {t["pane_bg"]};
    border-radius: 4px;
}}

QPushButton {{
    background-color: {t["btn_bg"]};
    color: {t["text"]};
    border: 1px solid {t["btn_border"]};
    border-radius: {r_btn}px;
    padding: 6px 14px;
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: {t["btn_hover"]};
    border-color: {t["accent"]};
    color: {t["text_bright"]};
}}

QPushButton:pressed {{
    background-color: {t["btn_pressed"]};
}}

QPushButton:checked {{
    background-color: {t["accent_bg"]};
    border-color: {t["accent"]};
    color: {t["text_bright"]};
}}

QPushButton[accent="primary"] {{
    background-color: {t["accent_strong"]};
    border-color: {primary_bd};
    color: {primary_fg};
    font-weight: 700;
}}

QPushButton[accent="primary"]:hover {{
    background-color: {t["accent_hover"]};
    color: {primary_fg};
}}

QPushButton[accent="outline"] {{
    background-color: {t["accent_bg"]};
    border-color: {t["accent"]};
    color: {t["text_bright"]};
}}

QPushButton[accent="outline"]:hover {{
    background-color: {t["btn_hover"]};
    border-color: {t["accent"]};
}}

QPushButton[accent="danger"] {{
    background-color: {t["danger_bg"]};
    border-color: {t["danger_border"]};
    color: {t["danger_fg"]};
}}

QPushButton[accent="danger"]:hover {{
    background-color: {t["danger_hover"]};
}}

QPushButton[accent="success"] {{
    background-color: {t["success_bg"]};
    border-color: {t["success_border"]};
    color: {t["success_fg"]};
}}

QPushButton[accent="guard"] {{
    background-color: {t["guard_bg"]};
    border-color: {t["guard_border"]};
    color: {t["guard_fg"]};
}}

QPushButton[accent="guard"]:hover {{
    background-color: {t["guard_hover"]};
    border-color: {t["guard_border"]};
}}

QPushButton[accent="status"] {{
    background-color: transparent;
    color: {t["text_muted"]};
    border: none;
    padding: 2px 8px;
    font-size: 12px;
}}

QPushButton[accent="status-new"] {{
    background-color: transparent;
    color: {t["success"]};
    border: none;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 700;
}}

QLineEdit, QTextEdit, QPlainTextEdit {{
    placeholder-text-color: {t["text_muted"]};
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background-color: {t["input_bg"]};
    color: {t["text_bright"]};
    border: 1px solid {t["border"]};
    border-radius: {r_input}px;
    padding: 5px 10px;
    selection-background-color: {t["accent_strong"]};
    selection-color: {primary_fg};
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: {t["accent"]};
}}

QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    width: 20px;
    background-color: {spin_btn_bg};
    border-left: 1px solid {t["border"]};
}}

QSpinBox::up-button, QDoubleSpinBox::up-button {{
    border-top-right-radius: {r_input - 1}px;
    border-bottom: 1px solid {t["border_soft"]};
}}

QSpinBox::down-button, QDoubleSpinBox::down-button {{
    border-bottom-right-radius: {r_input - 1}px;
}}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background-color: {t["btn_hover"]};
}}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url({icons["up"]});
    width: 11px;
    height: 11px;
}}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url({icons["down"]});
    width: 11px;
    height: 11px;
}}

QComboBox::drop-down {{
    border: none;
    width: 26px;
}}

QComboBox::down-arrow {{
    image: url({icons["down"]});
    width: 12px;
    height: 12px;
    margin-right: 4px;
}}

QComboBox QAbstractItemView {{
    background-color: {t["pane_bg"]};
    color: {t["text"]};
    border: 1px solid {t["btn_border"]};
    border-radius: {r_input}px;
    padding: 4px;
    selection-background-color: {t["accent_strong"]};
    selection-color: {primary_fg};
    outline: 0;
}}

QListWidget, QTableWidget {{
    background-color: {t["input_bg"]};
    alternate-background-color: {t["table_alt"]};
    border: 1px solid {t["border"]};
    border-radius: {r_card}px;
    gridline-color: transparent;
    outline: 0;
}}

QTableWidget::item {{
    padding: 5px 8px;
    border-bottom: 1px solid {t["border_soft"]};
}}

QTableWidget::item:selected {{
    background-color: {t["accent_bg"]};
    color: {t["text_bright"]};
}}

QListWidget::item {{
    padding: 6px 10px;
    border-radius: 6px;
}}

QListWidget::item:selected {{
    background-color: {t["accent_bg"]};
    color: {t["text_bright"]};
}}

QHeaderView::section {{
    background-color: {t["header_bg"]};
    color: {t["accent_soft"]};
    padding: 7px 10px;
    border: none;
    border-bottom: 1px solid {t["border"]};
    font-weight: 600;
}}

QCheckBox {{
    spacing: 8px;
    color: {t["text"]};
}}

QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid {t["btn_border"]};
    background-color: {t["input_bg"]};
}}

QCheckBox::indicator:hover {{
    border-color: {t["accent"]};
}}

QCheckBox::indicator:checked {{
    background-color: {check_bg};
    border-color: {t["accent"]};
    image: url({icons["check"]});
}}

QProgressBar {{
    background-color: {t["input_bg"]};
    border: 1px solid {t["border"]};
    border-radius: 6px;
    text-align: center;
    color: {t["text_bright"]};
    height: 18px;
}}

QProgressBar::chunk {{
    background-color: {t["accent_strong"]};
    border-radius: 5px;
}}

QMenu {{
    background-color: {t["pane_bg"]};
    color: {t["text"]};
    border: 1px solid {t["btn_border"]};
    border-radius: {r_card}px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 6px;
}}

QMenu::item:selected {{
    background-color: {t["accent_bg"]};
    color: {t["text_bright"]};
}}

QMenu::item:disabled {{
    color: {t["text_muted"]};
}}

QMenu::separator {{
    height: 1px;
    margin: 4px 8px;
    background-color: {t["border"]};
}}

QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: {t["btn_border"]};
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: {t["accent"]};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QStatusBar {{
    background-color: {t["bg"]};
    color: {t["text_muted"]};
    border-top: 1px solid {t["border_soft"]};
}}

QSplitter::handle:vertical {{
    background-color: {t["border"]};
    height: 6px;
    margin: 2px 60px;
    border-radius: 3px;
}}

QSplitter::handle:vertical:hover {{
    background-color: {t["accent"]};
}}

QToolTip {{
    background-color: {tooltip_bg};
    color: {t["text"]};
    border: 1px solid {t["btn_border"]};
    border-radius: 5px;
    padding: 3px 5px;
}}
"""


APP_STYLESHEET = build_stylesheet()


class NoWheelChangeFilter(QObject):
    """Block mouse-wheel value changes on combos/spinboxes/sliders so scrolling stays safe."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Wheel and isinstance(
            watched, (QComboBox, QAbstractSpinBox, QSlider)
        ):
            event.ignore()
            return True
        return False


def install_wheel_guard(app: QApplication) -> NoWheelChangeFilter:
    """Idempotently install the global NoWheelChangeFilter onto QApplication."""
    existing = getattr(app, "_eve_wheel_guard_filter", None)
    if isinstance(existing, NoWheelChangeFilter):
        return existing
    flt = NoWheelChangeFilter(app)
    app.installEventFilter(flt)
    app._eve_wheel_guard_filter = flt  # type: ignore[attr-defined]
    return flt
