"""A Beállítások ablak: Általános és Megjelenés fül."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QRadioButton,
    QTabWidget,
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
        self.resize(540, 360)

        tabs = QTabWidget()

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
        if not tray_available:
            g.addSpacing(10)
            g.addWidget(_hint("Ezen a rendszeren nem érhető el a tálca, ezért ezek a beállítások "
                              "most nem használhatók."))
        g.addStretch(1)
        tabs.addTab(general, "Általános")

        self.tray_cb.setChecked(settings.value("general/tray_icon", False, type=bool))
        self.close_cb.setChecked(settings.value("general/close_to_tray", False, type=bool))
        # a „Bezárás a tálcára” csak akkor kapcsolható, ha van tálcaikon
        self.tray_cb.setEnabled(tray_available)
        self.close_cb.setEnabled(tray_available and self.tray_cb.isChecked())
        self.tray_cb.toggled.connect(
            lambda on: self.close_cb.setEnabled(tray_available and on))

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
        # a világos téma még nincs kész: látszik, de nem választható
        self.light_rb.setEnabled(False)
        a.addWidget(_hint("A világos téma később érkezik.", 24))
        theme = settings.value("appearance/theme", "dark")
        self.dark_rb.setChecked(theme != "light")
        self.light_rb.setChecked(False)
        a.addStretch(1)
        tabs.addTab(look, "Megjelenés")

        # ---------- gombok ----------
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("OK")
        buttons.button(QDialogButtonBox.Cancel).setText("Mégse")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 12)
        lay.setSpacing(12)
        lay.addWidget(tabs, 1)
        lay.addWidget(buttons, 0, Qt.AlignRight)

    def accept(self) -> None:
        s = self._settings
        s.setValue("general/tray_icon", self.tray_cb.isChecked())
        s.setValue("general/close_to_tray", self.close_cb.isChecked())
        s.setValue("appearance/theme", "light" if self.light_rb.isChecked() else "dark")
        super().accept()
