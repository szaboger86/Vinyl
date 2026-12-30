"""Beállítások → Hibaelhárítás: Claude-fiók a hibakeresőhöz (nem kötelező).

A Vinyl nem tárol belépést: a gépen lévő Claude Code (`claude`) a saját bejelentkezésével fut,
a Claude-előfizetés keretéből (library/claude_account.py). Itt látszik az állapota, innen lehet
telepíteni, bejelentkezni és kijelentkezni.
"""

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

from library import claude_account
from ui.claude_setup import ClaudeSetupDialog


def _title(text: str) -> QLabel:
    label = QLabel(text)
    label.setStyleSheet("font-weight: 600;")
    return label


def _text(html: str, dim: bool = False) -> QLabel:
    label = QLabel(html)
    label.setTextFormat(Qt.RichText)
    label.setWordWrap(True)
    label.setOpenExternalLinks(True)
    if dim:
        label.setObjectName("dim")
    return label


class TroubleshootSettingsPanel(QWidget):
    _checked = Signal(object)  # a háttérszálból: claude_account.Status

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.status: claude_account.Status | None = None

        lay.addWidget(_title("Claude-fiók"))
        self.status_lbl = _text("Ellenőrzés…")
        self.status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.status_lbl)
        self.path_lbl = _text("", dim=True)
        self.path_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.path_lbl)
        row = QHBoxLayout()
        self.setup_btn = QPushButton("Bejelentkezés…")
        self.setup_btn.clicked.connect(self._setup)
        row.addWidget(self.setup_btn)
        self.logout_btn = QPushButton("Kijelentkezés")
        self.logout_btn.clicked.connect(self._logout)
        row.addWidget(self.logout_btn)
        recheck = QPushButton("Újraellenőrzés")
        recheck.setToolTip("Ha közben a terminálban jelentkeztél be vagy ki")
        recheck.clicked.connect(self.refresh)
        row.addWidget(recheck)
        row.addStretch(1)
        lay.addLayout(row)
        for w in (self.setup_btn, self.logout_btn):
            w.setEnabled(False)

        lay.addSpacing(16)
        lay.addWidget(_title("Mire jó"))
        lay.addWidget(_text(
            "Ha a hang nem úgy szól, ahogy kellene, és a „Miért nem szól?” panel sem ad megoldást, "
            "a Claude átnézi a gép hangbeállításait (PipeWire, ALSA, HDMI, a Vinyl beállításai és "
            "naplója), megmondja, mi a gond, és javítást javasol. Olyan hibákra is, amelyekre a "
            "Vinylben nincs előre megírt megoldás, például egy másik laptopon."))

        lay.addSpacing(10)
        lay.addWidget(_title("Előnyök"))
        lay.addWidget(_text(
            "• Ismeretlen, gépfüggő hibákra is talál magyarázatot és megoldást.<br>"
            "• A javítást kérésre el is végzi; minden lépést előbb megmutat, és csak a "
            "jóváhagyásod után futtatja.<br>"
            "• Nincs külön díj: a Claude-előfizetésed keretéből fut. A Vinyl nem tárol jelszót "
            "vagy kulcsot."))

        lay.addSpacing(10)
        lay.addWidget(_title("Hátrányok, tudnivalók"))
        lay.addWidget(_text(
            "• Internet kell, és a vizsgálat adatai (eszköznevek, hangbeállítások, naplórészletek) "
            "a Claude-hoz kerülnek. Személyes fájlokat nem küld.<br>"
            "• Egy hibakeresés fogyasztja az előfizetés keretét (egy nagyobb kérdésnyit).<br>"
            "• Az MI tévedhet: a javasolt parancsot olvasd el, mielőtt jóváhagyod. A rendszer "
            "szintű javításokhoz (csomag telepítése, /etc alatti beállítás) a rendszer saját "
            "jelszókérője jön fel; enélkül semmi sem fut rendszergazdaként."))

        lay.addSpacing(10)
        lay.addWidget(_title("Mi kell hozzá"))
        lay.addWidget(_text(
            "• <b>Claude-előfizetés</b> (Pro vagy Max) – "
            "<a href='https://claude.ai/upgrade'>claude.ai</a>.<br>"
            "• <b>Claude Code</b> ezen a gépen. Ha nincs, a „Telepítés és bejelentkezés…” gomb "
            "telepíti: a hivatalos telepítő, rendszergazdai jog nélkül (<tt>~/.local/bin/claude</tt>).<br>"
            "• <b>Egy bejelentkezés</b>: megnyílik a böngésző, ott jóváhagyod; ha kódot mutat, az "
            "ablakba beilleszted. A kijelentkezés csak a Claude Code-ból jelentkezik ki ezen a "
            "gépen, a claude.ai a böngészőben bejelentkezve marad.<br><br>"
            "Nem kötelező: a Vinyl Claude nélkül is teljesen működik.", dim=False))
        lay.addStretch(1)

        self._checked.connect(self._show)
        self.refresh()

    def refresh(self) -> None:
        self.status_lbl.setText("Ellenőrzés…")

        def work() -> None:
            status = claude_account.check()
            try:
                self._checked.emit(status)
            except RuntimeError:
                pass  # közben bezárták az ablakot

        threading.Thread(target=work, daemon=True).start()

    def _show(self, status: claude_account.Status) -> None:
        self.status = status
        color = "#4caf50" if status.ready else "#e0a030"
        self.status_lbl.setText(f"<span style='color:{color}'>●</span>&nbsp; {status.summary()}")
        self.path_lbl.setText(f"{status.command} · Claude Code {status.version}".strip(" ·")
                              if status.installed else "")
        self.path_lbl.setVisible(status.installed)
        self.setup_btn.setText("Telepítés és bejelentkezés…" if not status.installed else
                               "Újra bejelentkezés…" if status.logged_in else "Bejelentkezés…")
        self.setup_btn.setEnabled(True)
        self.logout_btn.setEnabled(status.installed and status.logged_in)

    def _setup(self) -> None:
        ClaudeSetupDialog(self).exec()
        self.refresh()

    def _logout(self) -> None:
        if self.status is None or not self.status.command:
            return
        if QMessageBox.question(
                self, "Kijelentkezés",
                "Kijelentkezel a Claude Code-ból ezen a gépen?\n\nUtána a Claude-os hibakereső nem "
                "működik, amíg újra be nem jelentkezel. Más programok (pl. a PyStudio Mini) is "
                "ezt a belépést használják. A claude.ai a böngészőben bejelentkezve marad.") \
                != QMessageBox.Yes:
            return
        claude_account.logout(self.status.command)
        self.refresh()
