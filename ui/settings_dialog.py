"""A Beállítások ablak: Általános, Zenetár, Lejátszás, Audió, Naplózás és Megjelenés fül."""

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QDoubleSpinBox,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

import app_log
from ui.library_folders import ScanIndicator


# hangerő-kiegyenlítés módjai
NORMALIZE_MODES = {"off": "Ki", "track": "ReplayGain – számonként", "album": "ReplayGain – albumonként",
                   "auto": "Automatikus hangosságkiegyenlítés"}

# melyik hangsáv szóljon többsávos fájlnál
TRACK_PREFS = {"auto": "Automatikus (amit az mpv választ)", "multi": "Többcsatornás (pl. DTS 5.1)",
               "stereo": "Sztereó (pl. FLAC 2.0)"}

# a kimeneti rendszerek (mpv `ao`); a kulcs az mpv neve
BACKENDS = {"auto": "Automatikus", "pipewire": "PipeWire", "pulse": "PulseAudio", "alsa": "ALSA"}
# passthrough: (mpv kodeknév, felirat)
SPDIF_CODECS = (("ac3", "AC3"), ("eac3", "E-AC3"), ("dts", "DTS"),
                ("dts-hd", "DTS-HD"), ("truehd", "TrueHD"))
# az ALSA listában a lejátszáshoz nem használható „bővítmény” jellegű bejegyzések
_ALSA_NOISE = re.compile(r"^alsa/(lavrate|samplerate|speexrate|jack|oss|speex|upmix|vdownmix|"
                         r"usbstream|dmix|surround)")


def audio_output_args(settings) -> tuple[str, str, str, bool]:
    """A mentett kimenet-beállítás: (backend, eszköz, passthrough-kodekek, AC3-kódolás) az mpv-nek."""
    backend = settings.value("audio/backend", "auto")
    device = settings.value("audio/device", "auto") if backend != "auto" else "auto"
    spdif = ""
    if settings.value("audio/passthrough", False, type=bool):
        spdif = settings.value("audio/spdif_codecs", ",".join(c for c, _n in SPDIF_CODECS))
    return backend, device, spdif, settings.value("audio/ac3_encode", False, type=bool)


def _hint(text: str, indent: int = 0) -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    label.setContentsMargins(indent, 0, 0, 0)
    return label


def _add_page(stack: QStackedWidget, page: QWidget) -> None:
    """Az oldal görgethető dobozban kerül a veremre: hosszú oldalon sem vágódik le a szöveg."""
    scroll = QScrollArea()
    scroll.setWidget(page)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    stack.addWidget(scroll)


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    page.setObjectName("page")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(8)
    return page, lay


class SettingsDialog(QDialog):
    """Az értékeket csak az OK menti el; a Mégse eldobja a módosításokat."""

    def __init__(self, settings, tray_available: bool, parent=None,
                 audio_devices: list[dict] | None = None, page: str | None = None,
                 folders_panel: QWidget | None = None, preview_cover=None) -> None:
        """folders_panel: a Zenetár oldal tartalma (a főablak adja, mert ő végzi a beolvasást).

        preview_cover(látszik, átlátszatlanság): az infópanel háttérborítójának azonnali
        előnézete – a kapcsoló és a csúszka nem az OK-ra, hanem rögtön hat; Mégse visszaállítja.

        A gombsor mellett a zenetár beolvasásának állapota bármelyik oldalon látszik
        (scan_indicator – a főablak frissíti)."""
        super().__init__(parent)
        self._settings = settings
        self._devices = audio_devices or []
        self._preview_cover = preview_cover
        self.setWindowTitle("Beállítások")
        self.setModal(True)
        self.setMinimumSize(620, 480)
        self.resize(760, 680)

        pages = QStackedWidget()
        names = []  # a bal oldali lista elemei, az oldalakkal egy sorrendben

        # ---------- Általános ----------
        general, g = _page()
        self.tray_cb = QCheckBox("Tálcaikon megjelenítése")
        self.close_cb = QCheckBox("Bezárás a tálcára")
        g.addWidget(self.tray_cb)
        g.addWidget(_hint("Ikon az értesítési területen (tálcán). Kattintásra elrejti vagy "
                          "előhozza az ablakot, jobb kattintásra lejátszásvezérlő menü nyílik.", 24))
        g.addSpacing(10)
        g.addWidget(self.close_cb)
        g.addWidget(_hint("Az ablak bezárásakor a program nem lép ki, hanem a tálcán fut tovább, "
                          "és a zene szól. Kilépés: a tálcaikon menüjéből vagy a Fájl → Kilépés "
                          "(Ctrl+Q) menüpontból.", 24))
        g.addSpacing(10)
        self.notify_cb = QCheckBox("Értesítés új számnál")
        g.addWidget(self.notify_cb)
        g.addWidget(_hint("Ha a program ablaka nincs az előtérben (minimalizálva van, a tálcán fut, "
                          "vagy másik program van elöl), a következő szám indulásakor értesítést "
                          "kapsz a számról: címmel, előadóval és borítóval.", 24))
        if not tray_available:
            g.addSpacing(10)
            g.addWidget(_hint("Ezen a rendszeren nem érhető el a tálca, ezért ezek a beállítások "
                              "most nem használhatók."))
        g.addSpacing(10)
        self.web_info_cb = QCheckBox("Zenei infók letöltése az internetről")
        g.addWidget(self.web_info_cb)
        g.addWidget(_hint("A jobb panel alján megjelenik a lejátszott szám előadójáról, albumáról "
                          "és magáról a számról szóló leírás a MusicBrainzről és a Wikipédiáról "
                          "(előbb magyarul, ha nincs, angolul); ha nincs leírás, a fájl címkéi. "
                          "Ehhez a program elküldi nekik az előadó, az album és a szám nevét. "
                          "Kikapcsolva az infó rész eltűnik, és a Lejátszási lista tölti ki a helyét.", 24))
        g.addSpacing(6)
        self.info_cover_cb = QCheckBox("Albumborító megjelenítése a háttérben")
        cover_row = QHBoxLayout()
        cover_row.setContentsMargins(24, 0, 0, 0)
        cover_row.addWidget(self.info_cover_cb)
        cover_row.addStretch(1)
        g.addLayout(cover_row)
        opacity_row = QHBoxLayout()
        opacity_row.setContentsMargins(48, 0, 0, 0)
        self.opacity_lbl = QLabel("Erőssége:")
        self.opacity_sl = QSlider(Qt.Horizontal)
        self.opacity_sl.setRange(2, 40)
        self.opacity_sl.setMaximumWidth(220)
        self.opacity_val = QLabel()
        self.opacity_val.setMinimumWidth(40)
        opacity_row.addWidget(self.opacity_lbl)
        opacity_row.addWidget(self.opacity_sl)
        opacity_row.addWidget(self.opacity_val)
        opacity_row.addStretch(1)
        g.addLayout(opacity_row)
        g.addWidget(_hint("Az album borítója halványan, vízjelként a szöveg mögött. A kapcsoló és "
                          "a csúszka azonnal hat, így közben látod az eredményt; a Mégse visszaállítja.",
                          48))
        g.addStretch(1)
        _add_page(pages, general)
        names.append("Általános")

        self.tray_cb.setChecked(settings.value("options/tray_icon", False, type=bool))
        self.close_cb.setChecked(settings.value("options/close_to_tray", False, type=bool))
        self.notify_cb.setChecked(settings.value("options/notify_track", True, type=bool))
        self.web_info_cb.setChecked(settings.value("options/web_info", True, type=bool))
        self._cover_orig = (settings.value("options/info_cover", True, type=bool),
                            settings.value("options/info_cover_opacity", 10, type=int))
        self.info_cover_cb.setChecked(self._cover_orig[0])
        self.opacity_sl.setValue(self._cover_orig[1])
        self.opacity_val.setText(f"{self._cover_orig[1]} %")
        self.web_info_cb.toggled.connect(lambda _on: self._update_cover_rows())
        self.info_cover_cb.toggled.connect(lambda _on: self._cover_changed())
        self.opacity_sl.valueChanged.connect(lambda _v: self._cover_changed())
        self._update_cover_rows()
        # a „Bezárás a tálcára” csak akkor kapcsolható, ha van tálcaikon
        self.tray_cb.setEnabled(tray_available)
        self.close_cb.setEnabled(tray_available and self.tray_cb.isChecked())
        self.tray_cb.toggled.connect(
            lambda on: self.close_cb.setEnabled(tray_available and on))

        # ---------- Zenetár ----------
        if folders_panel is not None:
            lib_page, lp = _page()
            lp.addWidget(folders_panel, 1)
            _add_page(pages, lib_page)
            names.append("Zenetár")

        # ---------- Lejátszás ----------
        play, pl = _page()
        title = QLabel("Dupla kattintás egy számra")
        title.setStyleSheet("font-weight: 600;")
        pl.addWidget(title)
        self.whole_rb = QRadioButton("Album / Előadó összes száma a Lejátszási listába")
        self.single_rb = QRadioButton("Csak a kiválasztott szám a Lejátszási listába")
        click_group = QButtonGroup(self)
        click_group.addButton(self.whole_rb)
        click_group.addButton(self.single_rb)
        pl.addWidget(self.whole_rb)
        pl.addWidget(_hint("A középső nézetben egy számra duplán kattintva a megnyitott album "
                           "(vagy mappa) összes száma lecseréli a lejátszási listát, és a "
                           "kattintott számnál indul a lejátszás.", 24))
        pl.addSpacing(6)
        pl.addWidget(self.single_rb)
        pl.addWidget(_hint("A kattintott szám a lejátszási lista végére kerül, és az szólal meg. "
                           "A lista többi eleme érintetlen marad, így a listát te állítod össze.", 24))
        whole = settings.value("options/dblclick_whole_album", True, type=bool)
        self.whole_rb.setChecked(whole)
        self.single_rb.setChecked(not whole)
        pl.addSpacing(18)
        title = QLabel("Hangerő-kiegyenlítés")
        title.setStyleSheet("font-weight: 600;")
        pl.addWidget(title)
        row = QHBoxLayout()
        row.addWidget(QLabel("Mód:"))
        self.norm_cb = QComboBox()
        for key, name in NORMALIZE_MODES.items():
            self.norm_cb.addItem(name, key)
        self.norm_cb.setCurrentIndex(max(0, self.norm_cb.findData(settings.value("normalize/mode", "off"))))
        row.addWidget(self.norm_cb, 1)
        pl.addLayout(row)
        row = QHBoxLayout()
        self.target_lbl = QLabel("Cél hangosság:")
        row.addWidget(self.target_lbl)
        self.target_sp = QSpinBox()
        self.target_sp.setRange(-30, -10)
        self.target_sp.setSuffix(" LUFS")
        self.target_sp.setValue(settings.value("normalize/target", -18, type=int))
        row.addWidget(self.target_sp)
        self.preamp_lbl = QLabel("ReplayGain előerősítés:")
        row.addWidget(self.preamp_lbl)
        self.preamp_sp = QDoubleSpinBox()
        self.preamp_sp.setRange(-12.0, 12.0)
        self.preamp_sp.setSingleStep(0.5)
        self.preamp_sp.setSuffix(" dB")
        self.preamp_sp.setValue(settings.value("normalize/rg_preamp", 0.0, type=float))
        row.addWidget(self.preamp_sp)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addWidget(_hint("ReplayGain: a fájlokba írt hangerő-címkéket használja, szám vagy album "
                           "szerint. Ha a számokban nincs ilyen címke, nem csinál semmit. "
                           "Automatikus: menet közben egyenlíti ki a hangosságot a megadott cél "
                           "szerint (EBU R128), címkék nélkül is; 48 kHz-re alakítja a hangot. "
                           "Nyers passthrough kimenetnél egyik sem működik.", 0))
        self.norm_cb.currentIndexChanged.connect(lambda _i: self._update_norm_rows())
        self._update_norm_rows()
        pl.addSpacing(18)
        title = QLabel("Hangerő-biztonság")
        title.setStyleSheet("font-weight: 600;")
        pl.addWidget(title)
        row = QHBoxLayout()
        row.addWidget(QLabel("Hangerőkorlát:"))
        self.max_vol_sp = QSpinBox()
        self.max_vol_sp.setRange(10, 100)
        self.max_vol_sp.setSuffix(" %")
        self.max_vol_sp.setValue(settings.value("volume/max", 100, type=int))
        row.addWidget(self.max_vol_sp)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addWidget(_hint("A csúszka 100%-a legfeljebb ekkora tényleges hangerőt ad (a csúszka "
                           "ennek arányában működik). Véd attól, hogy egy véletlen mozdulat "
                           "túl hangos hangot adjon.", 0))
        self.safe_cb = QCheckBox("Passthrough kimenetre váltáskor a lejátszás szünetel")
        self.safe_cb.setChecked(settings.value("audio/safe_switch", True, type=bool))
        pl.addWidget(self.safe_cb)
        pl.addWidget(_hint("Nyers bitstream (passthrough) kimenetnél a hangerőt csak a soundbar "
                           "szabályozza. A szünet alatt előbb lehalkíthatod, utána folytatod "
                           "a lejátszást (▶).", 24))
        pl.addStretch(1)
        _add_page(pages, play)
        names.append("Lejátszás")

        # ---------- Audió ----------
        audio, au = _page()
        title = QLabel("Kimenet")
        title.setStyleSheet("font-weight: 600;")
        au.addWidget(title)
        row = QHBoxLayout()
        row.addWidget(QLabel("Hangrendszer:"))
        self.backend_cb = QComboBox()
        for key, name in BACKENDS.items():
            self.backend_cb.addItem(name, key)
        row.addWidget(self.backend_cb, 1)
        au.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Eszköz:"))
        self.device_cb = QComboBox()
        row.addWidget(self.device_cb, 1)
        au.addLayout(row)
        au.addWidget(_hint("Automatikus: az mpv választja a rendszer alapértelmezett kimenetét "
                           "(ma jellemzően PipeWire). Ha egy konkrét hangrendszert vagy eszközt "
                           "választasz, az az OK-ra azonnal érvénybe lép, lejátszás közben is. "
                           "Ha az új kimenet nem nyitható meg, a program visszaáll az "
                           "automatikusra.", 0))
        au.addSpacing(14)
        self.spdif_cb = QCheckBox("Passthrough (bitstream) engedélyezése")
        au.addWidget(self.spdif_cb)
        codecs = QHBoxLayout()
        codecs.setContentsMargins(24, 0, 0, 0)
        self.codec_cbs = {}
        for key, name in SPDIF_CODECS:
            cb = QCheckBox(name)
            self.codec_cbs[key] = cb
            codecs.addWidget(cb)
        codecs.addStretch(1)
        au.addLayout(codecs)
        au.addWidget(_hint("A tömörített hangsávot (AC3, DTS…) feldolgozás nélkül küldi az "
                           "erősítőnek, például HDMI-n. Zenefájloknál (MP3, FLAC) nincs hatása. "
                           "Bekapcsolt Equalizer mellett nem működik, és nem minden kimenet "
                           "támogatja (ALSA/HDMI eszközzel a legmegbízhatóbb).", 24))
        au.addSpacing(10)
        self.ac3_cb = QCheckBox("Többcsatornás hang Dolby Digitalként (AC3, 640 kbps)")
        au.addWidget(self.ac3_cb)
        au.addWidget(_hint("A 3 vagy több csatornás hangot (DTS, DTS-HD, többcsatornás FLAC/PCM) "
                           "menet közben Dolby Digital 5.1-be kódolja, és bitstreamként küldi. "
                           "Soundbarhoz, amely Dolby-t fogad, de DTS-t vagy többcsatornás PCM-et "
                           "nem. A stereo hang PCM marad; az Equalizer ebben a módban is működik. "
                           "A passthrough-val együtt is bekapcsolható: a fent kijelölt kodekek "
                           "változatlanul mennek át, a többi kódolva.", 24))
        au.addSpacing(10)
        row = QHBoxLayout()
        row.addWidget(QLabel("Többsávos fájlnál (pl. MKA) előnyben:"))
        self.track_cb = QComboBox()
        for key, name in TRACK_PREFS.items():
            self.track_cb.addItem(name, key)
        self.track_cb.setCurrentIndex(max(0, self.track_cb.findData(settings.value("audio/track_pref", "auto"))))
        row.addWidget(self.track_cb, 1)
        au.addLayout(row)
        au.addWidget(_hint("Egy MKA-ban több hangsáv lehet (például DTS 5.1 és FLAC 2.0). Itt "
                           "dönthető el, melyik szóljon alapból; lejátszás közben az állapotsor "
                           "hangsáv-gombjával átválthatsz. A beállítás a következő számtól érvényes.", 0))
        au.addSpacing(10)
        self.follow_cb = QCheckBox("Rendszerhangerő követése Dolby Digital (AC3) módban")
        au.addWidget(self.follow_cb)
        au.addWidget(_hint("A bitstream megkerüli a Linux hangrendszerét, ezért a soundbar "
                           "PipeWire-hangereje (és az Easy Effects) rá nem hat. Bekapcsolva a "
                           "program a kódolás előtt maga alkalmazza a soundbar rendszerhangerejét, "
                           "és követi, ha a rendszer hangerőszabályzóján változtatod. Így ugyanaz "
                           "a soundbar-hangerő ugyanolyan hangos, mint PCM-nél. Csak közvetlen "
                           "(ALSA) kimenetnél működik.", 24))
        self.spdif_warn = _hint("⚠ Automatikus vagy PipeWire kimenetnél a bitstream (passthrough, "
                                "Dolby Digital) csak akkor megy át, ha a HDMI-kimeneten a "
                                "rendszerben engedélyezve van (pavucontrol → Kimeneti eszközök → "
                                "Speciális). Megbízhatóbb: ALSA hangrendszer, a HDMI-eszköz "
                                "kiválasztásával. Ha a kimenet nem fogadja, a program PCM-re vált.", 24)
        self.spdif_warn.setStyleSheet("color: #e0a030;")
        au.addWidget(self.spdif_warn)
        au.addSpacing(10)
        self.soundbar_ask_cb = QCheckBox("Rákérdezés a soundbar bekapcsolására az első lejátszás előtt")
        au.addWidget(self.soundbar_ask_cb)
        au.addWidget(_hint("Ha a program „közvetlenül a soundbarra” (ALSA) kimenettel indul, az első "
                           "lejátszás előtt egyszer megkérdezi, be van-e kapcsolva a soundbar, és a "
                           "zene csak kb. 3 mp-cel a válasz után indul. Linux hangrendszernél nem "
                           "kérdez. (A kikapcsolt soundbart a program magától nem ismeri fel: "
                           "készenlétben is bejelentkezik a HDMI-n.)", 24))
        au.addStretch(1)
        _add_page(pages, audio)
        names.append("Audió")

        saved_backend = settings.value("audio/backend", "auto")
        self.backend_cb.setCurrentIndex(max(0, self.backend_cb.findData(saved_backend)))
        self._saved_device = settings.value("audio/device", "auto")
        self._fill_devices()
        self.backend_cb.currentIndexChanged.connect(lambda _i: self._fill_devices())
        self.spdif_cb.setChecked(settings.value("audio/passthrough", False, type=bool))
        self.ac3_cb.setChecked(settings.value("audio/ac3_encode", False, type=bool))
        self.follow_cb.setChecked(settings.value("audio/follow_system_volume", True, type=bool))
        self.soundbar_ask_cb.setChecked(settings.value("audio/soundbar_ask", True, type=bool))
        enabled = settings.value("audio/spdif_codecs", ",".join(c for c, _n in SPDIF_CODECS))
        for key, cb in self.codec_cbs.items():
            cb.setChecked(key in str(enabled).split(","))
            cb.setEnabled(self.spdif_cb.isChecked())
        self.spdif_cb.toggled.connect(
            lambda on: [cb.setEnabled(on) for cb in self.codec_cbs.values()])
        for sig in (self.spdif_cb.toggled, self.ac3_cb.toggled, self.backend_cb.currentIndexChanged):
            sig.connect(lambda *_: self._update_spdif_warning())
        self._update_spdif_warning()
        if not self._devices:
            for w in (self.backend_cb, self.device_cb, self.spdif_cb, self.ac3_cb, self.follow_cb):
                w.setEnabled(False)
            au.insertWidget(1, _hint("A lejátszó nem érhető el, ezért a kimenet nem állítható."))

        # ---------- Naplózás ----------
        logp, lg = _page()
        title = QLabel("Napló")
        title.setStyleSheet("font-weight: 600;")
        lg.addWidget(title)
        cfg = app_log._read(settings)
        row = QHBoxLayout()
        row.addWidget(QLabel("Részletesség:"))
        self.log_level_cb = QComboBox()
        for key, name in app_log.LEVELS.items():
            self.log_level_cb.addItem(name, key)
        self.log_level_cb.setCurrentIndex(max(0, self.log_level_cb.findData(cfg["level"])))
        row.addWidget(self.log_level_cb, 1)
        lg.addLayout(row)
        row = QHBoxLayout()
        row.addWidget(QLabel("Az mpv (lejátszó) üzenetei:"))
        self.mpv_level_cb = QComboBox()
        for key, name in app_log.MPV_LEVELS.items():
            self.mpv_level_cb.addItem(name, key)
        self.mpv_level_cb.setCurrentIndex(max(0, self.mpv_level_cb.findData(cfg["mpv_level"])))
        row.addWidget(self.mpv_level_cb, 1)
        lg.addLayout(row)
        lg.addWidget(_hint("Hangproblémánál (nem szól, nem indul a szám) a „Részletes” az mpv-nél "
                           "megmutatja, milyen hangsávot talált, és melyik kimenetet nyitotta meg. "
                           "A „Debug” rendkívül sok üzenetet ír.", 0))
        lg.addSpacing(10)
        self.log_file_cb = QCheckBox("Naplófájl írása")
        self.log_file_cb.setChecked(cfg["file"])
        lg.addWidget(self.log_file_cb)
        self.log_console_cb = QCheckBox("Kiírás a terminálba is")
        self.log_console_cb.setChecked(cfg["console"])
        lg.addWidget(self.log_console_cb)
        lg.addWidget(_hint("A terminálba csak akkor látszik, ha a programot onnan indítottad. "
                           "A fejlesztői változatban alapból be van kapcsolva.", 24))
        lg.addSpacing(10)
        path = QLabel(str(app_log.LOG_FILE))
        path.setObjectName("dim")
        path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        path.setWordWrap(True)
        lg.addWidget(path)
        open_btn = QPushButton("Naplómappa megnyitása")
        open_btn.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(app_log.LOG_FILE.parent))))
        lg.addWidget(open_btn, 0, Qt.AlignLeft)
        lg.addStretch(1)
        _add_page(pages, logp)
        names.append("Naplózás")

        # ---------- Megjelenés ----------
        look, a = _page()
        title = QLabel("Téma")
        title.setStyleSheet("font-weight: 600;")
        a.addWidget(title)
        self.dark_rb = QRadioButton("Sötét")
        self.light_rb = QRadioButton("Világos")
        group = QButtonGroup(self)
        group.addButton(self.dark_rb)
        group.addButton(self.light_rb)
        a.addWidget(self.dark_rb)
        a.addWidget(self.light_rb)
        a.addWidget(_hint("A téma az OK gombra azonnal érvénybe lép, újraindítás nélkül.", 24))
        a.addSpacing(18)
        vt = QLabel("Vizualizáció")
        vt.setStyleSheet("font-weight: 600;")
        a.addWidget(vt)
        self.viz_gain_cb = QCheckBox("A sávok mutassák az Equalizer erősítését")
        self.viz_gain_cb.setChecked(settings.value("viz/follow_gain", True, type=bool))
        a.addWidget(self.viz_gain_cb)
        a.addWidget(_hint("Bekapcsolva a sávok az Equalizer sávjainak és előerősítőjének hatását "
                          "mutatják (a hangerőszabályzóét nem), és piros fejet kapnak, ha az EQ "
                          "túlvezérli őket, vagyis torzít. Kikapcsolva a felvétel eredeti szintjét "
                          "rajzolják.", 24))
        theme = settings.value("appearance/theme", "dark")
        self.dark_rb.setChecked(theme != "light")
        self.light_rb.setChecked(theme == "light")
        a.addStretch(1)
        _add_page(pages, look)
        names.append("Megjelenés")

        # ---------- gombok ----------
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("OK")
        buttons.button(QDialogButtonBox.Cancel).setText("Mégse")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        # függőleges „fülek”: bal oldalon a témák listája, jobb oldalon a hozzájuk tartozó oldal
        nav = QListWidget()
        nav.setObjectName("settingsNav")
        nav.setFixedWidth(150)
        nav.addItems(names)
        nav.currentRowChanged.connect(pages.setCurrentIndex)
        nav.setCurrentRow(max(0, names.index(page)) if page in names else 0)
        pane = QFrame()
        pane.setObjectName("settingsPane")
        pane_lay = QVBoxLayout(pane)
        pane_lay.setContentsMargins(0, 0, 0, 0)
        pane_lay.addWidget(pages)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(nav)
        body.addWidget(pane, 1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(12)
        lay.addLayout(body, 1)
        footer = QHBoxLayout()
        footer.setSpacing(16)
        self.scan_indicator = ScanIndicator()
        footer.addWidget(self.scan_indicator, 1)
        footer.addStretch(0)
        footer.addWidget(buttons, 0, Qt.AlignRight)
        lay.addLayout(footer)
        self.nav = nav  # (a próbákhoz is kényelmes)

    def _update_cover_rows(self) -> None:
        web = self.web_info_cb.isChecked()
        self.info_cover_cb.setEnabled(web)
        on = web and self.info_cover_cb.isChecked()
        for w in (self.opacity_lbl, self.opacity_sl, self.opacity_val):
            w.setEnabled(on)

    def _cover_changed(self) -> None:
        """A háttérborító beállítása rögtön látszik az infópanelen (előnézet)."""
        self.opacity_val.setText(f"{self.opacity_sl.value()} %")
        self._update_cover_rows()
        if self._preview_cover:
            self._preview_cover(self.info_cover_cb.isChecked(), self.opacity_sl.value())

    def reject(self) -> None:
        if self._preview_cover:  # Mégse: az előnézet visszaáll a mentett értékre
            self._preview_cover(*self._cover_orig)
        super().reject()

    def _update_norm_rows(self) -> None:
        mode = self.norm_cb.currentData()
        for w in (self.target_lbl, self.target_sp):
            w.setVisible(mode == "auto")
        for w in (self.preamp_lbl, self.preamp_sp):
            w.setVisible(mode in ("track", "album"))

    def _update_spdif_warning(self) -> None:
        bitstream = self.spdif_cb.isChecked() or self.ac3_cb.isChecked()
        risky = bitstream and self.backend_cb.currentData() in ("auto", "pipewire")
        self.spdif_warn.setVisible(risky)

    def _fill_devices(self) -> None:
        """Az eszközlista a kiválasztott hangrendszerhez."""
        backend = self.backend_cb.currentData()
        self.device_cb.clear()
        if backend == "auto":
            self.device_cb.addItem("Automatikus (a rendszer alapértelmezése)", "auto")
            self.device_cb.setEnabled(False)
            return
        self.device_cb.setEnabled(bool(self._devices))
        prefix = backend + "/"
        self.device_cb.addItem("Alapértelmezett", backend)
        for dev in self._devices:
            name = dev.get("name", "")
            if not name.startswith(prefix) or (backend == "alsa" and _ALSA_NOISE.match(name)):
                continue
            desc = dev.get("description") or name
            if sum(1 for d in self._devices if d.get("description") == desc
                   and d.get("name", "").startswith(prefix)) > 1:
                # azonos nevű eszközök (pl. több HDMI-kimenet): a csatlakozó nevével megkülönböztetve
                tail = re.search(r"__(.+?)__sink", name)
                desc += f" ({tail.group(1) if tail else name.split('/', 1)[1]})"
            self.device_cb.addItem(desc, name)
        saved = self._saved_device
        i = self.device_cb.findData(saved)
        if i < 0 and saved.startswith(prefix):  # a mentett eszköz most nincs csatlakoztatva
            self.device_cb.addItem(f"{saved.split('/', 1)[1]} (nem elérhető)", saved)
            i = self.device_cb.count() - 1
        self.device_cb.setCurrentIndex(max(0, i))

    def accept(self) -> None:
        s = self._settings
        s.setValue("options/tray_icon", self.tray_cb.isChecked())
        s.setValue("options/close_to_tray", self.close_cb.isChecked())
        s.setValue("options/notify_track", self.notify_cb.isChecked())
        s.setValue("options/web_info", self.web_info_cb.isChecked())
        s.setValue("options/info_cover", self.info_cover_cb.isChecked())
        s.setValue("options/info_cover_opacity", self.opacity_sl.value())
        if (self.backend_cb.currentData() != s.value("audio/backend", "auto")
                or (self.device_cb.currentData() or "auto") != s.value("audio/device", "auto")):
            s.remove("audio/direct_name")  # kézzel más kimenet: már nem a „közvetlenül a soundbarra” mód
        s.setValue("audio/backend", self.backend_cb.currentData())
        s.setValue("audio/device", self.device_cb.currentData() or "auto")
        s.setValue("audio/passthrough", self.spdif_cb.isChecked())
        s.setValue("audio/ac3_encode", self.ac3_cb.isChecked())
        s.setValue("audio/follow_system_volume", self.follow_cb.isChecked())
        s.setValue("audio/soundbar_ask", self.soundbar_ask_cb.isChecked())
        s.setValue("audio/track_pref", self.track_cb.currentData())
        s.setValue("viz/follow_gain", self.viz_gain_cb.isChecked())
        s.setValue("normalize/mode", self.norm_cb.currentData())
        s.setValue("normalize/target", self.target_sp.value())
        s.setValue("normalize/rg_preamp", self.preamp_sp.value())
        s.setValue("volume/max", self.max_vol_sp.value())
        s.setValue("audio/safe_switch", self.safe_cb.isChecked())
        s.setValue("audio/spdif_codecs",
                   ",".join(k for k, cb in self.codec_cbs.items() if cb.isChecked()))
        s.setValue("log/level", self.log_level_cb.currentData())
        s.setValue("log/mpv_level", self.mpv_level_cb.currentData())
        s.setValue("log/file", self.log_file_cb.isChecked())
        s.setValue("log/console", self.log_console_cb.isChecked())
        s.setValue("options/dblclick_whole_album", self.whole_rb.isChecked())
        s.setValue("appearance/theme", "light" if self.light_rb.isChecked() else "dark")
        super().accept()
