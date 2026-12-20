"""Equalizer: 12 sávos hangszínszabályzó, előbeállításokkal (saját is menthető) és előerősítővel.

Az `EqualizerPanel` a felület; vagy a középső rész aljára dokkolva, vagy az `EqualizerWindow`
önálló ablakában van (mint a vizualizáció).
"""

import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from player.engine import EQ_BANDS, OLD_EQ_BANDS
from ui.icons import app_icon

PREAMP_MIN_DB, PREAMP_MAX_DB = -24, 12   # az előerősítő tartománya (a sávoknál ±RANGE_DB)
RANGE_DB = 12            # a csúszkák ±12 dB-t fognak át
STEP = 2                 # a csúszka egysége: 0,5 dB (az érték = dB * 2)
CUSTOM = "Egyéni"

def migrate(gains: list[float]) -> list[float]:
    """A régi 10 sávos értékeket az új sávokra képezi (az új sávok a szomszédok átlagát kapják)."""
    if len(gains) != len(OLD_EQ_BANDS):
        return gains
    old = dict(zip(OLD_EQ_BANDS, gains))
    out = []
    for i, freq in enumerate(EQ_BANDS):
        if freq in old:
            out.append(float(old[freq]))
        else:
            out.append((out[-1] + old[EQ_BANDS[i + 1]]) / 2 if EQ_BANDS[i + 1] in old
                       else (out[-1] + old[EQ_BANDS[i + 2]]) / 2)
    return out


_PRESETS_10: dict[str, list[float]] = {
    "Lapos": [0.0] * 10,
    "Basszus": [6, 5, 4, 2, 0, 0, 0, 0, 0, 0],
    "Basszus + magas": [5, 4, 2, 0, -1, -1, 0, 2, 4, 5],
    "Magas": [0, 0, 0, 0, 0, 1, 3, 4, 5, 6],
    "Rock": [4, 3, 2, 0, -1, -1, 1, 3, 4, 4],
    "Pop": [-1, 1, 3, 4, 3, 0, -1, -1, 1, 2],
    "Jazz": [3, 2, 1, 2, -1, -1, 0, 1, 2, 3],
    "Klasszikus": [0, 0, 0, 0, 0, 0, -2, -2, -2, -4],
    "Hangok (beszéd)": [-3, -2, 0, 2, 4, 4, 3, 1, 0, -2],
    "Hangos (loudness)": [6, 4, 0, -1, -2, -1, 0, 3, 5, 1],
}
FLAT = [0.0] * len(EQ_BANDS)
PRESETS: dict[str, list[float]] = {name: migrate(g) for name, g in _PRESETS_10.items()}


def _label(freq: int) -> str:
    return f"{freq // 1000}k" if freq >= 1000 else str(freq)


class EqualizerPanel(QWidget):
    """Minden változásról jelet küld, a beállítást maga menti."""

    changed = Signal(object, float)   # gains (None = kikapcsolva), preamp dB

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._loading = True
        self.user_presets: dict[str, list[float]] = self._load_user_presets()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(6)

        top = QHBoxLayout()
        self.enabled = QCheckBox("Bekapcsolva")
        top.addWidget(self.enabled)
        top.addStretch(1)
        self.preset = QComboBox()
        self.preset.setMinimumWidth(150)
        top.addWidget(QLabel("Előbeállítás:"))
        top.addWidget(self.preset)
        save = QPushButton("Mentés…")
        save.setToolTip("A jelenlegi beállítás mentése saját előbeállításként")
        save.clicked.connect(self._save_preset)
        top.addWidget(save)
        self.delete_btn = QPushButton("Törlés")
        self.delete_btn.setToolTip("A kiválasztott saját előbeállítás törlése")
        self.delete_btn.clicked.connect(self._delete_preset)
        top.addWidget(self.delete_btn)
        reset = QPushButton("Alaphelyzet")
        reset.clicked.connect(self._reset)
        top.addWidget(reset)
        lay.addLayout(top)

        bands = QHBoxLayout()
        bands.setSpacing(6)
        self.preamp = self._slider()
        self.preamp.setRange(PREAMP_MIN_DB * STEP, PREAMP_MAX_DB * STEP)  # lejjebb is mehet: −24 dB
        bands.addLayout(self._column("Előerős.", self.preamp))
        sep = QLabel("│")
        sep.setObjectName("dim")
        bands.addWidget(sep)
        self.sliders: list[QSlider] = []
        for freq in EQ_BANDS:
            slider = self._slider()
            self.sliders.append(slider)
            bands.addLayout(self._column(_label(freq), slider))
        lay.addLayout(bands, 1)

        self._fill_presets()
        self._restore()
        self.enabled.toggled.connect(self._on_edit)
        self.preset.activated.connect(self._on_preset)
        self._loading = False

    # ---------- felépítés ----------
    def _slider(self) -> QSlider:
        s = QSlider(Qt.Vertical)
        s.setRange(-RANGE_DB * STEP, RANGE_DB * STEP)
        s.setPageStep(STEP)
        s.setTickPosition(QSlider.NoTicks)
        s.setMinimumHeight(80)
        s.valueChanged.connect(self._on_slider)
        return s

    def _column(self, name: str, slider: QSlider) -> QVBoxLayout:
        col = QVBoxLayout()
        value = QLabel("0")
        value.setObjectName("dim")
        value.setAlignment(Qt.AlignHCenter)
        slider.value_label = value  # a csúszka értékének kijelzése
        col.addWidget(value)
        col.addWidget(slider, 1, Qt.AlignHCenter)
        label = QLabel(name)
        label.setAlignment(Qt.AlignHCenter)
        col.addWidget(label)
        return col

    # ---------- értékek ----------
    def gains(self) -> list[float]:
        return [s.value() / STEP for s in self.sliders]

    def _set_gains(self, gains: list[float], preamp: float) -> None:
        for slider, g in zip(self.sliders, gains):
            slider.setValue(round(g * STEP))
        self.preamp.setValue(round(preamp * STEP))

    # ---------- előbeállítások (beépített + saját) ----------
    def _load_user_presets(self) -> dict[str, list[float]]:
        try:
            raw = json.loads(self._settings.value("eq/user_presets", "{}"))
            presets = {str(n): migrate([float(x) for x in g]) for n, g in raw.items()}
            return {n: g for n, g in presets.items() if len(g) == len(EQ_BANDS)}
        except (ValueError, TypeError, AttributeError):
            return {}

    def _all_presets(self) -> dict[str, list[float]]:
        return {**PRESETS, **self.user_presets}

    def _fill_presets(self, select: str | None = None) -> None:
        """A lista: beépítettek, saját előbeállítások, végül (ha kell) az Egyéni."""
        self.preset.blockSignals(True)
        self.preset.clear()
        self.preset.addItems(list(PRESETS))
        if self.user_presets:
            self.preset.insertSeparator(self.preset.count())
            self.preset.addItems(sorted(self.user_presets, key=str.casefold))
        self.preset.addItem(CUSTOM)
        if select:
            self.preset.setCurrentText(select)
        self.preset.blockSignals(False)
        self._update_delete_button()

    def _update_delete_button(self) -> None:
        self.delete_btn.setEnabled(self.preset.currentText() in self.user_presets)

    def _save_preset(self) -> None:
        current = self.preset.currentText()
        default = current if current in self.user_presets else ""
        name, ok = QInputDialog.getText(self, "Előbeállítás mentése", "Név:", text=default)
        name = name.strip()
        if not ok or not name:
            return
        if name in PRESETS:
            QMessageBox.warning(self, "Előbeállítás mentése",
                                "Ez a név egy beépített előbeállításé, válassz másikat.")
            return
        if name in self.user_presets and name != default:
            answer = QMessageBox.question(self, "Előbeállítás mentése",
                                          f"A(z) „{name}” már létezik. Felülírod?")
            if answer != QMessageBox.Yes:
                return
        self.user_presets[name] = self.gains()
        self._store_user_presets()
        self._fill_presets(select=name)
        self._save()

    def _delete_preset(self) -> None:
        name = self.preset.currentText()
        if name not in self.user_presets:
            return
        if QMessageBox.question(self, "Előbeállítás törlése",
                                f"Törlöd a(z) „{name}” előbeállítást?") != QMessageBox.Yes:
            return
        del self.user_presets[name]
        self._store_user_presets()
        self._fill_presets(select=CUSTOM)  # a csúszkák maradnak, csak a név megy el
        self._save()

    def _store_user_presets(self) -> None:
        self._settings.setValue("eq/user_presets", json.dumps(self.user_presets))

    def _reset(self) -> None:
        self.preset.setCurrentText("Lapos")
        self._on_preset()

    def _on_preset(self) -> None:
        self._update_delete_button()
        gains = self._all_presets().get(self.preset.currentText())
        if gains is not None:
            self._loading = True
            self._set_gains(gains, self.preamp.value() / STEP)
            self._loading = False
            self._on_edit()

    def _on_slider(self) -> None:
        for s in (*self.sliders, self.preamp):
            v = s.value() / STEP
            s.value_label.setText(f"{v:+g}" if v else "0")
        if self._loading:
            return
        # kézi húzás: ha nem egyezik egy előbeállítással, "Egyéni"
        current = self.gains()
        name = next((n for n, g in self._all_presets().items()
                     if [float(x) for x in g] == current), CUSTOM)
        self.preset.setCurrentText(name)
        self._update_delete_button()
        self._on_edit()

    def _on_edit(self) -> None:
        if not self._loading:
            self._save()
        self.apply()

    def apply(self) -> None:
        gains = self.gains() if self.enabled.isChecked() else None
        self.changed.emit(gains, self.preamp.value() / STEP)

    # ---------- mentés / betöltés ----------
    def _save(self) -> None:
        s = self._settings
        s.setValue("eq/enabled", self.enabled.isChecked())
        s.setValue("eq/gains", json.dumps(self.gains()))
        s.setValue("eq/preamp", self.preamp.value() / STEP)
        s.setValue("eq/preset", self.preset.currentText())

    def _restore(self) -> None:
        s = self._settings
        try:
            gains = migrate([float(x) for x in json.loads(s.value("eq/gains", "[]"))])
        except (ValueError, TypeError):
            gains = []
        if len(gains) != len(EQ_BANDS):
            gains = list(FLAT)
        self._set_gains(gains, float(s.value("eq/preamp", 0.0)))
        self.enabled.setChecked(s.value("eq/enabled", False, type=bool))
        self.preset.setCurrentText(s.value("eq/preset", "Lapos"))
        self._update_delete_button()
        for sl in (*self.sliders, self.preamp):
            v = sl.value() / STEP
            sl.value_label.setText(f"{v:+g}" if v else "0")


class EqualizerWindow(QWidget):
    """Önálló, átméretezhető ablak az equalizernek; fejlécén a visszadokkolás gombja."""

    dock_requested = Signal()

    def __init__(self, panel: EqualizerPanel, settings, parent=None) -> None:
        super().__init__(parent, Qt.Window)
        self._settings = settings
        self.panel = panel
        self.setWindowTitle("Vinyl – Equalizer")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(640, 320)
        self.resize(720, 380)
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(28)
        hrow = QHBoxLayout(head)
        hrow.setContentsMargins(10, 0, 2, 0)
        title = QLabel("EQUALIZER")
        title.setObjectName("sectionTitle")
        hrow.addWidget(title)
        hrow.addStretch(1)
        dock_btn = QPushButton("⇲ Vissza dokkolás")
        dock_btn.setObjectName("flat")
        dock_btn.setToolTip("Vissza a középső rész aljára (D)")
        dock_btn.clicked.connect(self.dock_requested)
        hrow.addWidget(dock_btn)
        self._lay.addWidget(head)
        geometry = settings.value("eq/geometry")
        if geometry:
            self.restoreGeometry(geometry)

    def attach_panel(self) -> None:
        """A panel ide költözik (dokkolásból kiemeléskor)."""
        self._lay.addWidget(self.panel, 1)
        self.panel.show()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._settings.setValue("eq/geometry", self.saveGeometry())
        super().hideEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.key() == Qt.Key_D:
            self.dock_requested.emit()
        else:
            super().keyPressEvent(event)
