"""Sötét téma (a docs/player.html színei alapján)."""

BG0 = "#15171c"
BG1 = "#1b1e25"
BG2 = "#22262f"
LINE = "#2c313c"
TEXT0 = "#e8e6df"
TEXT1 = "#9ea3ad"
TEXT2 = "#5c6270"
ACCENT = "#d9a441"
ACCENT_DIM = "#7a6230"

# Formátumcímkék neonszínei (a hangfájl kiterjesztése szerint)
FORMAT_COLORS = {
    "MP3": "#00d4ff",    # neon kék
    "FLAC": "#39ff88",   # neon zöld
    "MKA": "#ff4fd8",    # neon rózsaszín
    "M4A": "#ff9f1c",    # neon narancs
    "AAC": "#ff9f1c",
    "OGG": "#b388ff",    # neon lila
    "OPUS": "#b388ff",
    "WAV": "#ffe600",    # neon sárga
    "AIFF": "#ffe600",
    "WV": "#2dffd0",     # neon türkiz
    "APE": "#2dffd0",
    "WMA": "#ff5e5e",    # neon piros
}
FORMAT_MIXED = "#e8e6df"    # „Többféle formátum”
FORMAT_OTHER = "#9ea3ad"    # ismeretlen kiterjesztés

STYLESHEET = f"""
QWidget {{ background: {BG0}; color: {TEXT0}; font-size: 13px; }}
QMainWindow, QSplitter {{ background: {BG0}; }}
QSplitter::handle {{ background: {BG0}; }}
QSplitter::handle:horizontal {{ width: 5px; }}
QSplitter::handle:vertical {{ height: 5px; }}
QSplitter::handle:hover, QSplitter::handle:pressed {{ background: {ACCENT_DIM}; }}

QMenuBar {{ background: {BG1}; color: {TEXT1}; }}
QMenuBar::item {{ padding: 5px 10px; border-radius: 4px; background: transparent; }}
QMenuBar::item:selected {{ background: {BG2}; color: {TEXT0}; }}
QMenu {{ background: {BG2}; border: 1px solid {LINE}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {LINE}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px; }}

QLineEdit {{
    background: {BG0}; border: 1px solid {LINE}; border-radius: 6px;
    padding: 4px 10px; color: {TEXT0};
}}
QLineEdit:focus {{ border-color: {ACCENT_DIM}; }}

QPushButton {{
    background: transparent; border: 1px solid {LINE}; color: {TEXT1};
    border-radius: 5px; padding: 6px 8px;
}}
QPushButton:hover {{ color: {TEXT0}; border-color: #3a4150; }}
QPushButton:checked {{
    background: {ACCENT_DIM}; border-color: {ACCENT}; color: #f2e2b8;
}}

QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ padding: 6px 10px; color: {TEXT1}; }}
QListWidget::item:hover {{ background: {BG2}; color: {TEXT0}; }}
QListWidget::item:selected {{
    background: {BG2}; color: {TEXT0}; border-left: 2px solid {ACCENT};
}}

QTreeWidget {{ background: transparent; border: none; outline: none; }}
QTreeWidget::item {{ padding: 5px 2px; color: {TEXT1}; }}
QTreeWidget::item:hover {{ background: {BG2}; color: {TEXT0}; }}
QTreeWidget::item:selected {{ background: {BG2}; color: {TEXT0}; }}
QStackedWidget {{ background: transparent; }}

QWidget:disabled {{ color: {TEXT2}; }}

QTabWidget::pane {{ border: 1px solid {LINE}; border-radius: 6px; top: -1px; background: {BG1}; }}
QTabBar::tab {{
    background: transparent; color: {TEXT1}; padding: 8px 20px;
    border: none; border-bottom: 2px solid transparent;
}}
QTabBar::tab:selected {{ color: {TEXT0}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover:!selected {{ color: {TEXT0}; }}
QWidget#page {{ background: transparent; }}

QCheckBox, QRadioButton {{ spacing: 10px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{ border: 1px solid #4a5160; border-radius: 4px; background: {BG0}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:disabled {{ border-color: {LINE}; background: {BG1}; }}
QCheckBox::indicator:checked:disabled {{ background: {ACCENT_DIM}; border-color: {ACCENT_DIM}; }}
QRadioButton::indicator {{ border: 1px solid #4a5160; border-radius: 9px; background: {BG0}; }}
QRadioButton::indicator:checked {{
    border-color: {ACCENT};
    background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
        stop:0 {ACCENT}, stop:0.45 {ACCENT}, stop:0.55 {BG0}, stop:1 {BG0});
}}
QRadioButton::indicator:disabled {{ border-color: {LINE}; }}

QScrollBar:vertical {{ background: transparent; width: 8px; }}
QScrollBar::handle:vertical {{ background: {LINE}; border-radius: 4px; min-height: 20px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}

QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: {TEXT0}; width: 10px; height: 10px; margin: -3px 0; border-radius: 5px;
}}

QLabel {{ background: transparent; }}
QLabel#dim {{ color: {TEXT2}; font-size: 11px; }}
QLabel#title {{ font-size: 19px; font-weight: 600; }}
QLabel#sectionTitle {{ color: {TEXT2}; font-size: 10px; letter-spacing: 1px; }}

QFrame#sidebar, QFrame#rightPanel, QFrame#playerBar {{ background: {BG1}; }}
QFrame#playerBar QWidget, QFrame#sidebar QWidget, QFrame#rightPanel QWidget,
QWidget#topbar QWidget {{ background: transparent; }}
QFrame#playerBar QPushButton#flat:checked {{
    background: {ACCENT_DIM}; color: #f2e2b8; border-radius: 6px;
}}
QFrame#playerBar QPushButton#play {{ background: {ACCENT}; color: {BG0}; }}
QFrame#sidebar QFrame#sep, QFrame#rightPanel QFrame#sep {{ background: {LINE}; }}
QFrame#sidebar QPushButton:checked {{ background: {ACCENT_DIM}; }}
QFrame#visualizer {{ background: {BG1}; border-top: 1px solid {LINE}; }}
QFrame#playerBar {{ border-top: 1px solid {LINE}; }}
QFrame#sidebar {{ border-right: 1px solid {LINE}; }}
QFrame#rightPanel {{ border-left: 1px solid {LINE}; }}
QFrame#sep {{ background: {LINE}; max-height: 1px; }}

QPushButton#play {{
    background: {ACCENT}; color: {BG0}; border: none; border-radius: 17px;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; padding: 0;
}}
QPushButton#flat {{ border: none; color: {TEXT1}; font-size: 15px; padding: 4px 8px; }}
QPushButton#flat:hover {{ color: {TEXT0}; }}
"""
