"""Unified soft-modern rounded layout with 6 rich EVE-inspired color themes & smooth font helpers."""

from __future__ import annotations

from pathlib import Path
import tempfile

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen

LEGACY_THEME_ALIASES: dict[str, str] = {
    "modern": "caldari_blue",
    "glass": "caldari_blue",
    "photon": "caldari_blue",
}

DEFAULT_THEME_KEY = "caldari_blue"

# Fixed soft-modern rounded geometry (柔和现代战术风) paired with 6 distinct color palettes
THEME_PRESETS: dict[str, dict[str, object]] = {
    "caldari_blue": {
        "label": "深空舰桥蓝（默认）",
        "is_light": False,
        "bg": "#090e16",
        "pane_bg": "#0d1420",
        "card_bg": "#111b2a",
        "input_bg": "#0a1019",
        "tab_tray_bg": "#0c1421",
        "border": "#1e324a",
        "border_soft": "#162436",
        "btn_bg": "#152336",
        "btn_hover": "#1d324c",
        "btn_pressed": "#0f1d2e",
        "btn_border": "#2a4361",
        "accent": "#38bdf8",
        "accent_strong": "#0284c7",
        "accent_hover": "#0369a1",
        "accent_soft": "#7dd3fc",
        "accent_bg": "#17314d",
        "text": "#e2e8f0",
        "text_bright": "#f8fafc",
        "text_muted": "#94a3b8",
        "table_alt": "#0e1623",
        "header_bg": "#132032",
        "map_bg_inner": "#0d1a2b",
        "map_bg_outer": "#05080d",
        "map_grid": (56, 189, 248, 15),
        "map_edge": "#33506f",
        "map_card_bg": "#121d2d",
        "map_card_border": "#3f5875",
        "map_card_near": "#38bdf8",
        "map_card_text": "#e2e8f0",
        "map_hud_bg": (9, 15, 25, 228),
        "map_hud_border": (56, 189, 248, 88),
        "map_self_bg": "#0d3c52",
    },
    "amarr_gold": {
        "label": "艾玛鎏金殿堂",
        "is_light": False,
        "bg": "#110e0a",
        "pane_bg": "#17120c",
        "card_bg": "#1d170f",
        "input_bg": "#120e09",
        "tab_tray_bg": "#16110b",
        "border": "#3c2e1c",
        "border_soft": "#2c2215",
        "btn_bg": "#261e13",
        "btn_hover": "#352919",
        "btn_pressed": "#1a140d",
        "btn_border": "#523e24",
        "accent": "#fbbf24",
        "accent_strong": "#d97706",
        "accent_hover": "#b45309",
        "accent_soft": "#fcd34d",
        "accent_bg": "#3b2a12",
        "text": "#f3ead8",
        "text_bright": "#fffbeb",
        "text_muted": "#b8a689",
        "table_alt": "#18130d",
        "header_bg": "#221a10",
        "map_bg_inner": "#21190e",
        "map_bg_outer": "#0c0906",
        "map_grid": (251, 191, 36, 16),
        "map_edge": "#634c2c",
        "map_card_bg": "#211a10",
        "map_card_border": "#5c4628",
        "map_card_near": "#fbbf24",
        "map_card_text": "#f5ecd9",
        "map_hud_bg": (22, 17, 11, 232),
        "map_hud_border": (251, 191, 36, 95),
        "map_self_bg": "#3b2c0d",
    },
    "gallente_emerald": {
        "label": "盖伦特翡翠星云",
        "is_light": False,
        "bg": "#071213",
        "pane_bg": "#0b191b",
        "card_bg": "#0f2123",
        "input_bg": "#081416",
        "tab_tray_bg": "#0a1719",
        "border": "#1b3d40",
        "border_soft": "#142e31",
        "btn_bg": "#132c2f",
        "btn_hover": "#1a3c40",
        "btn_pressed": "#0d2022",
        "btn_border": "#265357",
        "accent": "#34d399",
        "accent_strong": "#059669",
        "accent_hover": "#047857",
        "accent_soft": "#6ee7b7",
        "accent_bg": "#113832",
        "text": "#dff5f0",
        "text_bright": "#f0fdfa",
        "text_muted": "#8ab4ae",
        "table_alt": "#0c1b1d",
        "header_bg": "#112629",
        "map_bg_inner": "#0c2224",
        "map_bg_outer": "#050d0e",
        "map_grid": (52, 211, 153, 15),
        "map_edge": "#2a5d5b",
        "map_card_bg": "#102426",
        "map_card_border": "#2f5f61",
        "map_card_near": "#34d399",
        "map_card_text": "#e2f7f3",
        "map_hud_bg": (9, 22, 24, 230),
        "map_hud_border": (52, 211, 153, 92),
        "map_self_bg": "#0c3d37",
    },
    "minmatar_crimson": {
        "label": "米玛塔尔赤铜战舰",
        "is_light": False,
        "bg": "#120c0c",
        "pane_bg": "#191111",
        "card_bg": "#211616",
        "input_bg": "#140d0d",
        "tab_tray_bg": "#170f0f",
        "border": "#422726",
        "border_soft": "#301d1c",
        "btn_bg": "#2b1b1a",
        "btn_hover": "#3b2422",
        "btn_pressed": "#1d1211",
        "btn_border": "#593533",
        "accent": "#fb923c",
        "accent_strong": "#ea580c",
        "accent_hover": "#c2410c",
        "accent_soft": "#fdba74",
        "accent_bg": "#422216",
        "text": "#f3e5e2",
        "text_bright": "#fff7ed",
        "text_muted": "#b89690",
        "table_alt": "#1a1212",
        "header_bg": "#261817",
        "map_bg_inner": "#241414",
        "map_bg_outer": "#0d0808",
        "map_grid": (251, 146, 60, 15),
        "map_edge": "#693f3b",
        "map_card_bg": "#231717",
        "map_card_border": "#613a36",
        "map_card_near": "#fb923c",
        "map_card_text": "#f5e6e3",
        "map_hud_bg": (24, 15, 15, 232),
        "map_hud_border": (251, 146, 60, 95),
        "map_self_bg": "#3d2213",
    },
    "triglavian_violet": {
        "label": "三神裔星渊紫",
        "is_light": False,
        "bg": "#0c0916",
        "pane_bg": "#120e21",
        "card_bg": "#17122b",
        "input_bg": "#0e0a1a",
        "tab_tray_bg": "#100c1e",
        "border": "#302554",
        "border_soft": "#241c40",
        "btn_bg": "#1f1838",
        "btn_hover": "#2b214d",
        "btn_pressed": "#151026",
        "btn_border": "#423370",
        "accent": "#c084fc",
        "accent_strong": "#9333ea",
        "accent_hover": "#7e22ce",
        "accent_soft": "#d8b4fe",
        "accent_bg": "#2d1d4d",
        "text": "#ebe5fa",
        "text_bright": "#faf5ff",
        "text_muted": "#a294c2",
        "table_alt": "#130f24",
        "header_bg": "#1c1633",
        "map_bg_inner": "#1a1333",
        "map_bg_outer": "#08060f",
        "map_grid": (192, 132, 252, 16),
        "map_edge": "#4c3c78",
        "map_card_bg": "#18132e",
        "map_card_border": "#493973",
        "map_card_near": "#c084fc",
        "map_card_text": "#ede7fb",
        "map_hud_bg": (17, 13, 31, 232),
        "map_hud_border": (192, 132, 252, 95),
        "map_self_bg": "#281b4d",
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
        "accent_strong": "#0284c7",
        "accent_hover": "#0369a1",
        "accent_soft": "#0369a1",
        "accent_bg": "#dbeafe",
        "text": "#1e293b",
        "text_bright": "#0f172a",
        "text_muted": "#64748b",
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
    },
}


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

    danger_bg = "#fee2e2" if is_light else "#7f1d1d"
    danger_hover = "#fecaca" if is_light else "#991b1b"
    danger_fg = "#991b1b" if is_light else "#fee2e2"
    success_bg = "#dcfce7" if is_light else "#14532d"
    success_fg = "#166534" if is_light else "#dcfce7"
    guard_bg = "#fef3c7" if is_light else "#78350f"
    guard_hover = "#fde68a" if is_light else "#92400e"
    guard_fg = "#92400e" if is_light else "#fef3c7"
    tooltip_bg = "#ffffff" if is_light else str(t["pane_bg"])
    check_bg = str(t["accent_strong"])
    spin_btn_bg = str(t["btn_bg"])
    icons = _ensure_ui_icons(str(t["text_muted"]), "#ffffff")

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
    border: 1px solid transparent;
    padding: 7px 18px;
    margin: 2px 3px;
    border-radius: {r_tab}px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: {t["accent_bg"]};
    color: {t["text_bright"]};
    border: 1px solid {t["accent"]};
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
    border-color: {t["accent"]};
    color: #ffffff;
}}

QPushButton[accent="primary"]:hover {{
    background-color: {t["accent_hover"]};
}}

QPushButton[accent="danger"] {{
    background-color: {danger_bg};
    border-color: #ef4444;
    color: {danger_fg};
}}

QPushButton[accent="danger"]:hover {{
    background-color: {danger_hover};
}}

QPushButton[accent="success"] {{
    background-color: {success_bg};
    border-color: #22c55e;
    color: {success_fg};
}}

QPushButton[accent="guard"] {{
    background-color: {guard_bg};
    border-color: #f59e0b;
    color: {guard_fg};
}}

QPushButton[accent="guard"]:hover {{
    background-color: {guard_hover};
    border-color: #fbbf24;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background-color: {t["input_bg"]};
    color: {t["text_bright"]};
    border: 1px solid {t["border"]};
    border-radius: {r_input}px;
    padding: 5px 10px;
    selection-background-color: {t["accent_strong"]};
    selection-color: #ffffff;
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
    selection-color: #ffffff;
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
