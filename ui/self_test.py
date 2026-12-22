"""Önellenőrzés: a program tesztjeinek futtatása saját ablakban (Eszközök menü).

A tesztek külön folyamatban, ideiglenes mappákkal futnak, ezért a szóló zenéhez, a beállításokhoz
és a zenetárhoz nem nyúlnak. Az eredményt a tests/run.py soronként, JSON-ban küldi.
"""

import json
import logging
import sys
from pathlib import Path

from PySide6.QtCore import QProcess, QProcessEnvironment, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

LOG = logging.getLogger("vinyl.selftest")
ROOT = Path(__file__).resolve().parent.parent
TIME_LIMIT = 60_000  # ms: ennyi után a beragadt futást leállítjuk
MARK_SIZE = 22
OK_COLOR, BAD_COLOR = "#2e9d5b", "#d14343"


def self_test_available() -> bool:
    return (ROOT / "tests" / "run.py").is_file()


class SelfTestWindow(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Önellenőrzés")
        self.resize(560, 620)
        self._proc: QProcess | None = None
        self._buffer = b""
        self._stderr = b""
        self._total = self._passed = self._failed = 0
        self._first_bad: QListWidgetItem | None = None
        self._done = self._timed_out = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        self.summary = QLabel()
        self.summary.setStyleSheet("font-size: 15px; font-weight: 600;")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        hint = QLabel("A program működését ellenőrzi, soundbar és hang nélkül. A lejátszást, a "
                      "beállításokat és a zenetárat nem érinti.")
        hint.setObjectName("dim")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        lay.addWidget(self.progress)
        self.list = QListWidget()
        self.list.setIconSize(QSize(MARK_SIZE, MARK_SIZE))
        self._marks = {True: self._mark("✓", OK_COLOR), False: self._mark("✕", BAD_COLOR)}
        lay.addWidget(self.list, 1)
        self.details = QPlainTextEdit()  # csak hiba esetén látszik; másolható
        self.details.setReadOnly(True)
        self.details.setFixedHeight(180)
        lay.addWidget(self.details)
        row = QHBoxLayout()
        row.addStretch(1)
        self.again_btn = QPushButton("Újra")
        self.again_btn.clicked.connect(self.start)
        close_btn = QPushButton("Bezárás")
        close_btn.clicked.connect(self.close)
        row.addWidget(self.again_btn)
        row.addWidget(close_btn)
        lay.addLayout(row)

        self._limit = QTimer(self)
        self._limit.setSingleShot(True)
        self._limit.setInterval(TIME_LIMIT)
        self._limit.timeout.connect(self._too_long)

    def _mark(self, char: str, color: str) -> QIcon:
        """Színes jel a sor elejére; a sor szövege semleges színű marad."""
        ratio = self.devicePixelRatioF()
        pix = QPixmap(QSize(MARK_SIZE, MARK_SIZE) * ratio)
        pix.setDevicePixelRatio(ratio)
        pix.fill(Qt.transparent)
        p = QPainter(pix)
        font = self.font()
        font.setPixelSize(MARK_SIZE - 4)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QRect(0, 0, MARK_SIZE, MARK_SIZE), Qt.AlignCenter, char)
        p.end()
        return QIcon(pix)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not event.spontaneous():
            self.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if not event.spontaneous():
            self._stop()

    # ---------- futtatás ----------
    def start(self) -> None:
        self._stop()
        self.list.clear()
        self.details.clear()
        self.details.hide()
        self._buffer = self._stderr = b""
        self._total = self._passed = self._failed = 0
        self._first_bad = None
        self._done = self._timed_out = False
        self.progress.setRange(0, 0)
        self.summary.setText("Ellenőrzés…")
        self.again_btn.setEnabled(False)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONDONTWRITEBYTECODE", "1")  # telepítve a mappa nem írható
        proc = QProcess(self)
        proc.setProcessEnvironment(env)
        proc.setWorkingDirectory(str(ROOT))
        proc.readyReadStandardOutput.connect(self._read)
        proc.readyReadStandardError.connect(self._read_errors)
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(self._not_started)
        self._proc = proc
        self._limit.start()
        proc.start(sys.executable, ["-m", "tests.run"])

    def _stop(self) -> None:
        self._limit.stop()
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.blockSignals(True)
            proc.kill()
            proc.waitForFinished(1000)
            proc.deleteLater()

    def _too_long(self) -> None:
        self._timed_out = True
        if self._proc is not None:
            self._proc.kill()

    def _not_started(self, error) -> None:
        if error == QProcess.FailedToStart:
            self._finished()

    def _read_errors(self) -> None:
        if self._proc is not None:
            self._stderr += bytes(self._proc.readAllStandardError())

    def _read(self) -> None:
        if self._proc is None:
            return
        self._buffer += bytes(self._proc.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            try:
                data = json.loads(line)
            except ValueError:
                continue  # nem a tesztfuttató sora
            if "total" in data:
                self._total = data["total"]
                self.progress.setRange(0, max(1, self._total))
            elif "done" in data:
                self._done = True
            elif "test" in data:
                self._add_result(data)

    def _add_result(self, data: dict) -> None:
        ok = data["ok"]
        name = data["test"].rpartition(".")[2]  # a függvény neve; alatta, hogy mit ellenőriz
        item = QListWidgetItem(self._marks[ok], name + (f"\n{data['name']}" if data["name"] else ""))
        item.setToolTip(data["test"])
        item.setFlags(Qt.ItemIsEnabled)
        if ok:
            self._passed += 1
        else:
            self._failed += 1
            self._first_bad = self._first_bad or item
            self.details.appendPlainText(f"{data['test']}\n{data['error']}")
            self.details.show()
        self.list.addItem(item)
        self.list.scrollToBottom()
        self.progress.setValue(self._passed + self._failed)

    def _finished(self, *_args) -> None:
        if self._proc is None:
            return
        self._read()
        self._read_errors()
        self._stop()
        self.again_btn.setEnabled(True)
        self.progress.setRange(0, max(1, self._total))
        self.progress.setValue(self._passed + self._failed)
        if not self._done:
            text = ("Az ellenőrzés túl sokáig tartott, leállítottam." if self._timed_out
                    else "Az ellenőrzés nem futott végig.")
            self.details.appendPlainText(self._stderr.decode(errors="replace")[-4000:])
            self.details.show()
        elif self._failed:
            text = f"✕ {self._failed} hiba a(z) {self._total} ellenőrzésből."
        else:
            text = f"✓ Minden rendben: {self._passed} ellenőrzés sikeres."
        if self._first_bad is not None:  # a hiba látsszon, ne kelljen megkeresni
            self.list.scrollToItem(self._first_bad, QListWidget.PositionAtCenter)
        good = self._done and not self._failed
        self.summary.setText(f"<span style='color:{OK_COLOR if good else BAD_COLOR}'>{text}</span>")
        LOG.log(logging.INFO if good else logging.WARNING, "Önellenőrzés: %s", text)
