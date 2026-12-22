"""Gyors hangkimenet-választó: az állapotsor „Audio kimenet” gombjáról nyíló felugró panel.

Két út közül lehet választani:
  * Linux hangrendszer – a hang a PipeWire-en megy át (rendszer-hangerő, más programok is szólnak);
  * Közvetlenül a soundbarra – ALSA-n, bitstreamként a HDMI-re; a soundbar dekódol.
A részletes kimenet-beállítás továbbra is a Beállítások → Audió fülön van.
"""

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from player.hdmi import alsa_device_for, hdmi_sinks
from ui.settings_dialog import SPDIF_CODECS

_CODEC_NAMES = dict(SPDIF_CODECS)

# ---------------------------------------------------------------------------
# SZÖVEGEK – a panel minden felirata itt van, a szövegezéshez elég ezt átírni.
# Helyőrzők: {name} = a HDMI-készülék neve (pl. „Citation MB”),
#            {codecs} = a változatlanul átmenő formátumok (pl. „AC3, E-AC3, TrueHD”).
# ---------------------------------------------------------------------------
TEXTS = {
    "title": "Hangkimenet",

    "system_title": "Linux hangrendszer",
    "system_text": "A hang a rendszer hangkezelőjén (PipeWire) megy át: működik a panel "
                   "hangerőszabályzója, és közben más programok is szólhatnak.",

    "direct_title": "Közvetlenül a {name} felé",
    "direct_text": "A hang megkerüli a hangrendszert, és egyenesen a HDMI-re megy ({name}); "
                   "a dekódolást a soundbar végzi. Változatlanul átmegy: {codecs}",
    "direct_text_slider": "A hang megkerüli a hangrendszert, és egyenesen a HDMI-re megy ({name}). "
                          "Az 5.1-es hang (DTS, AC3) Dolby Digitalként szól.",
    "direct_text_pcm": "A hang megkerüli a hangrendszert, és egyenesen a HDMI-re megy ({name}). "
                       "Az 5.1-es hang (DTS, AC3) kibontva, tömörítetlenül szól.",
    # a „direct_text” folytatása: ha a készülék fogad AC3-at / ha nem
    "direct_text_ac3": "; a többi többcsatornás hang (pl. DTS) Dolby Digitalként.",
    "direct_text_no_ac3": ".",
    "direct_text_volume": " A hangerőt a soundbaron állítsd.",
    "direct_no_codecs": "semmi",

    # ha nincs bekapcsolt HDMI-hangeszköz
    "direct_missing_title": "Közvetlenül a soundbarra",
    "direct_missing_text": "Nincs bekapcsolt HDMI-hangeszköz (soundbar, erősítő). Kapcsold be, "
                           "és nyisd meg újra ezt a panelt.",

    "custom_note": "Most egyéni kimenet van beállítva (Beállítások → Audió).",
    "diagnose": "Miért nem szól?",
    "details": "Részletes beállítások…",
}


def current_mode(settings) -> str:
    """'system', 'direct' vagy 'custom' (a Beállításokban kézzel összerakott kimenet)."""
    backend = settings.value("audio/backend", "auto")
    if backend == "alsa" and settings.value("audio/direct_name", ""):
        return "direct"
    bitstream = (settings.value("audio/passthrough", False, type=bool)
                 or settings.value("audio/ac3_encode", False, type=bool))
    if backend == "auto" and not bitstream:
        return "system"
    return "custom"


def apply_mode(settings, mode: str, sink: dict | None = None, device: str | None = None) -> None:
    """A választás beírása a kimenet-beállításokba (ugyanazok a kulcsok, mint az Audió fülön)."""
    if mode == "direct" and sink and device:
        codecs = [c for c, _n in SPDIF_CODECS if c in sink["codecs"]]
        settings.setValue("audio/backend", "alsa")
        settings.setValue("audio/device", device)
        settings.setValue("audio/direct_name", sink["name"])
        settings.setValue("audio/passthrough", bool(codecs))
        settings.setValue("audio/spdif_codecs", ",".join(codecs))
        # amit a soundbar nem fogad (pl. DTS), az Dolby Digitalként menjen – ha fogad AC3-at
        settings.setValue("audio/ac3_encode", "ac3" in sink["codecs"])
    else:
        settings.setValue("audio/backend", "auto")
        settings.setValue("audio/device", "auto")
        settings.remove("audio/direct_name")
        settings.setValue("audio/passthrough", False)
        settings.setValue("audio/ac3_encode", False)


class _Option(QFrame):
    """Kattintható választólap: cím + magyarázat."""

    clicked = Signal()

    def __init__(self, title: str, text: str) -> None:
        super().__init__()
        self.setObjectName("audioOption")
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 10)
        lay.setSpacing(3)
        head = QLabel(title)
        head.setObjectName("audioOptionTitle")
        lay.addWidget(head)
        self.text = QLabel(text)
        self.text.setObjectName("dim")
        self.text.setWordWrap(True)
        lay.addWidget(self.text)

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled() and self.rect().contains(event.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class AudioOutputPopup(QFrame):
    """Keret nélküli felugró panel; mellé kattintva bezárul."""

    chosen = Signal()            # a kimenet megváltozott (a beállítások már elmentve)
    details_requested = Signal()  # „Részletes beállítások…”
    diagnose_requested = Signal()  # „Miért nem szól?”

    def __init__(self, settings, audio_devices: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Popup)
        self.setObjectName("audioPopup")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFixedWidth(360)
        self._settings = settings

        # a csatlakoztatott HDMI-készülék, amelyhez az mpv ALSA-eszköze is megvan
        self._sink, self._device = None, None
        for sink in hdmi_sinks():
            device = alsa_device_for(sink["name"], audio_devices)
            if device:
                self._sink, self._device = sink, device
                break

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)
        title = QLabel(TEXTS["title"])
        title.setStyleSheet("font-weight: 600;")
        lay.addWidget(title)

        self.system_opt = _Option(TEXTS["system_title"], TEXTS["system_text"])
        lay.addWidget(self.system_opt)

        if self._sink:
            name = self._sink["name"]
            passed = ", ".join(_CODEC_NAMES[c] for c, _n in SPDIF_CODECS if c in self._sink["codecs"])
            text = TEXTS["direct_text"].format(name=name, codecs=passed or TEXTS["direct_no_codecs"])
            text += TEXTS["direct_text_ac3" if "ac3" in self._sink["codecs"] else "direct_text_no_ac3"]
            text += TEXTS["direct_text_volume"]
            if settings.value("audio/soundbar_volume", True, type=bool) and "ac3" in self._sink["codecs"]:
                text = TEXTS["direct_text_slider"].format(name=name)
            if self._sink["pcm_channels"] >= 6 and settings.value("audio/multichannel_pcm", False, type=bool):
                text = TEXTS["direct_text_pcm"].format(name=name)
            head = TEXTS["direct_title"].format(name=name)
        else:
            head, text = TEXTS["direct_missing_title"], TEXTS["direct_missing_text"]
        self.direct_opt = _Option(head, text)
        self.direct_opt.setEnabled(self._sink is not None)
        lay.addWidget(self.direct_opt)

        mode = current_mode(settings)
        self.system_opt.set_selected(mode == "system")
        self.direct_opt.set_selected(mode == "direct")
        if mode == "custom":
            note = QLabel(TEXTS["custom_note"])
            note.setObjectName("dim")
            note.setWordWrap(True)
            lay.addWidget(note)

        links = QHBoxLayout()
        for key, signal in (("diagnose", self.diagnose_requested), ("details", self.details_requested)):
            link = QPushButton(TEXTS[key])
            link.setObjectName("flat")
            link.setStyleSheet("font-size: 12px; padding: 2px 0;")
            link.setCursor(Qt.PointingHandCursor)
            link.clicked.connect(lambda _c=False, s=signal: self._follow(s))
            links.addWidget(link)
            if key == "diagnose":
                links.addStretch(1)
        lay.addLayout(links)

        self.system_opt.clicked.connect(lambda: self._choose("system"))
        self.direct_opt.clicked.connect(lambda: self._choose("direct"))

    def _choose(self, mode: str) -> None:
        if mode != current_mode(self._settings) or mode == "direct":
            apply_mode(self._settings, mode, self._sink, self._device)
            self.chosen.emit()
        self.close()

    def _follow(self, signal) -> None:
        self.close()
        signal.emit()

    def popup_above(self, anchor: QWidget) -> None:
        """Megnyitás a gomb fölött, jobbra igazítva (a programablakon belül tartva).

        Nem a képernyőhöz igazítunk: Wayland alatt minden kijelző a (0,0) pontból indul, és
        tükrözött második kijelzőnél (pl. HDMI) az `anchor.screen()` a kisebbet adhatja vissza,
        amitől a panel a képernyő aljának közepére csúszott."""
        self.adjustSize()
        top_right = anchor.mapToGlobal(QPoint(anchor.width(), 0))
        pos = QPoint(top_right.x() - self.width(), top_right.y() - self.height() - 6)
        win = anchor.window()
        area = QRect(win.mapToGlobal(QPoint(0, 0)), win.size())
        pos.setX(max(area.left() + 4, min(pos.x(), area.right() - self.width() - 4)))
        pos.setY(max(area.top() + 4, pos.y()))
        self.move(pos)
        self.show()
