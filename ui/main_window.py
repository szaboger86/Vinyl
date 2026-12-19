"""A Vinyl főablak váza: csak helykitöltők, zene és lejátszás még nincs."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenuBar,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from app_version import APP_CHANNEL, APP_NAME, APP_VERSION
from ui import style

# Helykitöltő borítók színei
COVER_COLORS = [
    ("#e8544a", "#d9a441"), ("#3a6ea5", "#7ac1ce"), ("#4c4f56", "#8b8f98"),
    ("#5a8f5a", "#b7d97a"), ("#8a4fa0", "#d99ad0"), ("#a05a3a", "#e0b080"),
    ("#2f6f73", "#7ad1c0"), ("#a03a5a", "#e07a90"),
]


def cover_pixmap(c1: str, c2: str, size: int) -> QPixmap:
    """Színátmenetes négyzet – egyelőre ez játssza a borítót."""
    pm = QPixmap(size, size)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0, QColor(c1))
    grad.setColorAt(1, QColor(c2))
    p = QPainter(pm)
    p.fillRect(0, 0, size, size, grad)
    p.end()
    return pm


def separator() -> QFrame:
    line = QFrame()
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


class VisualizerBar(QFrame):
    """Helykitöltő vizualizáció-sáv: halvány, mozdulatlan oszlopok."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("visualizer")
        self.setFixedHeight(48)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        color = QColor(style.ACCENT_DIM)
        w, h = self.width(), self.height()
        bar_w, gap = 4, 3
        n = w // (bar_w + gap)
        for i in range(n):
            # kiszámítható, szép hullámforma – nem valódi hang
            level = 0.15 + 0.5 * abs(((i * 7) % 23) / 23 - 0.5) * 2 * (1 - i / (n * 1.4))
            bh = int(level * (h - 10))
            p.fillRect(i * (bar_w + gap) + 8, h - 4 - bh, bar_w, bh, color)
        p.end()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} – {APP_CHANNEL}")
        self.resize(1280, 780)
        self.setMinimumSize(900, 560)

        self._build_top_bar()

        # --- három oszlop ---
        self.right_panel = self._build_right_panel()
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_sidebar())
        splitter.addWidget(self._build_center())
        splitter.addWidget(self.right_panel)
        splitter.setSizes([250, 700, 320])
        splitter.setStretchFactor(1, 1)

        # --- alsó sávok ---
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(splitter, 1)
        lay.addWidget(VisualizerBar())
        lay.addWidget(self._build_player_bar())
        self.setCentralWidget(central)

    # ---------- felső sáv: menü + keresés ----------
    def _build_top_bar(self) -> None:
        menubar = QMenuBar()

        file_menu = menubar.addMenu("Fájl")
        file_menu.addAction("Mappa hozzáadása a tárhoz…")
        file_menu.addAction("Könyvtár frissítése").setShortcut(QKeySequence("F5"))
        file_menu.addSeparator()
        quit_action = QAction("Kilépés", self)
        quit_action.setShortcut(QKeySequence("Ctrl+Q"))
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        view_menu = menubar.addMenu("Nézet")
        view_menu.addAction("Előadó szerint")
        view_menu.addAction("Album szerint")
        view_menu.addAction("Mappa szerint")
        view_menu.addSeparator()
        self.toggle_right = QAction("Jobb panel", self)
        self.toggle_right.setCheckable(True)
        self.toggle_right.setChecked(True)
        self.toggle_right.toggled.connect(lambda on: self.right_panel.setVisible(on))
        view_menu.addAction(self.toggle_right)

        tools_menu = menubar.addMenu("Eszközök")
        tools_menu.addAction("Equalizer…")
        tools_menu.addAction("Audio kimenet…")
        tools_menu.addSeparator()
        tools_menu.addAction("Beállítások…")

        search = QLineEdit()
        search.setPlaceholderText("Keresés — előadó, album, szám, fájlnév…")
        search.setMaximumWidth(420)

        bar = QWidget()
        bar.setObjectName("topbar")
        bar.setStyleSheet(f"QWidget#topbar {{ background: {style.BG1}; border-bottom: 1px solid {style.LINE}; }}")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 3, 6, 3)
        row.addWidget(menubar)
        row.addStretch(1)
        row.addWidget(search, 3)
        row.addStretch(1)
        # a menüsor ugyanolyan széles helyet foglaljon, hogy a kereső középen legyen
        spacer = QWidget()
        spacer.setFixedWidth(180)
        row.addWidget(spacer)
        self.setMenuWidget(bar)

    # ---------- bal oldal ----------
    def _build_sidebar(self) -> QWidget:
        box = QFrame()
        box.setObjectName("sidebar")
        box.setMinimumWidth(200)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        switch = QHBoxLayout()
        switch.setContentsMargins(10, 10, 10, 8)
        switch.setSpacing(4)
        group = QButtonGroup(self)
        group.setExclusive(True)
        for i, name in enumerate(("Előadó", "Album", "Mappa")):
            b = QPushButton(name)
            b.setCheckable(True)
            b.setChecked(i == 0)
            group.addButton(b)
            switch.addWidget(b)
        lay.addLayout(switch)
        lay.addWidget(separator())

        lst = QListWidget()
        for name in ("Amon Tobin", "Aphex Twin", "Boards of Canada", "Bonobo",
                     "Cornelius", "Four Tet", "Fennesz", "Mogwai", "Nils Frahm", "Tycho"):
            lst.addItem(name)
        lst.setCurrentRow(4)
        lay.addWidget(lst, 1)

        lay.addWidget(separator())
        foot = QLabel("  34 előadó  ·  186 album")
        foot.setObjectName("dim")
        foot.setFixedHeight(28)
        lay.addWidget(foot)
        return box

    # ---------- közép ----------
    def _build_center(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        title = QLabel("Cornelius")
        title.setObjectName("title")
        sub = QLabel("3 album · 1997–2006")
        sub.setObjectName("dim")
        head.setSpacing(12)
        head.addWidget(title)
        head.addWidget(sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(separator())

        # albumrács
        grid = QListWidget()
        grid.setViewMode(QListWidget.IconMode)
        grid.setResizeMode(QListWidget.Adjust)
        grid.setMovement(QListWidget.Static)
        grid.setIconSize(QSize(148, 148))
        grid.setGridSize(QSize(172, 200))
        grid.setSpacing(6)
        grid.setWordWrap(True)
        grid.setContentsMargins(18, 14, 18, 0)
        albums = [("Fantasma", 1997), ("Point", 2001), ("Sensuous", 2006),
                  ("Album 4", 2010), ("Album 5", 2012), ("Album 6", 2015),
                  ("Album 7", 2018), ("Album 8", 2021)]
        for (name, year), (c1, c2) in zip(albums, COVER_COLORS):
            item = QListWidgetItem(QIcon(cover_pixmap(c1, c2, 148)), f"{name}\n{year}")
            item.setTextAlignment(Qt.AlignHCenter)
            grid.addItem(item)
        grid.setCurrentRow(1)
        lay.addWidget(grid, 3)

        # „kinyitott” album: számlista (helykitöltő)
        lay.addWidget(separator())
        opened = QWidget()
        orow = QHBoxLayout(opened)
        orow.setContentsMargins(24, 14, 24, 14)
        orow.setSpacing(18)
        cover = QLabel()
        cover.setPixmap(cover_pixmap(*COVER_COLORS[1], 120))
        cover.setFixedSize(120, 120)
        orow.addWidget(cover, 0, Qt.AlignTop)

        info = QVBoxLayout()
        h = QLabel("Point")
        h.setStyleSheet("font-size: 17px; font-weight: 600;")
        meta = QLabel("Cornelius · 2001 · 44:12")
        meta.setObjectName("dim")
        info.addWidget(h)
        info.addWidget(meta)
        tracks = QListWidget()
        for n, (t, d) in enumerate([("Bug House", "4:58"), ("Point of View Point", "3:41"),
                                    ("Brazil", "3:20"), ("Smoke", "4:07"),
                                    ("Drop", "5:33"), ("Tone Twilight Zone", "4:44")], 1):
            tracks.addItem(f"{n:02d}    {t}    —    {d}")
        info.addWidget(tracks, 1)
        orow.addLayout(info, 1)
        lay.addWidget(opened, 2)
        return box

    # ---------- jobb panel ----------
    def _build_right_panel(self) -> QWidget:
        box = QFrame()
        box.setObjectName("rightPanel")
        box.setMinimumWidth(240)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lbl = QLabel("  LEJÁTSZÁSI LISTA")
        lbl.setObjectName("sectionTitle")
        lbl.setFixedHeight(32)
        lay.addWidget(lbl)
        lay.addWidget(separator())
        playlist = QListWidget()
        for n, t in enumerate(["Bug House", "Point of View Point", "Brazil", "Smoke", "Drop"], 1):
            playlist.addItem(f"{n:02d}   {t}")
        playlist.setCurrentRow(1)
        lay.addWidget(playlist, 3)

        lay.addWidget(separator())
        lbl2 = QLabel("  INFÓ AZ INTERNETRŐL")
        lbl2.setObjectName("sectionTitle")
        lbl2.setFixedHeight(32)
        lay.addWidget(lbl2)
        lay.addWidget(separator())

        info = QWidget()
        ilay = QVBoxLayout(info)
        ilay.setContentsMargins(14, 12, 14, 12)
        cover = QLabel()
        cover.setPixmap(cover_pixmap(*COVER_COLORS[1], 150))
        cover.setFixedSize(150, 150)
        ilay.addWidget(cover, 0, Qt.AlignHCenter)
        text = QLabel("Itt lesz majd az előadóról és az albumról szóló, "
                      "internetről letöltött leírás.")
        text.setObjectName("dim")
        text.setWordWrap(True)
        ilay.addWidget(text)
        ilay.addStretch(1)
        lay.addWidget(info, 2)
        return box

    # ---------- lejátszósáv ----------
    def _build_player_bar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("playerBar")
        bar.setFixedHeight(76)
        row = QHBoxLayout(bar)
        row.setContentsMargins(18, 0, 18, 0)
        row.setSpacing(18)

        # most szól
        np = QHBoxLayout()
        cover = QLabel()
        cover.setPixmap(cover_pixmap(*COVER_COLORS[1], 46))
        cover.setFixedSize(46, 46)
        np.addWidget(cover)
        txt = QVBoxLayout()
        txt.setSpacing(0)
        t1 = QLabel("Point of View Point")
        t1.setStyleSheet("font-weight: 600;")
        t2 = QLabel("Cornelius — Point")
        t2.setObjectName("dim")
        txt.addStretch(1)
        txt.addWidget(t1)
        txt.addWidget(t2)
        txt.addStretch(1)
        np.addLayout(txt)
        npw = QWidget()
        npw.setFixedWidth(240)
        npw.setLayout(np)
        row.addWidget(npw)

        # gombok + haladássáv
        mid = QVBoxLayout()
        mid.setSpacing(4)
        btns = QHBoxLayout()
        btns.addStretch(1)
        for sym, name in (("⇄", "Kevert"), ("⏮", "Előző"), ("▶", "Lejátszás"),
                          ("⏭", "Következő"), ("⟳", "Ismétlés")):
            b = QPushButton(sym)
            b.setToolTip(name)
            b.setObjectName("play" if name == "Lejátszás" else "flat")
            btns.addWidget(b)
        btns.addStretch(1)
        mid.addLayout(btns)

        scrub = QHBoxLayout()
        left = QLabel("1:23")
        left.setObjectName("dim")
        right = QLabel("3:41")
        right.setObjectName("dim")
        slider = QSlider(Qt.Horizontal)
        slider.setRange(0, 100)
        slider.setValue(38)
        scrub.addWidget(left)
        scrub.addWidget(slider, 1)
        scrub.addWidget(right)
        mid.addLayout(scrub)
        row.addLayout(mid, 1)

        # hangerő
        vol = QHBoxLayout()
        vol.addWidget(QLabel("🔊"))
        vs = QSlider(Qt.Horizontal)
        vs.setRange(0, 100)
        vs.setValue(65)
        vs.setFixedWidth(90)
        vol.addWidget(vs)
        volw = QWidget()
        volw.setFixedWidth(150)
        volw.setLayout(vol)
        row.addWidget(volw)
        return bar
