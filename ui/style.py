"""Témák: sötét (a docs/player.html színei) és világos (docs/player_light.html).

A színek modul-szintű nevek (BG0, ACCENT, …), amelyeket a program futás közben kérdez le
(`style.ACCENT`). Téma váltásához: `apply_theme("light")`, majd a `STYLESHEET`-et és a
`make_palette()`-et kell az alkalmazásra tenni.
"""

PALETTES = {
    "dark": {
        "BG0": "#15171c", "BG1": "#1b1e25", "BG2": "#22262f", "LINE": "#2c313c",
        "TEXT0": "#e8e6df", "TEXT1": "#9ea3ad", "TEXT2": "#5c6270",
        "ACCENT": "#d9a441", "ACCENT_DIM": "#7a6230",
        "BORDER": "#4a5160", "BORDER_HOVER": "#3a4150", "CHECKED_TEXT": "#f2e2b8",
        # a vizualizáció színei: alul sötétebb, fent világosabb
        "VIZ_LOW": "#7a6230", "VIZ_HIGH": "#ffc14c",
        "STATUS_FG": "#ffffff",  # az állapotsor felirata: intenzív fehér a sötét háttéren
        # formátumcímkék: neonszínek a sötét háttéren
        "FORMAT_COLORS": {
            "MP3": "#00d4ff", "FLAC": "#39ff88", "MKA": "#ff4fd8",
            "M4A": "#ff9f1c", "AAC": "#ff9f1c", "OGG": "#b388ff", "OPUS": "#b388ff",
            "WAV": "#ffe600", "AIFF": "#ffe600", "WV": "#2dffd0", "APE": "#2dffd0",
            "WMA": "#ff5e5e", "MID": "#ffb3e6", "MIDI": "#ffb3e6", "RMI": "#ffb3e6", "KAR": "#ffb3e6",
        },
        "FORMAT_MIXED": "#e8e6df", "FORMAT_OTHER": "#9ea3ad", "GLOW_ALPHA": 190,
        "MISSING": "#ff6b6b",  # az eltűnt (a lemezen nem található) számok címkéje
    },
    "light": {
        "BG0": "#f4f2ee", "BG1": "#fbfaf8", "BG2": "#eeece6", "LINE": "#ddd9d0",
        "TEXT0": "#2b2a26", "TEXT1": "#6b675e", "TEXT2": "#9a958a",
        "ACCENT": "#b5792e", "ACCENT_DIM": "#eddcc0",
        "BORDER": "#bdb8ac", "BORDER_HOVER": "#a39d90", "CHECKED_TEXT": "#7a5220",
        "VIZ_LOW": "#dcbf8e", "VIZ_HIGH": "#e0922a",
        "STATUS_FG": "#000000",  # világos háttéren a fehér olvashatatlan lenne: intenzív fekete
        # a világos háttéren a neonszínek elmosódnának: ugyanezek sötétebb, telített változatban
        "FORMAT_COLORS": {
            "MP3": "#0077b6", "FLAC": "#17924a", "MKA": "#c2189e",
            "M4A": "#d9730d", "AAC": "#d9730d", "OGG": "#7b4fd6", "OPUS": "#7b4fd6",
            "WAV": "#a58b00", "AIFF": "#a58b00", "WV": "#0f9f86", "APE": "#0f9f86",
            "WMA": "#d63b3b", "MID": "#b0407e", "MIDI": "#b0407e", "RMI": "#b0407e", "KAR": "#b0407e",
        },
        "FORMAT_MIXED": "#4a463d", "FORMAT_OTHER": "#6b675e", "GLOW_ALPHA": 90,
        "MISSING": "#c0392b",
    },
}

THEME = "dark"
STYLESHEET = ""


def apply_theme(name: str) -> None:
    """Átállítja a modul színeit és újraépíti a stíluslapot."""
    global THEME, STYLESHEET
    if name not in PALETTES:
        name = "dark"
    THEME = name
    globals().update(PALETTES[name])
    STYLESHEET = build_stylesheet()


def make_palette():
    """Qt-paletta a témához: ami nincs a stíluslapban (pl. rendszerdialógok), ahhoz igazodik."""
    from PySide6.QtGui import QColor, QPalette

    p = QPalette()
    roles = {
        QPalette.Window: BG0, QPalette.WindowText: TEXT0, QPalette.Base: BG1,
        QPalette.AlternateBase: BG2, QPalette.Text: TEXT0, QPalette.Button: BG2,
        QPalette.ButtonText: TEXT0, QPalette.ToolTipBase: BG2, QPalette.ToolTipText: TEXT0,
        QPalette.Highlight: ACCENT, QPalette.HighlightedText: BG0,
        QPalette.PlaceholderText: TEXT2, QPalette.Link: ACCENT,
    }
    for role, color in roles.items():
        p.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(TEXT2))
    return p


def rgba(color: str, alpha: float) -> str:
    """„#rrggbb” → „rgba(r, g, b, a)” a stíluslaphoz (áttetsző kiemelésekhez)."""
    c = color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {alpha})"


def build_stylesheet() -> str:
    sel_bg = rgba(ACCENT, 0.16)  # kijelölt sor: halvány borostyán, minden háttéren látszik
    return f"""
QWidget {{ background: {BG0}; color: {TEXT0}; font-size: 13px; }}
QMainWindow, QSplitter {{ background: {BG0}; }}
QSplitter::handle {{ background: {BG0}; }}
QSplitter::handle:horizontal {{ width: 5px; }}
QSplitter::handle:vertical {{ height: 5px; }}
QSplitter::handle:hover, QSplitter::handle:pressed {{ background: {ACCENT_DIM}; }}
QSplitter::handle:disabled {{ background: {BG0}; }}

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
QPushButton:hover {{ color: {TEXT0}; border-color: {BORDER_HOVER}; }}
QPushButton:checked {{
    background: {ACCENT_DIM}; border-color: {ACCENT}; color: {CHECKED_TEXT};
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
QTreeWidget[checks="true"]::indicator, QTreeWidget#wishlist::indicator {{
    width: 14px; height: 14px; border: 1px solid {BORDER}; border-radius: 4px; background: {BG0};
}}
QTreeWidget[checks="true"]::indicator:checked, QTreeWidget#wishlist::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QTreeWidget#wishlist QHeaderView::section {{
    background: transparent; color: {TEXT2}; border: none; padding: 2px 4px;
}}
QTreeWidget[card="true"] {{
    background: {BG1}; alternate-background-color: {BG0};
    border: 1px solid {LINE}; border-radius: 6px;
}}
QTreeWidget[card="true"]::item {{ padding: 5px 8px; border: none; }}
QTreeWidget[card="true"]::item:hover {{ background: {LINE}; color: {TEXT0}; }}
QTreeWidget[card="true"]::item:selected {{ background: {sel_bg}; color: {TEXT0}; }}
QTreeWidget[card="true"] QHeaderView {{ background: {BG1}; border: none; }}
QTreeWidget[card="true"] QHeaderView::section {{
    background: {BG1}; color: {TEXT2}; font-size: 11px; font-weight: 600;
    padding: 7px 8px; border: none; border-bottom: 1px solid {LINE};
    border-right: 1px solid {LINE};
}}
QTreeWidget[card="true"] QHeaderView::section:last {{ border-right: none; }}
QTreeWidget[card="true"] QHeaderView::section:hover {{ color: {TEXT1}; }}
QTreeWidget[card="true"]::branch:hover {{ background: transparent; }}

/* kulcs–érték táblázat (címkeszerkesztő): soronként vékony vonal, halvány kijelölés */
QTableWidget#tagTable {{
    background: transparent; border: none; outline: none;
    selection-background-color: {sel_bg}; selection-color: {TEXT0};
}}
QTableWidget#tagTable::item {{ padding: 4px 8px; border: none; border-bottom: 1px solid {LINE}; }}
QTableWidget#tagTable::item:hover {{ background: {BG2}; }}
QTableWidget#tagTable::item:selected {{ background: {sel_bg}; color: {TEXT0}; }}

/* cellán belüli szerkesztőmező: sötét háttér, borostyán keret */
QLineEdit#cellEditor {{
    background: {BG0}; color: {TEXT0}; border: 1px solid {ACCENT}; border-radius: 3px;
    padding: 0px 6px; selection-background-color: {ACCENT_DIM}; selection-color: {TEXT0};
}}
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
/* klasszikus böngészőfülek (pl. Beállítások → Zenetár): a kiválasztott fül egybeolvad a lappal */
QTabWidget#browserTabs::pane {{
    border: 1px solid {LINE}; border-radius: 6px; border-top-left-radius: 0; top: -1px; background: {BG0};
}}
QTabWidget#browserTabs QTabBar::tab {{
    background: {BG2}; color: {TEXT1}; padding: 7px 22px; margin-right: 3px;
    border: 1px solid {LINE}; border-bottom: none;
    border-top-left-radius: 7px; border-top-right-radius: 7px;
}}
QTabWidget#browserTabs QTabBar::tab:selected {{
    background: {BG0}; color: {TEXT0}; border-top: 2px solid {ACCENT}; margin-bottom: -1px;
}}
QTabWidget#browserTabs QTabBar::tab:hover:!selected {{ color: {TEXT0}; background: {BG1}; }}
QListWidget#settingsNav {{ background: {BG1}; border: 1px solid {LINE}; border-radius: 6px; padding: 4px; }}
QListWidget#settingsNav::item {{ padding: 9px 12px; border-radius: 4px; border-left: 2px solid transparent; }}
QListWidget#settingsNav::item:selected {{ background: {BG2}; color: {TEXT0}; border-left: 2px solid {ACCENT}; }}
QFrame#settingsPane {{ background: {BG1}; border: 1px solid {LINE}; border-radius: 6px; }}

QCheckBox, QRadioButton {{ spacing: 10px; background: transparent; }}
QCheckBox::indicator, QRadioButton::indicator {{ width: 16px; height: 16px; }}
QCheckBox::indicator {{ border: 1px solid {BORDER}; border-radius: 4px; background: {BG0}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox::indicator:disabled {{ border-color: {LINE}; background: {BG1}; }}
QCheckBox::indicator:checked:disabled {{ background: {ACCENT_DIM}; border-color: {ACCENT_DIM}; }}
QRadioButton::indicator {{ border: 1px solid {BORDER}; border-radius: 9px; background: {BG0}; }}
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
QSlider::sub-page:horizontal:disabled {{ background: {TEXT2}; }}
QSlider::handle:horizontal:disabled {{ background: {TEXT2}; }}
QSlider::groove:vertical {{ width: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::handle:vertical {{
    background: {TEXT0}; width: 10px; height: 10px; margin: 0 -3px; border-radius: 5px;
}}

QLabel {{ background: transparent; }}
QStatusBar {{ background: {BG1}; border-top: 1px solid {LINE}; color: {STATUS_FG}; font-size: 11px; }}
QStatusBar::item {{ border: none; }}
QStatusBar QPushButton#flat {{ color: {STATUS_FG}; font-size: 11px; padding: 2px 10px; }}
QStatusBar QPushButton#flat:hover {{ color: {ACCENT}; }}
QStatusBar QPushButton#flat:disabled {{ color: {TEXT1}; }}
QLabel#dim {{ color: {TEXT2}; font-size: 11px; }}
QLabel#live {{ color: {ACCENT}; font-size: 11px; font-weight: 600; letter-spacing: 1px; }}
QLabel#title {{ font-size: 19px; font-weight: 600; }}
QLabel#sectionTitle {{ color: {TEXT2}; font-size: 10px; letter-spacing: 1px; }}

QFrame#sidebar, QFrame#rightPanel, QFrame#playerBar {{ background: {BG1}; }}
QFrame#playerBar QWidget, QFrame#sidebar QWidget, QFrame#rightPanel QWidget,
QWidget#topbar QWidget {{ background: transparent; }}
/* a fenti átlátszó háttér a menüket is érintené (a menüsor menüi a felső sáv gyerekei) */
QWidget#topbar QMenu, QFrame#sidebar QMenu, QFrame#rightPanel QMenu,
QFrame#playerBar QMenu {{ background: {BG2}; }}
QFrame#playerBar QPushButton#flat:checked {{
    background: {ACCENT_DIM}; color: {CHECKED_TEXT}; border-radius: 6px;
}}
QFrame#playerBar QPushButton#play {{ background: {ACCENT}; color: {BG0}; }}
QFrame#sidebar QFrame#sep, QFrame#rightPanel QFrame#sep {{ background: {LINE}; }}
QPushButton#viewSwitch {{ padding: 6px 2px; }}
QFrame#sidebar QPushButton:checked {{ background: {ACCENT_DIM}; }}
QFrame#visualizer {{ background: {BG1}; border-top: 1px solid {LINE}; }}
QFrame#playerBar {{ border-top: 1px solid {LINE}; }}
QFrame#sidebar {{ border-right: 1px solid {LINE}; }}
QFrame#rightPanel {{ border-left: 1px solid {LINE}; }}
QFrame#sep {{ background: {LINE}; max-height: 1px; }}
QWidget#topbar {{ background: {BG1}; border-bottom: 1px solid {LINE}; }}
QFrame#opened {{ border-top: 1px solid {LINE}; }}

QToolTip {{
    background: {BG2}; color: {TEXT0}; border: 1px solid {LINE}; padding: 4px 6px;
}}

QPushButton#play {{
    background: {ACCENT}; color: {BG0}; border: none; border-radius: 17px;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; padding: 0;
}}
QPushButton#flat {{ border: none; color: {TEXT1}; font-size: 15px; padding: 4px 8px; }}
QPushButton#flat:hover {{ color: {TEXT0}; }}

/* „chip”: kattintható címke a több is választható listákhoz (pl. passthrough-kodekek) */
QPushButton#chip {{
    background: transparent; border: 1px solid {BORDER}; border-radius: 13px;
    padding: 4px 14px; color: {TEXT1};
}}
QPushButton#chip:hover {{ border-color: {TEXT1}; color: {TEXT0}; }}
QPushButton#chip:checked {{ background: {rgba(ACCENT, 0.16)}; border-color: {ACCENT}; color: {TEXT0}; }}
QPushButton#chip:checked:hover {{ background: {rgba(ACCENT, 0.24)}; }}
QPushButton#chip:disabled {{ border-color: {LINE}; color: {TEXT2}; }}
QPushButton#chip:checked:disabled {{ background: {rgba(ACCENT, 0.06)}; border-color: {ACCENT_DIM}; }}

/* az állapotsor audio-kimenet választója (ui/audio_popup.py) */
QFrame#audioPopup {{ background: {BG2}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#audioOption {{ background: transparent; border: 1px solid {LINE}; border-radius: 6px; }}
QFrame#audioOption:hover {{ background: {LINE}; }}
QFrame#audioOption[selected="true"] {{ border: 1px solid {ACCENT}; background: {BG1}; }}
QFrame#audioOption QLabel#dim {{ color: {TEXT1}; }}
QLabel#audioOptionTitle {{ color: {TEXT0}; font-weight: 600; }}
QFrame#audioOption QLabel:disabled {{ color: {TEXT2}; }}
QFrame#audioOption[selected="true"] QLabel#audioOptionTitle {{ color: {ACCENT}; }}
"""


apply_theme("dark")  # alapértelmezés; az indításkor a mentett téma felülírja
