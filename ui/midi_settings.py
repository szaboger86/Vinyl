"""Beállítások → Audió → MIDI: hangszerkészletek, erősítés, és a MIDI-szolgáltatás állapota.

Több hangszerkészlet is kipipálható; egyszerre egy szól, köztük a főablakból lehet váltani
(az állapotsor MIDI-gombja, vagy Eszközök → MIDI-hangszerkészlet).
"""

import json
import os
import threading
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from library import midi, midi_status
from ui import style

STATUS_REFRESH = 3000  # ms; csak amíg a fül látszik


def _default_font() -> str:
    font = midi.resolve_soundfont("")
    return os.path.realpath(font) if font else ""


def chosen_soundfonts(settings) -> list[str]:
    """A kipipált (és meglévő) hangszerkészletek. Amíg nem választottak, az összes telepített."""
    raw = settings.value("midi/soundfonts", None)
    if raw is None:
        paths = [str(p) for p in midi.available_soundfonts()]
        saved = settings.value("midi/soundfont", "")
        if saved and saved not in paths:
            paths.append(saved)
    else:
        try:
            paths = [str(p) for p in json.loads(raw)]
        except (ValueError, TypeError):
            paths = []
    return [p for p in paths if os.path.isfile(p)]


def _pick_active(wanted: str, chosen: list[str]) -> str:
    if wanted in chosen:
        return wanted
    default = _default_font()
    return default if default in chosen else (chosen[0] if chosen else "")


def active_soundfont(settings) -> str:
    """Amelyik most szól; mindig a kipipáltak egyike (üres: nincs kipipálva semmi, az alapértelmezett)."""
    return _pick_active(settings.value("midi/soundfont", ""), chosen_soundfonts(settings))


def midi_gain(settings) -> float:
    return settings.value("midi/gain", midi.DEFAULT_GAIN, type=float)


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("font-weight: 600;")
    return label


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    return label


class MidiSettingsPanel(QWidget):
    _status_ready = Signal(object)  # a háttérszálból: midi_status.Status
    _restarted = Signal(str)        # a háttérszálból: hibaüzenet, vagy üres, ha sikerült

    def __init__(self, settings) -> None:
        super().__init__()
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        lay.addWidget(_title("Hangszerkészletek (soundfont)"))
        lay.addWidget(_hint("A MIDI-fájlokban nincs hang, csak kotta: a hangszerkészlet adja a hangszerek "
                            "hangját. Pipáld ki, amelyek közt váltani szeretnél. Egyszerre egy szól; váltani "
                            "az állapotsor MIDI-gombjával vagy az Eszközök menüből lehet, lejátszás közben is."))
        self.font_boxes: dict[str, QCheckBox] = {}
        self._fonts_lay = QVBoxLayout()
        self._fonts_lay.setSpacing(6)
        lay.addLayout(self._fonts_lay)
        browse = QPushButton("Tallózás…")
        browse.setToolTip("Másik hangszerkészlet (.sf2, .sf3, .dls) felvétele a listára")
        browse.clicked.connect(self._browse)
        lay.addWidget(browse, 0, Qt.AlignLeft)

        row = QHBoxLayout()
        row.addWidget(QLabel("Most ez szóljon:"))
        self.active_cb = QComboBox()
        row.addWidget(self.active_cb, 1)
        lay.addLayout(row)
        chosen = chosen_soundfonts(settings)
        available = [str(p) for p in midi.available_soundfonts()]
        for path in available + [p for p in chosen if p not in available]:
            self._add_font(path, path in chosen)
        self._refill_active(active_soundfont(settings))

        row = QHBoxLayout()
        row.addWidget(QLabel("Erősítés:"))
        self.gain_sp = QDoubleSpinBox()
        self.gain_sp.setRange(midi.MIN_GAIN, midi.MAX_GAIN)
        self.gain_sp.setSingleStep(0.1)
        self.gain_sp.setDecimals(1)
        self.gain_sp.setValue(midi_gain(settings))
        row.addWidget(self.gain_sp)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_hint("A MIDI hangereje: 1,0 az alap; ha torzít, vedd lejjebb."))

        lay.addSpacing(18)
        lay.addWidget(_title("MIDI-szolgáltatás"))
        self.status_lbl = QLabel("Ellenőrzés…")
        self.status_lbl.setTextFormat(Qt.RichText)
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.status_lbl)
        self.service_btn = QPushButton("Szolgáltatás indítása")
        self.service_btn.setEnabled(False)  # az első ellenőrzésig nem tudjuk, fut-e
        self.service_btn.clicked.connect(self._restart_service)
        lay.addWidget(self.service_btn, 0, Qt.AlignLeft)
        lay.addWidget(_hint("A szolgáltatás más programoknak kell, például a Retro-Game-Launcher régi "
                            "játékainak; a Vinyl nélküle is játszik MIDI-t. Amíg fut, foglalhatja a "
                            "hangkimenetet. Beragadt hangnál indítsd újra. Az állapot magától frissül."))
        lay.addStretch(1)

        self._checking = False
        self._restarting = False
        self._status: midi_status.Status | None = None
        self._status_ready.connect(self._show_status)
        self._restarted.connect(self._on_restarted)
        self._timer = QTimer(self)
        self._timer.setInterval(STATUS_REFRESH)
        self._timer.timeout.connect(self._check_status)

    # ---------- hangszerkészletek ----------
    def _add_font(self, path: str, on: bool) -> None:
        box = QCheckBox(midi.soundfont_label(Path(path)))
        box.setToolTip(path)
        box.setChecked(on)
        box.toggled.connect(lambda _on: self._refill_active(self.active_cb.currentData() or ""))
        self.font_boxes[path] = box
        self._fonts_lay.addWidget(box)

    def add_font(self, path: str) -> None:
        """Tallózott készlet: a listára kerül, kipipálva, és ez lesz az aktív."""
        path = os.path.realpath(path)
        if path not in self.font_boxes:
            self._add_font(path, True)
        self.font_boxes[path].setChecked(True)
        self._refill_active(path)

    def _browse(self) -> None:
        current = self.active_cb.currentData()
        path, _f = QFileDialog.getOpenFileName(
            self, "Hangszerkészlet választása", os.path.dirname(current) if current else str(Path.home()),
            "Soundfont (*.sf2 *.sf3 *.dls);;Minden fájl (*)")
        if path:
            self.add_font(path)

    def chosen(self) -> list[str]:
        return [path for path, box in self.font_boxes.items() if box.isChecked()]

    def _refill_active(self, wanted: str) -> None:
        """Az aktív csak a kipipáltak közül választható."""
        chosen = self.chosen()
        self.active_cb.clear()
        for path in chosen:
            self.active_cb.addItem(midi.soundfont_label(Path(path)), path)
        if not chosen:
            default = _default_font()
            self.active_cb.addItem(f"Alapértelmezett ({midi.soundfont_label(Path(default))})" if default
                                   else "Nincs telepített hangszerkészlet", "")
        self.active_cb.setCurrentIndex(max(0, self.active_cb.findData(_pick_active(wanted, chosen))))
        self.active_cb.setEnabled(len(chosen) > 1)

    def values(self) -> dict:
        return {"midi/soundfonts": json.dumps(self.chosen()),
                "midi/soundfont": self.active_cb.currentData() or "",
                "midi/gain": round(self.gain_sp.value(), 1)}

    # ---------- a szolgáltatás állapota ----------
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._check_status()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def _check_status(self) -> None:
        if self._checking:
            return
        self._checking = True

        def work() -> None:
            status = midi_status.collect()
            try:
                self._status_ready.emit(status)
            except RuntimeError:
                pass  # közben bezárták az ablakot

        threading.Thread(target=work, daemon=True).start()

    def _show_status(self, status: midi_status.Status) -> None:
        self._checking = False
        self._status = status
        if not self._restarting:
            self.service_btn.setText("Szolgáltatás újraindítása" if status.synths else "Szolgáltatás indítása")
            self.service_btn.setEnabled(True)
        colors = {"ok": "#4caf50", "off": style.TEXT2, "warn": "#e0a030"}
        text = "<br>".join(f'<span style="color:{colors[level]}">●</span>&nbsp; {escape(line)}'
                           for level, line in midi_status.describe(status))
        if text != self.status_lbl.text():  # a kijelölt szöveg ne vesszen el minden frissítéskor
            self.status_lbl.setText(text)

    def _restart_service(self) -> None:
        users = [u for s in (self._status.synths if self._status else []) for u in s.users]
        if users and QMessageBox.question(
                self, "MIDI-szolgáltatás", "A szolgáltatást most használja: " + ", ".join(users)
                + ".\n\nAz újraindítás után ott a MIDI-zene elnémulhat, amíg a programot újra nem indítod. "
                "Újraindítsam?") != QMessageBox.Yes:
            return
        self._restarting = True
        self.service_btn.setEnabled(False)
        self.service_btn.setText("Indítás…")
        font, gain = self.active_cb.currentData() or "", self.gain_sp.value()

        def work() -> None:
            error = ""
            try:
                midi_status.restart(font, gain)
            except midi.MidiError as exc:
                error = str(exc)
            try:
                self._restarted.emit(error)
            except RuntimeError:
                pass  # közben bezárták az ablakot

        threading.Thread(target=work, daemon=True).start()

    def _on_restarted(self, error: str) -> None:
        self._restarting = False
        self.service_btn.setEnabled(True)
        self._check_status()
        if error:
            QMessageBox.warning(self, "MIDI-szolgáltatás", error)
