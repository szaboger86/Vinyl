"""A Vinyl főablak váza: csak helykitöltők, zene és lejátszás még nincs."""

import zlib
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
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
from library.db import Library
from library.worker import ScanWorker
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


def cover_for(name: str, size: int) -> QPixmap:
    """Amíg nincs valódi borító: az album nevéből képzett, mindig ugyanaz a színátmenet."""
    c1, c2 = COVER_COLORS[zlib.crc32(name.encode()) % len(COVER_COLORS)]
    return cover_pixmap(c1, c2, size)


def fmt_time(seconds: float) -> str:
    seconds = int(round(seconds or 0))
    h, rest = divmod(seconds, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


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

        self.library = Library()
        self.worker: ScanWorker | None = None
        self.current_artist: str | None = None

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

        self.reload_library()

    # ---------- felső sáv: menü + keresés ----------
    def _build_top_bar(self) -> None:
        menubar = QMenuBar()

        file_menu = menubar.addMenu("Fájl")
        self.add_folder_action = QAction("Mappa hozzáadása a tárhoz…", self)
        self.add_folder_action.setShortcut(QKeySequence("Ctrl+O"))
        self.add_folder_action.triggered.connect(self.add_folder)
        file_menu.addAction(self.add_folder_action)
        self.rescan_action = QAction("Könyvtár frissítése", self)
        self.rescan_action.setShortcut(QKeySequence("F5"))
        self.rescan_action.triggered.connect(self.rescan)
        file_menu.addAction(self.rescan_action)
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

        self.artist_list = QListWidget()
        self.artist_list.currentItemChanged.connect(self._artist_selected)
        lay.addWidget(self.artist_list, 1)

        lay.addWidget(separator())
        self.sidebar_footer = QLabel()
        self.sidebar_footer.setObjectName("dim")
        self.sidebar_footer.setFixedHeight(28)
        lay.addWidget(self.sidebar_footer)
        return box

    # ---------- közép ----------
    def _build_center(self) -> QWidget:
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        self.center_title = QLabel()
        self.center_title.setObjectName("title")
        self.center_sub = QLabel()
        self.center_sub.setObjectName("dim")
        head.setSpacing(12)
        head.addWidget(self.center_title)
        head.addWidget(self.center_sub, 0, Qt.AlignBottom)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(separator())

        # albumrács
        self.album_grid = QListWidget()
        grid = self.album_grid
        grid.setViewMode(QListWidget.IconMode)
        grid.setResizeMode(QListWidget.Adjust)
        grid.setMovement(QListWidget.Static)
        grid.setIconSize(QSize(148, 148))
        grid.setGridSize(QSize(172, 200))
        grid.setSpacing(6)
        grid.setWordWrap(True)
        grid.currentItemChanged.connect(self._album_selected)
        lay.addWidget(grid, 3)

        # „kinyitott” album: számlista
        lay.addWidget(separator())
        opened = QWidget()
        orow = QHBoxLayout(opened)
        orow.setContentsMargins(24, 14, 24, 14)
        orow.setSpacing(18)
        self.open_cover = QLabel()
        self.open_cover.setFixedSize(120, 120)
        orow.addWidget(self.open_cover, 0, Qt.AlignTop)

        info = QVBoxLayout()
        self.open_title = QLabel()
        self.open_title.setStyleSheet("font-size: 17px; font-weight: 600;")
        self.open_meta = QLabel()
        self.open_meta.setObjectName("dim")
        info.addWidget(self.open_title)
        info.addWidget(self.open_meta)
        self.track_list = QListWidget()
        info.addWidget(self.track_list, 1)
        orow.addLayout(info, 1)
        lay.addWidget(opened, 2)
        return box

    # ---------- zenetár ----------
    def add_folder(self) -> None:
        """Mappa-tallózó ablak: kiválasztott mappa felvétele és beolvasása."""
        if self.worker:
            return
        start = str(Path.home() / "Zenék") if (Path.home() / "Zenék").is_dir() else str(Path.home())
        path = QFileDialog.getExistingDirectory(self, "Zenemappa kiválasztása", start)
        if not path:
            return
        folder_id, state = self.library.add_folder(path)
        if state == "exists":
            self.statusBar().showMessage("Ez a mappa (vagy egy fölötte lévő) már a tárban van.", 6000)
            return
        self._start_scan([folder_id])

    def rescan(self) -> None:
        """Az összes felvett mappa újraolvasása (csak a változásokat)."""
        if self.worker:
            return
        if not self.library.folders():
            self.statusBar().showMessage("Még nincs mappa a tárban – Fájl → Mappa hozzáadása.", 6000)
            return
        self._start_scan(None)

    def _start_scan(self, folder_ids: list[int] | None) -> None:
        self.add_folder_action.setEnabled(False)
        self.rescan_action.setEnabled(False)
        self.worker = ScanWorker(folder_ids)
        self.worker.folder_started.connect(lambda p: self.statusBar().showMessage(f"Beolvasás: {p}"))
        self.worker.progress.connect(
            lambda done, total, _f: self.statusBar().showMessage(f"Beolvasás… {done} / {total} fájl")
        )
        self.worker.finished_scan.connect(self._scan_finished)
        self.worker.start()

    def _scan_finished(self, stats) -> None:
        self.worker.wait()
        self.worker = None
        self.add_folder_action.setEnabled(True)
        self.rescan_action.setEnabled(True)
        self.reload_library()
        msg = f"Kész: {stats.new_or_changed} új/módosított szám"
        if stats.removed:
            msg += f", {stats.removed} eltűnt"
        if stats.unreadable:
            msg += f", {stats.unreadable} fájl címkéje nem olvasható"
        self.statusBar().showMessage(msg, 10000)

    def reload_library(self) -> None:
        """A bal lista és a számlálók újratöltése az adatbázisból."""
        artists, albums, tracks = self.library.totals()
        self.sidebar_footer.setText(f"  {artists} előadó  ·  {albums} album  ·  {tracks} szám")
        keep = self.current_artist
        self.artist_list.blockSignals(True)
        self.artist_list.clear()
        for name, n_albums in self.library.artists():
            item = QListWidgetItem(name)
            item.setData(Qt.UserRole, name)
            item.setToolTip(f"{n_albums} album")
            self.artist_list.addItem(item)
        self.artist_list.blockSignals(False)

        if not tracks:
            self.current_artist = None
            self.album_grid.clear()
            self.track_list.clear()
            self.open_cover.clear()
            self.open_title.clear()
            self.open_meta.clear()
            self.center_title.setText("Üres a zenetár")
            self.center_sub.setText("Fájl → Mappa hozzáadása a tárhoz…")
            return
        row = 0
        for i in range(self.artist_list.count()):
            if self.artist_list.item(i).data(Qt.UserRole) == keep:
                row = i
                break
        self.artist_list.setCurrentRow(row)
        self._artist_selected(self.artist_list.currentItem(), None)

    def _artist_selected(self, item, _previous) -> None:
        if item is None:
            return
        artist = item.data(Qt.UserRole)
        self.current_artist = artist
        albums = self.library.albums(artist)
        years = [a[1] for a in albums if a[1]]
        span = ""
        if years:
            span = f" · {min(years)}" if min(years) == max(years) else f" · {min(years)}–{max(years)}"
        self.center_title.setText(artist)
        self.center_sub.setText(f"{len(albums)} album{span}")

        self.album_grid.blockSignals(True)
        self.album_grid.clear()
        for name, year, n, _dur in albums:
            it = QListWidgetItem(QIcon(cover_for(name, 148)), f"{name}\n{year or ''}")
            it.setTextAlignment(Qt.AlignHCenter)
            it.setData(Qt.UserRole, name)
            it.setToolTip(f"{n} szám")
            self.album_grid.addItem(it)
        self.album_grid.blockSignals(False)
        if albums:
            self.album_grid.setCurrentRow(0)
            self._album_selected(self.album_grid.currentItem(), None)

    def _album_selected(self, item, _previous) -> None:
        if item is None or self.current_artist is None:
            return
        album = item.data(Qt.UserRole)
        tracks = self.library.tracks(self.current_artist, album)
        total = sum(t[3] for t in tracks)
        self.open_cover.setPixmap(cover_for(album, 120))
        self.open_title.setText(album)
        self.open_meta.setText(f"{self.current_artist} · {len(tracks)} szám · {fmt_time(total)}")
        self.track_list.clear()
        for n, (no, title, _artist, dur, path) in enumerate(tracks, 1):
            row = QListWidgetItem(f"{no or n:02d}    {title}    —    {fmt_time(dur)}")
            row.setToolTip(path)
            self.track_list.addItem(row)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self.worker:
            self.worker.stop()
            self.worker.wait()
        # bezáráskor a listák már ne kérdezzenek az (épp lezárt) adatbázisból
        self.artist_list.blockSignals(True)
        self.album_grid.blockSignals(True)
        self.library.close()
        super().closeEvent(event)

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
