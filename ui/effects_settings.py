"""Beállítások → Audió → Effektek: Fade In (a szám eleje felerősödik) és Fade Out (a vége elhalkul).

Mindkettő pipával kapcsolható; az idő csúszkával, fél másodperces lépésekben állítható, mellette
az aktuális érték. Kikapcsolva a csúszka nem mozdítható, de látszik, mire van állítva.
A „Kipróbálás” egy próbadallamot játszik le a még nem mentett értékekkel (player/test_tone.py).
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from player import test_tone

FADE_MAX = 10.0   # mp
FADE_STEP = 0.5   # mp; a csúszka egy lépése
DEFAULT_FADE = 3.0  # mp; amíg még nem állították


def _seconds(settings, key: str) -> float:
    """A beállított idő (kikapcsolva is megmarad), a megengedett tartományra szorítva."""
    try:
        value = float(settings.value(key, DEFAULT_FADE))
    except (TypeError, ValueError):
        value = DEFAULT_FADE
    return min(FADE_MAX, max(0.0, value))


def _enabled(settings, key: str) -> bool:
    return settings.value(f"{key}_on", False, type=bool)


def fade_times(settings) -> tuple[float, float]:
    """A lejátszónak: (Fade In, Fade Out) mp-ben; a kikapcsolt 0."""
    return tuple(_seconds(settings, k) if _enabled(settings, k) else 0.0
                 for k in ("effects/fade_in", "effects/fade_out"))


def fade_label(seconds: float) -> str:
    if not seconds:
        return "Ki"
    return f"{seconds:g} mp".replace(".", ",")


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    return label


class FadeSlider(QWidget):
    """Pipa (be/ki), alatta csúszka 0,5–10 mp között, mellette az aktuális érték."""

    def __init__(self, title: str, on: bool, seconds: float) -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        self.check = QCheckBox(title)
        self.check.setStyleSheet("font-weight: 600;")
        self.check.setChecked(on)
        outer.addWidget(self.check)
        lay = QHBoxLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(lay)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(1, int(FADE_MAX / FADE_STEP))
        self.slider.setPageStep(2)
        self.slider.setTickPosition(QSlider.TicksBelow)
        self.slider.setTickInterval(2)  # másodpercenként egy jel
        self.slider.setValue(round(seconds / FADE_STEP))
        lay.addWidget(self.slider, 1)
        self.value_lbl = QLabel()
        self.value_lbl.setMinimumWidth(56)
        self.value_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        lay.addWidget(self.value_lbl)
        self.slider.valueChanged.connect(lambda _v: self._show())
        self.check.toggled.connect(lambda _on: self._show())
        self._show()

    def seconds(self) -> float:
        """A csúszka értéke (kikapcsolva is)."""
        return self.slider.value() * FADE_STEP

    def effective(self) -> float:
        """Amennyi ténylegesen hat: kikapcsolva 0."""
        return self.seconds() if self.check.isChecked() else 0.0

    def _show(self) -> None:
        on = self.check.isChecked()
        self.slider.setEnabled(on)
        text = fade_label(self.seconds())
        self.value_lbl.setText(text if on else f"Ki ({text})")
        self.value_lbl.setObjectName("" if on else "dim")
        self.value_lbl.style().unpolish(self.value_lbl)
        self.value_lbl.style().polish(self.value_lbl)


class EffectsSettingsPanel(QWidget):
    def __init__(self, settings, player=None) -> None:
        """player: a lejátszó (player/engine.py) a próbahanghoz; nélküle a gomb nem működik."""
        super().__init__()
        self.setObjectName("page")
        self.player = player
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.fade_in = FadeSlider("Fade In", _enabled(settings, "effects/fade_in"),
                                  _seconds(settings, "effects/fade_in"))
        lay.addWidget(self.fade_in)
        lay.addWidget(_hint("A szám az elején ennyi idő alatt erősödik fel teljes hangerőre. Ha egy "
                            "szám közepéről indítod (vagy odatekersz), nincs felerősítés."))

        lay.addSpacing(18)
        self.fade_out = FadeSlider("Fade Out", _enabled(settings, "effects/fade_out"),
                                   _seconds(settings, "effects/fade_out"))
        lay.addWidget(self.fade_out)
        lay.addWidget(_hint("A szám a végén ennyi idő alatt halkul el. Ha a szám rövidebb a kettő "
                            "összegénél, mindkettő arányosan rövidül."))

        lay.addSpacing(18)
        lay.addWidget(_hint("Mindkettő a most szóló számra is azonnal hat. Rádióadásnál és nyers "
                            "bitstreamnél (passthrough, pl. AC3/DTS egyenesen a soundbarra) nincs "
                            "hatásuk; a Dolby Digitalba kódolt és a PCM hangnál működnek."))

        lay.addSpacing(18)
        row = QHBoxLayout()
        self.try_btn = QPushButton("Kipróbálás")
        self.try_btn.setToolTip("Próbadallam a fenti (még nem mentett) beállításokkal")
        self.try_btn.clicked.connect(self._toggle_preview)
        row.addWidget(self.try_btn)
        self.try_lbl = QLabel()
        self.try_lbl.setObjectName("dim")
        self.try_lbl.setWordWrap(True)
        row.addWidget(self.try_lbl, 1)
        lay.addLayout(row)
        lay.addWidget(_hint("Egyenletes hangerejű dallam szól, így jól hallható a felerősödés és az "
                            "elhalkulás. Ami most szól, megáll, és a próba után ugyanonnan folytatódik."))
        lay.addStretch(1)
        for fs in (self.fade_in, self.fade_out):
            fs.check.toggled.connect(lambda _on: self._update_try())
            fs.slider.valueChanged.connect(lambda _v: self._update_try())
        if player is not None:
            player.preview_finished.connect(self._preview_done)
        self._update_try()

    def _update_try(self) -> None:
        playing = self.player is not None and self.player.previewing
        fade_in, fade_out = self.fade_in.effective(), self.fade_out.effective()
        self.try_btn.setText("Leállítás" if playing else "Kipróbálás")
        self.try_btn.setEnabled(self.player is not None and (playing or bool(fade_in or fade_out)))
        if playing:
            return
        if self.player is None:
            self.try_lbl.setText("A lejátszó nem érhető el.")
        elif not (fade_in or fade_out):
            self.try_lbl.setText("Kapcsold be legalább az egyiket.")
        else:
            self.try_lbl.setText(f"{test_tone.length_for(fade_in, fade_out):g} mp-es próbadallam".replace(".", ","))

    def _toggle_preview(self) -> None:
        if self.player.previewing:
            self.player.stop_preview()
            return
        fade_in, fade_out = self.fade_in.effective(), self.fade_out.effective()
        try:
            path = test_tone.fade_test_file(fade_in, fade_out)
        except OSError as exc:
            QMessageBox.warning(self, "Kipróbálás", f"A próbadallam nem készíthető el: {exc}")
            return
        self.player.start_preview(path, fade_in, fade_out)
        parts = [f"felerősödés {fade_label(fade_in)}" if fade_in else "",
                 f"elhalkulás {fade_label(fade_out)}" if fade_out else ""]
        self.try_lbl.setText("Szól: " + " · ".join(p for p in parts if p))
        self._update_try()

    def _preview_done(self) -> None:
        try:
            self._update_try()
        except RuntimeError:
            pass  # a panel már megszűnt

    def shutdown(self) -> None:
        """Az ablak bezárásakor: a próbahang leáll, a korábbi zene folytatódik."""
        if self.player is not None:
            try:
                self.player.preview_finished.disconnect(self._preview_done)
            except (RuntimeError, TypeError):
                pass
            self.player.stop_preview()

    def values(self) -> dict:
        return {"effects/fade_in": self.fade_in.seconds(), "effects/fade_out": self.fade_out.seconds(),
                "effects/fade_in_on": self.fade_in.check.isChecked(),
                "effects/fade_out_on": self.fade_out.check.isChecked()}
