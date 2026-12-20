"""A Beállítások ablak: Általános, Lejátszás és Megjelenés fül."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QRadioButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)


def _hint(text: str, indent: int = 0) -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    label.setContentsMargins(indent, 0, 0, 0)
    return label


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    page.setObjectName("page")
    lay = QVBoxLayout(page)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(8)
    return page, lay


class SettingsDialog(QDialog):
    """Az értékeket csak az OK menti el; a Mégse eldobja a módosításokat."""

    def __init__(self, settings, tray_available: bool, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle("Beállítások")
        self.setModal(True)
        self.setMinimumSize(600, 460)
        self.resize(620, 480)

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
        g.addStretch(1)
        pages.addWidget(general)
        names.append("Általános")

        self.tray_cb.setChecked(settings.value("options/tray_icon", False, type=bool))
        self.close_cb.setChecked(settings.value("options/close_to_tray", False, type=bool))
        self.notify_cb.setChecked(settings.value("options/notify_track", True, type=bool))
        # a „Bezárás a tálcára” csak akkor kapcsolható, ha van tálcaikon
        self.tray_cb.setEnabled(tray_available)
        self.close_cb.setEnabled(tray_available and self.tray_cb.isChecked())
        self.tray_cb.toggled.connect(
            lambda on: self.close_cb.setEnabled(tray_available and on))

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
        pl.addStretch(1)
        pages.addWidget(play)
        names.append("Lejátszás")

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
        theme = settings.value("appearance/theme", "dark")
        self.dark_rb.setChecked(theme != "light")
        self.light_rb.setChecked(theme == "light")
        a.addStretch(1)
        pages.addWidget(look)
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
        nav.setCurrentRow(0)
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
        lay.addWidget(buttons, 0, Qt.AlignRight)
        self.nav = nav  # (a próbákhoz is kényelmes)

    def accept(self) -> None:
        s = self._settings
        s.setValue("options/tray_icon", self.tray_cb.isChecked())
        s.setValue("options/close_to_tray", self.close_cb.isChecked())
        s.setValue("options/notify_track", self.notify_cb.isChecked())
        s.setValue("options/dblclick_whole_album", self.whole_rb.isChecked())
        s.setValue("appearance/theme", "light" if self.light_rb.isChecked() else "dark")
        super().accept()
