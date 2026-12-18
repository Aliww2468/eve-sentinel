"""Themeable EVE-inspired dark sci-fi stylesheets with smooth rounded geometry."""

from __future__ import annotations

THEME_PRESETS: dict[str, dict[str, int | str]] = {
    "modern": {
        "label": "柔和现代战术风（推荐）",
        "bg": "#090e16",
        "pane_bg": "#0d1420",
        "card_bg": "#101927",
        "input_bg": "#0a1019",
        "border": "#1d2e44",
        "border_soft": "#162336",
        "btn_bg": "#152336",
        "btn_hover": "#1d324c",
        "btn_border": "#2a4361",
        "r_card": 10,
        "r_btn": 8,
        "r_input": 8,
        "r_tab": 8,
        "r_pane": 10,
        "tab_pad": "7px 18px",
        "btn_pad": "6px 14px",
        "tab_tray_bg": "#0d1522",
    },
    "glass": {
        "label": "极简圆润毛玻璃风",
        "bg": "#080d15",
        "pane_bg": "#0c1421",
        "card_bg": "#101b2c",
        "input_bg": "#0a111c",
        "border": "#213650",
        "border_soft": "#192a40",
        "btn_bg": "#16273e",
        "btn_hover": "#1f3756",
        "btn_border": "#305075",
        "r_card": 14,
        "r_btn": 13,
        "r_input": 11,
        "r_tab": 11,
        "r_pane": 14,
        "tab_pad": "8px 20px",
        "btn_pad": "6px 16px",
        "tab_tray_bg": "#0d1726",
    },
    "photon": {
        "label": "EVE Photon 精细风",
        "bg": "#0a0f16",
        "pane_bg": "#0e1520",
        "card_bg": "#111a26",
        "input_bg": "#090e14",
        "border": "#22354c",
        "border_soft": "#1a293c",
        "btn_bg": "#162436",
        "btn_hover": "#1f334d",
        "btn_border": "#2c4666",
        "r_card": 6,
        "r_btn": 6,
        "r_input": 5,
        "r_tab": 6,
        "r_pane": 6,
        "tab_pad": "7px 16px",
        "btn_pad": "5px 13px",
        "tab_tray_bg": "#0c131d",
    },
}


def build_stylesheet(
    theme: str = "modern",
    ui_font: str = "Microsoft YaHei UI",
    font_size: int = 13,
) -> str:
    """Build complete QSS for the chosen theme preset and typography."""
    t = THEME_PRESETS.get(theme, THEME_PRESETS["modern"])
    size = max(11, min(18, int(font_size)))
    font_stack = f'"{ui_font}", "Microsoft YaHei UI", "Segoe UI", sans-serif'

    return f"""
QMainWindow, QWidget {{
    background-color: {t["bg"]};
    color: #e2e8f0;
    font-family: {font_stack};
    font-size: {size}px;
}}

QTabWidget::pane {{
    border: 1px solid {t["border"]};
    background-color: {t["pane_bg"]};
    border-radius: {t["r_pane"]}px;
    margin-top: 6px;
}}

QTabWidget::tab-bar {{
    alignment: left;
}}

QTabBar {{
    background-color: {t["tab_tray_bg"]};
    border: 1px solid {t["border_soft"]};
    border-radius: {int(t["r_tab"]) + 2}px;
    padding: 3px;
}}

QTabBar::tab {{
    background-color: transparent;
    color: #94a3b8;
    border: 1px solid transparent;
    padding: {t["tab_pad"]};
    margin: 2px 3px;
    border-radius: {t["r_tab"]}px;
    font-weight: 600;
}}

QTabBar::tab:selected {{
    background-color: #19304a;
    color: #e0f2fe;
    border: 1px solid #38bdf8;
}}

QTabBar::tab:hover:!selected {{
    background-color: #152336;
    color: #e2e8f0;
}}

QGroupBox {{
    border: 1px solid {t["border"]};
    border-radius: {t["r_card"]}px;
    margin-top: 12px;
    padding: 14px 10px 10px 10px;
    background-color: {t["card_bg"]};
    font-weight: 600;
    color: #7dd3fc;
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
    color: #e2e8f0;
    border: 1px solid {t["btn_border"]};
    border-radius: {t["r_btn"]}px;
    padding: {t["btn_pad"]};
    font-weight: 600;
}}

QPushButton:hover {{
    background-color: {t["btn_hover"]};
    border-color: #38bdf8;
    color: #f8fafc;
}}

QPushButton:pressed {{
    background-color: #0f1d2e;
}}

QPushButton:checked {{
    background-color: #1b3654;
    border-color: #38bdf8;
    color: #e0f2fe;
}}

QPushButton[accent="primary"] {{
    background-color: #0284c7;
    border-color: #38bdf8;
    color: #ffffff;
}}

QPushButton[accent="primary"]:hover {{
    background-color: #0369a1;
}}

QPushButton[accent="danger"] {{
    background-color: #7f1d1d;
    border-color: #ef4444;
    color: #fee2e2;
}}

QPushButton[accent="danger"]:hover {{
    background-color: #991b1b;
}}

QPushButton[accent="success"] {{
    background-color: #14532d;
    border-color: #22c55e;
    color: #dcfce7;
}}

QPushButton[accent="guard"] {{
    background-color: #78350f;
    border-color: #f59e0b;
    color: #fef3c7;
}}

QPushButton[accent="guard"]:hover {{
    background-color: #92400e;
    border-color: #fbbf24;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QTextEdit, QPlainTextEdit {{
    background-color: {t["input_bg"]};
    color: #f1f5f9;
    border: 1px solid {t["border"]};
    border-radius: {t["r_input"]}px;
    padding: 5px 10px;
    selection-background-color: #0284c7;
}}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QTextEdit:focus, QPlainTextEdit:focus {{
    border-color: #38bdf8;
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView {{
    background-color: #0d1624;
    color: #e2e8f0;
    border: 1px solid #2c4a6e;
    border-radius: {t["r_input"]}px;
    padding: 4px;
    selection-background-color: #0369a1;
    outline: 0;
}}

QListWidget, QTableWidget {{
    background-color: {t["input_bg"]};
    alternate-background-color: #0e1623;
    border: 1px solid {t["border"]};
    border-radius: {t["r_card"]}px;
    gridline-color: transparent;
    outline: 0;
}}

QTableWidget::item {{
    padding: 5px 8px;
    border-bottom: 1px solid {t["border_soft"]};
}}

QTableWidget::item:selected {{
    background-color: #183452;
    color: #ffffff;
}}

QListWidget::item {{
    padding: 6px 10px;
    border-radius: {max(4, int(t["r_btn"]) - 2)}px;
}}

QListWidget::item:selected {{
    background-color: #183452;
    color: #e0f2fe;
}}

QHeaderView::section {{
    background-color: #131f30;
    color: #93c5fd;
    padding: 7px 10px;
    border: none;
    border-bottom: 1px solid {t["border"]};
    font-weight: 600;
}}

QCheckBox {{
    spacing: 8px;
    color: #dbeafe;
}}

QCheckBox::indicator {{
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid #355275;
    background-color: {t["input_bg"]};
}}

QCheckBox::indicator:hover {{
    border-color: #38bdf8;
}}

QCheckBox::indicator:checked {{
    background-color: #0284c7;
    border-color: #38bdf8;
}}

QMenu {{
    background-color: #0d1624;
    color: #e2e8f0;
    border: 1px solid #2b4566;
    border-radius: {t["r_card"]}px;
    padding: 5px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: {max(4, int(t["r_btn"]) - 2)}px;
}}

QMenu::item:selected {{
    background-color: #193554;
    color: #f8fafc;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: #243954;
    min-height: 28px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background: #38bdf8;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QStatusBar {{
    background-color: #080d14;
    color: #94a3b8;
    border-top: 1px solid {t["border_soft"]};
}}

QSplitter::handle:vertical {{
    background-color: #162438;
    height: 6px;
    margin: 2px 60px;
    border-radius: 3px;
}}

QSplitter::handle:vertical:hover {{
    background-color: #38bdf8;
}}

QToolTip {{
    background-color: #0c1422;
    color: #e2e8f0;
    border: 1px solid #2c4a6e;
    border-radius: 5px;
    padding: 3px 5px;
}}
"""


APP_STYLESHEET = build_stylesheet()
