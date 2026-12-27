"""A Beállítások ablak: Általános, Zenetár, Lejátszás, Audió, Értesítések, Naplózás, Hibaelhárítás és
Megjelenés fül."""

import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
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
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import app_log
from app_version import APP_NAME
from player.hdmi import hdmi_sinks
from ui import notifier, style
from ui.icons import app_icon
from ui.notify_popup import POSITIONS, STYLES, paint as paint_notification
from ui.toggle_switch import ToggleSwitch
from ui.library_folders import ScanIndicator
from ui.effects_settings import EffectsSettingsPanel
from ui.midi_settings import MidiSettingsPanel
from ui.nas_settings import NasSettingsPanel
from ui.troubleshoot_settings import TroubleshootSettingsPanel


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


ATMOS_CODECS = ("eac3", "truehd")  # ezekben lehet Dolby Atmos, ami PCM-ként elveszne


def multichannel_pcm(settings) -> bool:
    """Tömörítetlen 5.1 / 7.1 PCM a közvetlen (ALSA) kimeneten, ha a készülék fogad ilyet. Alapból ki:
    USB-C–HDMI átalakítón át néma maradhat akkor is, ha a soundbar jelzi, hogy ismeri."""
    if settings.value("audio/backend", "auto") != "alsa":
        return False
    name = settings.value("audio/direct_name", "")
    if not settings.value("audio/multichannel_pcm", False, type=bool):
        return False
    sink = next((s for s in hdmi_sinks() if s["name"] == name), None)
    return sink is None or sink["pcm_channels"] >= 6


def audio_output_args(settings) -> tuple[str, str, str, bool, bool]:
    """A mentett kimenet-beállítás az mpv-nek: (backend, eszköz, passthrough-kodekek, AC3-kódolás,
    többcsatornás PCM)."""
    backend = settings.value("audio/backend", "auto")
    device = settings.value("audio/device", "auto") if backend != "auto" else "auto"
    spdif = ""
    if settings.value("audio/passthrough", False, type=bool):
        spdif = settings.value("audio/spdif_codecs", ",".join(c for c, _n in SPDIF_CODECS))
    ac3, multi = settings.value("audio/ac3_encode", False, type=bool), multichannel_pcm(settings)
    slider = (ac3 and backend == "alsa" and settings.value("audio/direct_name", "")
              and settings.value("audio/soundbar_volume", True, type=bool))
    if multi or slider:  # hogy a csúszka mindenre hasson, legfeljebb az Atmos mehet nyersen
        keep = ATMOS_CODECS if settings.value("audio/atmos_passthrough", False, type=bool) else ()
        spdif = ",".join(c for c in spdif.split(",") if c in keep)
    return backend, device, spdif, ac3 and not multi, multi


def _hint(text: str, indent: int = 0) -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    label.setContentsMargins(indent, 0, 0, 0)
    return label


def _sep() -> QFrame:
    line = QFrame()
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


def _switch(lay: QVBoxLayout, title: str, hint: str = "", indent: int = 0,
            sep: bool = True) -> ToggleSwitch:
    """Beállítás-sor: balra a cím (alatta halványan a súgó), jobbra a be/ki csúszka.
    A címre vagy a súgóra kattintás is kapcsol. indent: alárendelt beállítás beljebb."""
    row = QWidget()
    h = QHBoxLayout(row)
    h.setContentsMargins(indent, 6, 0, 6)
    h.setSpacing(18)
    text = QVBoxLayout()
    text.setSpacing(3)
    label = QLabel(title)
    label.setWordWrap(True)
    text.addWidget(label)
    labels = [label]
    if hint:
        labels.append(_hint(hint))
        text.addWidget(labels[-1])
    h.addLayout(text, 1)
    switch = ToggleSwitch()
    h.addWidget(switch, 0, Qt.AlignTop)
    switch.link_labels(*labels)
    lay.addWidget(row)
    if sep:
        lay.addWidget(_sep())
    return switch


def _chip(name: str) -> QPushButton:
    """Kattintható címke (be/ki) a több is választható listákhoz. Bekapcsolva „✓” áll előtte;
    a szélessége a pipás változathoz igazodik, így kattintáskor nem ugrál a sor."""
    chip = QPushButton(name)
    chip.setObjectName("chip")
    chip.setCheckable(True)
    chip.setCursor(Qt.PointingHandCursor)
    chip.toggled.connect(lambda on: chip.setText(f"✓ {name}" if on else name))
    chip.setText(f"✓ {name}")
    chip.ensurePolished()
    chip.setFixedWidth(chip.sizeHint().width())
    chip.setText(name)
    return chip


def _scroll(page: QWidget) -> QScrollArea:
    """Görgethető doboz: hosszú oldalon sem vágódik le a szöveg."""
    scroll = QScrollArea()
    scroll.setWidget(page)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    return scroll


def _add_page(stack: QStackedWidget, page: QWidget) -> None:
    """Az oldal görgethető dobozban kerül a veremre."""
    stack.addWidget(_scroll(page))


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    page.setObjectName("page")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(8)
    return page, lay


class NotifyPreview(QWidget):
    """Egy beépített értesítés kicsinyített képe, ugyanazzal a rajzolóval. Kattintásra kiválasztja."""

    def __init__(self, key: str, button: QRadioButton) -> None:
        super().__init__()
        self._style, self._button = key, button
        self._cover = app_icon().pixmap(256, 256)
        self.setFixedHeight(130)
        self.setMinimumWidth(130)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._button.setChecked(True)

    def paintEvent(self, _event) -> None:  # noqa: N802
        st = STYLES[self._style]
        scale = min(self.width() / st.width, self.height() / st.height, 1.0)
        p = QPainter(self)
        if not self.isEnabled():
            p.setOpacity(0.4)
        p.translate((self.width() - st.width * scale) / 2, (self.height() - st.height * scale) / 2)
        p.scale(scale, scale)
        paint_notification(p, {"style": self._style, "app": APP_NAME, "title": "A szám címe", "body": "Előadó — Album",
                               "colors": notifier.popup_colors()}, self._cover)
        p.end()


class SettingsDialog(QDialog):
    """Az értékeket csak az OK menti el; a Mégse eldobja a módosításokat."""

    def __init__(self, settings, tray_available: bool, parent=None,
                 audio_devices: list[dict] | None = None, page: str | None = None,
                 folders_panel: QWidget | None = None, preview_cover=None,
                 preview_theme=None, preview_notify=None, player=None) -> None:
        """page: a megnyíló oldal neve; az Audió fülei: „Audió/MIDI”, „Audió/Effektek”.

        folders_panel: a Zenetár oldal tartalma (a főablak adja, mert ő végzi a beolvasást).

        preview_cover(látszik, átlátszatlanság): az infópanel háttérborítójának azonnali
        előnézete – a kapcsoló és a csúszka nem az OK-ra, hanem rögtön hat; Mégse visszaállítja.
        preview_theme(téma): a téma-csúszka ugyanígy azonnal hat („dark” / „light”).

        preview_notify(beépített-e, stílus, hely): próbaértesítést küld a mentés előtti választással.

        player: a lejátszó, az Effektek fül próbahangjához (Kipróbálás).

        A gombsor mellett a zenetár beolvasásának állapota bármelyik oldalon látszik
        (scan_indicator – a főablak frissíti)."""
        super().__init__(parent)
        self._settings = settings
        self._devices = audio_devices or []
        self._preview_cover = preview_cover
        self._preview_theme = preview_theme
        self.setWindowTitle("Beállítások")
        self.setModal(True)
        self.setMinimumSize(620, 480)
        self.resize(860, 700)

        pages = QStackedWidget()
        names = []  # a bal oldali lista elemei, az oldalakkal egy sorrendben

        # ---------- Általános ----------
        general, g = _page()
        self.tray_cb = _switch(g, "Tálcaikon megjelenítése",
                               "Ikon az értesítési területen (tálcán). Kattintásra elrejti vagy "
                               "előhozza az ablakot, jobb kattintásra lejátszásvezérlő menü nyílik.")
        self.close_cb = _switch(g, "Bezárás a tálcára",
                                "Az ablak bezárásakor a program nem lép ki, hanem a tálcán fut "
                                "tovább, és a zene szól. Kilépés: a tálcaikon menüjéből vagy a "
                                "Fájl → Kilépés (Ctrl+Q) menüpontból.", indent=24)
        if not tray_available:
            g.addWidget(_hint("Ezen a rendszeren nem érhető el a tálca, ezért a tálcás beállítások "
                              "most nem használhatók."))
            g.addWidget(_sep())
        self.web_info_cb = _switch(g, "Zenei infók letöltése az internetről",
                                   "A jobb panel alján megjelenik a lejátszott szám előadójáról, "
                                   "albumáról és magáról a számról szóló leírás a MusicBrainzről és "
                                   "a Wikipédiáról (előbb magyarul, ha nincs, angolul); ha nincs "
                                   "leírás, a fájl címkéi. Ehhez a program elküldi nekik az előadó, "
                                   "az album és a szám nevét. Kikapcsolva az infó rész eltűnik, és "
                                   "a Lejátszási lista tölti ki a helyét.")
        self.info_cover_cb = _switch(g, "Albumborító megjelenítése a háttérben",
                                     "Az album borítója halványan, vízjelként a szöveg mögött. A "
                                     "kapcsoló és a csúszka azonnal hat, így közben látod az "
                                     "eredményt; a Mégse visszaállítja.", indent=24, sep=False)
        opacity_row = QHBoxLayout()
        opacity_row.setContentsMargins(24, 0, 0, 6)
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
        g.addWidget(_sep())
        g.addStretch(1)
        _add_page(pages, general)
        names.append("Általános")

        self.tray_cb.setChecked(settings.value("options/tray_icon", False, type=bool))
        self.close_cb.setChecked(settings.value("options/close_to_tray", False, type=bool))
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

        # ---------- Zenetár: Általános · Helyi · NAS (böngészőfülek) ----------
        self.scan_start_cb = self.list_covers_cb = self.allow_delete_cb = self.auto_covers_cb = None
        self.nas_panel = self.lib_tabs = None
        if folders_panel is not None:
            gen_page, lp = _page()
            self.list_covers_cb = _switch(
                lp, "Borítók a bal oldali listákban",
                "Az Előadó és az Album nézet listájában a sorok előtt az előadó képe, illetve az "
                "album borítója. Kikapcsolva a lista csak szöveges, így több sor fér el.")
            self.auto_covers_cb = _switch(
                lp, "Hiányzó borítók automatikus keresése",
                "Minden beolvasás után a háttérben megkeresi a MusicBrainz / Cover Art Archive "
                "oldalon a borító nélküli albumok borítóját, és a biztos találatot cover.jpg "
                "néven az album mappájába menti. Amihez nincs találat, azt megjelöli, és "
                "legközelebb kihagyja. Kikapcsolva a borítót csak kézzel, az Eszközök → "
                "Borítókezelő ablakban lehet letölteni.")
            self.allow_delete_cb = _switch(
                lp, "Fájlok törlésének engedélyezése a gyorsmenüből",
                "A számlistán és az albumrácson jobb kattintásra megjelenik az „Áthelyezés a "
                "Lomtárba…” menüpont. A törlés előtt mindig megerősítést kér, és a fájlok a "
                "Lomtárból visszaállíthatók. A NAS fájljaira nem vonatkozik.", sep=False)
            lp.addStretch(1)

            local_page, lc = _page()
            lc.addWidget(folders_panel, 1)
            lc.addSpacing(10)
            lc.addWidget(_sep())
            self.scan_start_cb = _switch(
                lc, "Gyűjtemény frissítése induláskor",
                "A program indulásakor a háttérben újraolvassa a tármappákat: felveszi az új "
                "számokat, frissíti a megváltozottakat, és megjelöli az eltűnteket.", sep=False)

            self.nas_panel = NasSettingsPanel(settings)
            nas_page, nc = _page()
            nc.addWidget(self.nas_panel, 1)

            self.lib_tabs = QTabWidget()
            self.lib_tabs.setObjectName("browserTabs")
            for tab_page, label in ((gen_page, "Általános"), (local_page, "Helyi"), (nas_page, "NAS")):
                self.lib_tabs.addTab(_scroll(tab_page), label)
            lib_page, lt = _page()
            lt.addWidget(self.lib_tabs, 1)
            self.scan_start_cb.setChecked(settings.value("library/scan_on_start", False, type=bool))
            self.list_covers_cb.setChecked(settings.value("library/list_covers", True, type=bool))
            self.auto_covers_cb.setChecked(settings.value("covers/auto_search", False, type=bool))
            self.allow_delete_cb.setChecked(settings.value("library/allow_delete", False, type=bool))
            pages.addWidget(lib_page)  # a fülek lapjai maguk görgethetők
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
        self.max_vol_lbl = QLabel("Hangerőkorlát:")
        row.addWidget(self.max_vol_lbl)
        self.max_vol_sp = QSpinBox()
        self.max_vol_sp.setRange(10, 100)
        self.max_vol_sp.setSuffix(" %")
        self.max_vol_sp.setValue(settings.value("volume/max", 100, type=int))
        row.addWidget(self.max_vol_sp)
        row.addStretch(1)
        pl.addLayout(row)
        pl.addWidget(_hint("A csúszka 100%-a legfeljebb ekkora tényleges hangerőt ad (a csúszka "
                           "ennek arányában működik). Véd attól, hogy egy véletlen mozdulat "
                           "túl hangos hangot adjon. Csak ALSA hangrendszernél (közvetlenül a "
                           "soundbarra) hat; PipeWire / PulseAudio / Automatikus módban a rendszer "
                           "hangereje szabályoz, ott a korlát nem halkít.", 0))
        pl.addSpacing(6)
        self.bar_vol_cb = _switch(pl, "A hangerőcsúszka a soundbar hangerejéhez igazodik",
                                  "„Közvetlenül a soundbarra” módban, ha a soundbar a hálózaton is "
                                  "elérhető (Google Cast). A legnagyobb hangerőt a távirányítóval "
                                  "állítod be a soundbaron; a csúszka eddig ér, és ehhez képest "
                                  "halkít. Nyers bitstreamnél (pl. Atmos) csak visszajelez.")
        self.bar_vol_cb.setChecked(settings.value("audio/soundbar_volume", True, type=bool))
        pl.addSpacing(6)
        self.bar_osd_cb = _switch(pl, "A soundbar hangereje megjelenik a képernyőn",
                                  "Amikor a távirányítóval állítod vagy némítod. A Linux "
                                  "hangrendszerén át is működik, ha az a soundbarra szól.")
        self.bar_osd_cb.setChecked(settings.value("options/soundbar_osd", True, type=bool))
        pl.addSpacing(6)
        self.safe_cb = _switch(pl, "Passthrough (nyers bitstream) előtt a lejátszás szünetel",
                               "Nyers bitstream (passthrough) kimenetnél a hangerőt csak a soundbar "
                               "szabályozza. Kimenetváltáskor és az első ilyen (pl. AC3) szám előtt "
                               "szünet lesz: előbb lehalkíthatod a soundbart, utána folytatod "
                               "a lejátszást (▶).")
        self.safe_cb.setChecked(settings.value("audio/safe_switch", True, type=bool))
        pl.addSpacing(18)
        title = QLabel("Hibás fájlok")
        title.setStyleSheet("font-weight: 600;")
        pl.addWidget(title)
        self.skip_cb = _switch(pl, "Hibás fájl átugrása",
                               "Ha egy szám nem játszható le (sérült vagy hiányzó fájl), a program "
                               "jelzi, és magától a következőre lép. Kikapcsolva megáll a hibás "
                               "számnál. Ha a hangkimenettel van baj, nem ugrál.")
        self.skip_cb.setChecked(settings.value("options/skip_failed", True, type=bool))
        pl.addStretch(1)
        _add_page(pages, play)
        names.append("Lejátszás")

        # ---------- Audió: Általános · Effektek · MIDI (böngészőfülek) ----------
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
        self.multi_cb = _switch(au, "Többcsatornás hang tömörítetlenül (5.1 / 7.1 PCM)",
                                "Közvetlen (ALSA) HDMI-kimenetnél a DTS, AC3 és többcsatornás FLAC "
                                "kibontva, minőségromlás nélkül megy a soundbarra. Így a "
                                "hangerőcsúszka, az Equalizer és a kiegyenlítés is minden számra "
                                "hat. Ha ilyenkor néma a többcsatornás hang, kapcsold ki: sok "
                                "USB-C–HDMI átalakító nem engedi át.", sep=False)
        self.atmos_cb = _switch(au, "Dolby Atmos hang átengedése (E-AC3, TrueHD)",
                                "„Közvetlenül a soundbarra” módban a program minden hangot kibont, hogy "
                                "a hangerőcsúszka működjön; az Atmos viszont így elvész. Bekapcsolva ezek "
                                "a formátumok nyersen mennek, ha a passthrough-nál is ki vannak jelölve. "
                                "Közben a hangerő csak a távirányítóval állítható.")
        self.spdif_cb = _switch(au, "Passthrough (bitstream) engedélyezése",
                                "A tömörített hangsávot (AC3, DTS…) feldolgozás nélkül küldi az "
                                "erősítőnek, például HDMI-n. Zenefájloknál (MP3, FLAC) nincs hatása. "
                                "Bekapcsolt Equalizer mellett nem működik, és nem minden kimenet "
                                "támogatja (ALSA/HDMI eszközzel a legmegbízhatóbb).", sep=False)
        self.codecs_lbl = _hint("Átengedett formátumok (kattintással ki/be):")
        au.addWidget(self.codecs_lbl)
        codecs = QHBoxLayout()
        codecs.setContentsMargins(0, 2, 0, 8)
        codecs.setSpacing(8)
        self.codec_cbs = {}
        for key, name in SPDIF_CODECS:
            self.codec_cbs[key] = chip = _chip(name)
            codecs.addWidget(chip)
        codecs.addStretch(1)
        au.addLayout(codecs)
        au.addWidget(_sep())
        self.ac3_cb = _switch(au, "Többcsatornás hang Dolby Digitalként (AC3, 640 kbps)",
                              "A 3 vagy több csatornás hangot (DTS, DTS-HD, többcsatornás FLAC/PCM) "
                              "menet közben Dolby Digital 5.1-be kódolja, és bitstreamként küldi. "
                              "Soundbarhoz, amely Dolby-t fogad, de DTS-t vagy többcsatornás PCM-et "
                              "nem. A stereo hang PCM marad; az Equalizer ebben a módban is működik. "
                              "A passthrough-val együtt is bekapcsolható: a fent kijelölt kodekek "
                              "változatlanul mennek át, a többi kódolva.")
        au.addSpacing(6)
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
        au.addSpacing(6)
        au.addWidget(_sep())
        self.follow_cb = _switch(au, "Rendszerhangerő követése közvetlen kimenetnél",
                                 "A közvetlen kimenet megkerüli a Linux hangrendszerét, ezért a soundbar "
                                 "PipeWire-hangereje (és az Easy Effects) rá nem hat. Bekapcsolva a "
                                 "program maga alkalmazza a soundbar "
                                 "rendszerhangerejét, és követi, ha a rendszer hangerőszabályzóján "
                                 "változtatod. Így ugyanaz a soundbar-hangerő ugyanolyan hangos, "
                                 "mint a Linux hangrendszerén át. Ha a csúszka magát a soundbart "
                                 "állítja, nincs rá szükség, és nem hat.")
        self.spdif_warn = _hint("⚠ Automatikus vagy PipeWire kimenetnél a bitstream (passthrough, "
                                "Dolby Digital) csak akkor megy át, ha a HDMI-kimeneten a "
                                "rendszerben engedélyezve van (pavucontrol → Kimeneti eszközök → "
                                "Speciális). Megbízhatóbb: ALSA hangrendszer, a HDMI-eszköz "
                                "kiválasztásával. Ha a kimenet nem fogadja, a program PCM-re vált.")
        self.spdif_warn.setStyleSheet("color: #e0a030;")
        au.addWidget(self.spdif_warn)
        self.soundbar_ask_cb = _switch(au, "Rákérdezés a soundbar bekapcsolására az első lejátszás előtt",
                                       "Ha a program „közvetlenül a soundbarra” (ALSA) kimenettel "
                                       "indul, az első lejátszás előtt egyszer megkérdezi, be van-e "
                                       "kapcsolva a soundbar, és a zene csak kb. 3 mp-cel a válasz "
                                       "után indul. Linux hangrendszernél nem kérdez. (A kikapcsolt "
                                       "soundbart a program magától nem ismeri fel: készenlétben is "
                                       "bejelentkezik a HDMI-n.)")
        au.addStretch(1)
        self.effects_panel = EffectsSettingsPanel(settings, player)
        effects_page, ec = _page()
        ec.addWidget(self.effects_panel, 1)
        self.midi_panel = MidiSettingsPanel(settings)
        midi_page, mc = _page()
        mc.addWidget(self.midi_panel, 1)
        self.audio_tabs = QTabWidget()
        self.audio_tabs.setObjectName("browserTabs")
        for tab_page, label in ((audio, "Általános"), (effects_page, "Effektek"), (midi_page, "MIDI")):
            self.audio_tabs.addTab(_scroll(tab_page), label)
        audio_page, at = _page()
        at.addWidget(self.audio_tabs, 1)
        pages.addWidget(audio_page)  # a fülek lapjai maguk görgethetők
        names.append("Audió")

        saved_backend = settings.value("audio/backend", "auto")
        self.backend_cb.setCurrentIndex(max(0, self.backend_cb.findData(saved_backend)))
        self._saved_device = settings.value("audio/device", "auto")
        self._fill_devices()
        self.backend_cb.currentIndexChanged.connect(lambda _i: self._fill_devices())
        self.backend_cb.currentIndexChanged.connect(lambda _i: self._update_cap_row())
        self._update_cap_row()
        self.spdif_cb.setChecked(settings.value("audio/passthrough", False, type=bool))
        self.ac3_cb.setChecked(settings.value("audio/ac3_encode", False, type=bool))
        self.multi_cb.setChecked(settings.value("audio/multichannel_pcm", False, type=bool))
        self.atmos_cb.setChecked(settings.value("audio/atmos_passthrough", False, type=bool))
        self.follow_cb.setChecked(settings.value("audio/follow_system_volume", True, type=bool))
        self.soundbar_ask_cb.setChecked(settings.value("audio/soundbar_ask", True, type=bool))
        enabled = settings.value("audio/spdif_codecs", ",".join(c for c, _n in SPDIF_CODECS))
        for key, cb in self.codec_cbs.items():
            cb.setChecked(key in str(enabled).split(","))
            cb.setEnabled(self.spdif_cb.isChecked())
        self.codecs_lbl.setEnabled(self.spdif_cb.isChecked())
        self.spdif_cb.toggled.connect(
            lambda on: [w.setEnabled(on) for w in (*self.codec_cbs.values(), self.codecs_lbl)])
        for sig in (self.spdif_cb.toggled, self.ac3_cb.toggled, self.backend_cb.currentIndexChanged):
            sig.connect(lambda *_: self._update_spdif_warning())
        self._update_spdif_warning()
        if not self._devices:
            for w in (self.backend_cb, self.device_cb, self.spdif_cb, self.ac3_cb, self.follow_cb):
                w.setEnabled(False)
            au.insertWidget(1, _hint("A lejátszó nem érhető el, ezért a kimenet nem állítható."))

        # ---------- Értesítések ----------
        note, nt = _page()
        self.builtin_rb = QRadioButton("Beépített / Saját OSD")
        self.native_rb = QRadioButton("Natív (Rendszerértesítés)")
        type_group = QButtonGroup(self)
        type_group.addButton(self.builtin_rb)
        type_group.addButton(self.native_rb)
        nt.addWidget(self.builtin_rb)
        nt.addWidget(_hint("A Vinyl saját kis ablaka, a program színeivel; kattintásra eltűnik. "
                           "Válaszd ki, melyik legyen az aktív:", 24))
        styles_row = QWidget()
        cards = QHBoxLayout(styles_row)
        cards.setContentsMargins(24, 4, 0, 4)
        cards.setSpacing(12)
        self.style_rbs = {}
        style_group = QButtonGroup(self)
        for key, st in STYLES.items():
            self.style_rbs[key] = rb = QRadioButton("Aktív")
            style_group.addButton(rb)
            col = QVBoxLayout()
            col.setSpacing(6)
            name = QLabel(st.name)
            col.addWidget(name, 0, Qt.AlignHCenter)
            col.addWidget(NotifyPreview(key, rb))
            col.addWidget(rb, 0, Qt.AlignHCenter)
            cards.addLayout(col, 1)
        nt.addWidget(styles_row)
        position_row = QWidget()
        row = QHBoxLayout(position_row)
        row.setContentsMargins(24, 4, 0, 4)
        row.addWidget(QLabel("Helye a képernyőn:"))
        self.position_cb = QComboBox()
        for key, name in POSITIONS.items():
            self.position_cb.addItem(name, key)
        self.position_cb.setCurrentIndex(self.position_cb.findData(notifier.saved_position(settings)))
        row.addWidget(self.position_cb)
        row.addStretch(1)
        nt.addWidget(position_row)
        nt.addSpacing(6)
        nt.addWidget(self.native_rb)
        nt.addWidget(_hint("A rendszer (KDE) értesítése, a rendszerbeállításokban megadott helyen.", 24))
        self.notify_preview_btn = QPushButton("Előnézet")
        self.notify_preview_btn.setToolTip("Próbaértesítés a kiválasztott megjelenéssel és hellyel")
        self.notify_preview_btn.setEnabled(preview_notify is not None)
        self.notify_preview_btn.clicked.connect(lambda: preview_notify(*self._notify_choice()))
        nt.addSpacing(6)
        nt.addWidget(self.notify_preview_btn, 0, Qt.AlignLeft)
        for w in (styles_row, position_row):
            self.builtin_rb.toggled.connect(w.setEnabled)
        builtin = settings.value("notify/type", "native") == "builtin"
        self.builtin_rb.setChecked(builtin)
        self.native_rb.setChecked(not builtin)
        styles_row.setEnabled(builtin)
        position_row.setEnabled(builtin)
        self.style_rbs[notifier.saved_style(settings)].setChecked(True)
        nt.addSpacing(18)
        title = QLabel("Miről jöjjön értesítés")
        title.setStyleSheet("font-weight: 600;")
        nt.addWidget(title)
        self.notify_cbs = {
            "track": _switch(nt, "Számváltás", "Új szám indulásakor, rádiónál új állomásnál és új számcímnél."),
            "pause": _switch(nt, "Szüneteltetés"),
            "resume": _switch(nt, "Folytatás"),
            "volume": _switch(nt, "Hangerőváltás",
                              "Hangerő-állításkor és némításkor, akkor is, ha a Vinyl van elöl. "
                              "Görgetésnél zavaró lehet, ezért alapból ki van kapcsolva."),
        }
        for event, cb in self.notify_cbs.items():
            cb.setChecked(notifier.enabled(settings, event))
        self.notify_front_cb = _switch(
            nt, "Akkor is, ha a Vinyl az előtérben van",
            "Kikapcsolva a számváltás, a szüneteltetés és a folytatás csak akkor jelez, ha a Vinyl "
            "ablaka nincs az előtérben.", sep=False)
        self.notify_front_cb.setChecked(settings.value("notify/foreground", False, type=bool))
        nt.addStretch(1)
        _add_page(pages, note)
        names.append("Értesítések")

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
        lg.addSpacing(6)
        lg.addWidget(_sep())
        self.log_file_cb = _switch(lg, "Naplófájl írása")
        self.log_file_cb.setChecked(cfg["file"])
        self.log_console_cb = _switch(lg, "Kiírás a terminálba is",
                                      "A terminálba csak akkor látszik, ha a programot onnan "
                                      "indítottad. A fejlesztői változatban alapból be van kapcsolva.")
        self.log_console_cb.setChecked(cfg["console"])
        lg.addSpacing(6)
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

        # ---------- Hibaelhárítás: Claude-fiók a hibakeresőhöz ----------
        trouble, tr = _page()
        self.troubleshoot_panel = TroubleshootSettingsPanel()
        tr.addWidget(self.troubleshoot_panel, 1)
        _add_page(pages, trouble)
        names.append("Hibaelhárítás")

        # ---------- Megjelenés ----------
        look, a = _page()
        title = QLabel("Téma")
        title.setStyleSheet("font-weight: 600;")
        a.addWidget(title)
        a.addWidget(_sep())
        # Sötét ⟨csúszka⟩ Világos – azonnal hat (előnézet); a Mégse visszaállítja
        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 8, 0, 4)
        theme_row.setSpacing(12)
        self._dark_lbl, self._light_lbl = dark_lbl, light_lbl = QLabel("Sötét"), QLabel("Világos")
        self.theme_sw = ToggleSwitch(two_way=True)
        self.theme_sw.link_labels(dark_lbl, light_lbl)
        theme_row.addWidget(dark_lbl)
        theme_row.addWidget(self.theme_sw)
        theme_row.addWidget(light_lbl)
        theme_row.addStretch(1)
        a.addLayout(theme_row)
        a.addWidget(_hint("A téma azonnal életbe lép, újraindítás nélkül; a Mégse visszaállítja."))
        a.addSpacing(18)
        title = QLabel("Online rádió")
        title.setStyleSheet("font-weight: 600;")
        a.addWidget(title)
        a.addWidget(_sep())
        row = QHBoxLayout()
        row.addWidget(QLabel("Állomások megjelenítése:"))
        self.radio_layout_cb = QComboBox()
        self.radio_layout_cb.addItem("Lista", "list")
        self.radio_layout_cb.addItem("Kártyák", "cards")
        self.radio_layout_cb.setCurrentIndex(
            max(0, self.radio_layout_cb.findData(settings.value("radio/layout", "list"))))
        row.addWidget(self.radio_layout_cb)
        row.addStretch(1)
        a.addLayout(row)
        a.addWidget(_hint("A rádiónézet fejlécében is bármikor átváltható."))
        a.addSpacing(18)
        vt = QLabel("Vizualizáció")
        vt.setStyleSheet("font-weight: 600;")
        a.addWidget(vt)
        a.addWidget(_sep())
        self.viz_gain_cb = _switch(a, "A sávok mutassák az Equalizer erősítését",
                                   "Bekapcsolva a sávok az Equalizer sávjainak és előerősítőjének "
                                   "hatását mutatják (a hangerőszabályzóét nem), és piros fejet "
                                   "kapnak, ha az EQ túlvezérli őket, vagyis torzít. Kikapcsolva a "
                                   "felvétel eredeti szintjét rajzolják.")
        self.viz_gain_cb.setChecked(settings.value("viz/follow_gain", True, type=bool))
        self._theme_orig = settings.value("appearance/theme", "dark")
        self.theme_sw.setChecked(self._theme_orig == "light")
        self.theme_sw.toggled.connect(self._theme_changed)
        self._mark_theme_side()
        a.addStretch(1)
        _add_page(pages, look)
        names.append("Megjelenés")

        # ---------- gombok ----------
        # saját feliratú gombok: a szabványos gombok szövegét a Qt stílusváltáskor (pl. a
        # téma élő előnézetekor) visszaírja angolra („Cancel”)
        buttons = QDialogButtonBox()
        ok = buttons.addButton("OK", QDialogButtonBox.AcceptRole)
        ok.setDefault(True)
        buttons.addButton("Mégse", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        # függőleges „fülek”: bal oldalon a témák listája, jobb oldalon a hozzájuk tartozó oldal
        nav = QListWidget()
        nav.setObjectName("settingsNav")
        nav.setFixedWidth(150)
        nav.addItems(names)
        nav.currentRowChanged.connect(pages.setCurrentIndex)
        page, _sep_, tab = (page or "").partition("/")
        nav.setCurrentRow(names.index(page) if page in names else 0)
        if page == "Audió" and tab:  # pl. „Audió/MIDI”, „Audió/Effektek”
            labels = [self.audio_tabs.tabText(i) for i in range(self.audio_tabs.count())]
            if tab in labels:
                self.audio_tabs.setCurrentIndex(labels.index(tab))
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

    def _mark_theme_side(self) -> None:
        """A kiválasztott téma felirata félkövér, a másiké halvány."""
        light = self.theme_sw.isChecked()
        for label, active in ((self._dark_lbl, not light), (self._light_lbl, light)):
            label.setStyleSheet("font-weight: 600;" if active else f"color: {style.TEXT2};")

    def _theme_changed(self, light: bool) -> None:
        if self._preview_theme:
            self._preview_theme("light" if light else "dark")
        self._mark_theme_side()  # utána: a halvány szín már az új témából jön

    def reject(self) -> None:
        if self._preview_cover:  # Mégse: az előnézet visszaáll a mentett értékre
            self._preview_cover(*self._cover_orig)
        if self._preview_theme and self.theme_sw.isChecked() != (self._theme_orig == "light"):
            self._preview_theme(self._theme_orig)
        if self.nas_panel is not None:
            self.nas_panel.shutdown()
        self.effects_panel.shutdown()
        super().reject()

    def _update_norm_rows(self) -> None:
        mode = self.norm_cb.currentData()
        for w in (self.target_lbl, self.target_sp):
            w.setVisible(mode == "auto")
        for w in (self.preamp_lbl, self.preamp_sp):
            w.setVisible(mode in ("track", "album"))

    def _update_cap_row(self) -> None:
        """A hangerőkorlát csak ALSA-kimeneten hat (lásd Player._cap_active)."""
        on = self.backend_cb.currentData() == "alsa"
        self.max_vol_sp.setEnabled(on)
        self.max_vol_lbl.setEnabled(on)
        self.max_vol_sp.setToolTip("" if on else "Csak ALSA hangrendszernél hat.")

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

    def _notify_choice(self) -> tuple[bool, str, str]:
        """(beépített-e, stílus, hely) a jelenlegi, még nem mentett választás szerint."""
        style_name = next(k for k, rb in self.style_rbs.items() if rb.isChecked())
        return self.builtin_rb.isChecked(), style_name, self.position_cb.currentData()

    def accept(self) -> None:
        s = self._settings
        s.setValue("options/tray_icon", self.tray_cb.isChecked())
        s.setValue("options/close_to_tray", self.close_cb.isChecked())
        builtin, style_name, position = self._notify_choice()
        s.setValue("notify/type", "builtin" if builtin else "native")
        s.setValue("notify/style", style_name)
        s.setValue("notify/position", position)
        for event, cb in self.notify_cbs.items():
            s.setValue(notifier.EVENTS[event][0], cb.isChecked())
        s.setValue("notify/foreground", self.notify_front_cb.isChecked())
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
        s.setValue("audio/multichannel_pcm", self.multi_cb.isChecked())
        s.setValue("audio/atmos_passthrough", self.atmos_cb.isChecked())
        s.setValue("audio/follow_system_volume", self.follow_cb.isChecked())
        s.setValue("audio/soundbar_ask", self.soundbar_ask_cb.isChecked())
        s.setValue("audio/track_pref", self.track_cb.currentData())
        s.setValue("viz/follow_gain", self.viz_gain_cb.isChecked())
        s.setValue("normalize/mode", self.norm_cb.currentData())
        s.setValue("normalize/target", self.target_sp.value())
        s.setValue("normalize/rg_preamp", self.preamp_sp.value())
        s.setValue("volume/max", self.max_vol_sp.value())
        s.setValue("audio/soundbar_volume", self.bar_vol_cb.isChecked())
        s.setValue("options/soundbar_osd", self.bar_osd_cb.isChecked())
        s.setValue("options/skip_failed", self.skip_cb.isChecked())
        for key, value in self.effects_panel.values().items():
            s.setValue(key, value)
        for key, value in self.midi_panel.values().items():
            s.setValue(key, value)
        s.setValue("audio/safe_switch", self.safe_cb.isChecked())
        s.setValue("audio/spdif_codecs",
                   ",".join(k for k, cb in self.codec_cbs.items() if cb.isChecked()))
        s.setValue("log/level", self.log_level_cb.currentData())
        s.setValue("log/mpv_level", self.mpv_level_cb.currentData())
        s.setValue("log/file", self.log_file_cb.isChecked())
        s.setValue("log/console", self.log_console_cb.isChecked())
        s.setValue("options/dblclick_whole_album", self.whole_rb.isChecked())
        s.setValue("appearance/theme", "light" if self.theme_sw.isChecked() else "dark")
        s.setValue("radio/layout", self.radio_layout_cb.currentData())
        if self.scan_start_cb is not None:
            s.setValue("library/scan_on_start", self.scan_start_cb.isChecked())
            s.setValue("library/list_covers", self.list_covers_cb.isChecked())
            s.setValue("covers/auto_search", self.auto_covers_cb.isChecked())
            s.setValue("library/allow_delete", self.allow_delete_cb.isChecked())
        if self.nas_panel is not None:
            for key, value in self.nas_panel.values().items():
                s.setValue(key, value)
            self.nas_panel.shutdown()
        self.effects_panel.shutdown()
        super().accept()
