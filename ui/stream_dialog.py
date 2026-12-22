"""Saját rádióstream felvétele vagy szerkesztése. Mentés előtt a program kipróbálja a címet."""

from urllib.parse import urlsplit

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
)

from library.radio import GROUPS, Station
from player.stream_probe import StreamProbe


def valid_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


class StreamDialog(QDialog):
    def __init__(self, stations: list[Station], station: Station | None = None, parent=None) -> None:
        """station: a szerkesztendő saját állomás; None: új. Elfogadás után az adatok: `values()`."""
        super().__init__(parent)
        self._stations, self._station = stations, station
        self._codec, self._bitrate = (station.codec, station.bitrate) if station else ("", 0)
        self._tested = station.url if station else ""  # ezt a címet már kipróbáltuk
        self._failed = ""                              # ez a cím nem indult el
        self.setWindowTitle("Saját stream szerkesztése" if station else "Saját stream felvétele")
        self.setMinimumWidth(460)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(12)
        form = QFormLayout()
        form.setSpacing(10)
        self.url_edit = QLineEdit(station.url if station else "")
        self.url_edit.setPlaceholderText("https://…")
        self.name_edit = QLineEdit(station.name if station else "")
        self.name_edit.setPlaceholderText("üresen hagyva az adás által küldött név")
        self.group_cb = QComboBox()
        self.group_cb.addItem("nincs megadva", "")
        for group in GROUPS:
            self.group_cb.addItem(group, group)
        self.country_cb = QComboBox()
        for text, code in (("nincs megadva", ""), ("Magyar", "HU"), ("Külföldi", "XX")):
            self.country_cb.addItem(text, code)
        self.talk_cb = QCheckBox("Hírek, beszélgetés")
        if station:
            self.group_cb.setCurrentIndex(max(0, self.group_cb.findData(station.group)))
            self.country_cb.setCurrentIndex(max(0, self.country_cb.findData(station.country)))
            self.talk_cb.setChecked(station.talk)
        for label, widget in (("Cím (URL):", self.url_edit), ("Név:", self.name_edit),
                              ("Műfaj:", self.group_cb), ("Ország:", self.country_cb), ("", self.talk_cb)):
            form.addRow(label, widget)
        lay.addLayout(form)
        self.status = QLabel("Mentés előtt a program hang nélkül kipróbálja a címet.")
        self.status.setObjectName("dim")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        buttons = QDialogButtonBox()
        self.save_btn = buttons.addButton("Mentés", QDialogButtonBox.AcceptRole)
        self.save_btn.setDefault(True)
        buttons.addButton("Mégse", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

        self.probe = StreamProbe(self)
        self.probe.done.connect(self._probe_done)
        self.probe.failed.connect(self._probe_failed)
        self.url_edit.textChanged.connect(self._url_changed)
        self.url_edit.setFocus()

    def _url(self) -> str:
        return self.url_edit.text().strip()

    def _url_changed(self) -> None:
        self.probe.cancel()
        self._failed = ""
        self.save_btn.setText("Mentés")
        self.save_btn.setEnabled(True)
        self.status.setText("Mentés előtt a program hang nélkül kipróbálja a címet.")

    def _save(self) -> None:
        url = self._url()
        if not valid_url(url):
            self.status.setText("A cím http:// vagy https:// kezdetű legyen.")
            return
        same = next((s for s in self._stations if s.url == url and s is not self._station), None)
        if same:
            self.status.setText(f"Ez a cím már szerepel a listában: {same.name}.")
            return
        if url == self._failed:  # „Mentés így is”
            self._codec, self._bitrate = "", 0
            self.accept()
        elif url == self._tested:
            self.accept()
        else:
            self.save_btn.setEnabled(False)
            self.status.setText("Cím kipróbálása…")
            self.probe.start(url)

    def _probe_done(self, info: dict) -> None:
        self._codec, self._bitrate, self._tested = info["codec"], info["bitrate"], self._url()
        if not self.name_edit.text().strip():
            self.name_edit.setText(info["name"])
        self.accept()

    def _probe_failed(self, text: str) -> None:
        self._failed = self._url()
        self.save_btn.setEnabled(True)
        self.save_btn.setText("Mentés így is")
        self.status.setText(f"{text} Ellenőrizd a címet; ha most csak szünetel az adás, így is elmentheted.")

    def values(self) -> dict:
        group = self.group_cb.currentData()
        url = self._url()
        return {"url": url, "name": self.name_edit.text().strip() or urlsplit(url).hostname,
                "group": group, "genre": group.lower() or "saját stream",
                "country": self.country_cb.currentData(), "talk": self.talk_cb.isChecked(),
                "codec": self._codec, "bitrate": self._bitrate}

    def done(self, result: int) -> None:
        self.probe.cancel()
        super().done(result)
