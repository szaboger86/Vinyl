"""Beállítások → Zenetár → NAS: a NAS kiválasztása (tallózással), és a kapcsolat ellenőrzése.

A felhasználó a Tallózás ablakban választja ki az eszközt, a megosztást és a zenemappát; a
csatolást, az útvonalakat és az IP-tartalékot a program intézi. Az Ellenőrzés végignézi, hogy a
rendszer eléri-e a NAS-t; a javítható hibákat (hiányzó csomag, ufw-szabály) a „Javítás…” gomb
rendezi el – előbb megmutatja a parancsokat, és csak jóváhagyás után futtatja őket (pkexec).

Az értékek az OK gombra mentődnek (values()); az ellenőrzés a még el nem mentett választással fut.
"""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library import nas
from ui import style

PATH_ROLE = Qt.UserRole
LOADED_ROLE = Qt.UserRole + 1


def _dim(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("dim")
    label.setWordWrap(True)
    return label


def _sep() -> QFrame:
    line = QFrame()
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


class _Threads:
    """A háttérszálak tárolása, amíg futnak (különben a Python idő előtt eldobná őket)."""

    def __init__(self) -> None:
        self._running: set = set()

    def start(self, fn, args: tuple, done) -> None:
        call = nas.Call(fn, *args)
        call.done.connect(done)
        call.finished.connect(lambda c=call: self._running.discard(c))
        self._running.add(call)
        call.start()

    def wait(self) -> None:
        for call in list(self._running):
            call.wait()

    @property
    def busy(self) -> bool:
        return bool(self._running)


class NasBrowseDialog(QDialog):
    """Eszköz → megosztás → mappa: a NAS zenemappájának kiválasztása a hálózaton."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("NAS tallózása")
        self.resize(820, 480)
        self._threads = _Threads()
        self.device: nas.Device | None = None
        self.share = ""
        self._share_dir = ""

        def column(title: str, widget: QWidget, extra: QWidget | None = None) -> QVBoxLayout:
            col = QVBoxLayout()
            head = QHBoxLayout()
            label = QLabel(title)
            label.setObjectName("sectionTitle")
            head.addWidget(label)
            head.addStretch(1)
            if extra is not None:
                head.addWidget(extra)
            col.addLayout(head)
            col.addWidget(widget, 1)
            return col

        self.devices = QListWidget()
        self.devices.currentItemChanged.connect(self._device_chosen)
        self.refresh_btn = QPushButton("Keresés újra")
        self.refresh_btn.clicked.connect(self._discover)
        self.shares = QListWidget()
        self.shares.currentItemChanged.connect(self._share_chosen)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemExpanded.connect(self._load_children)
        self.tree.currentItemChanged.connect(lambda *_a: self._update_result())

        cols = QHBoxLayout()
        cols.setSpacing(12)
        cols.addLayout(column("ESZKÖZÖK", self.devices, self.refresh_btn), 3)
        cols.addLayout(column("MEGOSZTÁSOK", self.shares), 2)
        cols.addLayout(column("ZENEMAPPA", self.tree), 4)

        self.status = _dim()
        self.result = QLabel()
        self.result.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.warning = QLabel()
        self.warning.setWordWrap(True)
        self.buttons = QDialogButtonBox()
        self.ok_btn = self.buttons.addButton("Kiválasztás", QDialogButtonBox.AcceptRole)
        self.buttons.addButton("Mégse", QDialogButtonBox.RejectRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(_dim("Válaszd ki a NAS-t, a megosztást, majd azt a mappát, amelyben a zenék "
                           "vannak. A program ennél feljebb nem enged lépni a NAS fülön.\n"
                           f"Példa (a jelenlegi működő beállítás): {nas.EXAMPLE_LOCATION}"))
        lay.addLayout(cols, 1)
        lay.addWidget(self.status)
        lay.addWidget(self.result)
        lay.addWidget(self.warning)
        lay.addWidget(self.buttons)
        self._update_result()
        self._discover()

    # ---------- lépések ----------
    def _discover(self) -> None:
        self.devices.clear()
        self.shares.clear()
        self.tree.clear()
        self.refresh_btn.setEnabled(False)
        self.status.setText("Eszközök keresése a hálózaton…")
        self._threads.start(nas.discover_devices, (), self._devices_found)

    def _devices_found(self, devices: list) -> None:
        self.refresh_btn.setEnabled(True)
        self.status.setText(f"{len(devices)} eszköz található." if devices else
                            "Nem található eszköz. Futtasd az Ellenőrzést a NAS beállításainál.")
        for d in devices:
            it = QListWidgetItem(f"{d.name}\n{d.host} · {d.ip}")
            it.setData(PATH_ROLE, d)
            it.setIcon(self.style().standardIcon(QStyle.SP_DriveNetIcon))
            self.devices.addItem(it)
        if len(devices) == 1:
            self.devices.setCurrentRow(0)

    def _device_chosen(self, item, _prev) -> None:
        self.shares.clear()
        self.tree.clear()
        self.share = self._share_dir = ""
        self.device = item.data(PATH_ROLE) if item else None
        self._update_result()
        if self.device:
            self.status.setText(f"Megosztások lekérdezése: {self.device.host}…")
            self._threads.start(nas.list_shares, (self.device.host,),
                                lambda shares, d=self.device: self._shares_found(d, shares))

    def _shares_found(self, device, shares: list) -> None:
        if device is not self.device:
            return
        self.status.setText("Válassz megosztást." if shares else "Nem található megosztás.")
        for name in shares:
            it = QListWidgetItem(self.style().standardIcon(QStyle.SP_DirIcon), name)
            self.shares.addItem(it)

    def _share_chosen(self, item, _prev) -> None:
        self.tree.clear()
        self._share_dir = ""
        self.share = item.text() if item else ""
        self._update_result()
        if self.device and self.share:
            self.status.setText(f"Csatolás: smb://{self.device.host}/{self.share}…")
            self._threads.start(nas.mount, (self.device.host, self.share, "", self.device.ip),
                                lambda r, s=self.share: self._mounted(s, r))

    def _mounted(self, share: str, result) -> None:
        if share != self.share:
            return
        if not result.path:
            self.status.setText(result.error)
            return
        self.status.setText("Válaszd ki a zenemappát (kinyitható mappák).")
        self._share_dir = result.path
        top = self._make_item(self.tree, result.path, share)
        top.setExpanded(True)
        self.tree.setCurrentItem(top)

    def _make_item(self, parent, path: str, label: str | None = None) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent)
        item.setText(0, label or os.path.basename(path))
        item.setIcon(0, self.style().standardIcon(QStyle.SP_DirIcon))
        item.setData(0, PATH_ROLE, path)
        item.setData(0, LOADED_ROLE, False)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        return item

    def _load_children(self, item: QTreeWidgetItem) -> None:
        if item.data(0, LOADED_ROLE):
            return
        item.setData(0, LOADED_ROLE, True)
        dirs, _files = nas.list_dir(item.data(0, PATH_ROLE))
        for d in dirs:
            self._make_item(item, d)
        item.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicatorWhenChildless)

    # ---------- eredmény ----------
    @property
    def root(self) -> str:
        """A kiválasztott zenemappa a megosztáson belül („Multimédia1/Audió”)."""
        item = self.tree.currentItem()
        if not item or not self._share_dir:
            return ""
        rel = os.path.relpath(item.data(0, PATH_ROLE), self._share_dir)
        return "" if rel == "." else rel

    def _update_result(self) -> None:
        ready = bool(self.device and self.share and self._share_dir and self.tree.currentItem())
        self.ok_btn.setEnabled(ready)
        self.warning.setText("")
        if ready:
            self.result.setText(f"Kiválasztva:  smb://{self.device.host}/{self.share}/{self.root}")
            missing = nas.missing_tab_folders(self.tree.currentItem().data(0, PATH_ROLE))
            if missing:  # pl. véletlenül egy almappát (…/MP3) választott
                self.warning.setStyleSheet(f"color: {style.MISSING};")
                self.warning.setText("⚠ Ebben a mappában nincs: " + ", ".join(f"„{m}”" for m in missing)
                                     + " – az ilyen alfülek üresek lesznek. Biztosan ez a zenemappa?")
        else:
            self.result.setText("")

    def done(self, code: int) -> None:  # noqa: D401 – bezáráskor a háttérszálakat megvárjuk
        self._threads.wait()
        super().done(code)


class NasSettingsPanel(QWidget):
    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self._settings = settings
        self._threads = _Threads()
        self.host = settings.value("nas/host", nas.DEFAULT_HOST)
        self.share = settings.value("nas/share", nas.DEFAULT_SHARE)
        self.root = settings.value("nas/root", nas.DEFAULT_ROOT)
        self.last_ip = settings.value("nas/last_ip", "")
        self._checks: list = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 8, 4, 4)
        lay.setSpacing(8)
        title = QLabel("Hálózati zenetár (NAS)")
        title.setStyleSheet("font-weight: 600;")
        lay.addWidget(title)
        lay.addWidget(_dim("A NAS fül innen tudja, honnan töltse a zenéket. A csatolást a program "
                           "végzi (gio mount), rendszerindítást nem érint; a NAS-on semmit nem módosít."))

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        self.host_val, self.share_val, self.root_val = QLabel(), QLabel(), QLabel()
        for row, (name, value) in enumerate((("Eszköz:", self.host_val), ("Megosztás:", self.share_val),
                                             ("Zenemappa:", self.root_val))):
            grid.addWidget(_dim(name), row, 0)
            value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            grid.addWidget(value, row, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        lay.addWidget(_dim(
            f"Példa, a jelenlegi működő beállítás:  {nas.EXAMPLE_LOCATION}\n"
            "A zenemappa az a mappa, amelyben a „DTS 6 ch (MKA)”, „Mesejátékok”, „MP3”, „FLAC” … "
            "almappák vannak – ne valamelyik almappa (pl. …/MP3), különben az alfülek üresek lesznek."))

        row = QHBoxLayout()
        self.browse_btn = QPushButton("Tallózás…")
        self.browse_btn.clicked.connect(self._browse)
        self.check_btn = QPushButton("Ellenőrzés")
        self.check_btn.clicked.connect(self._check)
        row.addWidget(self.browse_btn)
        row.addWidget(self.check_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_sep())

        self.results = QLabel()
        self.results.setTextFormat(Qt.RichText)
        self.results.setWordWrap(True)
        self.results.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.results)
        self.fix_btn = QPushButton("Javítás…")
        self.fix_btn.clicked.connect(self._fix)
        self.fix_btn.hide()
        lay.addWidget(self.fix_btn, 0, Qt.AlignLeft)
        lay.addStretch(1)
        self._show_values()

    # ---------- értékek ----------
    def _show_values(self) -> None:
        ip = f"   ({self.last_ip})" if self.last_ip else ""
        self.host_val.setText((self.host or "– nincs kiválasztva –") + ip)
        self.share_val.setText(self.share or "–")
        self.root_val.setText(self.root or "(a megosztás gyökere)")

    def values(self) -> dict:
        return {"nas/host": self.host, "nas/share": self.share, "nas/root": self.root,
                "nas/last_ip": self.last_ip}

    def _browse(self) -> None:
        dialog = NasBrowseDialog(self)
        if dialog.exec() and dialog.device:
            self.host, self.last_ip = dialog.device.host, dialog.device.ip
            self.share, self.root = dialog.share, dialog.root
            self._show_values()
            self.results.setText("")
            self.fix_btn.hide()

    # ---------- ellenőrzés, javítás ----------
    def _check(self) -> None:
        self.check_btn.setEnabled(False)
        self.fix_btn.hide()
        self.results.setText("Ellenőrzés folyamatban…")
        self._threads.start(nas.run_checks, (self.host, self.share, self.root, self.last_ip),
                            self._checked)

    def _checked(self, checks: list) -> None:
        self.check_btn.setEnabled(True)
        self._checks = checks
        lines = []
        for c in checks:
            mark = (f"<span style='color:{style.FORMAT_COLORS['FLAC']}'>✓</span>" if c.ok else
                    f"<span style='color:{style.MISSING}'>✗</span>")
            detail = c.detail.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>")
            lines.append(f"{mark}&nbsp; <b>{c.title}</b> — <span style='color:{style.TEXT1}'>{detail}</span>")
        if all(c.ok for c in checks):
            lines.append("<br>Minden rendben: a NAS elérhető.")
        self.results.setText("<br>".join(lines))
        self.fix_btn.setVisible(any(c.fix and not c.ok for c in checks))

    def _fix(self) -> None:
        script = nas.fix_script(self._checks)
        if not script:
            return
        box = QMessageBox(QMessageBox.Question, "Javítás",
                          "A javításhoz ezeket a parancsokat futtatom rendszergazdaként "
                          "(a rendszer jelszót kér):\n\n" + script, QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText("Futtatás")
        box.button(QMessageBox.Cancel).setText("Mégse")
        if box.exec() != QMessageBox.Yes:
            return
        self.fix_btn.setEnabled(False)
        self.results.setText("Javítás folyamatban…")
        self._threads.start(nas.run_fix, (script,), self._fixed)

    def _fixed(self, result: tuple) -> None:
        ok, message = result
        self.fix_btn.setEnabled(True)
        if not ok:
            QMessageBox.warning(self, "Javítás", f"A javítás nem sikerült.\n\n{message}")
        self._check()  # az eredmény újraellenőrzése

    def shutdown(self) -> None:
        """A dialógus bezárásakor: a futó ellenőrzést megvárjuk."""
        self._threads.wait()
