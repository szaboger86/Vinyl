"""A Vinyl főablak váza: csak helykitöltők, zene és lejátszás még nincs."""

import json
import logging
import os
import random
import zlib
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QFile, QIODevice, QPoint, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QGuiApplication,
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QImageReader,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QAbstractItemView,
    QMenu,
    QMenuBar,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QStyleOptionSlider,
    QSystemTrayIcon,
    QTreeWidget,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import app_log
from app_paths import CACHE_DIR, app_settings
from app_version import APP_CHANNEL, APP_NAME, APP_VERSION
from library import duplicates, playlist_file
from library.covers import cover_for_track, embedded_cover, find_artist_cover, forget_covers
from library.db import Library
from library.now_playing import NowPlaying
from library import claude_account, midi, nas
from library.radio import Station, is_slogan
from library.radio_store import RadioStore
from library.scanner import rescan_files
from library.storage import StorageRegistry
from library.tags import is_writable
from library.wishlist import Wishlist
from library.worker import CoverSearchWorker, ScanWorker
from player.engine import MPV_ERROR, Player
from player.diagnose import output_blocker
from player.hdmi import SinkWatcher, alsa_device_for, pipewire_hdmi_name
from player.soundbar import SoundbarVolume

try:
    from player.spectrum import SpectrumAnalyzer
    SPECTRUM_ERROR = ""
except ImportError as exc:  # nincs numpy: a vizualizáció nélkül is megy a program
    SpectrumAnalyzer = None
    SPECTRUM_ERROR = f"hiányzik a numpy ({exc})"
try:
    from ui.mpris import Mpris, metadata as mpris_metadata
except ImportError:  # nincs QtDBus: az asztal médiavezérlője nélkül is megy a program
    Mpris = None
from ui import style
from ui.about_dialog import AboutDialog
from ui.audio_popup import AudioOutputPopup
from ui.duplicates_panel import DuplicatesPanel, DuplicatesWindow
from ui.equalizer_panel import EqualizerPanel, EqualizerWindow
from ui.folder_tree import fill_tree
from ui.osd import VolumeOsd
from ui.self_test import SelfTestWindow, self_test_available
from ui.sound_check import SoundCheckWindow
from ui.media_info import MediaInfoDialog
from ui.troubleshoot_window import TroubleshootWindow
from ui.effects_settings import fade_times
from ui.midi_settings import active_soundfont, chosen_soundfonts, midi_gain
from ui.toast import Toast
from ui.icons import app_icon
from ui.info_panel import InfoPanel
from ui.notifier import Notifier, enabled as notify_enabled
from ui.playlist_widget import PlaylistList
from ui.radio_panel import RadioPanel, RadioSide, RadioTree, saved_layout, station_pixmap
from ui.track_table import ROLE_TRACKS, TrackList, split_mka_name, tracks_from_label
from ui.settings_dialog import BACKENDS, SettingsDialog, audio_output_args
from ui.side_tabs import SideTabs
from ui.nas_panel import NasSide
from ui.cover_manager import CoverManagerWindow
from ui.storage_window import StorageWindow
from ui.stream_dialog import StreamDialog
from ui.tag_editor import TagEditor, TagEditorDialog
from ui.library_folders import LibraryFoldersPanel
from ui.visualizer import VisualizerBar, VizSource, WinampCanvas, WinampWindow
from ui.wishlist_panel import WishlistPanel

VIEWS = ("artist", "album", "folder", "radio", "nas")  # Előadó / Album / Mappa / Rádió / NAS
LOCAL_VIEWS = (("artist", "Előadó"), ("album", "Album"), ("folder", "Mappa"))
# a bal szélső függőleges fülek; a Helyi fül panelje a fenti három nézet között vált
SOURCES = (("local", "Helyi"), ("nas", "NAS"), ("radio", "Rádió"))


def source_of(view: str) -> str:
    """Melyik bal szélső fülhöz tartozik a nézet."""
    return view if view in ("radio", "nas") else "local"
ICON_KEY = Qt.UserRole + 1     # a lista elemének „honnan töltsük az ikont” adata
ICON_LOADED = Qt.UserRole + 2  # igaz, ha az ikon már a végleges
SEARCH_HINT = "Szűrés — előadó, album, szám, fájlnév…   (Ctrl+F)"
RADIO_SEARCH_HINT = "Szűrés — állomás, műfaj…   (Ctrl+F)"
LIST_ICON = 40                 # a bal oldali listák ikonmérete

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


_cover_cache: dict[tuple[str, int], QPixmap] = {}


def _square_from_reader(reader: QImageReader, size: int) -> QPixmap | None:
    """Beolvasott kép négyzetre vágva (középen), gyorsan kicsinyítve."""
    reader.setAutoTransform(True)
    src = reader.size()
    if src.isValid() and src.width() and src.height():
        # a rövidebb oldal legyen `size`; dekódolás közben kicsinyít (nagy képnél is gyors)
        scale = size / min(src.width(), src.height())
        if scale < 1:
            reader.setScaledSize(QSize(max(round(src.width() * scale), size),
                                       max(round(src.height() * scale), size)))
    img = reader.read()
    if img.isNull():
        return None
    x, y = (img.width() - size) // 2, (img.height() - size) // 2
    pm = QPixmap.fromImage(img.copy(max(x, 0), max(y, 0), size, size))
    if pm.width() != size or pm.height() != size:
        pm = pm.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return pm


def _load_square(path: str, size: int) -> QPixmap | None:
    """Borító a képfájlból (a mappából) vagy – `beagyazott:` előtaggal – a zenefájlból."""
    key = (path, size)
    if key in _cover_cache:
        return _cover_cache[key]
    pm = None
    if path.startswith("beagyazott:"):
        data = embedded_cover(path.removeprefix("beagyazott:"))
        if data:
            buf = QBuffer()
            buf.setData(QByteArray(data))
            buf.open(QIODevice.ReadOnly)
            pm = _square_from_reader(QImageReader(buf), size)
    else:
        pm = _square_from_reader(QImageReader(path), size)
    if pm:
        _cover_cache[key] = pm
    return pm


def cover_for(name: str, size: int, track_path: str | None = None) -> QPixmap:
    """Az album borítója: a mappában talált kép, utána a zenefájlba ágyazott kép,
    ennek hiányában az album nevéből képzett (mindig ugyanolyan) színátmenet."""
    if track_path:
        for source in (cover_for_track(track_path), "beagyazott:" + track_path):
            if source:
                pm = _load_square(source, size)
                if pm:
                    return pm
    c1, c2 = COVER_COLORS[zlib.crc32(name.encode()) % len(COVER_COLORS)]
    return cover_pixmap(c1, c2, size)


_tile_cache: dict[tuple[str, int], QPixmap] = {}


def letter_tile(text: str, size: int) -> QPixmap:
    """Semleges csempe az első betűvel – ez látszik, amíg/ha nincs kép."""
    key = (text[:1].upper(), size)
    if key not in _tile_cache:
        pm = QPixmap(size, size)
        pm.fill(QColor(style.BG2))
        p = QPainter(pm)
        p.setPen(QColor(style.TEXT2))
        font = p.font()
        font.setPixelSize(int(size * 0.5))
        p.setFont(font)
        p.drawText(pm.rect(), Qt.AlignCenter, key[0])
        p.end()
        _tile_cache[key] = pm
    return _tile_cache[key]


SKIP_FAILED_DELAY = 1000  # ms: hibás fájl után ennyi idő múlva jön a következő szám


def fmt_time(seconds: float) -> str:
    seconds = int(round(seconds or 0))
    h, rest = divmod(seconds, 3600)
    m, sec = divmod(rest, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


class ClickSlider(QSlider):
    """Csúszka, ami kattintásra oda ugrik, ahová kattintottak (és onnan húzható is)."""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            style = self.style()
            groove = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderGroove, self)
            handle = style.subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
            span = max(groove.width() - handle.width(), 1)
            x = int(event.position().x()) - groove.x() - handle.width() // 2
            self.setValue(QStyle.sliderValueFromPosition(
                self.minimum(), self.maximum(), x, span))
        super().mousePressEvent(event)  # innen indulhat a húzás is


class VolumeSlider(ClickSlider):
    """Hangerőcsúszka: `fine` módban a görgő kattanásonként 1%-ot lép (a Qt alapból 3-at)."""

    fine = False

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self._wheel = 0

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.fine:
            super().wheelEvent(event)
            return
        # egy kattanás 120 egység; a finom görgők és érintőpadok kisebb adagokban küldik
        self._wheel += event.angleDelta().y()
        steps = int(self._wheel / 120)
        self._wheel -= steps * 120
        if steps:
            self.setValue(self.value() + steps)
        event.accept()


def separator() -> QFrame:
    line = QFrame()
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


LOG = logging.getLogger("vinyl.ui")


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {APP_VERSION} – {APP_CHANNEL}")
        self.resize(1280, 780)
        self.setMinimumSize(900, 560)

        self.library = Library()
        self.worker: ScanWorker | None = None
        self.folders_panel: LibraryFoldersPanel | None = None  # csak amíg a Beállítások nyitva
        self.settings_dialog: SettingsDialog | None = None
        self.storage_window: StorageWindow | None = None  # első megnyitáskor jön létre
        self.cover_window: CoverManagerWindow | None = None  # első megnyitáskor jön létre
        self.cover_worker: CoverSearchWorker | None = None  # borítók keresése az interneten
        self.tag_dialog: TagEditorDialog | None = None
        self._scan_state = (False, "", 0, 0)  # (fut-e, felirat, kész, összes) – a Beállításoknak
        self.current_artist: str | None = None
        self.settings = app_settings()
        self.muted = self.settings.value("muted", False, type=bool)
        self.soundbar: SoundbarVolume | None = None  # a soundbar saját hangereje (közvetlen módban)
        self._output_fallback = False
        self._migrate_settings()
        self.query = ""  # a szűrősáv aktuális szövege
        self._badge_paths: list[str] = []
        self.notifier = Notifier(self)
        self.mpris: Mpris | None = None   # az ablak felépítése után jön létre
        self._mpris_cover = ("", "")      # (mihez tartozik, a borító fájlja)
        self._volume_note = QTimer(self)  # húzásnál, görgetésnél ne minden lépés küldjön értesítést
        self._volume_note.setSingleShot(True)
        self._volume_note.setInterval(120)
        self._volume_note.timeout.connect(self._notify_volume)
        self.tray: QSystemTrayIcon | None = None
        self._quitting = False       # igaz, ha tényleg ki akarunk lépni (nem csak a tálcára zárni)
        self._close_to_tray = False
        self._cleaned = False        # a takarítás csak egyszer fusson le
        self.setWindowIcon(app_icon())
        self.view = self.settings.value("view", "artist")
        if self.view not in VIEWS:
            self.view = "artist"
        self.current_dir: str | None = None
        self._icon_target = None  # (lista, betöltő függvény) – a háttérben töltődő ikonok
        self._icon_timer = QTimer(self)
        self._icon_timer.setInterval(15)
        self._icon_timer.timeout.connect(self._icon_tick)
        self._grid_sizes: list[int] | None = None
        self.queue: list[dict] = []
        self.queue_index = -1
        self._soundbar_waiting = False    # a soundbar-kérdés után várunk a lejátszás indításával
        self._soundbar_confirmed = False  # a program futása alatt egyszer kérdezünk rá
        self._output_fallback = False     # a mentett kimenet nem nyílt meg: ideiglenesen az automatikus szól
        self._failed_in_row = 0           # egymás után ennyi szám nem volt lejátszható
        self.troubleshooter: TroubleshootWindow | None = None  # első megnyitáskor jön létre
        self.sound_check: SoundCheckWindow | None = None  # „Miért nem szól?”, első megnyitáskor jön létre
        self.self_test: SelfTestWindow | None = None  # Önellenőrzés, első megnyitáskor jön létre
        self._auto_next = False           # igaz, ha a szám magától ért véget (nem kérdezünk rá)
        self.shuffle = self.settings.value("shuffle", False, type=bool)
        self.repeat = self.settings.value("repeat", False, type=bool)
        self.order: list[int] = []  # a lejátszás sorrendje (a queue indexei); kevertnél véletlen
        self.order_pos = 0
        self._duration = 0.0
        self._seeking = False
        try:
            self.player: Player | None = Player()
        except RuntimeError:
            self.player = None

        self._build_top_bar()

        # az online rádió nézete
        self.radio_playing: Station | None = None  # a lejátszósávon lévő állomás (leállítva is)
        self.radio_on = False  # szól, vagy szólnia kellene (csatlakozik)
        self.radio_store = RadioStore()
        self.radio_panel = RadioPanel(self.radio_store.stations(), saved_layout(self.settings))
        self.radio_side = RadioSide()
        for st in reversed(self.radio_store.history(self.radio_panel.stations)):
            self.radio_side.add_history(st)
        self.radio_side.history_cleared.connect(self.radio_store.clear_history)
        for song in reversed(self.radio_store.songs()):
            self.radio_side.add_song(*song)
        self.radio_side.songs_cleared.connect(self.radio_store.clear_songs)
        self.now_playing = NowPlaying(self)  # számcím a honlapról, ahol az adás nem küldi
        self.now_playing.title.connect(self._set_radio_title)
        self.radio_tree = RadioTree(self.radio_panel)
        self.radio_tree.category_changed.connect(self.radio_panel.set_category)
        self.radio_panel.selected.connect(self.radio_side.show_station)
        self.radio_panel.activated.connect(self._radio_activated)
        self.radio_panel.toggled.connect(self._radio_toggled)
        self.radio_panel.favorite_changed.connect(self._radio_favorite_changed)
        self.radio_panel.add_requested.connect(self._add_stream)
        self.radio_panel.edit_requested.connect(self._edit_stream)
        self.radio_panel.delete_requested.connect(self._delete_stream)
        self.radio_panel.layout_changed.connect(lambda v: self.settings.setValue("radio/layout", v))
        self.radio_side.station_activated.connect(self._radio_activated)

        # --- három oszlop ---
        self.right_panel = self._build_right_panel()
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_sidebar())
        # középen a zenetár, vagy helyette a beszerzési lista
        self.wishlist_panel = WishlistPanel(Wishlist())
        self.center_stack = QStackedWidget()
        self.center_stack.addWidget(self._build_center())
        self.center_stack.addWidget(self.wishlist_panel)
        splitter.addWidget(self.center_stack)
        splitter.addWidget(self.right_panel)
        splitter.setSizes([250, 700, 320])
        splitter.setStretchFactor(1, 1)
        # az állítható felosztások, és amit kilépéskor megjegyzünk
        self.splitters = {
            "layout/columns": splitter,
            "layout/center": self.center_splitter,
            "layout/right": self.right_splitter,
        }
        for key, sp in self.splitters.items():
            state = self.settings.value(key)
            if state:
                sp.restoreState(state)
        self._set_layout_locked(self.lock_layout_action.isChecked())

        # --- alsó sávok ---
        central = QWidget()
        lay = QVBoxLayout(central)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(splitter, 1)
        self.analyzer = SpectrumAnalyzer() if SpectrumAnalyzer else None
        self.viz_source = VizSource(self.player, self.analyzer)
        self.viz_source.on_unavailable = self._viz_unavailable
        self.viz_canvas = WinampCanvas(self.viz_source)
        self.viz_window = WinampWindow(self.viz_canvas, self.settings, self)
        self.viz_canvas.dock_requested.connect(self._dock_viz)
        self.viz_canvas.undock_requested.connect(self._undock_viz)
        self.viz_canvas.fullscreen_requested.connect(self.viz_window.toggle_fullscreen)
        self.viz_canvas.close_requested.connect(self._close_viz)
        self.viz_canvas.double_clicked.connect(
            lambda: self._undock_viz() if self.viz_canvas.docked
            else self.viz_window.toggle_fullscreen())
        self.visualizer = VisualizerBar(self.settings, self.viz_source)
        self.visualizer.winamp_requested.connect(self._open_visualizer)
        lay.addWidget(self.visualizer)
        self.visualizer.setVisible(self.settings.value("viz/bar_visible", True, type=bool))
        lay.addWidget(self._build_player_bar())
        self.setCentralWidget(central)

        if not self.analyzer:
            self._viz_unavailable(SPECTRUM_ERROR)

        if self.player:
            p = self.player
            p.position_changed.connect(self._on_position)
            p.duration_changed.connect(self._on_duration)
            p.playing_changed.connect(self._on_playing_changed)
            p.track_ended.connect(self._on_track_ended)
            p.failed.connect(self._on_play_failed)
            p.stream_state.connect(self._radio_state)
            p.stream_title.connect(self._set_radio_title)
            p.stream_failed.connect(self._radio_failed)
            p.bitstream_failed.connect(lambda msg: self.statusBar().showMessage(msg, 15000))
            p.output_status.connect(self._output_status)
            p.output_failed.connect(self._audio_output_failed)
            p.midi_loaded.connect(self._midi_loaded)
            p.midi_switch_failed.connect(lambda msg: self.statusBar().showMessage(msg, 15000))
            p.safety_pause.connect(lambda msg: self.statusBar().showMessage(msg, 20000))
            self.soundbar = SoundbarVolume(p, self.settings, self)
            self.soundbar.changed.connect(self._soundbar_changed)
            self.sink_watcher = SinkWatcher(self)
            self.sink_watcher.changed.connect(self._configure_soundbar)
            self.osd_toast = Toast(self)
            self.output_toast = Toast(self)
            self.osd = VolumeOsd(lambda text: self.osd_toast.show_message(text, "info", 1500), self)
            self.soundbar.remote_changed.connect(self._soundbar_remote)
            self.soundbar.message.connect(lambda msg: self.statusBar().showMessage(msg, 10000))
            p.set_volume(self.vol_slider.value())
            p.set_muted(self.muted)
            self.eq_panel.changed.connect(p.set_equalizer)
            p.output_changed.connect(self._update_audio_status)
            p.tracks_changed.connect(self._refresh_track_links)
            self._resolve_direct_device()
            self._apply_volume_settings()
            p.set_audio_output(*audio_output_args(self.settings))
            self.eq_panel.apply()  # a mentett beállítás érvényesítése
        else:
            self.statusBar().showMessage(
                "A lejátszás nem érhető el: hiányzik a python-mpv vagy a libmpv2 "
                f"({MPV_ERROR})")

        self._build_status_bar()
        if self.player:
            self._configure_soundbar()
        self._restore_queue()
        self._set_view(self.view, reload=False)
        if self.source != "nas" and any(nas.is_nas_path(t["path"]) for t in self.queue):
            self._nas_mount()  # a listán NAS-os szám is van: legyen lejátszható
        self.reload_library()
        if self.settings.value("library/scan_on_start", False, type=bool):
            QTimer.singleShot(1500, self._scan_on_start)
        QTimer.singleShot(2000, self._fill_missing_durations)
        if self.settings.value("viz/docked", False, type=bool):
            self._dock_viz()  # legutóbb dokkolva maradt: úgy indul
        if self.settings.value("eq/docked", False, type=bool):
            self._dock_eq()
        self._build_tray()
        if self.player and Mpris:
            self._start_mpris()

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
        quit_action.triggered.connect(self._quit)
        file_menu.addAction(quit_action)

        view_menu = menubar.addMenu("Nézet")
        self.source_actions = {}
        source_group = QActionGroup(self)
        for key, label in (("local", "Helyi zenetár"), ("nas", "NAS"), ("radio", "Online rádió")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setActionGroup(source_group)
            act.triggered.connect(lambda _checked=False, k=key: self._set_source(k))
            view_menu.addAction(act)
            self.source_actions[key] = act
        view_menu.addSeparator()
        self.view_actions = {}
        self.view_group = QActionGroup(self)
        for key, label in zip(VIEWS, ("Helyi: előadó szerint", "Helyi: album szerint",
                                     "Helyi: mappa szerint")):
            act = QAction(label, self)
            act.setCheckable(True)
            act.setActionGroup(self.view_group)
            act.triggered.connect(lambda _checked=False, k=key: self._set_view(k))
            view_menu.addAction(act)
            self.view_actions[key] = act
        self.wishlist_action = QAction("Beszerzési lista", self)
        self.wishlist_action.setCheckable(True)
        self.wishlist_action.setShortcut(QKeySequence("Ctrl+B"))
        self.wishlist_action.toggled.connect(self._show_wishlist)
        view_menu.addAction(self.wishlist_action)
        view_menu.addSeparator()
        self.toggle_right = QAction("Jobb panel", self)
        self.toggle_right.setCheckable(True)
        self.toggle_right.setChecked(True)
        self.toggle_right.toggled.connect(self._toggle_right_panel)
        view_menu.addAction(self.toggle_right)
        self.toggle_viz_bar = QAction("Vizualizációs sáv (alul)", self)
        self.toggle_viz_bar.setCheckable(True)
        self.toggle_viz_bar.setChecked(self.settings.value("viz/bar_visible", True, type=bool))
        self.toggle_viz_bar.toggled.connect(self._toggle_viz_bar)
        view_menu.addAction(self.toggle_viz_bar)
        self.dock_action = QAction("Vizualizáció a bal oldalon", self)
        self.dock_action.setCheckable(True)
        self.dock_action.toggled.connect(self._viz_dock_toggled)
        view_menu.addAction(self.dock_action)
        self.statusbar_action = QAction("Állapotsor", self)
        self.statusbar_action.setCheckable(True)
        self.statusbar_action.toggled.connect(self._toggle_status_bar)
        view_menu.addAction(self.statusbar_action)
        self.eq_dock_action = QAction("Equalizer a középső rész alján", self)
        self.eq_dock_action.setCheckable(True)
        self.eq_dock_action.toggled.connect(lambda on: self._dock_eq() if on else self._close_eq_dock())
        view_menu.addAction(self.eq_dock_action)
        view_menu.addSeparator()
        self.lock_layout_action = QAction("Ablakok rögzítése", self)
        self.lock_layout_action.setCheckable(True)
        self.lock_layout_action.setChecked(self.settings.value("view/layout_locked", False, type=bool))
        self.lock_layout_action.toggled.connect(self._set_layout_locked)
        view_menu.addAction(self.lock_layout_action)

        tools_menu = menubar.addMenu("Eszközök")
        eq_action = QAction("Equalizer…", self)
        eq_action.triggered.connect(self._open_equalizer)
        tools_menu.addAction(eq_action)
        sound_action = QAction("Miért nem szól?…", self)
        sound_action.triggered.connect(self._open_sound_check)
        tools_menu.addAction(sound_action)
        trouble_action = QAction("Hibakereső (Claude)…", self)
        trouble_action.setToolTip("Gombnyomásra megkeresi a hanghiba okát, és kérésre kijavítja")
        trouble_action.triggered.connect(self._open_troubleshooter)
        tools_menu.addAction(trouble_action)
        info_action = QAction("Médiainfó…", self)
        info_action.setToolTip("A most szóló vagy a kijelölt szám minden adata (kodek, bitráta, …)")
        info_action.triggered.connect(lambda: self._open_media_info())
        tools_menu.addAction(info_action)
        midi_menu = tools_menu.addMenu("MIDI-hangszerkészlet")
        midi_menu.aboutToShow.connect(lambda: self._fill_midi_menu(midi_menu))
        storage_action = QAction("Zenék tárolása…", self)
        storage_action.triggered.connect(self._open_storage)
        tools_menu.addAction(storage_action)
        covers_action = QAction("Borítókezelő…", self)
        covers_action.triggered.connect(self._open_cover_manager)
        tools_menu.addAction(covers_action)
        tag_action = QAction("Tag szerkesztő…", self)
        tag_action.triggered.connect(self._open_tag_dialog)
        tools_menu.addAction(tag_action)
        if self_test_available():
            test_action = QAction("Önellenőrzés…", self)
            test_action.triggered.connect(self._open_self_test)
            tools_menu.addAction(test_action)
        tools_menu.addSeparator()
        settings_action = QAction("Beállítások…", self)
        settings_action.setShortcut(QKeySequence("Ctrl+,"))
        settings_action.triggered.connect(self._open_settings)
        tools_menu.addAction(settings_action)

        help_menu = menubar.addMenu("Súgó")
        about_action = QAction("Névjegy", self)
        about_action.triggered.connect(self._open_about)
        help_menu.addAction(about_action)

        search = QLineEdit()
        self.search_edit = search
        search.setPlaceholderText(SEARCH_HINT)
        search.setClearButtonEnabled(True)
        # gépelés közben kis késleltetéssel szűr, hogy ne minden betűre számoljon
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(200)
        self._search_timer.timeout.connect(self._apply_filter)
        search.textChanged.connect(lambda _t: self._search_timer.start())
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Escape"), search, activated=search.clear)

        bar = QWidget()
        bar.setObjectName("topbar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(6, 3, 6, 3)
        row.addWidget(menubar)
        row.addStretch(1)
        self.setMenuWidget(bar)  # a szűrőmező a bal oldali sávban van (_build_sidebar)

    # ---------- bal oldal ----------
    def _build_sidebar(self) -> QWidget:
        box = QFrame()
        box.setObjectName("sidebar")
        box.setMinimumWidth(210)
        outer = QHBoxLayout(box)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # bal szélen a függőleges fülek (Helyi / NAS / Rádió), mellettük a kiválasztott fül panelje
        self.side_tabs = SideTabs(SOURCES)
        self.side_tabs.changed.connect(self._set_source)
        outer.addWidget(self.side_tabs)
        content = QWidget()
        outer.addWidget(content, 1)
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # a szűrőmező a bal sáv tetején: itt keresi az ember, minden fülön ugyanott van
        search_row = QHBoxLayout()
        search_row.setContentsMargins(10, 10, 10, 0)
        search_row.addWidget(self.search_edit)
        lay.addLayout(search_row)

        # a Helyi fül saját váltója: Előadó · Album · Mappa
        self.local_switch = QWidget()
        switch_lay = QVBoxLayout(self.local_switch)
        switch_lay.setContentsMargins(0, 0, 0, 0)
        switch_lay.setSpacing(0)
        switch = QHBoxLayout()
        switch.setContentsMargins(10, 10, 10, 8)
        switch.setSpacing(4)
        self.view_buttons = {}
        for key, name in LOCAL_VIEWS:
            b = QPushButton(name)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setObjectName("viewSwitch")
            b.clicked.connect(lambda _c=False, k=key: self._set_view(k))
            switch.addWidget(b)
            self.view_buttons[key] = b
        switch_lay.addLayout(switch)
        switch_lay.addWidget(separator())
        lay.addWidget(self.local_switch)

        # a nézetek külön listák, ugyanazon a helyen
        self.artist_list = QListWidget()
        self.artist_list.currentItemChanged.connect(self._artist_selected)
        self.album_list = QListWidget()
        self.album_list.currentItemChanged.connect(self._album_list_selected)
        for lst in (self.artist_list, self.album_list):
            lst.setIconSize(QSize(LIST_ICON, LIST_ICON))
            lst.verticalScrollBar().valueChanged.connect(self._icons_scrolled)
        self.folder_tree = QTreeWidget()
        self.folder_tree.setColumnCount(2)
        self.folder_tree.setHeaderHidden(True)
        self.folder_tree.setIndentation(16)
        self.folder_tree.header().setStretchLastSection(False)
        self.folder_tree.header().setSectionResizeMode(0, self.folder_tree.header().ResizeMode.Stretch)
        self.folder_tree.header().setSectionResizeMode(1, self.folder_tree.header().ResizeMode.ResizeToContents)
        self.folder_tree.currentItemChanged.connect(self._folder_selected)
        # a bal oldali listában kattintva a beszerzési listáról visszatérünk a zenetárhoz
        for w in (self.artist_list, self.album_list, self.folder_tree, self.radio_tree):
            w.itemClicked.connect(lambda *_a: self._show_wishlist(False))
        self.side_stack = QStackedWidget()
        for w in (self.artist_list, self.album_list, self.folder_tree, self.radio_tree):
            self.side_stack.addWidget(w)
        # a NAS fül panelje: alfülek és a NAS mappafája (a fülre kattintáskor csatolódik)
        self.nas_side = NasSide(nas.DEFAULT_TABS)
        self.nas_side.set_tab(self.settings.value("nas/tab", 0, type=int))
        self.nas_side.tab_changed.connect(lambda i: self.settings.setValue("nas/tab", i))
        self.nas_side.folder_selected.connect(self._nas_folder_selected)
        self.nas_side.retry_requested.connect(self._nas_mount)
        self.side_stack.addWidget(self.nas_side)
        self._nas_worker = None      # a csatolást végző háttérszál
        self._nas_tag_worker = None  # a megnyitott mappa címkéit olvasó háttérszál
        self._nas_generation = 0     # mappaváltáskor nő: a régi mappa címkéi már nem kellenek
        self._nas_tags: dict[str, dict] = {}  # útvonal -> címkék (a munkamenet alatt)
        self._nas_dir: str | None = None
        self._nas_tag_dir: str | None = None  # amelyik mappa címkéit utoljára kértük
        self._nas_threads: set = set()  # a még futó címkeolvasók (leállítva is, amíg ki nem lépnek)

        # a lista alatt dokkolható vizualizáció-panel, húzható elválasztóval
        self.viz_dock = QFrame()
        self.viz_dock.setObjectName("vizDock")
        dock_lay = QVBoxLayout(self.viz_dock)
        dock_lay.setContentsMargins(0, 0, 0, 0)
        dock_lay.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(28)
        hrow = QHBoxLayout(head)
        hrow.setContentsMargins(10, 0, 2, 0)
        title = QLabel("VIZUALIZÁCIÓ")
        title.setObjectName("sectionTitle")
        hrow.addWidget(title)
        hrow.addStretch(1)
        for text, tip, slot in (("↗", "Kiemelés külön ablakba", lambda: self._undock_viz()),
                                ("✕", "Bezárás", lambda: self._close_viz_dock())):
            btn = QPushButton(text)
            btn.setObjectName("flat")
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            hrow.addWidget(btn)
        dock_lay.addWidget(head)
        dock_lay.addWidget(separator())
        self.viz_dock_body = QVBoxLayout()
        self.viz_dock_body.setContentsMargins(0, 0, 0, 0)
        dock_lay.addLayout(self.viz_dock_body, 1)
        self.viz_dock.hide()
        self.viz_dock_height = self.settings.value("viz/dock_height", 190, type=int)

        self.sidebar_splitter = QSplitter(Qt.Vertical)
        self.sidebar_splitter.setChildrenCollapsible(False)
        self.sidebar_splitter.addWidget(self.side_stack)
        self.sidebar_splitter.addWidget(self.viz_dock)
        self.sidebar_splitter.setStretchFactor(0, 1)
        lay.addWidget(self.sidebar_splitter, 1)

        lay.addWidget(separator())
        self.sidebar_footer = QLabel()
        self.sidebar_footer.setObjectName("dim")
        self.sidebar_footer.setFixedHeight(28)
        lay.addWidget(self.sidebar_footer)
        return box

    def _build_nas_page(self) -> QWidget:
        """A NAS középső oldala, amíg nincs csatolva (betöltés, hiba); utána a zenetár oldala látszik."""
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        title = QLabel("NAS")
        title.setObjectName("title")
        head.addWidget(title)
        head.addStretch(1)
        lay.addLayout(head)
        lay.addWidget(separator())
        self.nas_note = QLabel()
        self.nas_note.setObjectName("dim")
        self.nas_note.setAlignment(Qt.AlignCenter)
        self.nas_note.setWordWrap(True)
        lay.addWidget(self.nas_note, 1)
        return page

    # ---------- közép ----------
    def _build_center(self) -> QWidget:
        library_page = QWidget()
        lay = QVBoxLayout(library_page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(24, 14, 24, 10)
        self.center_title = QLabel()
        self.center_title.setObjectName("title")
        self.center_sub = QLabel()
        self.center_sub.setObjectName("dim")
        head.setSpacing(12)
        self.artist_pic = QLabel()
        self.artist_pic.setFixedSize(64, 64)
        self.artist_pic.hide()
        head.addWidget(self.artist_pic)
        head.addWidget(self.center_title)
        head.addWidget(self.center_sub, 0, Qt.AlignBottom)
        self.center_head = head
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
        grid.itemDoubleClicked.connect(lambda _it: self._play_from_album(0))
        grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        grid.setDragEnabled(True)
        grid.setDragDropMode(QAbstractItemView.DragOnly)
        grid.setContextMenuPolicy(Qt.CustomContextMenu)
        grid.customContextMenuRequested.connect(lambda pos: self._source_menu(grid, pos))

        # „kinyitott” album: számlista
        opened = QFrame()
        opened.setObjectName("opened")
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
        # formátumcímke: az album címe alatt, az összidő (meta) fölött
        self.format_badge = QLabel()
        self.format_badge.hide()
        badge_row = QHBoxLayout()
        badge_row.setContentsMargins(0, 2, 0, 2)
        badge_row.addWidget(self.format_badge)
        badge_row.addStretch(1)
        info.addLayout(badge_row)
        info.addWidget(self.open_meta)
        self.track_list = TrackList()
        self.track_list.itemDoubleClicked.connect(
            lambda _it: self._track_activated(self.track_list.currentRow()))
        self.track_list.track_link_clicked.connect(self._track_link_menu)
        self.track_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.track_list.setDragEnabled(True)
        self.track_list.setDragDropMode(QAbstractItemView.DragOnly)
        self.track_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.track_list.customContextMenuRequested.connect(
            lambda pos: self._source_menu(self.track_list, pos))
        info.addWidget(self.track_list, 1)
        orow.addLayout(info, 1)

        # a két rész között húzható a vízszintes vonal
        self.center_splitter = QSplitter(Qt.Vertical)
        self.center_splitter.setChildrenCollapsible(False)
        self.center_splitter.addWidget(grid)
        self.center_splitter.addWidget(opened)
        self.center_splitter.setSizes([300, 200])
        self.center_splitter.setStretchFactor(0, 1)
        lay.addWidget(self.center_splitter, 1)
        # a zenetár helyén jelenik meg a rádió; az equalizer mindkettő alatt ott marad
        self.center_pages = QStackedWidget()
        self.center_pages.addWidget(library_page)
        self.center_pages.addWidget(self.radio_panel)
        self.center_pages.addWidget(self._build_nas_page())
        # az equalizer a középső rész aljára dokkolható (vagy külön ablakban van)
        self.eq_panel = EqualizerPanel(self.settings)
        self.eq_window = EqualizerWindow(self.eq_panel, self.settings, self)
        self.eq_window.dock_requested.connect(self._dock_eq)
        self.eq_dock = QFrame()
        self.eq_dock.setObjectName("vizDock")
        self.eq_dock.setMinimumHeight(150)
        self.eq_dock_height = self.settings.value("eq/dock_height", 230, type=int)
        edock_lay = QVBoxLayout(self.eq_dock)
        edock_lay.setContentsMargins(0, 0, 0, 0)
        edock_lay.setSpacing(0)
        ehead = QWidget()
        ehead.setFixedHeight(28)
        erow = QHBoxLayout(ehead)
        erow.setContentsMargins(10, 0, 2, 0)
        etitle = QLabel("EQUALIZER")
        etitle.setObjectName("sectionTitle")
        erow.addWidget(etitle)
        erow.addStretch(1)
        for text, tip, slot in (("↗", "Kiemelés külön ablakba", lambda: self._undock_eq()),
                                ("✕", "Bezárás", lambda: self._close_eq_dock())):
            btn = QPushButton(text)
            btn.setObjectName("flat")
            btn.setToolTip(tip)
            btn.clicked.connect(slot)
            erow.addWidget(btn)
        edock_lay.addWidget(ehead)
        edock_lay.addWidget(separator())
        self.eq_dock_body = QVBoxLayout()
        self.eq_dock_body.setContentsMargins(0, 0, 0, 0)
        edock_lay.addLayout(self.eq_dock_body, 1)
        self.eq_dock.hide()
        # a dokk magassága az osztóvonallal húzható
        self.center_outer = QSplitter(Qt.Vertical)
        self.center_outer.setChildrenCollapsible(False)
        self.center_outer.addWidget(self.center_pages)
        self.center_outer.addWidget(self.eq_dock)
        self.center_outer.setStretchFactor(0, 1)
        self.center_outer.setStretchFactor(1, 0)
        return self.center_outer

    # ---------- zenetár ----------
    def add_folder(self) -> None:
        """Mappa-tallózó ablak: kiválasztott mappa felvétele és beolvasása."""
        if self.worker:
            return
        start = str(Path.home() / "Zenék") if (Path.home() / "Zenék").is_dir() else str(Path.home())
        parent = QApplication.activeModalWidget() or self
        path = QFileDialog.getExistingDirectory(parent, "Zenemappa kiválasztása", start)
        if not path:
            return
        folder_id, state = self.library.add_folder(path)
        if state == "exists":
            msg = "Ez a mappa (vagy egy fölötte lévő) már a tárban van."
            self.statusBar().showMessage(msg, 6000)
            self._show_scan_state(False, msg)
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

    def _scan_on_start(self) -> None:
        """Beállítások → Zenetár → „Gyűjtemény frissítése induláskor”: csendes újraolvasás."""
        if self.worker is None and self.library.folders():
            LOG.info("Gyűjtemény frissítése induláskor")
            self._start_scan(None)

    def _fill_missing_durations(self) -> None:
        """Induláskor: ha vannak hossz nélküli MKA-k (a címkeolvasó nem látja), a háttérben pótoljuk."""
        if self.worker is not None or not self.library.folders():
            return
        missing = self.library.conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE format = 'MKA' AND COALESCE(duration, 0) = 0").fetchone()[0]
        if missing:
            LOG.info("%d MKA hossz nélkül: a hosszak pótlása a háttérben", missing)
            self._start_scan(None)

    def _start_scan(self, folder_ids: list[int] | None) -> None:
        self.add_folder_action.setEnabled(False)
        self.rescan_action.setEnabled(False)
        LOG.info("Zenetár beolvasása indul (mappák: %s)", folder_ids or "mind")
        self.worker = ScanWorker(folder_ids)
        self.worker.folder_started.connect(self._scan_folder_started)
        self.worker.progress.connect(self._scan_progress)
        if self.folders_panel:
            self.folders_panel.refresh()  # az újonnan felvett mappa már látsszon
        self._scan_folder = ""
        self._show_scan_state(True, "Zenetár beolvasása indul…")
        self.worker.finished_scan.connect(self._scan_finished)
        self.worker.start()

    def _scan_finished(self, stats) -> None:
        self.worker.wait()
        self.worker = None
        self.add_folder_action.setEnabled(True)
        self.rescan_action.setEnabled(True)
        forget_covers()
        _cover_cache.clear()
        self.reload_library()
        msg = f"Kész: {stats.new_or_changed} új/módosított szám"
        if stats.removed:
            msg += f", {stats.removed} eltűnt"
        if stats.unreadable:
            msg += f", {stats.unreadable} fájl címkéje nem olvasható"
        if stats.unavailable:
            msg += f", {stats.unavailable} mappa nem elérhető (kimaradt)"
        LOG.info("Beolvasás kész: %s", msg)
        self.statusBar().showMessage(msg, 10000)
        if self.folders_panel:
            self.folders_panel.refresh()
        self._refresh_storage_window()
        self._refresh_cover_window()
        self._show_scan_state(False, f"Zenetár beolvasása – {msg[0].lower()}{msg[1:]}")
        if self.settings.value("covers/auto_search", False, type=bool):
            self._start_cover_search()

    def _scan_folder_started(self, path: str) -> None:
        self._scan_folder = path
        self.statusBar().showMessage(f"Beolvasás: {path}")
        self._show_scan_state(True, f"Zenetár beolvasása: {path}")

    def _scan_progress(self, done: int, total: int, _file: str) -> None:
        self.statusBar().showMessage(f"Beolvasás… {done} / {total} fájl")
        self._show_scan_state(True, f"Zenetár beolvasása: {self._scan_folder}", done, total)

    def _show_scan_state(self, scanning: bool, text: str, done: int = 0, total: int = 0) -> None:
        """A beolvasás állapota a Beállítások ablakban: a Zenetár oldalon és a gombsor mellett."""
        self._scan_state = (scanning, text, done, total)
        if self.folders_panel:
            self.folders_panel.set_scanning(*self._scan_state)
        if self.settings_dialog:
            self.settings_dialog.scan_indicator.show_state(*self._scan_state)

    def _open_storage(self) -> None:
        """Eszközök → Zenék tárolása: a nyilvántartó ablak (előadó · album · tárolás helye)."""
        if self.storage_window is None:
            self.storage_window = StorageWindow(self.library, StorageRegistry(), self.settings, self)
        self.storage_window.show()  # a megjelenéskor frissül
        self.storage_window.raise_()
        self.storage_window.activateWindow()

    def _refresh_storage_window(self) -> None:
        if self.storage_window is not None and self.storage_window.isVisible():
            self.storage_window.refresh()

    # ---------- borítókezelő ----------
    def _open_cover_manager(self) -> None:
        """Eszközök → Borítókezelő: az albumok borítóállapota, letöltés, csere, törlés."""
        if self.cover_window is None:
            self.cover_window = CoverManagerWindow(self.library, self.settings, self)
            self.cover_window.covers_changed.connect(self._covers_changed)
            self.cover_window.auto_requested.connect(self._start_cover_search)
            self.cover_window.auto_stop_requested.connect(self._stop_cover_search)
            if self.cover_worker is not None:
                self.cover_window.set_auto_state(True, "Keresés…")
        self.cover_window.show()  # a megjelenéskor frissül
        self.cover_window.raise_()
        self.cover_window.activateWindow()

    def _refresh_cover_window(self) -> None:
        if self.cover_window is not None and self.cover_window.isVisible():
            self.cover_window.refresh()

    def _covers_changed(self) -> None:
        """Borító került a lemezre vagy a Lomtárba: a listák és a borítók frissítése."""
        forget_covers()
        _cover_cache.clear()
        self.reload_library()

    def _start_cover_search(self) -> None:
        """Borítók keresése a borító nélküli albumokhoz (beolvasás után vagy a Borítókezelőből)."""
        if self.cover_worker is not None:
            return
        if self.worker is not None:
            if self.cover_window is not None:
                self.cover_window.set_auto_state(False, "A borítókeresés a zenetár beolvasása után "
                                                    "indítható.", "warning")
            return
        self.cover_worker = CoverSearchWorker()
        self.cover_worker.progress.connect(self._cover_search_progress)
        self.cover_worker.finished_search.connect(self._cover_search_finished)
        if self.cover_window is not None:
            self.cover_window.set_auto_state(True, "Keresés indul…")
        self.cover_worker.start()

    def _stop_cover_search(self) -> None:
        if self.cover_worker is not None:
            self.cover_worker.stop()
            if self.cover_window is not None:
                self.cover_window.set_auto_state(True, "Leállítás…")

    def _cover_search_progress(self, done: int, total: int, album: str) -> None:
        if self.cover_window is not None:
            self.cover_window.set_auto_state(True, f"Borítókeresés: {done} / {total}\n{album}")

    def _cover_search_finished(self, stats) -> None:
        self.cover_worker.wait()
        self.cover_worker = None
        parts = [f"{stats.saved} letöltve"]
        if stats.not_found:
            parts.append(f"{stats.not_found} nincs találat")
        if stats.failed:
            parts.append(f"{stats.failed} kimaradt (legközelebb újra)")
        msg = "Borítók: " + ", ".join(parts)
        if stats.offline:
            msg += " (megszakadt: nincs hálózat)"
        LOG.info(msg)
        if stats.saved or stats.not_found or stats.failed or stats.offline:
            self.statusBar().showMessage(msg, 10000)
        if stats.saved:
            self._covers_changed()
        if self.cover_window is not None:
            # piros: megszakadt (nincs hálózat); borostyán: volt kihagyott album;
            # fehér: csak „nincs találat” volt; zöld: minden megvan
            kind = ("error" if stats.offline else "warning" if stats.failed
                    else "neutral" if stats.not_found and not stats.saved else "success")
            self.cover_window.set_auto_state(False, msg, kind)
            self._refresh_cover_window()

    # ---------- tagszerkesztő ----------
    def _edit_tags(self, paths: list[str], skipped: int = 0) -> None:
        """Gyorsmenü → Címkék szerkesztése: a jobb panelen, a Lejátszási lista helyén."""
        editor = self.panel_tag_editor
        if self.top_stack.currentWidget() is editor and editor.is_dirty():
            answer = QMessageBox.question(
                self, "Címkék szerkesztése", "Az előző módosítások még nincsenek mentve. Menti őket?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if answer == QMessageBox.Cancel or (answer == QMessageBox.Save and not editor.save()):
                return
        if not self.right_panel.isVisible():
            self.toggle_right.setChecked(True)
        editor.load(paths, skipped)
        self._show_panel_editor(True)

    def _show_panel_editor(self, show: bool) -> None:
        self._show_on_top(self.panel_tag_editor if show else None)

    def _show_on_top(self, widget: QWidget | None) -> None:
        """Szerkesztő vagy duplikátumkereső a lejátszási lista helyén (None: vissza a listához).
        Arra az időre a jobb panel felső része nagyobb helyet kap; utána visszaáll."""
        was_list = self.top_stack.currentIndex() == 0
        if widget is not None:
            if was_list:
                self._right_sizes = self.right_splitter.sizes()
            self.top_stack.setCurrentWidget(widget)
            total = sum(self._right_sizes)
            if was_list and self.info_section.isVisible():
                self.right_splitter.setSizes([max(total - 140, 1), min(140, total)])
        elif not was_list:
            self.top_stack.setCurrentIndex(0)
            if getattr(self, "_right_sizes", None):
                self.right_splitter.setSizes(self._right_sizes)

    def _open_tag_dialog(self) -> None:
        """Eszközök → Tag szerkesztő: külön ablak a zenetár MP3-as számaival."""
        if self.tag_dialog is None:
            self.tag_dialog = TagEditorDialog(self.library, self.settings, self)
            self.tag_dialog.saved.connect(self._tags_saved)
        else:
            self.tag_dialog.refresh()
        self.tag_dialog.show()
        self.tag_dialog.raise_()
        self.tag_dialog.activateWindow()

    def _tags_saved(self, paths: list[str]) -> None:
        """Címkék mentése után: a fájlok újraolvasása a tárba, és ahol látszanak, frissítés."""
        rescan_files(self.library, paths)
        changed = set(paths)
        if self.radio_playing is None:
            self.player.reload_if_playing(changed)  # a fájl eltolódott: ne olvassa tovább régi offsettel
        for t in self.queue:
            if t["path"] in changed:
                row = self.library.track_by_path(t["path"])
                if row:
                    t.update(title=row["title"], album=row["album"],
                             artist=row["artist"] or row["group_artist"])
        self._refresh_playlist()
        if (self.radio_playing is None and 0 <= self.queue_index < len(self.queue)
                and self.queue[self.queue_index]["path"] in changed):
            t = self.queue[self.queue_index]
            self.np_title.setText(t["title"])
            self.np_artist.setText(f"{t['artist']} — {t['album']}")
            self.info_panel.show_track(t, self.library.track_by_path(t["path"]))
        self.reload_library()
        self._refresh_storage_window()
        if self.tag_dialog is not None and self.tag_dialog.isVisible():
            self.tag_dialog.refresh()
        if self.panel_tag_editor.paths and changed & set(self.panel_tag_editor.paths) \
                and self.sender() is not self.panel_tag_editor:
            self.panel_tag_editor.load(self.panel_tag_editor.paths)  # a másik ablakban írták át
        LOG.info("Címkék mentve: %d fájl", len(paths))
        self.statusBar().showMessage(f"Címkék mentve: {len(paths)} fájl.", 6000)

    def _make_folders_panel(self) -> LibraryFoldersPanel:
        """A Beállítások → Zenetár oldal tartalma, a beolvasáshoz bekötve."""
        panel = LibraryFoldersPanel(self.library)
        panel.add_requested.connect(self.add_folder)
        panel.rescan_requested.connect(self._rescan_folders)
        panel.folder_removed.connect(self._storage_changed)
        return panel

    def _rescan_folders(self, folder_ids: list[int] | None) -> None:
        if self.worker or folder_ids == []:
            return
        self._start_scan(folder_ids)

    def _storage_changed(self) -> None:
        """Mappát vettek ki a tárból: borító-gyorsítótár és a bal lista frissítése."""
        forget_covers()
        _cover_cache.clear()
        self.reload_library()
        self._refresh_storage_window()
        self.statusBar().showMessage("A mappa kikerült a tárból.", 6000)

    # ---------- nézetváltás ----------
    @property
    def source(self) -> str:
        """A kiválasztott bal szélső fül: local / nas / radio."""
        return source_of(self.view)

    def _set_source(self, source: str) -> None:
        """Váltás a bal szélső fülek között; a Helyi fülön az utoljára használt nézet nyílik meg."""
        if source == "local":
            last = self.settings.value("view/local", "artist")
            self._set_view(last if source_of(last) == "local" and last in VIEWS else "artist")
        else:
            self._set_view(source)

    def _set_view(self, view: str, reload: bool = True) -> None:
        self.view = view
        source = self.source
        self.settings.setValue("view", view)
        radio, nas = source == "radio", source == "nas"
        if source == "local":
            self.settings.setValue("view/local", view)
            self.view_buttons[view].setChecked(True)
            self.view_actions[view].setChecked(True)
        self._show_wishlist(False)
        self.side_tabs.set_current(source)
        self.source_actions[source].setChecked(True)
        self.local_switch.setVisible(source == "local")
        self.side_stack.setCurrentIndex(VIEWS.index(view))
        # albumrács csak az Előadó nézetben van; a másik kettőben a megnyitott album tölti ki a közepet
        self._show_grid(view == "artist")
        self.center_pages.setCurrentIndex(2 if nas and not self.nas_side.ready else 1 if radio else 0)
        if nas and not self.nas_side.ready:
            self._nas_mount()
        self.right_pages.setCurrentIndex(1 if radio else 0)
        self.search_edit.setPlaceholderText(RADIO_SEARCH_HINT if radio else SEARCH_HINT)
        self.artist_pic.setVisible(False)
        if reload:
            self.reload_library()

    # ---------- NAS ----------
    def _nas_footer(self, text: str = "") -> None:
        host = self.settings.value("nas/host", nas.DEFAULT_HOST)
        if not text:
            text = "csatolva" if self.nas_side.ready else "nincs csatolva"
        self.sidebar_footer.setText(f"  NAS  ·  {host}  ·  {text}")

    def _nas_location(self) -> tuple:
        return tuple(self.settings.value(f"nas/{k}", d) for k, d in
                     (("host", nas.DEFAULT_HOST), ("share", nas.DEFAULT_SHARE), ("root", nas.DEFAULT_ROOT)))

    def _nas_reset(self) -> None:
        """Másik NAS / mappa a beállításokban: a régi fa és címkék eldobva, újracsatolás."""
        LOG.info("A NAS helye megváltozott: %s", "/".join(self._nas_location()))
        if self._nas_tag_worker is not None:
            self._nas_tag_worker.stop()
        self._nas_generation += 1
        self._nas_tags.clear()
        self._nas_dir = self._nas_tag_dir = None
        self.nas_side.reset()
        if self.source == "nas":
            self.center_pages.setCurrentIndex(2)
            self._nas_mount()
        else:
            self._nas_footer()

    def _nas_mount(self) -> None:
        """A NAS felcsatolása háttérszálon; közben „Betöltés…” látszik."""
        if self._nas_worker is not None:
            return
        host = self.settings.value("nas/host", nas.DEFAULT_HOST)
        self.nas_side.show_status(f"Betöltés…\n{host}", retry=False)
        self.nas_note.setText("A NAS csatolása folyamatban…")
        self._nas_footer("betöltés…")
        self._nas_worker = nas.MountWorker(
            host, self.settings.value("nas/share", nas.DEFAULT_SHARE),
            self.settings.value("nas/root", nas.DEFAULT_ROOT), self.settings.value("nas/last_ip", ""))
        self._nas_worker.done.connect(self._nas_mounted)
        self._nas_worker.start()

    def _nas_mounted(self, result) -> None:
        self._nas_worker.wait()
        self._nas_worker = None
        if not result.path:
            LOG.warning("A NAS nem csatolható: %s", result.error)
            self.nas_side.show_status(result.error, retry=True)
            self.nas_note.setText(result.error)
            self._nas_footer("nem érhető el")
            return
        LOG.info("NAS csatolva: %s (%s)", result.path, result.ip)
        if result.ip:
            self.settings.setValue("nas/last_ip", result.ip)
        self.nas_side.set_root(result.path)
        if self.source == "nas":
            self.center_pages.setCurrentIndex(0)
        self._nas_footer()

    def _nas_folder_selected(self, path: str) -> None:
        self._nas_dir = path
        if self.source == "nas":
            self._show_nas_folder(path)

    def _show_nas_folder(self, path: str) -> None:
        """A NAS egy mappájának számai középen; a címkéket a háttérben olvassuk be."""
        self._show_grid(False)
        self.center_pages.setCurrentIndex(0)
        # a fül gyökerénél nem gyűjtünk az almappákból (az egész NAS-t bejárná, és a többi fül
        # mappáit is): ott csak a saját fájlok látszanak
        tab_root = os.path.normpath(path) == os.path.normpath(self.nas_side.tab_root())
        files, recursive = nas.folder_files(path, deep=not tab_root)
        q = self.query.casefold()
        if q:
            files = [f for f in files if q in os.path.relpath(f, path).casefold()
                     or q in (self._nas_tags.get(f, {}).get("title") or "").casefold()
                     or q in (self._nas_tags.get(f, {}).get("artist") or "").casefold()]
        rows, total = [], 0.0
        for n, f in enumerate(files, 1):
            t = self._nas_tags.get(f, {})
            stem = os.path.splitext(os.path.basename(f))[0]
            shown, extra = split_mka_name(f, t.get("title") or stem)
            if recursive and shown == (t.get("title") or stem):
                shown = os.path.relpath(f, path) if not t.get("title") else shown
            dur = t.get("duration") or 0.0
            total += dur
            rows.append({"no": f"{n:02d}", "title": shown,
                         "extra": extra or os.path.splitext(f)[1].lstrip(".").upper(),
                         "tracks": tracks_from_label(extra), "time": fmt_time(dur) if dur else "",
                         "path": f, "missing": False,
                         "data": {"path": f, "title": t.get("title") or stem,
                                  "artist": t.get("artist") or t.get("group_artist") or "",
                                  "album": t.get("album") or os.path.basename(os.path.dirname(f)),
                                  "duration": dur}})
        name = self.nas_side.tabs[self.nas_side.current_tab][0] if tab_root else os.path.basename(path)
        root = self.nas_side.root
        rel = os.path.relpath(path, os.path.dirname(root)) if root else path
        self.center_title.setText(name)
        self.center_sub.setText(rel)
        self.artist_pic.setVisible(False)
        note = " · almappákkal együtt" if recursive else ""
        if recursive and len(files) >= nas.MAX_FOLDER_FILES:
            note = f" · az első {nas.MAX_FOLDER_FILES} az almappákból"
        filt = "  (szűrve)" if q else ""
        meta = f"{len(files)} fájl · {fmt_time(total)}{note}{filt}"
        if not files and not q:
            meta = "Válassz egy mappát bal oldalt."
        self._show_rows(name, meta, rows, "Formátum")
        self._nas_footer(f"{len(files)} fájl")
        missing = [f for f in files if f not in self._nas_tags]
        # ugyanannál a mappánál (pl. egy címkecsomag megérkezésekor) nem indítjuk újra
        if path != self._nas_tag_dir or (missing and self._nas_tag_worker is None):
            self._nas_read_tags(path, missing)

    def _nas_read_tags(self, path: str, paths: list[str]) -> None:
        if self._nas_tag_worker is not None:
            self._nas_tag_worker.stop()
        self._nas_generation += 1
        self._nas_tag_dir = path
        if not paths:
            self._nas_tag_worker = None
            return
        worker = nas.TagWorker(self._nas_generation, paths, self.nas_side.root)
        worker.batch.connect(self._nas_tags_read)
        worker.finished.connect(lambda w=worker: self._nas_tag_thread_done(w))
        self._nas_threads.add(worker)
        self._nas_tag_worker = worker
        worker.start()

    def _nas_tag_thread_done(self, worker) -> None:
        self._nas_threads.discard(worker)
        if worker is self._nas_tag_worker:
            self._nas_tag_worker = None
        worker.deleteLater()

    def _nas_tags_read(self, generation: int, tags: dict) -> None:
        self._nas_tags.update(tags)  # a régi mappa címkéi is jók későbbre
        if generation != self._nas_generation or self.source != "nas" or not self._nas_dir:
            return
        # a kijelölés és a görgetés maradjon meg a frissítés után
        row = self.track_list.currentRow()
        scroll = self.track_list.verticalScrollBar().value()
        self._show_nas_folder(self._nas_dir)
        if row >= 0:
            self.track_list.setCurrentRow(row)
        self.track_list.verticalScrollBar().setValue(scroll)

    # ---------- online rádió ----------
    def _radio_footer(self) -> None:
        stations = self.radio_panel.stations
        self.sidebar_footer.setText(
            f"  {len(stations)} állomás  ·  {sum(st.favorite for st in stations)} kedvenc")

    def _radio_favorite_changed(self, st: Station) -> None:
        self.radio_store.save_favorite(st)
        self._radio_list_changed()

    def _radio_list_changed(self) -> None:
        self.radio_tree.refresh_counts()
        self._radio_footer()

    def _add_stream(self) -> None:
        stations = self.radio_panel.stations
        dialog = StreamDialog(stations, parent=self)
        if dialog.exec() != StreamDialog.Accepted:
            return
        st = Station(**dialog.values(), own=True)
        if not self.radio_store.save_own(st):
            self.statusBar().showMessage("A saját stream nem menthető (a részletek a naplóban).", 10000)
            return
        stations.append(st)
        self.radio_panel.refresh()
        self._radio_list_changed()
        self.statusBar().showMessage(f"Felvéve a saját streamek közé: {st.name}", 6000)

    def _edit_stream(self, st: Station) -> None:
        dialog = StreamDialog(self.radio_panel.stations, st, self)
        if dialog.exec() != StreamDialog.Accepted:
            return
        values, old_url = dialog.values(), st.url
        if not self.radio_store.save_own(replace(st, **values)):
            self.statusBar().showMessage("A módosítás nem menthető (a részletek a naplóban).", 10000)
            return
        for name, value in values.items():
            setattr(st, name, value)
        self.radio_panel.refresh()
        self._radio_list_changed()
        self.radio_side.station_changed(st)
        self.radio_side.rename_history(st)
        if st is self.radio_playing:
            self.np_title.setText(st.name)
            self.np_artist.setText(st.now or st.genre)
            if st.url != old_url and self.radio_on:  # a régi címről az újra vált
                self._stop_radio()
                self._radio_activated(st)

    def _delete_stream(self, st: Station) -> None:
        box = QMessageBox(QMessageBox.Question, "Saját stream törlése",
                          f"Törlöd a saját streamek közül?\n\n{st.name}", QMessageBox.NoButton, self)
        delete = box.addButton("Törlés", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton("Mégse", QMessageBox.RejectRole))
        box.exec()
        if box.clickedButton() is delete:
            self._remove_stream(st)

    def _remove_stream(self, st: Station) -> None:
        if not self.radio_store.delete_own(st):
            self.statusBar().showMessage("A stream nem törölhető (a részletek a naplóban).", 10000)
            return
        if st is self.radio_playing:
            self._stop_radio()
            self._end_radio()
            self.np_title.setText("Nincs lejátszás")
            self.np_artist.clear()
            self.np_cover.clear()
            self._update_play_button()
        self.radio_panel.stations.remove(st)
        self.radio_panel.refresh()
        self.radio_side.forget(st)
        self._radio_list_changed()

    def _radio_toggled(self, st: Station) -> None:
        if st is self.radio_playing:
            self.toggle_play()
        else:
            self._radio_activated(st)

    def _radio_activated(self, st: Station) -> None:
        """Állomás indítása; a szóló zenét leváltja, a lejátszási lista megmarad."""
        if not self.player or (st is self.radio_playing and self.radio_on):
            return
        if self._soundbar_off_warning(lambda: self._radio_activated(st)):
            return
        resumed = st is self.radio_playing
        if self.radio_playing not in (None, st):
            self._set_radio_title("")
        self.radio_playing, self.radio_on = st, True
        self.radio_side.show_station(st)
        self.radio_side.add_history(st)
        self.radio_store.add_history(st)
        self.np_title.setText(st.name)
        self.np_cover.setPixmap(station_pixmap(st.name, 46))
        self._set_radio_title("")
        self._radio_state("connecting")
        self._refresh_track_links()
        if resumed:
            self._notify("resume", "Folytatás", st.name)
        else:
            self._notify("track", st.name, st.genre)
        # mint a zenénél: ha a soundbar hangereje elérhető, előbb biztonságos szintre áll
        self.soundbar.prepare(lambda: self._start_stream(st))

    def _start_stream(self, st: Station) -> None:
        if st is self.radio_playing and self.radio_on:  # közben leállíthatták vagy mást indíthattak
            self.player.play_stream(st.url)

    def _set_radio_title(self, title: str) -> None:
        st = self.radio_playing
        if st is None:
            return
        if is_slogan(title, st.name):
            title = ""
        st.now = title
        self._mpris_update()
        self.np_artist.setText(title or st.genre)
        self.radio_side.station_changed(st)
        self.radio_panel.cards.viewport().update()
        if self.tray:
            self.tray.setToolTip(f"Vinyl\n{st.name}" + (f"\n{title}" if title else ""))
        if title:
            self._notify("track", title, st.name)
            song = self.radio_store.add_song(st.name, title)
            if song:
                self.radio_side.add_song(*song)

    def _radio_state(self, state: str) -> None:
        """connecting | playing | reconnecting (a lejátszótól), stopped"""
        if self.radio_playing is None:
            return
        self.live_label.setText({"playing": "●  ÉLŐ ADÁS", "connecting": "KAPCSOLÓDÁS…",
                                 "reconnecting": "ÚJRACSATLAKOZÁS…", "stopped": "LEÁLLÍTVA"}[state])
        self._show_live_bar(True)
        if state == "playing":
            self.now_playing.start(self.radio_playing)
        elif state in ("connecting", "stopped"):
            self.now_playing.stop()
        self.radio_panel.set_active(self.radio_playing, self.radio_on)
        self._update_play_button()

    def _stop_radio(self) -> None:
        """Élő adásnál a szünet leállítás: a kapcsolat bontva, a ▶ az élő adásnál folytatja."""
        self.radio_on = False
        self.player.stop()
        self._set_radio_title("")
        self._radio_state("stopped")

    def _radio_failed(self, message: str) -> None:
        if self.radio_playing is None:
            return
        self.statusBar().showMessage(f"{self.radio_playing.name}: {message}", 15000)
        self.radio_on = False
        self._set_radio_title("")
        self._radio_state("stopped")

    def _end_radio(self) -> None:
        """Zene indul a rádió helyett: a lejátszósáv visszaáll."""
        if self.radio_playing is None:
            return
        self._set_radio_title("")
        self.now_playing.stop()
        self.radio_playing, self.radio_on = None, False
        self.radio_panel.set_active(None)
        self._show_live_bar(False)

    def _show_live_bar(self, live: bool) -> None:
        """Élő adásnál nincs mit tekerni: a haladássáv helyén az adás állapota."""
        for w in (self.time_left, self.seek_slider, self.time_right):
            w.setVisible(not live)
        self.live_label.setVisible(live)
        self.visualizer.set_live(live)

    def _radio_step(self, step: int) -> bool:
        """Előző/Következő rádiónál: a szomszédos állomás. Hamis, ha nem rádió van a sávon."""
        if self.radio_playing is None:
            return False
        st = self.radio_panel.neighbour(step)
        if st:
            self._radio_activated(st)
        return True

    def _show_wishlist(self, show: bool) -> None:
        """A középső részen a beszerzési lista (igaz) vagy a zenetár (hamis)."""
        self.center_stack.setCurrentWidget(self.wishlist_panel if show else self.center_stack.widget(0))
        if self.wishlist_action.isChecked() != show:
            self.wishlist_action.blockSignals(True)
            self.wishlist_action.setChecked(show)
            self.wishlist_action.blockSignals(False)
        if show:
            self.wishlist_panel.focus_input()

    def _show_grid(self, show: bool) -> None:
        if show == (not self.album_grid.isHidden()):
            return
        if show:
            self.album_grid.show()
            if self._grid_sizes:
                self.center_splitter.setSizes(self._grid_sizes)
        else:
            self._grid_sizes = self.center_splitter.sizes()
            self.album_grid.hide()

    # ---------- ikonok a bal oldali listákban (háttérben, fokozatosan) ----------
    def _artist_image_path(self, artist: str) -> str | None:
        roots = [path for _id, path in self.library.folders()]
        return find_artist_cover(self.library.artist_dirs(artist), roots)

    def _artist_icon(self, item) -> QIcon:
        name = item.data(ICON_KEY)
        path = self._artist_image_path(name)
        pm = _load_square(path, LIST_ICON) if path else None
        return QIcon(pm or letter_tile(name, LIST_ICON))

    def _album_icon(self, item) -> QIcon:
        album, sample = item.data(ICON_KEY)
        return QIcon(cover_for(album, LIST_ICON, sample))

    def _list_covers(self) -> bool:
        """Beállítások → Zenetár: látszanak-e a képek a bal oldali Előadó/Album listában."""
        return self.settings.value("library/list_covers", True, type=bool)

    def _start_icon_loading(self, lst, loader) -> None:
        on = self._list_covers()
        lst.setIconSize(QSize(LIST_ICON, LIST_ICON) if on else QSize(0, 0))
        if not on:
            self._icon_target = None
            self._icon_timer.stop()
            return
        self._icon_target = (lst, loader)
        self._icon_timer.start()

    def _icons_scrolled(self, _value: int) -> None:
        if self._icon_target and not self._icon_timer.isActive():
            self._icon_timer.start()  # a most látszó sorokat töltse be először

    def _icon_tick(self) -> None:
        """Egy lépésben néhány ikont tölt be, a látható sorokkal kezdve."""
        if not self._icon_target:
            self._icon_timer.stop()
            return
        lst, loader = self._icon_target
        n = lst.count()
        first = max(lst.indexAt(QPoint(4, 4)).row(), 0)
        done = 0
        for k in range(n):
            item = lst.item((first + k) % n)
            if item.data(ICON_LOADED):
                continue
            item.setIcon(loader(item))
            item.setData(ICON_LOADED, True)
            done += 1
            if done >= 6:
                return
        self._icon_timer.stop()  # minden ikon megvan

    def _clear_center(self) -> None:
        self.format_badge.hide()
        self.album_grid.clear()
        self.track_list.clear()
        self.open_cover.clear()
        self.open_title.clear()
        self.open_meta.clear()

    def reload_library(self) -> None:
        """A bal lista és a számlálók újratöltése az adatbázisból (az aktuális nézetben)."""
        if self.view == "radio":
            self.radio_panel.set_query(self.query)
            self._radio_footer()
            return
        if self.source == "nas":
            if self._nas_dir:
                self._show_nas_folder(self._nas_dir)
            else:
                self._nas_footer()
            return
        artists, albums, tracks = self.library.totals(self.query)
        all_tracks = self.library.totals()[2] if self.query else tracks
        note = "  (szűrve)" if self.query else ""
        self.sidebar_footer.setText(
            f"  {artists} előadó  ·  {albums} album  ·  {tracks} szám{note}")

        if not tracks:
            for w in (self.artist_list, self.album_list, self.folder_tree):
                w.blockSignals(True)
                w.clear()
                w.blockSignals(False)
            self.current_artist = None
            self._clear_center()
            if all_tracks:
                self.center_title.setText("Nincs találat")
                self.center_sub.setText(f"Nincs a(z) „{self.query.strip()}” szűrésnek megfelelő szám")
            else:
                self.center_title.setText("Üres a zenetár")
                self.center_sub.setText("Fájl → Mappa hozzáadása a tárhoz…")
            return
        {"artist": self._reload_artists, "album": self._reload_albums,
         "folder": self._reload_folders}[self.view]()

    def _reload_artists(self) -> None:
        keep = self.current_artist
        self.artist_list.blockSignals(True)
        self.artist_list.clear()
        for name, n_albums in self.library.artists(self.query):
            item = QListWidgetItem(name)
            if self._list_covers():
                item.setIcon(QIcon(letter_tile(name, LIST_ICON)))
            item.setData(Qt.UserRole, name)
            item.setData(ICON_KEY, name)
            item.setToolTip(f"{n_albums} album")
            self.artist_list.addItem(item)
        self.artist_list.blockSignals(False)
        self._start_icon_loading(self.artist_list, self._artist_icon)
        row = 0
        for i in range(self.artist_list.count()):
            if self.artist_list.item(i).data(Qt.UserRole) == keep:
                row = i
                break
        self.artist_list.setCurrentRow(row)
        self._artist_selected(self.artist_list.currentItem(), None)

    def _reload_albums(self) -> None:
        keep = (self.current_artist, self.open_title.text())
        self.album_list.blockSignals(True)
        self.album_list.clear()
        for album, artist, year, n, _dur, sample in self.library.all_albums(self.query):
            item = QListWidgetItem(f"{album}\n{artist}")
            if self._list_covers():
                item.setIcon(QIcon(letter_tile(album, LIST_ICON)))
            item.setData(Qt.UserRole, (artist, album, year))
            item.setData(ICON_KEY, (album, sample))
            item.setToolTip(f"{n} szám")
            self.album_list.addItem(item)
        self.album_list.blockSignals(False)
        self._start_icon_loading(self.album_list, self._album_icon)
        row = 0
        for i in range(self.album_list.count()):
            artist, album, _y = self.album_list.item(i).data(Qt.UserRole)
            if (artist, album) == keep:
                row = i
                break
        self.album_list.setCurrentRow(row)
        self._album_list_selected(self.album_list.currentItem(), None)

    def _reload_folders(self) -> None:
        self.folder_tree.blockSignals(True)
        self.folder_tree.clear()
        roots = [path for _id, path in self.library.folders()]
        chosen = fill_tree(self.folder_tree, roots, self.library.folder_rows(self.query),
                           expand_all=bool(self.query), keep_dir=self.current_dir)
        self.folder_tree.blockSignals(False)
        if chosen:
            self.folder_tree.setCurrentItem(chosen)
            self._folder_selected(chosen, None)

    def _artist_selected(self, item, _previous) -> None:
        if item is None:
            return
        artist = item.data(Qt.UserRole)
        # ugyanannál az előadónál megtartjuk a kiválasztott albumot (pl. szűrés közben)
        keep_album = None
        if artist == self.current_artist and self.album_grid.currentItem():
            keep_album = self.album_grid.currentItem().data(Qt.UserRole)
        self.current_artist = artist
        albums = self.library.albums(artist, self.query)
        years = [a[1] for a in albums if a[1]]
        span = ""
        if years:
            span = f" · {min(years)}" if min(years) == max(years) else f" · {min(years)}–{max(years)}"
        self.center_title.setText(artist)
        self.center_sub.setText(f"{len(albums)} album{span}")
        pic = self._artist_image_path(artist)
        pm = _load_square(pic, 64) if pic else None
        if pm:
            self.artist_pic.setPixmap(pm)
        self.artist_pic.setVisible(pm is not None)
        # képpel a címsor magasabb: az alcím a cím mellett középen ül, nem lent
        self.center_head.setAlignment(
            self.center_sub, Qt.AlignVCenter if pm else Qt.AlignBottom)

        self.album_grid.blockSignals(True)
        self.album_grid.clear()
        for name, year, n, _dur, sample in albums:
            it = QListWidgetItem(QIcon(cover_for(name, 148, sample)), f"{name}\n{year or ''}")
            it.setTextAlignment(Qt.AlignHCenter)
            it.setData(Qt.UserRole, name)
            it.setToolTip(f"{n} szám")
            self.album_grid.addItem(it)
        self.album_grid.blockSignals(False)
        if albums:
            row = next((i for i, a in enumerate(albums) if a[0] == keep_album), 0)
            self.album_grid.setCurrentRow(row)
            self._album_selected(self.album_grid.currentItem(), None)

    def _album_selected(self, item, _previous) -> None:
        """Albumrács: az előadó egyik albuma."""
        if item is None or self.current_artist is None:
            return
        self._show_album(self.current_artist, item.data(Qt.UserRole))

    def _album_list_selected(self, item, _previous) -> None:
        """Album nézet: a bal oldali albumlista egy eleme."""
        if item is None:
            return
        artist, album, year = item.data(Qt.UserRole)
        self.current_artist = artist
        self.center_title.setText(album)
        self.center_sub.setText(f"{artist}{f' · {year}' if year else ''}")
        self._show_album(artist, album)

    def _show_album(self, artist: str, album: str) -> None:
        tracks = self.library.tracks(artist, album, self.query)
        total = sum(t[3] for t in tracks)
        gone = self.library.missing_paths()
        rows = []
        for n, (no, title, track_artist, dur, path) in enumerate(tracks, 1):
            shown, extra = split_mka_name(path, title)
            rows.append({"no": f"{no or n:02d}", "title": shown, "extra": extra,
                         "tracks": tracks_from_label(extra), "time": fmt_time(dur), "path": path,
                         "missing": path in gone,
                         "data": {"path": path, "title": title, "artist": track_artist,
                                  "album": album, "duration": dur}})
        self._show_rows(album, f"{artist} · {len(tracks)} szám · {fmt_time(total)}", rows)

    def _folder_selected(self, item, _previous) -> None:
        """Mappa nézet: egy mappa fájljai."""
        if item is None:
            return
        directory = item.data(0, Qt.UserRole)
        self.current_dir = directory
        files, recursive = self.library.dir_tracks(directory, self.query)
        gone = self.library.missing_paths()
        rows, total = [], 0.0
        for n, (no, title, artist, dur, path, fmt) in enumerate(files, 1):
            name = os.path.relpath(path, directory)
            total += dur
            shown, extra = split_mka_name(path, os.path.splitext(os.path.basename(path))[0])
            if shown == os.path.splitext(os.path.basename(path))[0]:
                shown = name  # nem MKA-nevezéktan: a fájlnév (almappával, ha van)
            rows.append({"no": f"{n:02d}", "title": shown, "extra": extra or str(fmt or ""),
                         "tracks": tracks_from_label(extra), "time": fmt_time(dur), "path": path,
                         "missing": path in gone,
                         "data": {"path": path, "title": title, "artist": artist,
                                  "album": os.path.basename(os.path.dirname(path)), "duration": dur}})
        name = os.path.basename(directory) or directory
        self.center_title.setText(name)
        self.center_sub.setText(directory)
        extra = " · almappákkal együtt" if recursive else ""
        self._show_rows(name, f"{len(files)} fájl · {fmt_time(total)}{extra}", rows, "Formátum")

    def _set_format_badge(self, paths: list[str]) -> None:
        """Neon címke a számok formátumáról: egy formátumnál annak neve, többnél „Többféle formátum”."""
        self._badge_paths = paths
        formats = sorted({os.path.splitext(p)[1].lstrip(".").upper() or "?" for p in paths})
        if not formats:
            self.format_badge.hide()
            return
        if len(formats) == 1:
            text, color = formats[0], style.FORMAT_COLORS.get(formats[0], style.FORMAT_OTHER)
            tip = ""
        else:
            text, color, tip = "Többféle formátum", style.FORMAT_MIXED, ", ".join(formats)
        c = QColor(color)
        self.format_badge.setText(text)
        self.format_badge.setToolTip(tip)
        self.format_badge.setStyleSheet(
            f"QLabel {{ color: {color}; background: rgba({c.red()}, {c.green()}, {c.blue()}, 28);"
            f" border: 1px solid {color}; border-radius: 4px; padding: 1px 8px;"
            f" font-size: 11px; font-weight: 700; letter-spacing: 1px; }}")
        glow = QGraphicsDropShadowEffect(self.format_badge)  # a „neon” fénylés
        glow.setColor(QColor(c.red(), c.green(), c.blue(), style.GLOW_ALPHA))
        glow.setBlurRadius(14)
        glow.setOffset(0, 0)
        self.format_badge.setGraphicsEffect(glow)
        self.format_badge.show()

    def _show_rows(self, title: str, meta: str, rows: list[dict],
                   extra_title: str = "Hangsávok") -> None:
        """A közepén lévő megnyitott panel: borító, cím, és a táblázatos számlista."""
        self._set_format_badge([r["path"] for r in rows])
        sample = rows[0]["path"] if rows else None
        self.open_cover.setPixmap(cover_for(title, 120, sample))
        self.open_title.setText(title)
        self.open_meta.setText(meta)
        self.track_list.set_rows(rows, extra_title)
        self._refresh_track_links()

    def _focus_search(self) -> None:
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _apply_filter(self) -> None:
        self.query = self.search_edit.text().strip()
        self.reload_library()

    # ---------- felosztások mentése ----------
    def _save_layout(self) -> None:
        for key, sp in self.splitters.items():
            # rejtett jobb panelnél az oszlopok mérete torz lenne: azt nem írjuk felül
            if key == "layout/columns" and self.right_panel.isHidden():
                continue
            # rejtett albumrácsnál (Album/Mappa nézet) a közép felosztása nem értelmezhető
            if key == "layout/center" and self.album_grid.isHidden():
                continue
            self.settings.setValue(key, sp.saveState())

    def _set_layout_locked(self, locked: bool) -> None:
        """Ablakok rögzítése: egyik osztóvonal sem húzható (oszlopok, bal és alsó panelek)."""
        self.settings.setValue("view/layout_locked", locked)
        for sp in (*self.splitters.values(), self.sidebar_splitter, self.center_outer):
            split_cursor = Qt.SplitHCursor if sp.orientation() == Qt.Horizontal else Qt.SplitVCursor
            for i in range(1, sp.count()):
                handle = sp.handle(i)
                handle.setEnabled(not locked)  # letiltva nem kap egéreseményt
                handle.setCursor(Qt.ArrowCursor if locked else split_cursor)

    def _toggle_right_panel(self, on: bool) -> None:
        if not on:
            self._save_layout()  # elrejtés előtt, amíg a méretek még épek
        self.right_panel.setVisible(on)

    # ---------- tálcaikon, beállítások, kilépés ----------
    def _migrate_settings(self) -> None:
        """Régi hibás kulcsnevek átemelése. A „general/…” kulcsokat a Qt a fájlba `[%General]`
        néven írta, de „General/…” (nagy G) néven olvasta vissza, így sosem találta meg őket."""
        for key in ("tray_icon", "close_to_tray", "tray_hint_shown"):
            old = f"General/{key}"
            if self.settings.contains(old):
                if not self.settings.contains(f"options/{key}"):
                    self.settings.setValue(f"options/{key}", self.settings.value(old))
                self.settings.remove(old)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(app_icon(), self)
        self.tray.setToolTip("Vinyl")
        self.tray_menu = QMenu()  # a QSystemTrayIcon nem birtokolja: tartanunk kell
        self.tray_menu.addAction("Megnyitás / elrejtés").triggered.connect(self._toggle_window)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Lejátszás / szünet").triggered.connect(self.toggle_play)
        self.tray_menu.addAction("Előző").triggered.connect(self.previous_track)
        self.tray_menu.addAction("Következő").triggered.connect(self.next_track)
        self.tray_menu.addSeparator()
        self.tray_menu.addAction("Kilépés").triggered.connect(self._quit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.apply_general_settings()

    def apply_general_settings(self) -> None:
        """Az Általános és az Értesítések fül beállításainak életbe léptetése."""
        available = QSystemTrayIcon.isSystemTrayAvailable()
        show = available and self.settings.value("options/tray_icon", False, type=bool)
        self.tray.setVisible(show)
        # tálcaikon nélkül a bezárás a tálcára kizárná magát az ablakból: csak akkor él, ha látszik az ikon
        self._close_to_tray = show and self.settings.value("options/close_to_tray", False, type=bool)
        self.notifier.configure(self.settings)
        self._apply_info_settings()

    def _apply_info_settings(self) -> None:
        """Infópanel: látszik-e (a letöltés be van-e kapcsolva) és a háttérborító beállítása."""
        web = self.settings.value("options/web_info", True, type=bool)
        self.info_panel.set_web_enabled(web)
        self.info_section.setVisible(web)
        self.info_panel.set_watermark(self.settings.value("options/info_cover", True, type=bool),
                                      self.settings.value("options/info_cover_opacity", 10, type=int))

    # ---------- állapotsor: az audio kimenet ----------
    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        bar.setSizeGripEnabled(False)
        self.audio_status = QPushButton()
        self.audio_status.setObjectName("flat")
        self.audio_status.setCursor(Qt.PointingHandCursor)
        self.audio_status.setToolTip("Hangkimenet váltása: Linux hangrendszer vagy közvetlenül "
                                     "a soundbarra")
        self.audio_status.clicked.connect(self._open_audio_popup)
        self.midi_button = QPushButton()  # csak MIDI-számnál látszik
        self.midi_button.setObjectName("flat")
        self.midi_button.setCursor(Qt.PointingHandCursor)
        self.midi_button.setToolTip("Váltás másik MIDI-hangszerkészletre")
        self.midi_button.clicked.connect(self._open_midi_menu)
        self.midi_button.hide()
        bar.addPermanentWidget(self.midi_button)
        bar.addPermanentWidget(self.audio_status)
        visible = self.settings.value("view/statusbar", True, type=bool)
        bar.setVisible(visible)
        self.statusbar_action.setChecked(visible)
        self._update_audio_status()

    @staticmethod
    def _track_label(t: dict) -> str:
        rate = f" · {t['rate'] / 1000:g} kHz" if t.get("rate") else ""
        title = t.get("title") or ""
        if title.upper().startswith(str(t.get("codec", "")).upper()):
            title = ""  # a cím csak a kodeket ismételné („DTS 5.1 1510 Kbps…”)
        extra = "".join(f" · {x}" for x in (t.get("lang"), title) if x)
        return f"{t['codec'].upper()} {t['layout']}".strip() + rate + extra

    def _refresh_track_links(self) -> None:
        """A számlistában a most szóló fájl sorának aktív hangsávja világít."""
        row, tid = None, None
        if (self.player and self.radio_playing is None and not self.player.is_idle
                and 0 <= self.queue_index < len(self.queue)):
            path = self.queue[self.queue_index]["path"]
            for i in range(self.track_list.count()):
                data = self.track_list.item(i).data(Qt.UserRole)
                if data and data["path"] == path:
                    row = i
                    break
            if row is not None:
                tid = next((t["id"] for t in self.player.audio_tracks() if t["selected"]), None)
        self.track_list.set_active_track(row, tid)

    def _track_link_menu(self, row: int, pos) -> None:
        """Hangsáv-hivatkozás a számlistában: a szóló fájlnál váltás, másiknál indítás a kért sávval."""
        item = self.track_list.item(row)
        data = item.data(Qt.UserRole) if item else None
        if not data or not self.player:
            return
        playing = (self.radio_playing is None and not self.player.is_idle and 0 <= self.queue_index < len(self.queue)
                   and self.queue[self.queue_index]["path"] == data["path"])
        menu = QMenu(self)
        live = self.player.audio_tracks() if playing else []
        if live:
            group = QActionGroup(menu)
            for t in live:
                act = menu.addAction(f"#{t['id']}  {self._track_label(t)}")
                act.setCheckable(True)
                act.setChecked(t["selected"])
                group.addAction(act)
                act.triggered.connect(lambda _c=False, tid=t["id"]: self.player.set_audio_track(tid))
        else:
            for t in item.data(ROLE_TRACKS):
                act = menu.addAction(f"▶  {t['label']}")
                act.triggered.connect(
                    lambda _c=False, tid=t["id"], r=row: self._play_row_with_track(r, tid))
        menu.exec(pos)

    def _play_row_with_track(self, row: int, track_id: int) -> None:
        self.player.set_next_track(track_id)
        self._track_activated(row)

    def _open_audio_popup(self) -> None:
        popup = AudioOutputPopup(self.settings,
                                 self.player.audio_devices() if self.player else [], self)
        popup.chosen.connect(self._apply_audio_output)
        popup.details_requested.connect(lambda: self._open_settings("Audió"))
        popup.diagnose_requested.connect(self._open_sound_check)
        if not self.player:
            popup.setEnabled(False)
        popup.popup_above(self.audio_status)

    # ---------- MIDI: gyors váltás a kipipált hangszerkészletek közt ----------
    def _fill_midi_menu(self, menu: QMenu) -> None:
        menu.clear()
        active = active_soundfont(self.settings)
        group = QActionGroup(menu)
        for path in chosen_soundfonts(self.settings):
            act = menu.addAction(midi.soundfont_label(Path(path)))
            act.setCheckable(True)
            act.setChecked(path == active)
            group.addAction(act)
            act.triggered.connect(lambda _c=False, p=path: self._choose_soundfont(p))
        menu.addSeparator()
        menu.addAction("MIDI beállításai…").triggered.connect(lambda: self._open_settings("Audió/MIDI"))

    def _open_midi_menu(self) -> None:
        menu = QMenu(self)
        self._fill_midi_menu(menu)
        top = self.midi_button.mapToGlobal(self.midi_button.rect().topLeft())
        menu.exec(top - QPoint(0, menu.sizeHint().height()))
        menu.deleteLater()

    def _choose_soundfont(self, path: str) -> None:
        self.settings.setValue("midi/soundfont", path)
        if self.player:
            self.player.set_midi(path, midi_gain(self.settings))
        self._update_midi_button()

    def _midi_loaded(self, uri: str) -> None:
        """Elindult (vagy készletet váltott) a MIDI: a vizualizáció is ezt a hangot mutassa."""
        if self.analyzer:
            self.analyzer.load(uri)
            self.visualizer.start()

    def _update_midi_button(self) -> None:
        track = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else {}
        on = self.radio_playing is None and midi.is_midi(track.get("path") or "")
        self.midi_button.setVisible(on)
        if on:
            font = midi.resolve_soundfont(active_soundfont(self.settings))
            self.midi_button.setText("MIDI: " + (midi.soundfont_label(font) if font else "nincs hangszerkészlet"))

    def _media_info_target(self) -> str:
        """Eszközök → Médiainfó: a kijelölt szám, ha nincs, a most szóló (rádiónál nincs ilyen)."""
        item = self.track_list.currentItem()
        if item is not None and item.isSelected() and item.data(Qt.UserRole):
            return item.data(Qt.UserRole)["path"]
        if self.radio_playing is None and 0 <= self.queue_index < len(self.queue):
            return self.queue[self.queue_index].get("path") or ""
        return ""

    def _open_media_info(self, path: str = "") -> None:
        """Külön (nem modális) ablak a fájl minden adatával; több is nyitva lehet egyszerre."""
        path = path or self._media_info_target()
        if not path or not os.path.exists(path):
            start = os.path.dirname(path) if path else str(Path.home())
            path, _f = QFileDialog.getOpenFileName(
                self, "Médiainfó – fájl választása", start,
                "Hangfájlok (*.mp3 *.flac *.mka *.mkv *.m4a *.ogg *.opus *.wav *.mid *.midi *.rmi *.kar);;"
                "Minden fájl (*)")
            if not path:
                return
        dialog = MediaInfoDialog(path, active_soundfont(self.settings), self)
        dialog.show()

    def _open_troubleshooter(self) -> None:
        """Eszközök → Hibakereső (Claude). Claude-bejelentkezés nélkül a Beállításokba terel."""
        status = claude_account.check()
        if not status.ready:
            box = QMessageBox(QMessageBox.Information, "Hibakereső (Claude)",
                              "A hibakeresőhöz Claude-bejelentkezés kell.\n\n" + status.summary()
                              + "\n\nA Beállítások → Hibaelhárítás oldalon egy gombnyomással "
                              "beállítható (Claude-előfizetés kell hozzá).", QMessageBox.NoButton, self)
            go = box.addButton("Beállítások → Hibaelhárítás", QMessageBox.AcceptRole)
            box.addButton("Mégse", QMessageBox.RejectRole)
            box.exec()
            if box.clickedButton() is go:
                self._open_settings("Hibaelhárítás")
            return
        if self.troubleshooter is None:
            self.troubleshooter = TroubleshootWindow(self.settings, self._sound_facts, self)
            self.troubleshooter.settings_changed.connect(self._troubleshooter_settings_changed)
        self.troubleshooter.show()
        self.troubleshooter.raise_()
        self.troubleshooter.activateWindow()

    def _troubleshooter_settings_changed(self) -> None:
        """A hibakereső a Vinyl beállításait írta át: ugyanúgy érvényesítjük, mint OK után."""
        LOG.info("A hibakereső módosította a beállításokat")
        self._apply_audio_output()
        self.apply_general_settings()

    def _open_sound_check(self) -> None:
        if self.sound_check is None:
            self.sound_check = SoundCheckWindow(self._sound_facts, self)
            self.sound_check.troubleshoot_requested.connect(self._open_troubleshooter)
        self.sound_check.show()
        self.sound_check.raise_()
        self.sound_check.activateWindow()

    def _open_self_test(self) -> None:
        if self.self_test is None:
            self.self_test = SelfTestWindow(self)
        self.self_test.show()
        self.self_test.raise_()
        self.self_test.activateWindow()

    def _sound_facts(self) -> tuple[dict | None, dict, list[dict]]:
        """A „Miért nem szól?” panel adatai: (lejátszó, soundbar, az mpv eszközlistája)."""
        if not self.player:
            return None, {"connected": False, "level": 0, "muted": False}, []
        info = self.player.diagnostic_info()
        info["direct_name"] = self.settings.value("audio/direct_name", "") if info["backend"] == "alsa" else ""
        info["fallback"] = self._output_fallback
        level, muted = self.soundbar.real
        return (info, {"connected": self.soundbar.connected, "level": level, "muted": muted},
                self.player.audio_devices())

    def _resolve_direct_device(self) -> None:
        """„Közvetlenül a soundbarra” módban az ALSA-eszközt a készülék neve alapján keressük
        meg újra: a HDMI DEV-sorszáma újradugáskor / portcserénél elcsúszhat."""
        name = self.settings.value("audio/direct_name", "")
        if not name or not self.player or self.settings.value("audio/backend") != "alsa":
            return
        device = alsa_device_for(name, self.player.audio_devices())
        if device and device != self.settings.value("audio/device"):
            LOG.info("A %s új ALSA-eszköze: %s", name, device)
            self.settings.setValue("audio/device", device)

    def _toggle_status_bar(self, on: bool) -> None:
        self.statusBar().setVisible(on)
        self.settings.setValue("view/statusbar", on)

    def _update_audio_status(self) -> None:
        """„Audio kimenet: PipeWire – Eszköz · 44,1 kHz · 2 csat.” (az aktuális, tényleges kimenet)."""
        if not hasattr(self, "audio_status"):
            return
        backend, device, *_rest = audio_output_args(self.settings)
        if getattr(self, "_output_fallback", False):
            backend = device = "auto"
        info = self.player.output_info() if self.player else {}
        ao = info.get("ao")
        name = BACKENDS.get(ao) or (ao or "").capitalize()
        if not ao:  # még nem szólt semmi: a beállított kimenet
            name = BACKENDS.get(backend, backend) + (" (indításkor nyílik meg)" if backend == "auto" else "")
        parts = [name]
        if device not in ("auto", backend):
            desc = next((d.get("description") for d in (self.player.audio_devices() if self.player else [])
                         if d.get("name") == device), None)
            parts[0] += f" – {desc or device.split('/', 1)[-1]}"
        if info.get("rate"):
            hz = info["rate"] / 1000
            parts.append(f"{hz:g} kHz".replace(".", ","))
        fmt = info.get("format") or ""
        if info.get("channels") and not fmt.startswith("spdif-"):  # bitstreamnél a vivő 2 csat.
            parts.append(f"{info['channels']} csat.")
        if fmt.startswith("spdif-"):  # bitstream megy ki: mit kap az erősítő/soundbar
            codec = fmt[6:]
            if codec == "ac3" and info.get("ac3") and not info.get("raw_bitstream"):
                parts.append("Dolby Digital (AC3)")
            else:
                parts.append(f"bitstream: {codec.upper()}")
        elif info.get("bitstream_off"):
            parts.append("PCM (a bitstream nem ment át)")
        if getattr(self, "_output_fallback", False):
            parts[0] += " (tartalék)"
        if self.soundbar and self.soundbar.connected and not self.soundbar.linked:
            parts.append("Soundbar: némítva" if self.soundbar.muted else f"Soundbar: {self.soundbar.level}%")
        self.audio_status.setText("Audio kimenet: " + " · ".join(parts))
        self._update_midi_button()
        self._update_volume_controls(info.get("volume_control", True), info.get("system_volume"))

    def _update_volume_controls(self, usable: bool, system_pct: int | None = None) -> None:
        """Közvetlen bitstream (passthrough) kimenetnél a hangerő és a némítás nem működik: inaktív."""
        bar = self.soundbar
        if bar and (bar.linked or self.player.external_volume):  # a csúszka a soundbar szintjéhez igazodik
            for w in (self.vol_slider, self.mute_btn, self.vol_label):
                w.setEnabled(bar.controllable)
            self._update_mute_button()
            if not bar.linked:
                tip = "A soundbar most nem érhető el a hálózaton: használd a távirányítót."
            elif not bar.controllable:
                tip = (f"A soundbar hangereje: {bar.level}%. ALSA módban, nyers Dolby hangnál a csúszka "
                       "csak visszajelez: a távirányítóval állítsd.")
            else:
                tip = self._soundbar_tip()
            self.vol_slider.setToolTip(tip)
            return
        for w in (self.vol_slider, self.mute_btn, self.vol_label):
            w.setEnabled(usable)
        if usable:
            self.vol_slider.setToolTip(
                f"A soundbar rendszerhangerejével ({system_pct}%) együtt hat" if system_pct is not None else "")
            self._update_mute_button()
        else:
            tip = ("Bitstream (passthrough) kimenetnél a hangerőt a soundbaron vagy az erősítőn "
                   "kell állítani: a fájl hangja változatlanul megy ki.")
            self.vol_slider.setToolTip(tip)
            self.mute_btn.setToolTip(tip)

    def _soundbar_tip(self) -> str:
        real = self.soundbar.real[0]
        return f"Legfeljebb a soundbar hangerejéig ({real}%) ér; feljebb a távirányítóval hangosíthatsz."

    def _soundbar_changed(self) -> None:
        """A soundbar hangereje, némítása vagy elérhetősége változott: a csúszka követi."""
        bar = self.soundbar
        external = bar.linked or self.player.external_volume
        s = self.vol_slider
        s.blockSignals(True)
        s.setRange(0, max(bar.real[0], 1) if external else 100)
        s.fine = external  # a soundbar szűk tartományban használható: finomabb lépés kell
        if not s.isSliderDown():
            s.setValue(bar.level if external else self.settings.value("volume", 65, type=int))
        s.blockSignals(False)
        self.vol_label.setText(f"{bar.level if external and not s.isSliderDown() else s.value()}%")
        self._update_audio_status()
        self._refresh_gain_display()

    def _soundbar_remote(self, percent: int, muted: bool) -> None:
        if self.settings.value("options/soundbar_osd", True, type=bool):
            self.osd.show_volume(percent, muted)

    def _configure_soundbar(self) -> None:
        """„Közvetlenül a soundbarra” módban a csúszka a soundbar szintjéhez igazodik (ha nincs kikapcsolva).
        Linux hangrendszernél, ha az a soundbarra szól, csak a visszajelzés él: ott más programok is
        szólnak, ezért a csúszka a Vinyl saját hangereje marad."""
        st = self.settings
        backend = "auto" if self._output_fallback else st.value("audio/backend", "auto")
        if backend == "alsa":
            name = st.value("audio/direct_name", "")
        else:
            device = "auto" if self._output_fallback else st.value("audio/device", "auto") or "auto"
            name = pipewire_hdmi_name(self.player.audio_devices(), device.partition("/")[2])
        self.sink_watcher.set_active(backend != "alsa")
        self.soundbar.configure(name or "", self._slider_controls_bar())

    def _slider_controls_bar(self) -> bool:
        st = self.settings
        return bool(st.value("audio/backend", "auto") == "alsa" and not self._output_fallback
                    and st.value("audio/direct_name", "")
                    and st.value("audio/soundbar_volume", True, type=bool))

    def _apply_volume_settings(self) -> None:
        """Rendszerhangerő-követés, hangerő-kiegyenlítés, hangerőkorlát, biztonsági szünet."""
        st, p = self.settings, self.player
        if not p:
            return
        p.set_follow_system_volume(st.value("audio/follow_system_volume", True, type=bool))
        p.set_track_preference(st.value("audio/track_pref", "auto"))
        p.set_safe_switch(st.value("audio/safe_switch", True, type=bool))
        p.set_max_volume(st.value("volume/max", 100, type=int))
        p.set_fade(*fade_times(st))
        p.set_midi(active_soundfont(st), midi_gain(st))
        self.viz_source.follow_gain = st.value("viz/follow_gain", True, type=bool)
        p.set_normalization(st.value("normalize/mode", "off"), st.value("normalize/target", -18, type=int),
                            st.value("normalize/rg_preamp", 0.0, type=float))

    def _apply_audio_output(self) -> None:
        """A mentett kimenet érvényesítése; ha az új kimenet nem nyílik meg, vissza az automatikusra."""
        if not self.player:
            return
        self._resolve_direct_device()
        self._apply_volume_settings()
        self._output_fallback = False
        if not self._slider_controls_bar():
            self._configure_soundbar()  # a program előbb vegye vissza a hangerőt, mint hogy megszólal
        self.player.set_audio_output(*audio_output_args(self.settings))
        self._configure_soundbar()
        self._update_audio_status()
        self._refresh_gain_display()

    def _output_blocker(self) -> str:
        """A program neve, amely a beállított közvetlen (ALSA) kimenetet foglalja; különben üres."""
        backend, device, *_rest = audio_output_args(self.settings)
        if backend != "alsa" or self._output_fallback:
            return ""
        return output_blocker(device, self.player.audio_devices())

    def _output_status(self, msg: str) -> None:
        """Kimenetváltás közbeni állapot toastban; ha más program foglalja a kimenetet, megnevezzük."""
        if not msg:  # megnyílt, vagy a hibaablak következik
            self.output_toast.dismiss()
            return
        blocker = self._output_blocker()
        if blocker:
            msg = (f"A kimenetet most ez használja: {blocker}. Állítsd le ott a hangot, "
                   "és a Vinyl átveszi…")
        # próbánként (1–3 mp) megújul; ha közben mást indítanak, magától eltűnik
        self.output_toast.show_message(msg, "warning" if blocker else "info", 4000)

    def _audio_output_failed(self) -> None:
        """A lejátszó az újrapróbálások után sem tudta megnyitni az új kimenetet."""
        if not self.player:
            return
        LOG.warning("A beállított audio kimenet nem nyílt meg")
        # a beállítást NEM írjuk felül, és magától sem szól tovább: a soundbar lehet, hogy csak
        # ki van kapcsolva, ilyenkor egy váratlan hangszórós lejátszás rosszabb, mint a csend
        blocker = self._output_blocker()
        if blocker:
            text = (f"A kimenetet most más program használja: {blocker}.\n\n"
                    "Közvetlen módban egyszerre csak egy program szólhat. Állítsd le ott a hangot, majd "
                    "próbáld újra, vagy válts a Linux hangrendszerére: azon együtt is szólhatnak.")
        else:
            text = ("A beállított audio kimenet nem nyitható meg.\n\n"
                    "Ha soundbarra vagy erősítőre szól, ellenőrizd, hogy be van-e kapcsolva, "
                    "majd próbáld újra.")
        box = QMessageBox(QMessageBox.Warning, "Audio kimenet", text, QMessageBox.NoButton, self)
        retry = box.addButton("Újrapróbálás", QMessageBox.AcceptRole)
        fallback = box.addButton("Váltás a Linux hangrendszerre", QMessageBox.ActionRole)
        box.addButton("Mégse", QMessageBox.RejectRole)
        box.setDefaultButton(retry)
        box.exec()
        if self.radio_playing is not None and box.clickedButton() not in (retry, fallback):
            self._stop_radio()
        if box.clickedButton() is retry:
            self.player.retry_failed_output()
        elif box.clickedButton() is fallback:
            # csak erre a futásra: a mentett kimenet marad, a következő indításkor újra azzal próbál
            self._output_fallback = True
            self._configure_soundbar()
            self.player.set_audio_output("auto", "auto", *audio_output_args(self.settings)[2:],
                                         reason="a beállított kimenet nem nyílt meg")
            self.player.resume_after_failure()  # ugyanarról a pontról, nem elölről
            self.statusBar().showMessage(
                "Ideiglenesen a Linux hangrendszer szól; a beállított kimenet megmaradt.", 10000)
        self._update_audio_status()

    def _open_settings(self, page: str | None = None) -> None:
        self.folders_panel = self._make_folders_panel()
        dialog = SettingsDialog(self.settings, QSystemTrayIcon.isSystemTrayAvailable(), self,
                                audio_devices=self.player.audio_devices() if self.player else None,
                                page=page if isinstance(page, str) else None,
                                folders_panel=self.folders_panel,
                                preview_cover=self.info_panel.set_watermark,
                                preview_theme=self.change_theme,
                                preview_notify=self._preview_notification,
                                player=self.player)
        self.settings_dialog = dialog
        if self.worker is None:
            self._scan_state = (False, "", 0, 0)  # a korábbi eredmény már nem érdekes
        self._show_scan_state(*self._scan_state)
        covers_before = self._list_covers()
        nas_before = self._nas_location()
        accepted = dialog.exec()
        self.folders_panel = self.settings_dialog = None  # az ablakkal együtt megszűnnek
        if accepted:
            app_log.apply(self.settings)
            LOG.info("Beállítások mentve")
            self._apply_audio_output()
            self.apply_general_settings()
            theme = self.settings.value("appearance/theme", "dark")
            if theme != style.THEME:
                self.change_theme(theme)
            self.radio_panel.set_layout(saved_layout(self.settings))
            if self._list_covers() != covers_before:
                self.reload_library()
            if self._nas_location() != nas_before:
                self._nas_reset()
        else:
            self.notifier.configure(self.settings)  # az előnézet folyamata ne maradjon feleslegesen

    # ---------- equalizer: a középső rész aljára dokkolva vagy külön ablakban ----------
    def _set_eq_docked(self, docked: bool) -> None:
        self.settings.setValue("eq/docked", docked)
        self.eq_dock_action.blockSignals(True)
        self.eq_dock_action.setChecked(docked)
        self.eq_dock_action.blockSignals(False)

    def _open_equalizer(self) -> None:
        """Eszközök → Equalizer: ha dokkolva van, mutatja; különben megnyitja az ablakát."""
        if self.eq_dock.isVisible():
            return
        self._undock_eq()

    def _remember_eq_height(self) -> None:
        if self.eq_dock.isVisible() and self.eq_dock.height() > 100:
            self.eq_dock_height = self.eq_dock.height()
            self.settings.setValue("eq/dock_height", self.eq_dock_height)

    def _apply_eq_height(self) -> None:
        total = self.center_outer.height()
        h = min(self.eq_dock_height, max(total - 200, 150))
        self.center_outer.setSizes([max(total - h, 1), h])

    def _dock_eq(self) -> None:
        self.eq_window.hide()
        self.eq_dock_body.addWidget(self.eq_panel)
        self.eq_dock.show()
        self.eq_panel.show()
        self._set_eq_docked(True)
        QTimer.singleShot(0, self._apply_eq_height)  # a méretezéshez már kész elrendezés kell

    def _undock_eq(self) -> None:
        self._remember_eq_height()
        self.eq_dock.hide()
        self._set_eq_docked(False)
        self.eq_window.attach_panel()
        self.eq_window.show()
        self.eq_window.raise_()
        self.eq_window.activateWindow()

    def _close_eq_dock(self) -> None:
        self._remember_eq_height()
        self.eq_dock.hide()
        self._set_eq_docked(False)

    def _open_about(self) -> None:
        AboutDialog(self).exec()

    def change_theme(self, theme: str) -> None:
        """Téma váltása futás közben: stíluslap, paletta, és ami a színeket előre kiszámolva tárolja."""
        style.apply_theme(theme)
        app = QApplication.instance()
        app.setPalette(style.make_palette())
        app.setStyleSheet(style.STYLESHEET)
        _tile_cache.clear()                    # a betűcsempék a régi színekkel készültek
        self._set_format_badge(self._badge_paths)  # a címke színe is témafüggő
        self.reload_library()                  # a listák ikonjai újra készülnek
        self.visualizer.update()
        self.info_panel.refresh_style()
        self.radio_side.refresh_style()

    # ---------- az asztal médiavezérlője (MPRIS) ----------
    def _start_mpris(self) -> None:
        self.mpris = Mpris(self._mpris_state, self.player.position, {
            "raise": self._raise_window, "quit": self._quit, "next": self.next_track,
            "previous": self.previous_track, "toggle": self.toggle_play, "stop": self._stop_playback,
            "seek": self.player.seek, "volume": self._set_volume_ratio,
            "shuffle": self.shuffle_btn.setChecked, "repeat": self.repeat_btn.setChecked}, self)
        self.player.seeked.connect(self.mpris.seeked)
        self.mpris.update()

    def _mpris_update(self) -> None:
        if self.mpris:
            self.mpris.update()

    def _mpris_state(self) -> dict:
        p, st = self.player, self.radio_playing
        t = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else None
        if st is not None:  # a leállított adás a ▶-re folytatódik: szünetnek látszik
            status = "Playing" if self.radio_on and not p.is_paused else "Paused"
            artist, _, title = st.now.partition(" – ")
            key, length = f"radio:{st.key}:{st.now}", 0.0
            fields = (title, artist, st.name) if title else (st.name, st.genre, "")
        else:
            status = "Playing" if p.is_playing else "Paused" if p.is_paused else "Stopped"
            length = p.duration() or (t.get("duration") or 0 if t else 0)
            key = f"{self.queue_index}:{t['path']}" if t else ""
            fields = (t["title"], t["artist"], t["album"]) if t else ()
        if key != self._mpris_cover[0]:
            self._mpris_cover = (key, self._notification_cover())
        cover = self._mpris_cover[1]
        track_id = f"/org/vinyl/track/{zlib.crc32(key.encode()):08x}"
        s = self.vol_slider
        return {
            "PlaybackStatus": status,
            "Metadata": mpris_metadata(track_id, *fields, length,
                                       QUrl.fromLocalFile(cover).toString(QUrl.FullyEncoded) if cover else "") if key else {},
            "LoopStatus": "Playlist" if self.repeat else "None", "Shuffle": self.shuffle,
            "Volume": 0.0 if self._shown_muted() else s.value() / max(s.maximum(), 1),
            # a lista végén, ismétlés nélkül nincs következő: a gomb legyen inaktív
            "CanGoNext": st is not None or (self.repeat and bool(self.order))
            or self.order_pos + (self.queue_index >= 0) < len(self.order),
            "CanGoPrevious": bool(key), "CanPause": bool(key),
            "CanPlay": bool(key or self.queue or self.track_list.count()),
            "CanSeek": st is None and status != "Stopped" and length > 0,
        }

    def _set_volume_ratio(self, ratio: float) -> None:
        if self.vol_slider.isEnabled():  # nyers bitstreamnél a program nem tud halkítani
            self.vol_slider.setValue(round(ratio * self.vol_slider.maximum()))
        self._mpris_update()

    def _stop_playback(self) -> None:
        if self.radio_playing is None:
            self.player.stop()
        elif self.radio_on:
            self._stop_radio()

    def _raise_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ---------- értesítések ----------
    def _notification_cover(self) -> str:
        """A lejátszósávon lévő szám borítója vagy állomás képe fájlként (a gyorsítótár-mappában,
        a legutóbbi 20 marad)."""
        st = self.radio_playing
        t = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else None
        if st is None and t is None:
            return ""
        name = f"radio:{st.name}" if st else t["album"] + os.path.dirname(t["path"])
        cache = CACHE_DIR
        try:
            cache.mkdir(parents=True, exist_ok=True)
            file = cache / f"cover-256-{zlib.crc32(name.encode()):08x}.png"
            if not file.exists():
                pixmap = station_pixmap(st.name, 256) if st else cover_for(t["album"], 256, t["path"])
                pixmap.save(str(file), "PNG")
            old = sorted(cache.glob("cover-*.png"), key=lambda f: f.stat().st_mtime)[:-20]
            for f in old:
                f.unlink(missing_ok=True)
            return str(file)
        except OSError:
            return ""

    def _now_playing(self) -> str:
        if self.radio_playing is not None:
            return self.radio_playing.name
        if 0 <= self.queue_index < len(self.queue):
            t = self.queue[self.queue_index]
            return f"{t['title']} — {t['artist']}"
        return ""

    def _notify(self, event: str, title: str, body: str, progress: int | None = None) -> None:
        """Értesítés, ha az eseménynél be van kapcsolva. A hangerő kivételével csak akkor, ha a
        program egyik ablaka sincs az előtérben (különben a változás amúgy is látszik), hacsak a
        „notify/foreground” beállítás mást nem mond."""
        if not notify_enabled(self.settings, event):
            return
        if (event != "volume" and QApplication.activeWindow() is not None
                and not self.settings.value("notify/foreground", False, type=bool)):
            return
        cover = self._notification_cover()
        if self.notifier.notify(title, body, cover, progress, transient=event != "track"):
            return
        if self.tray is not None and self.tray.isVisible():  # nincs notify-send: a tálca üzenete
            self.tray.showMessage(title, body, QIcon(cover) if cover else app_icon(), 4000)

    def _preview_notification(self, builtin: bool, style_name: str, position: str) -> None:
        """Beállítások → Értesítések → Előnézet: a lejátszósávon lévő számmal, vagy mintaszöveggel."""
        cover = self._notification_cover()
        title, body = "A szám címe", "Előadó — Album"
        if self.radio_playing is not None:
            title, body = self.radio_playing.name, self.radio_playing.now or self.radio_playing.genre
        elif cover:
            t = self.queue[self.queue_index]
            title, body = t["title"], f"{t['artist']} — {t['album']}"
        else:
            file = CACHE_DIR / "notify-sample.png"
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            app_icon().pixmap(256, 256).save(str(file), "PNG")
            cover = str(file)
        if not self.notifier.preview(builtin, style_name, position, title, body, cover):
            QMessageBox.information(self.settings_dialog or self, "Előnézet",
                                    "A rendszerértesítéshez hiányzik a notify-send (libnotify-bin csomag).")

    def _volume_touched(self) -> None:
        if not self._volume_note.isActive() and notify_enabled(self.settings, "volume"):
            self._volume_note.start()

    def _notify_volume(self) -> None:
        muted, level = self._shown_muted(), self.vol_slider.value()
        self._notify("volume", "Némítva" if muted else f"Hangerő: {level}%", self._now_playing(),
                     0 if muted else level)

    def _toggle_window(self) -> None:
        if self.isVisible() and not self.isMinimized():
            self.hide()
        else:
            self._raise_window()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:          # bal kattintás
            self._toggle_window()
        elif reason == QSystemTrayIcon.MiddleClick:    # középső: lejátszás / szünet
            self.toggle_play()

    def _hide_to_tray(self) -> None:
        self.hide()
        if not self.settings.value("options/tray_hint_shown", False, type=bool):
            self.settings.setValue("options/tray_hint_shown", True)
            self.tray.showMessage("Vinyl", "A program a tálcán fut tovább. "
                                  "Kilépés: jobb kattintás a tálcaikonon.",
                                  QSystemTrayIcon.Information, 5000)

    def _quit(self) -> None:
        """Valódi kilépés (a tálcára zárás megkerülésével)."""
        self._quitting = True
        self.close()
        QApplication.quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        # az ablak bezárása a tálcára küldi, kivéve valódi kilépéskor és munkamenet-lezáráskor
        if (self._close_to_tray and not self._quitting and self.tray.isVisible()
                and not QGuiApplication.instance().isSavingSession()):
            event.ignore()
            self._hide_to_tray()
            return
        if self._cleaned:
            super().closeEvent(event)
            return
        self._cleaned = True
        self.tray.hide()  # ne maradjon szellemikon a tálcán
        self._volume_note.stop()
        self.now_playing.stop()
        self.notifier.shutdown()
        if self.mpris:
            self.mpris.shutdown()
        if self.worker:
            self.worker.stop()
            self.worker.wait()
        if self.cover_worker:
            self.cover_worker.stop()
            self.cover_worker.wait()  # legfeljebb az épp futó letöltés idejéig vár
        for w in self._nas_threads:  # a NAS címkeolvasói: legfeljebb az épp olvasott fájlig
            w.stop()
            w.wait()
        if self._nas_worker:
            self._nas_worker.wait(1000)  # a csatolásra nem várunk sokáig
        # bezáráskor a listák már ne kérdezzenek az (épp lezárt) adatbázisból
        self._icon_timer.stop()
        for w in (self.artist_list, self.album_list, self.folder_tree, self.album_grid):
            w.blockSignals(True)
        self._remember_dock_height()
        self._remember_eq_height()
        self.viz_window.close()  # bezáráskor elmenti a méretét is
        self.eq_window.close()
        self.viz_canvas.stop()
        self.visualizer.stop()  # a lejátszó leállítása előtt: ne kérdezzen rá még egyszer
        self._save_layout()
        self.settings.sync()
        if self.analyzer:
            self.analyzer.shutdown()
        if self.player:
            self.sink_watcher.set_active(False)
            self.soundbar.shutdown(wait=True)
            self.osd.shutdown()
            self.player.shutdown()
        self.library.close()
        self.radio_store.close()
        super().closeEvent(event)

    # ---------- jobb panel ----------
    def _build_right_panel(self) -> QWidget:
        box = QFrame()
        box.setObjectName("rightPanel")
        box.setMinimumWidth(240)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        top = QWidget()
        tlay = QVBoxLayout(top)
        tlay.setContentsMargins(0, 0, 0, 0)
        tlay.setSpacing(0)
        lbl = QLabel("  LEJÁTSZÁSI LISTA")
        lbl.setObjectName("sectionTitle")
        lbl.setFixedHeight(32)
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 4, 0)
        head.setSpacing(0)
        head.addWidget(lbl, 1)
        head.addWidget(self._build_playlist_button())
        tlay.addLayout(head)
        tlay.addWidget(separator())
        self.playlist_list = PlaylistList()
        self.playlist_list.itemDoubleClicked.connect(
            lambda _it: self._play_index(self.playlist_list.currentRow()))
        self.playlist_list.dropped_from.connect(self._playlist_dropped)
        self.playlist_list.rows_moved.connect(self._playlist_move)
        self.playlist_list.remove_requested.connect(self._playlist_remove)
        self.playlist_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.playlist_list.customContextMenuRequested.connect(self._playlist_menu)
        tlay.addWidget(self.playlist_list, 1)

        # a felső rész helyén jelenhet meg a tagszerkesztő (a számlista gyorsmenüjéből)
        self.panel_tag_editor = TagEditor(panel_mode=True)
        self.panel_tag_editor.saved.connect(self._tags_saved)
        self.panel_tag_editor.close_requested.connect(lambda: self._show_panel_editor(False))
        self.top_stack = QStackedWidget()
        self.top_stack.addWidget(top)
        self.top_stack.addWidget(self.panel_tag_editor)
        self.duplicates_panel = DuplicatesPanel()
        self.duplicates_panel.apply_requested.connect(self._apply_duplicates)
        self.duplicates_panel.close_requested.connect(self._close_duplicates)
        self.duplicates_panel.window_toggled.connect(self._toggle_duplicates_window)
        self.top_stack.addWidget(self.duplicates_panel)
        self.duplicates_window = DuplicatesWindow(self)

        bottom = QWidget()
        blay = QVBoxLayout(bottom)
        blay.setContentsMargins(0, 0, 0, 0)
        blay.setSpacing(0)
        blay.addWidget(separator())
        lbl2 = QLabel("  INFÓ AZ INTERNETRŐL")
        lbl2.setObjectName("sectionTitle")
        lbl2.setFixedHeight(32)
        blay.addWidget(lbl2)
        blay.addWidget(separator())

        self.info_panel = InfoPanel()
        blay.addWidget(self.info_panel, 1)
        self.info_section = bottom  # kikapcsolt infónál rejtve: a Lejátszási lista tölti ki a helyét
        self._apply_info_settings()

        self.right_splitter = QSplitter(Qt.Vertical)
        self.right_splitter.setChildrenCollapsible(False)
        self.right_splitter.addWidget(self.top_stack)
        self.right_splitter.addWidget(bottom)
        self.right_splitter.setSizes([300, 200])
        self.right_pages = QStackedWidget()  # zenetár / online rádió
        self.right_pages.addWidget(self.right_splitter)
        self.right_pages.addWidget(self.radio_side)
        lay.addWidget(self.right_pages, 1)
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
        self.np_cover = QLabel()
        self.np_cover.setFixedSize(46, 46)
        np.addWidget(self.np_cover)
        txt = QVBoxLayout()
        txt.setSpacing(0)
        self.np_title = QLabel("Nincs lejátszás")
        self.np_title.setStyleSheet("font-weight: 600;")
        self.np_artist = QLabel("")
        self.np_artist.setObjectName("dim")
        txt.addStretch(1)
        txt.addWidget(self.np_title)
        txt.addWidget(self.np_artist)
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
            if name == "Kevert":
                b.setToolTip("Kevert lejátszás")
                b.setCheckable(True)
                b.setChecked(self.shuffle)
                b.toggled.connect(self._set_shuffle)
                self.shuffle_btn = b
            elif name == "Ismétlés":
                b.setToolTip("Lejátszási lista ismétlése")
                b.setCheckable(True)
                b.setChecked(self.repeat)
                b.toggled.connect(self._set_repeat)
                self.repeat_btn = b
            elif name == "Előző":
                b.clicked.connect(self.previous_track)
            elif name == "Lejátszás":
                self.play_btn = b
                b.clicked.connect(self.toggle_play)
            elif name == "Következő":
                b.clicked.connect(self.next_track)
        btns.addStretch(1)
        mid.addLayout(btns)

        scrub = QHBoxLayout()
        self.time_left = QLabel("0:00")
        self.time_left.setObjectName("dim")
        self.time_right = QLabel("0:00")
        self.time_right.setObjectName("dim")
        self.seek_slider = ClickSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek_slider.sliderReleased.connect(self._seek_released)
        scrub.addWidget(self.time_left)
        scrub.addWidget(self.seek_slider, 1)
        scrub.addWidget(self.time_right)
        self.live_label = QLabel("●  ÉLŐ ADÁS")
        self.live_label.setObjectName("live")
        self.live_label.setAlignment(Qt.AlignCenter)
        self.live_label.hide()
        scrub.addWidget(self.live_label)
        mid.addLayout(scrub)
        row.addLayout(mid, 1)

        # hangerő + némítás
        vol = QHBoxLayout()
        self.mute_btn = QPushButton()
        self.mute_btn.setObjectName("flat")
        self.mute_btn.clicked.connect(lambda: self.set_muted(not self._shown_muted()))
        self.mute_btn.clicked.connect(lambda: self._volume_touched())
        vol.addWidget(self.mute_btn)
        self.vol_slider = VolumeSlider(Qt.Horizontal)
        self.vol_slider.setRange(0, 100)
        self.vol_slider.setValue(self.settings.value("volume", 65, type=int))
        self.vol_slider.setFixedWidth(90)
        self.vol_slider.valueChanged.connect(self._volume_changed)
        self.vol_slider.valueChanged.connect(lambda _v: self._volume_touched())
        self.vol_slider.valueChanged.connect(lambda _v: self._mpris_update())
        vol.addWidget(self.vol_slider)
        self.vol_label = QLabel(f"{self.vol_slider.value()}%")  # közvetlen módban a soundbar értéke
        self.vol_label.setObjectName("dim")
        self.vol_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.vol_label.setFixedWidth(self.vol_label.fontMetrics().horizontalAdvance("100%") + 6)
        self.vol_slider.valueChanged.connect(lambda v: self.vol_label.setText(f"{v}%"))
        vol.addWidget(self.vol_label)
        volw = QWidget()
        volw.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)
        volw.setLayout(vol)
        row.addWidget(volw)
        self._update_mute_button()
        return bar

    # ---------- hangerő ----------
    def _refresh_gain_display(self) -> None:
        """A vizualizáció erősítés-kijelzőjének frissítése (akkor is, ha épp nem mozog a látvány)."""
        if hasattr(self, "viz_source"):
            self.viz_source.refresh_gain()
            self.visualizer.update()
            self.viz_canvas.update()

    def _volume_changed(self, value: int) -> None:
        if self.soundbar and self.soundbar.linked:
            self.soundbar.set_level(value)
            if self.soundbar.muted:
                self.set_muted(False)
            self.vol_slider.setToolTip(self._soundbar_tip())
            return
        self.settings.setValue("volume", value)
        if self.player:
            self.player.set_volume(value)
        if self.muted:  # hangerőt állítani = visszahangosítás
            self.set_muted(False)
        self._refresh_gain_display()

    def _shown_muted(self) -> bool:
        return self.soundbar.muted if self.soundbar and self.soundbar.linked else self.muted

    def set_muted(self, muted: bool) -> None:
        if self.soundbar and self.soundbar.linked:
            self.soundbar.set_muted(muted)
            self._update_mute_button()
            return
        self.muted = muted
        self.settings.setValue("muted", muted)
        if self.player:
            self.player.set_muted(muted)
        self._update_mute_button()
        self._refresh_gain_display()

    def _update_mute_button(self) -> None:
        muted = self._shown_muted()
        self.mute_btn.setText("🔇" if muted else "🔊")
        self.mute_btn.setToolTip("Némítás feloldása" if muted else "Némítás")
        self._mpris_update()

    # ---------- lejátszás ----------
    def play_tracks(self, tracks: list[dict], start: int) -> None:
        """A megadott számok lesznek a lejátszási lista, és a start-adiknál indul."""
        if not tracks:
            return
        LOG.info("Új lejátszási lista: %d szám, indul a(z) %d.", len(tracks), start + 1)
        self.queue = list(tracks)
        self._refresh_playlist()
        self._play_index(start)

    # ---------- a lejátszási lista szerkesztése ----------
    def _refresh_playlist(self) -> None:
        """A lista megjelenítése a sorból (és a sor mentése)."""
        self.playlist_list.clear()
        for n, t in enumerate(self.queue, 1):
            self.playlist_list.addItem(f"{n:02d}   {t['title']}")
        if 0 <= self.queue_index < len(self.queue):
            self.playlist_list.setCurrentRow(self.queue_index)
        for act in (self.save_playlist_action, self.duplicates_action, self.clear_playlist_action):
            act.setEnabled(bool(self.queue))
        self._refresh_duplicates(force=True)
        self._save_queue()
        self._mpris_update()

    def _save_queue(self) -> None:
        keys = ("path", "title", "artist", "album", "duration")
        self.settings.setValue("playlist/queue", json.dumps(
            [{k: t.get(k) for k in keys} for t in self.queue]))
        self.settings.setValue("playlist/index", self.queue_index)

    def _restore_queue(self) -> None:
        """Induláskor az utolsó lejátszási lista visszaállítása (lejátszás nélkül)."""
        try:
            tracks = json.loads(self.settings.value("playlist/queue", "[]"))
        except (ValueError, TypeError):
            return
        tracks = [t for t in tracks if isinstance(t, dict) and t.get("path")]
        if not tracks:
            return
        self.queue = tracks
        index = self.settings.value("playlist/index", -1, type=int)
        self.queue_index = index if 0 <= index < len(tracks) else -1
        self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()

    def _playlist_insert(self, tracks: list[dict], row: int | None = None,
                         as_next: bool = False) -> None:
        """Számok beszúrása a sorba. A szóló szám nem szakad meg, a jelenlegi szám marad az aktuális."""
        if not tracks:
            return
        n = len(tracks)
        playing = self.queue_index >= 0 and len(self.order) == len(self.queue)
        if as_next:
            row = self.queue_index + 1 if self.queue_index >= 0 else len(self.queue)
        elif row is None or not 0 <= row <= len(self.queue):
            row = len(self.queue)
        self.queue[row:row] = [dict(t) for t in tracks]
        if self.queue_index >= 0 and row <= self.queue_index:
            self.queue_index += n
        new = list(range(row, row + n))
        if playing and self.shuffle:
            # a kevert sorrend megmarad; az új számok a hátralévők közé kerülnek
            self.order = [i + n if i >= row else i for i in self.order]
            if as_next:
                at = self.order_pos + 1
                self.order[at:at] = new
            else:
                for i in new:
                    self.order.insert(random.randint(self.order_pos + 1, len(self.order)), i)
        else:
            self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()
        self.statusBar().showMessage(
            f"{n} szám hozzáadva a lejátszási listához", 3000)

    def _playlist_move(self, rows: list[int], target: int) -> None:
        """Átrendezés húzással: a kijelölt sorok a target elé kerülnek."""
        current = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else None
        moved = [self.queue[r] for r in rows]
        before = sum(1 for r in rows if r < target)
        rest = [t for i, t in enumerate(self.queue) if i not in set(rows)]
        at = target - before
        self.queue = rest[:at] + moved + rest[at:]
        if current is not None:
            self.queue_index = next(i for i, t in enumerate(self.queue) if t is current)
        self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()
        for i in range(at, at + len(moved)):
            self.playlist_list.item(i).setSelected(True)

    def _playlist_remove(self, rows: list[int]) -> None:
        """Sorok törlése. A most szóló számot nem töröljük, az szól tovább."""
        rows = [r for r in rows if r != self.queue_index]
        if not rows:
            return
        current = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else None
        drop = set(rows)
        self.queue = [t for i, t in enumerate(self.queue) if i not in drop]
        if current is not None:
            self.queue_index = next(i for i, t in enumerate(self.queue) if t is current)
        self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()

    def _playlist_clear(self) -> None:
        """A lista ürítése; ha szól valami, az a szám lejátszódik, de utána nem jön másik."""
        self.queue = []
        self.queue_index = -1
        self.order, self.order_pos = [], 0
        self._refresh_playlist()

    def _build_playlist_button(self) -> QPushButton:
        """A lista fejlécének ☰ gombja; a menüje a gomb alatt, a jobb széléhez igazítva nyílik."""
        self.playlist_btn = QPushButton("☰")
        self.playlist_btn.setObjectName("flat")
        self.playlist_btn.setToolTip("Lejátszólista betöltése, mentése, duplikátumok, ürítés")
        self.playlist_btn.clicked.connect(self._open_playlist_menu)
        self.playlist_file_menu = QMenu(self)
        # nyitott menünél a gombra kattintás csak becsukja, nem nyitja ki rögtön újra
        self.playlist_file_menu.setAttribute(Qt.WA_NoMouseReplay)
        self.load_playlist_action = self.playlist_file_menu.addAction("Lejátszólista betöltése…")
        self.load_playlist_action.triggered.connect(self._load_playlist)
        self.save_playlist_action = self.playlist_file_menu.addAction("Lejátszólista mentése…")
        self.save_playlist_action.triggered.connect(self._save_playlist)
        self.playlist_file_menu.addSeparator()
        self.duplicates_action = self.playlist_file_menu.addAction("Duplikátumok eltávolítása…")
        self.duplicates_action.triggered.connect(self._open_duplicates)
        self.clear_playlist_action = self.playlist_file_menu.addAction("Lista ürítése")
        self.clear_playlist_action.triggered.connect(self._playlist_clear)
        for act in (self.save_playlist_action, self.duplicates_action, self.clear_playlist_action):
            act.setEnabled(False)  # üres listánál nincs mit
        return self.playlist_btn

    def _open_playlist_menu(self) -> None:
        menu, btn = self.playlist_file_menu, self.playlist_btn
        menu.popup(btn.mapToGlobal(QPoint(btn.width() - menu.sizeHint().width(), btn.height())))

    # ---------- lejátszólista-fájlok (M3U, PLS) ----------
    def _playlist_dir(self) -> str:
        music = Path.home() / "Zenék"
        last = self.settings.value("playlist/dir", "")
        return last if last and os.path.isdir(last) else str(music if music.is_dir() else Path.home())

    def _save_playlist(self) -> None:
        """☰ → Lejátszólista mentése: a jelenlegi lista kiírása M3U vagy PLS fájlba."""
        if not self.queue:
            return
        path, chosen = QFileDialog.getSaveFileName(
            self, "Lejátszólista mentése", os.path.join(self._playlist_dir(), "Lejátszólista.m3u"),
            "M3U lejátszólista (*.m3u *.m3u8);;PLS lejátszólista (*.pls)")
        if not path:
            return
        if Path(path).suffix.lower() not in playlist_file.SUFFIXES:
            path += ".pls" if "*.pls" in chosen else ".m3u"
            # a kiegészített névre a fájlválasztó még nem kérdezett rá
            if os.path.exists(path) and QMessageBox.question(
                    self, "Lejátszólista mentése",
                    f"Már van ilyen nevű fájl:\n{path}\n\nFelülírod?") != QMessageBox.Yes:
                return
        try:
            playlist_file.save(path, self.queue)
        except OSError as exc:
            LOG.warning("A lejátszólista mentése nem sikerült: %s", exc)
            QMessageBox.warning(self, "Lejátszólista mentése",
                                f"A lejátszólistát nem sikerült menteni:\n{path}\n\n{exc.strerror or exc}")
            return
        self.settings.setValue("playlist/dir", os.path.dirname(path))
        self.statusBar().showMessage(
            f"Lejátszólista mentve: {os.path.basename(path)} ({len(self.queue)} szám)", 6000)

    def _load_playlist(self) -> None:
        """☰ → Lejátszólista betöltése: a fájl számai váltják a listát. A lejátszás nem indul el
        magától, és ami épp szól, az szól tovább."""
        path, _chosen = QFileDialog.getOpenFileName(
            self, "Lejátszólista betöltése", self._playlist_dir(),
            "Lejátszólisták (*.m3u *.m3u8 *.pls *.M3U *.M3U8 *.PLS);;Minden fájl (*)")
        if not path:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            loaded = playlist_file.load(path, self.library.track_by_path)
        except OSError as exc:
            QApplication.restoreOverrideCursor()
            LOG.warning("A lejátszólista betöltése nem sikerült: %s", exc)
            QMessageBox.warning(self, "Lejátszólista betöltése",
                                f"A lejátszólistát nem sikerült megnyitni:\n{path}\n\n{exc.strerror or exc}")
            return
        QApplication.restoreOverrideCursor()
        self.settings.setValue("playlist/dir", os.path.dirname(path))
        if loaded.tracks:
            self._replace_queue(loaded.tracks)
            self.statusBar().showMessage(
                f"Lejátszólista betöltve: {os.path.basename(path)} ({len(loaded.tracks)} szám)", 6000)
        notes = []
        if loaded.missing:
            more = f"\n…és még {len(loaded.missing) - 12}" if len(loaded.missing) > 12 else ""
            notes.append(f"{len(loaded.missing)} szám fájlja nem található:\n"
                         + "\n".join(f"•  {name}" for name in loaded.missing[:12]) + more)
        if loaded.streams:
            notes.append(f"{loaded.streams} internetes cím kimaradt; ezeket az Online rádió "
                         "nézetben lehet felvenni.")
        if not loaded.tracks:
            notes.insert(0, "A fájlban nincs lejátszható szám, a jelenlegi lista megmaradt.")
        if notes:
            QMessageBox.information(self, "Lejátszólista betöltése", "\n\n".join(notes))

    def _replace_queue(self, tracks: list[dict]) -> None:
        """A lista cseréje lejátszás nélkül. Ha a most szóló szám az újban is benne van, onnan
        folytatódik; ha nincs, utána az új lista első száma jön."""
        sounding = self._sounding_track()
        current = sounding["path"] if sounding else None
        self.queue = list(tracks)
        self.queue_index = next((i for i, t in enumerate(tracks) if t["path"] == current), -1)
        self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()

    def _sounding_track(self) -> dict | None:
        """A lista épp szóló (vagy szüneteltetett) száma; None, ha semmi vagy a rádió szól."""
        if self.player and not self.player.is_idle and self.radio_playing is None \
                and 0 <= self.queue_index < len(self.queue):
            return self.queue[self.queue_index]
        return None

    # ---------- duplikátumok ----------
    def _open_duplicates(self) -> None:
        """☰ → Duplikátumok eltávolítása: a többször szereplő számok közül a kiválasztott marad."""
        self._dup_sounding = self._sounding_track()
        groups = duplicates.find(self.queue, self._dup_sounding)
        if not groups:
            self.statusBar().showMessage("Nincs duplikátum a lejátszási listán (azonos előadó, cím "
                                         "és album).", 6000)
            return
        self.duplicates_panel.load(groups)
        self._show_duplicates()

    def _show_duplicates(self) -> None:
        """A lejátszási lista helyén, vagy (ha legutóbb azt választották) külön ablakban."""
        windowed = self.settings.value("duplicates/window", False, type=bool)
        panel, window = self.duplicates_panel, self.duplicates_window
        panel.set_windowed(windowed)
        if windowed:
            window.box.addWidget(panel)
            panel.show()
            window.show()
            window.raise_()
            window.activateWindow()
        else:
            if self.top_stack.indexOf(panel) < 0:
                self.top_stack.addWidget(panel)
            self._show_on_top(panel)

    def _close_duplicates(self) -> None:
        self.duplicates_window.close()
        if self.top_stack.currentWidget() is self.duplicates_panel:
            self._show_on_top(None)

    def _toggle_duplicates_window(self) -> None:
        self._close_duplicates()
        self.settings.setValue("duplicates/window",
                               not self.settings.value("duplicates/window", False, type=bool))
        self._show_duplicates()

    def _refresh_duplicates(self, force: bool = False) -> None:
        """Nyitott duplikátumkeresőnél: a lista (force) vagy a szóló szám változásának követése."""
        if self.top_stack.currentWidget() is not self.duplicates_panel \
                and not self.duplicates_window.isVisible():
            return
        sounding = self._sounding_track()
        if not force and sounding is self._dup_sounding:
            return
        self._dup_sounding = sounding
        groups = duplicates.find(self.queue, sounding)
        if groups:
            self.duplicates_panel.load(groups, keep_choices=True)
        else:
            self._close_duplicates()

    def _apply_duplicates(self) -> None:
        groups, files = self.duplicates_panel.groups, []
        if self.duplicates_panel.trash_cb.isChecked():
            files = self._after_duplicates(groups)[1]
            if files and not self._confirm_trash(files):
                return  # Mégse: vissza a választáshoz
        self._close_duplicates()
        self._remove_duplicates(groups, files)

    def _after_duplicates(self, groups: list) -> tuple[list[dict], list[str]]:
        """(a megmaradó lista, a Lomtárba tehető fájlok). A most szóló szám akkor is marad, ha
        a lejátszás választás közben ért oda."""
        sounding = self._sounding_track()
        drop = [c.track for g in groups for c in g if not c.keep and c.track is not sounding]
        ids = {id(t) for t in drop}
        rest = [t for t in self.queue if id(t) not in ids]
        return rest, duplicates.trashable(drop, rest)

    def _remove_duplicates(self, groups: list, confirmed: list[str]) -> None:
        """confirmed: a Lomtárba tételre jóváhagyott fájlok; ha közben változott a lejátszás,
        csak az kerül oda, ami most is kivehető."""
        rest, files = self._after_duplicates(groups)
        current = self.queue[self.queue_index] if 0 <= self.queue_index < len(self.queue) else None
        if current is not None and not any(t is current for t in rest):
            # nem szól, és kikerült: a megtartott párja lép a helyére
            current = next((c.track for g in groups if any(c.track is current for c in g)
                            for c in g if c.keep), None)
        n = len(self.queue) - len(rest)
        self.queue = rest
        self.queue_index = next((i for i, t in enumerate(rest) if t is current), -1)
        self._rebuild_order(max(self.queue_index, 0))
        self._refresh_playlist()
        LOG.info("Duplikátumok: %d szám kikerült a lejátszási listáról", n)
        self.statusBar().showMessage(f"{n} duplikátum kikerült a lejátszási listáról.", 6000)
        files = [p for p in files if p in confirmed]
        if files:
            self._move_to_trash(files)

    def _playlist_menu(self, pos) -> None:
        menu = QMenu(self)
        rows = sorted(self.playlist_list.row(i) for i in self.playlist_list.selectedItems())
        item = self.playlist_list.itemAt(pos)
        row = self.playlist_list.row(item) if item is not None else -1
        if 0 <= row < len(self.queue) and self.queue[row].get("path"):
            path = self.queue[row]["path"]
            menu.addAction("Médiainfó…").triggered.connect(lambda: self._open_media_info(path))
            menu.addSeparator()
        if rows:
            menu.addAction("Eltávolítás a listáról").triggered.connect(
                lambda: self._playlist_remove(rows))
        clear = menu.addAction("Lista ürítése")
        clear.setEnabled(bool(self.queue))
        clear.triggered.connect(self._playlist_clear)
        menu.exec(self.playlist_list.viewport().mapToGlobal(pos))

    def _tracks_of(self, source) -> list[dict]:
        """A forráslista kijelölt elemeinek számai (szám vagy teljes album)."""
        items = source.selectedItems()
        if source is self.track_list:
            return [i.data(Qt.UserRole) for i in items if i.data(Qt.UserRole)]
        tracks: list[dict] = []
        if source is self.album_grid and self.current_artist is not None:
            for it in sorted(items, key=source.row):
                album = it.data(Qt.UserRole)
                for no, title, artist, dur, path in self.library.tracks(
                        self.current_artist, album, self.query):
                    tracks.append({"path": path, "title": title, "artist": artist,
                                   "album": album, "duration": dur})
        return tracks

    def _playlist_dropped(self, source, row: int) -> None:
        self._playlist_insert(self._tracks_of(source), row)

    def _source_menu(self, source, pos) -> None:
        """Jobb klikk a középső nézeten: hozzáadás a lejátszási listához."""
        item = source.itemAt(pos)
        if item is None:
            return
        if not item.isSelected():
            source.clearSelection()
            item.setSelected(True)
            source.setCurrentItem(item)
        menu = QMenu(self)
        what = "album" if source is self.album_grid else "szám(ok)"
        menu.addAction(f"Hozzáadás a lejátszási listához ({what})").triggered.connect(
            lambda: self._playlist_insert(self._tracks_of(source)))
        menu.addAction("Lejátszás következőként").triggered.connect(
            lambda: self._playlist_insert(self._tracks_of(source), as_next=True))
        if source is self.track_list and item.data(Qt.UserRole):
            path = item.data(Qt.UserRole)["path"]
            menu.addAction("Médiainfó…").triggered.connect(lambda: self._open_media_info(path))
        menu.addSeparator()
        paths = [t["path"] for t in self._tracks_of(source)]
        on_nas = [p for p in paths if nas.is_nas_path(p)]
        paths = [p for p in paths if p not in on_nas]  # a NAS fájljait a program nem módosítja
        mp3 = [p for p in paths if is_writable(p)]
        edit = menu.addAction("Címkék szerkesztése…" if mp3 else
                              "Címkék szerkesztése… (a NAS-on nem)" if on_nas and not paths else
                              "Címkék szerkesztése… (egyelőre csak MP3)")
        edit.setEnabled(bool(mp3))
        edit.triggered.connect(lambda: self._edit_tags(mp3, len(paths) - len(mp3)))
        gone_set = self.library.missing_paths()
        gone = [p for p in paths if p in gone_set]
        present = [p for p in paths if p not in gone_set]
        if gone or self.settings.value("library/allow_delete", False, type=bool):
            menu.addSeparator()
        if gone:
            menu.addAction(f"Eltűnt számok kivétele a tárból ({len(gone)})").triggered.connect(
                lambda: self._remove_missing(gone))
        if self.settings.value("library/allow_delete", False, type=bool):
            trash = menu.addAction("Áthelyezés a Lomtárba…")
            trash.setEnabled(bool(present))
            trash.triggered.connect(lambda: self._trash_tracks(present))
        menu.exec(source.viewport().mapToGlobal(pos))

    # ---------- eltűnt számok, törlés a Lomtárba ----------
    def _remove_missing(self, paths: list[str]) -> None:
        """Az eltűntként jelölt számok kivétele a tárból (a lemezen úgysincsenek meg)."""
        n = self.library.remove_tracks(paths)
        LOG.info("Eltűnt számok kivéve a tárból: %d", n)
        self._library_files_changed()
        self.statusBar().showMessage(f"{n} eltűnt szám kikerült a tárból.", 6000)

    def _trash_tracks(self, paths: list[str]) -> None:
        """Gyorsmenü → Áthelyezés a Lomtárba: megerősítés után a fájlok a Lomtárba kerülnek,
        és kikerülnek a tárból és a lejátszási listáról. A most szóló számhoz nem nyúl."""
        playing = self.queue[self.queue_index]["path"] if 0 <= self.queue_index < len(self.queue) else None
        skipped_playing = playing in paths
        paths = [p for p in paths if p != playing]
        if not paths:
            QMessageBox.information(self, "Áthelyezés a Lomtárba",
                                    "A most szóló számot nem lehet a Lomtárba helyezni.")
            return
        if self._confirm_trash(paths, "A most szóló számot kihagyom." if skipped_playing else ""):
            self._move_to_trash(paths)

    def _confirm_trash(self, paths: list[str], note: str = "") -> bool:
        # a mappa is látszik: az azonos nevű fájlok így különböztethetők meg
        names = "\n".join(f"•  {os.path.join(*Path(p).parts[-2:])}" for p in paths[:12])
        if len(paths) > 12:
            names += f"\n…és még {len(paths) - 12} fájl"
        text = (f"Biztosan a Lomtárba helyezed ezt a(z) {len(paths)} fájlt?\n\n{names}\n\n"
                "A fájlok kikerülnek a zenetárból és a lejátszási listáról; a Lomtárból "
                "visszaállíthatók.")
        if note:
            text += f"\n\n{note}"
        box = QMessageBox(QMessageBox.Warning, "Áthelyezés a Lomtárba", text,
                          QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText("Áthelyezés a Lomtárba")
        box.button(QMessageBox.Cancel).setText("Mégse")
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes

    def _move_to_trash(self, paths: list[str]) -> None:
        """Fájlok a Lomtárba; kikerülnek a tárból és a lejátszási listáról is."""
        done, failed = [], []
        for p in paths:
            (done if QFile.moveToTrash(p) else failed).append(p)
        if done:
            self.library.remove_tracks(done)
            gone = set(done)
            rows = [i for i, t in enumerate(self.queue) if t.get("path") in gone]
            if rows:
                self._playlist_remove(rows)
            self._library_files_changed()
        LOG.info("Lomtárba helyezve: %d fájl, sikertelen: %d", len(done), len(failed))
        self.statusBar().showMessage(f"{len(done)} fájl a Lomtárba került.", 6000)
        if failed:
            more = f"\n…és még {len(failed) - 12}" if len(failed) > 12 else ""
            QMessageBox.warning(
                self, "Áthelyezés a Lomtárba",
                f"{len(failed)} fájlt nem sikerült a Lomtárba helyezni (pl. nincs írási jog, "
                "vagy a meghajtón nincs Lomtár):\n\n"
                + "\n".join(os.path.basename(p) for p in failed[:12]) + more)

    def _library_files_changed(self) -> None:
        """Számok kerültek ki a tárból: borító-gyorsítótár, listák, tárolási ablak frissítése."""
        forget_covers()
        _cover_cache.clear()
        self.reload_library()
        self._refresh_storage_window()
        self._refresh_cover_window()

    # ---------- sorrend: kevert / ismétlés ----------
    def _rebuild_order(self, current: int) -> None:
        """A lejátszási sorrend újragyártása úgy, hogy a `current` szám az aktuális.
        Kevertnél ez az első, utána jön a többi véletlen sorrendben (mindegyik egyszer)."""
        n = len(self.queue)
        if not n:
            self.order, self.order_pos = [], 0
            return
        current = min(max(current, 0), n - 1)
        if self.shuffle:
            rest = [i for i in range(n) if i != current]
            random.shuffle(rest)
            self.order, self.order_pos = [current, *rest], 0
        else:
            self.order, self.order_pos = list(range(n)), current

    def _set_shuffle(self, on: bool) -> None:
        self.shuffle = on
        self.settings.setValue("shuffle", on)
        self._mpris_update()
        if self.queue:  # a most szóló szám marad, a hátralévők sorrendje változik
            self._rebuild_order(self.queue_index)

    def _set_repeat(self, on: bool) -> None:
        self.repeat = on
        self.settings.setValue("repeat", on)
        self._mpris_update()

    def _step(self, step: int) -> bool:
        """Lépés a sorrendben (+1 következő, -1 előző). Hamis, ha nincs hová lépni."""
        n = len(self.order)
        if not n:
            return False
        pos = self.order_pos + step
        if step > 0 and self.queue_index < 0:  # ebből a listából még semmi sem szólt: az első jön
            pos = self.order_pos
        if not 0 <= pos < n:
            if not self.repeat:
                return False
            if step > 0:  # a lista végén elölről
                if self.shuffle:
                    self._reshuffle(avoid_first=self.order[self.order_pos])
                pos = 0
            else:
                pos = n - 1
        self.order_pos = pos
        self._play_index(self.order[pos], rebuild=False)
        return True

    def _reshuffle(self, avoid_first: int) -> None:
        """Új véletlen sorrend a következő körre; a most szólt szám ne nyisson megint."""
        order = list(range(len(self.queue)))
        random.shuffle(order)
        if len(order) > 1 and order[0] == avoid_first:
            k = random.randrange(1, len(order))
            order[0], order[k] = order[k], order[0]
        self.order = order

    def _soundbar_off_warning(self, start: Callable[[], None]) -> bool:
        """Indítás után az első lejátszás előtt egyszer rákérdez, be van-e kapcsolva a soundbar –
        csak „közvetlenül a soundbarra” (ALSA) módban; a Linux hangrendszerén át nem.
        Kikapcsolható: Beállítások → Audió („audio/soundbar_ask”).

        A kikapcsolt soundbart nem lehet felismerni: készenlétben is bejelentkezik a HDMI-n
        (azonos ELD-vel), és elfogadja a hangot, HDMI-CEC pedig nincs. Ezért kérdezünk.
        Igaz, ha a lejátszás most nem indul (a kérdés után, kb. 3 mp múlva indul, vagy Mégse)."""
        if self._soundbar_confirmed or self._soundbar_waiting or self._auto_next:
            return False
        if not self.settings.value("audio/soundbar_ask", True, type=bool):
            return False  # Beállítások → Audió: kikapcsolva nem kérdez
        if not self.settings.value("audio/direct_name", "") \
                or self.settings.value("audio/backend") != "alsa":
            return False
        box = QMessageBox(QMessageBox.Question, "Soundbar",
                          "Be van kapcsolva a soundbar?\n\n"
                          "Ha nincs, előbb kapcsold be, és állítsd be a hangerőt.",
                          QMessageBox.Ok | QMessageBox.Cancel, self)
        box.button(QMessageBox.Ok).setText("Lejátszás")
        box.button(QMessageBox.Cancel).setText("Mégse")
        if box.exec() != QMessageBox.Ok:
            return True  # nem indul; a következő lejátszásnál újra kérdez
        self._soundbar_confirmed = True
        self._soundbar_waiting = True
        QTimer.singleShot(3000, lambda: self._start_after_soundbar(start))
        return True

    def _start_after_soundbar(self, start: Callable[[], None]) -> None:
        self._soundbar_waiting = False
        self._apply_audio_output()  # a HDMI-eszköz sorszáma bekapcsoláskor elcsúszhat
        start()

    def _play_index(self, i: int, rebuild: bool = True) -> None:
        if not self.player or not (0 <= i < len(self.queue)):
            return
        if self._soundbar_off_warning(lambda: self._play_index(i, rebuild)):
            return
        if rebuild:  # kézi választásnál (dupla kattintás stb.) innen számoljuk a sorrendet
            self._rebuild_order(i)
        self._end_radio()
        self.queue_index = i
        t = self.queue[i]
        # ha a soundbar hangereje elérhető, előbb biztonságos szintre áll, és csak utána indul
        self.soundbar.prepare(lambda: self.player.play(t["path"]))
        if self.analyzer:
            if midi.is_midi(t["path"]):
                self.analyzer.clear()  # az élő hangja az indulásakor jön (_midi_loaded)
            else:
                self.analyzer.load(t["path"])
            self.visualizer.start()
        self._update_midi_button()
        self.playlist_list.setCurrentRow(i)
        self.np_title.setText(t["title"])
        self.np_artist.setText(f"{t['artist']} — {t['album']}")
        if self.tray:
            self.tray.setToolTip(f"Vinyl\n{t['title']} — {t['artist']}")
        self._mpris_update()
        self._notify("track", t["title"], f"{t['artist']} — {t['album']}")
        self.np_cover.setPixmap(cover_for(t["album"], 46, t["path"]))
        self.info_panel.show_track(t, self.library.track_by_path(t["path"]))
        self.time_left.setText("0:00")
        self.seek_slider.setValue(0)
        self._refresh_duplicates()

    def toggle_play(self) -> None:
        if self.radio_playing is not None:
            if not self.radio_on:
                self._radio_activated(self.radio_playing)
            elif self.player.is_paused:  # biztonsági szünet (nyers bitstream) után folytatás
                self.player.toggle_pause()
                self._notify("resume", "Folytatás", self.radio_playing.name)
            else:
                self._stop_radio()
                self._notify("pause", "Leállítva", self.radio_playing.name)
            return
        if not self.player:
            return
        if self.player.is_idle:
            if self.queue:
                self._play_index(max(self.queue_index, 0))
            elif self.track_list.count():
                self._play_from_album(0)
        else:
            self.player.toggle_pause()
            if self.player.is_paused:
                self._notify("pause", "Szüneteltetve", self._now_playing())
            else:
                self._notify("resume", "Folytatás", self._now_playing())

    def next_track(self) -> None:
        if not self._radio_step(+1):
            self._step(+1)

    def previous_track(self) -> None:
        if self._radio_step(-1) or not self.player:
            return
        # a szám elején az előzőre ugrik, később a szám elejére
        if self.seek_slider.value() > 0 and self._duration and \
                self.seek_slider.value() / 1000 * self._duration > 3:
            self.player.seek(0)
        elif not self._step(-1):
            self.player.seek(0)

    def _track_activated(self, row: int) -> None:
        """Dupla kattintás egy számra: az egész album a listába, vagy csak az a szám (beállítás)."""
        if self.settings.value("options/dblclick_whole_album", True, type=bool):
            self._play_from_album(row)
            return
        item = self.track_list.item(row)
        track = item.data(Qt.UserRole) if item else None
        if not track:
            return
        at = len(self.queue)
        self._playlist_insert([track], at)
        self._play_index(at)

    def _play_from_album(self, row: int) -> None:
        tracks = [self.track_list.item(i).data(Qt.UserRole) for i in range(self.track_list.count())]
        self.play_tracks(tracks, row)

    def _on_position(self, pos: float) -> None:
        if pos > 0:
            self._failed_in_row = 0
        self.time_left.setText(fmt_time(pos))
        if self._duration and not self._seeking:
            self.seek_slider.setValue(int(pos / self._duration * 1000))

    def _on_duration(self, dur: float) -> None:
        self._duration = dur
        self.time_right.setText(fmt_time(dur))
        self._mpris_update()

    def _viz_unavailable(self, reason: str) -> None:
        """Kiírja, miért nem működik a vizualizáció – hogy ne tűnjön úgy, mintha nem is lenne."""
        msg = f"Vizualizáció nem elérhető: {reason}"
        self.visualizer.message = msg
        self.viz_source.message = reason
        self.visualizer.update()
        self.statusBar().showMessage(f"{msg}. A requirements.txt telepítése pótolja.", 15000)

    # ---------- Winamp-szerű vizualizáció: külön ablak vagy a bal oldalra dokkolva ----------
    def _toggle_viz_bar(self, on: bool) -> None:
        self.visualizer.setVisible(on)
        self.settings.setValue("viz/bar_visible", on)

    def _open_visualizer(self) -> None:
        """Jobb kattintás a sávon: külön ablak (ha dokkolva volt, kiemeli onnan)."""
        self._undock_viz()

    def _set_viz_docked(self, docked: bool) -> None:
        self.viz_canvas.docked = docked
        self.settings.setValue("viz/docked", docked)
        self.dock_action.blockSignals(True)
        self.dock_action.setChecked(docked)
        self.dock_action.blockSignals(False)

    def _remember_dock_height(self) -> None:
        if self.viz_dock.isVisible() and self.viz_dock.height() > 40:
            self.viz_dock_height = self.viz_dock.height()
            self.settings.setValue("viz/dock_height", self.viz_dock_height)

    def _apply_dock_height(self) -> None:
        total = self.sidebar_splitter.height()
        h = min(self.viz_dock_height, max(total - 140, 80))
        self.sidebar_splitter.setSizes([max(total - h, 1), h])

    def _dock_viz(self) -> None:
        """A látvány a bal oldali lista aljára kerül."""
        self.viz_window.hide()
        self.viz_dock_body.addWidget(self.viz_canvas)
        self.viz_dock.show()
        self.viz_canvas.show()
        self._set_viz_docked(True)
        QTimer.singleShot(0, self._apply_dock_height)  # a méretezéshez már kész elrendezés kell

    def _undock_viz(self) -> None:
        """A látvány külön ablakba kerül."""
        self._remember_dock_height()
        self.viz_dock.hide()
        self._set_viz_docked(False)
        self.viz_window.attach_canvas()
        self.viz_window.show()
        self.viz_window.raise_()
        self.viz_window.activateWindow()

    def _close_viz_dock(self) -> None:
        self._remember_dock_height()
        self.viz_dock.hide()  # a vászon vele elrejtőzik, az időzítője leáll
        self._set_viz_docked(False)

    def _close_viz(self) -> None:
        if self.viz_canvas.docked:
            self._close_viz_dock()
        else:
            self.viz_window.close()

    def _viz_dock_toggled(self, on: bool) -> None:
        self._dock_viz() if on else self._close_viz_dock()

    def _update_play_button(self) -> None:
        # rádiónál csatlakozás közben is ⏸: ilyenkor is le lehet állítani
        playing = self.player.is_playing if self.radio_playing is None \
            else self.radio_on and not self.player.is_paused
        self.play_btn.setText("⏸" if playing else "▶")
        self._refresh_duplicates()
        self._mpris_update()

    def _on_playing_changed(self, playing: bool) -> None:
        self._update_play_button()
        if playing and not self.player.is_live:
            self.visualizer.start()

    def _on_play_failed(self, message: str, bad_file: bool) -> None:
        """Nem szólalt meg a szám. Hibás fájlnál (ha be van kapcsolva) rövid várakozás után a
        következő jön; ha a kimenettel van baj, nem, mert az sem szólalna meg."""
        if self.radio_playing is not None:  # itt csak kimeneti hiba lehet; az adás hibája: _radio_failed
            self._radio_failed(message)
            return
        name = ""
        if 0 <= self.queue_index < len(self.queue):
            name = self.queue[self.queue_index]["title"]
        skip = bad_file and self.settings.value("options/skip_failed", True, type=bool)
        if not skip:
            self.statusBar().showMessage(f"{message} ({name})" if name and bad_file else message, 6000)
            return
        self._failed_in_row += 1
        if self._failed_in_row >= len(self.queue):  # körbeért: a listában semmi sem játszható le
            self._failed_in_row = 0
            self.statusBar().showMessage("A lejátszási lista egyik száma sem játszható le.", 15000)
            return
        self.statusBar().showMessage(f"Hibás fájl, átugorva: {name}", 8000)
        QTimer.singleShot(SKIP_FAILED_DELAY, lambda i=self.queue_index: self._skip_failed(i))

    def _skip_failed(self, index: int) -> None:
        # ha közben a felhasználó mást indított, nem szólunk bele
        if (self.player and self.player.is_idle and self.queue_index == index
                and self.radio_playing is None):
            self._on_track_ended()

    def _on_track_ended(self) -> None:
        if self.radio_playing is not None:
            return  # a szám vége az átváltás közben ért ide
        self._auto_next = True
        try:
            if not self._step(+1):
                self.seek_slider.setValue(0)
                self.time_left.setText("0:00")
        finally:
            self._auto_next = False

    def _seek_released(self) -> None:
        self._seeking = False
        if self.player and self._duration:
            self.player.seek(self.seek_slider.value() / 1000 * self._duration)
