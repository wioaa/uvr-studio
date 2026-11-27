"""配色与全局样式表。"""

from __future__ import annotations

# 深色专业音频软件配色
COLORS = {
    "bg": "#12141a",
    "bg_alt": "#171a21",
    "panel": "#1d212b",
    "panel_hi": "#232833",
    "border": "#2b3140",
    "border_hi": "#3a4256",
    "text": "#e7eaf0",
    "text_dim": "#8b94a7",
    "text_faint": "#5d6577",
    "accent": "#4d8dff",
    "accent_hi": "#6ba1ff",
    "accent_dim": "#2f5fb5",
    "green": "#31d0a0",
    "amber": "#f0b429",
    "red": "#f0564a",
    "vocal": "#4d8dff",
    "inst": "#31d0a0",
    "other": "#a06cff",
}

# 各音轨配色循环，分轨卡片按顺序取
STEM_COLORS = ["#4d8dff", "#31d0a0", "#f0b429", "#a06cff", "#f0564a", "#00c2d1"]

FONT_STACK = '"Segoe UI", "Microsoft YaHei UI", "PingFang SC", sans-serif'


def build_qss() -> str:
    c = COLORS
    return f"""
* {{
    font-family: {FONT_STACK};
    font-size: 13px;
    color: {c['text']};
    outline: none;
}}

QWidget#Root {{
    background: {c['bg']};
}}

QWidget {{
    background: transparent;
}}

/* ---------- 面板 ---------- */
QFrame#Panel {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 10px;
}}

QFrame#Card {{
    background: {c['bg_alt']};
    border: 1px solid {c['border']};
    border-radius: 8px;
}}

QLabel#SectionTitle {{
    color: {c['text_dim']};
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
    padding: 2px 0;
}}

QLabel#Title {{
    font-size: 16px;
    font-weight: 600;
}}

QLabel#Muted {{
    color: {c['text_dim']};
}}

QLabel#Faint {{
    color: {c['text_faint']};
    font-size: 12px;
}}

/* ---------- 按钮 ---------- */
QPushButton {{
    background: {c['panel_hi']};
    border: 1px solid {c['border']};
    border-radius: 7px;
    padding: 7px 14px;
    color: {c['text']};
}}
QPushButton:hover {{
    background: #2a3040;
    border-color: {c['border_hi']};
}}
QPushButton:pressed {{
    background: #1a1f29;
}}
QPushButton:disabled {{
    color: {c['text_faint']};
    background: {c['bg_alt']};
    border-color: {c['border']};
}}

QPushButton#Primary {{
    background: {c['accent']};
    border: none;
    color: #ffffff;
    font-weight: 600;
    font-size: 14px;
    padding: 11px 18px;
    border-radius: 8px;
}}
QPushButton#Primary:hover {{
    background: {c['accent_hi']};
}}
QPushButton#Primary:disabled {{
    background: {c['accent_dim']};
    color: #b9c6dd;
}}

QPushButton#Ghost {{
    background: transparent;
    border: 1px solid {c['border']};
}}
QPushButton#Ghost:hover {{
    background: {c['panel_hi']};
}}

QPushButton#Tiny {{
    padding: 3px 9px;
    font-size: 12px;
    border-radius: 6px;
}}

/* 预设按钮：两行文字，选中态描边高亮 */
QPushButton#Preset {{
    background: {c['bg_alt']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    padding: 6px 8px;
    font-size: 12px;
    line-height: 135%;
    text-align: center;
}}
QPushButton#Preset:hover {{
    background: {c['panel_hi']};
    border-color: {c['border_hi']};
}}
QPushButton#Preset:checked {{
    background: {c['accent_dim']};
    border-color: {c['accent']};
    color: #ffffff;
    font-weight: 600;
}}

QPushButton#IconBtn {{
    background: {c['panel_hi']};
    border: 1px solid {c['border']};
    border-radius: 15px;
    min-width: 30px;
    max-width: 30px;
    min-height: 30px;
    max-height: 30px;
    font-size: 13px;
    padding: 0;
}}
QPushButton#IconBtn:hover {{
    border-color: {c['accent']};
    color: {c['accent_hi']};
}}

/* ---------- 输入 ---------- */
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox {{
    background: {c['bg_alt']};
    border: 1px solid {c['border']};
    border-radius: 7px;
    padding: 6px 10px;
    selection-background-color: {c['accent']};
}}
QComboBox:hover, QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
    border-color: {c['border_hi']};
}}
QComboBox:focus, QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {c['accent']};
}}
/* 注意：不要给 QComboBox::drop-down 写样式 —— 一旦接管这个子控件，
   Qt 就不再画系统自带的箭头，界面上会变成一个看不出能点的输入框。 */
QComboBox QAbstractItemView {{
    background: {c['panel']};
    border: 1px solid {c['border_hi']};
    border-radius: 6px;
    selection-background-color: {c['accent']};
    padding: 4px;
    outline: none;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    background: {c['panel_hi']};
    border: none;
    width: 16px;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-bottom: 5px solid {c['text_dim']};
    width: 0; height: 0;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: none;
    border-left: 4px solid transparent;
    border-right: 4px solid transparent;
    border-top: 5px solid {c['text_dim']};
    width: 0; height: 0;
}}

/* ---------- 列表 ---------- */
QListWidget {{
    background: {c['bg_alt']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    padding: 4px;
    outline: none;
}}
QListWidget::item {{
    padding: 7px 9px;
    border-radius: 6px;
    margin: 1px 2px;
}}
QListWidget::item:hover {{
    background: {c['panel_hi']};
}}
QListWidget::item:selected {{
    background: {c['accent_dim']};
    color: #ffffff;
}}

/* ---------- 进度条 ---------- */
QProgressBar {{
    background: {c['bg_alt']};
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: transparent;
}}
QProgressBar::chunk {{
    background: {c['accent']};
    border-radius: 4px;
}}

/* ---------- 滑块 ---------- */
QSlider::groove:horizontal {{
    height: 4px;
    background: {c['border']};
    border-radius: 2px;
}}
QSlider::sub-page:horizontal {{
    background: {c['accent']};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {c['text']};
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}
QSlider::handle:horizontal:hover {{
    background: {c['accent_hi']};
}}

/* ---------- 滚动条 ---------- */
QScrollArea {{
    border: none;
    background: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 9px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {c['border_hi']};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{
    background: {c['text_faint']};
}}
QScrollBar::add-line, QScrollBar::sub-line,
QScrollBar::add-page, QScrollBar::sub-page {{
    background: none;
    border: none;
    height: 0;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 9px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {c['border_hi']};
    border-radius: 4px;
    min-width: 30px;
}}

/* ---------- 其他 ---------- */
QToolTip {{
    background: {c['panel_hi']};
    color: {c['text']};
    border: 1px solid {c['border_hi']};
    border-radius: 5px;
    padding: 5px 8px;
}}

QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    border: 1px solid {c['border_hi']};
    background: {c['bg_alt']};
}}
QCheckBox::indicator:checked {{
    background: {c['accent']};
    border-color: {c['accent']};
}}

QPlainTextEdit#Log {{
    background: {c['bg_alt']};
    border: 1px solid {c['border']};
    border-radius: 8px;
    color: {c['text_dim']};
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 12px;
    padding: 6px;
}}

QMenu {{
    background: {c['panel']};
    border: 1px solid {c['border_hi']};
    border-radius: 8px;
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 22px;
    border-radius: 5px;
}}
QMenu::item:selected {{
    background: {c['accent_dim']};
}}

QSplitter::handle {{
    background: transparent;
    width: 8px;
}}
"""
