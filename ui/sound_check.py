"""„Miért nem szól?” panel: mi a baj, mi halkít és mennyit, mi megy ki, és ki fogja a HDMI-kimenetet.

Amíg nyitva van, magától frissül. A rendszer lekérdezése háttérszálon fut, hogy a felület ne akadjon.
"""

import logging
import threading
from html import escape

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from player.diagnose import Report, analyze, format_db, system_snapshot
from ui import style

LOG = logging.getLogger("vinyl.soundcheck")
REFRESH_MS = 1500
MARKS = {"ok": ("✓", "#2e9d5b"), "warn": ("!", "#c97d12"), "bad": ("✕", "#d14343")}


class SoundCheckWindow(QDialog):
    _snapshot_ready = Signal(object)  # a háttérszálból a főszálra; None = nem sikerült
    troubleshoot_requested = Signal()  # „Hibakereső (Claude)…”: ha ez a panel nem segített

    def __init__(self, facts, parent=None) -> None:
        """facts() → (lejátszó, soundbar, az mpv eszközlistája); a főszálon hívjuk."""
        super().__init__(parent)
        self._facts = facts
        self._busy = False
        self._logged = ""
        self.setWindowTitle("Miért nem szól?")
        self.resize(560, 620)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(14, 6, 14, 10)
        hint = QLabel("Nem segített?")
        hint.setObjectName("dim")
        bottom.addWidget(hint)
        claude_btn = QPushButton("Hibakereső (Claude)…")
        claude_btn.setToolTip("A Claude végignézi a gépet, megnevezi az okot, és kérésre kijavítja")
        claude_btn.clicked.connect(self.troubleshoot_requested)
        bottom.addWidget(claude_btn)
        bottom.addStretch(1)
        outer.addLayout(bottom)
        page = QWidget()
        page.setObjectName("page")
        scroll.setWidget(page)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(6)

        self.verdict = self._label()
        self.verdict.setText("Ellenőrzés…")
        lay.addWidget(self.verdict)
        self.sections: dict[str, tuple[QLabel, QLabel]] = {}
        for key, title in (("notes", "Még ezekre figyelj"), ("gains", "Mi halkít, és mennyit"),
                           ("output", "Mi megy ki"), ("holders", "Ki használja a HDMI-kimenetet")):
            head = QLabel(title)
            head.setStyleSheet("font-weight: 600; margin-top: 14px;")
            body = self._label()
            lay.addWidget(head)
            lay.addWidget(body)
            self.sections[key] = (head, body)
            head.hide()
            body.hide()
        lay.addStretch(1)

        self._snapshot_ready.connect(self._show_snapshot)
        self._timer = QTimer(self)
        self._timer.setInterval(REFRESH_MS)
        self._timer.timeout.connect(self.refresh)

    @staticmethod
    def _label() -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return label

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()
        self._timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        if self._busy:
            return
        devices = self._facts()[2]
        self._busy = True
        threading.Thread(target=self._collect, args=(devices,), daemon=True).start()

    def _collect(self, devices: list[dict]) -> None:
        try:
            snapshot = system_snapshot(devices)
        except Exception:  # a panel hibája ne maradjon rejtve, de a programot se zavarja
            LOG.exception("A hangrendszer állapota nem olvasható le")
            snapshot = None
        try:
            self._snapshot_ready.emit(snapshot)
        except RuntimeError:
            pass  # közben kilépett a program

    def _show_snapshot(self, snapshot: dict | None) -> None:
        self._busy = False
        if not self.isVisible():
            return
        if snapshot is None:
            self.verdict.setText("A hangrendszer állapota nem olvasható le (részletek a naplóban).")
            return
        self.show_report(analyze(*self._facts()[:2], snapshot, self._facts()[2]))

    # ---------- megjelenítés ----------
    def show_report(self, r: Report) -> None:
        mark, color = MARKS[r.kind]
        if r.headline != self._logged:
            self._logged = r.headline
            LOG.info("Miért nem szól: %s %s", r.headline, r.advice)
        advice = f"<br><span style='color:{style.TEXT1}'>{escape(r.advice).replace(chr(10), '<br>')}</span>" if r.advice else ""
        self._set(self.verdict, f"<table><tr><td style='color:{color}; font-size:20px; font-weight:700;"
                  f" padding-right:12px'>{mark}</td><td><span style='font-size:15px; font-weight:600'>"
                  f"{escape(r.headline)}</span>{advice}</td></tr></table>")
        self._section("notes", "<br>".join("• " + escape(n) for n in r.notes))
        rows = []
        cuts = [db for _l, _s, db in r.gains if db is not None and db < -0.05]
        for label, state, db in r.gains:
            strongest = bool(cuts) and db == min(cuts)
            rows.append(self._row(label, state, format_db(db), style.ACCENT if strongest else ""))
        if r.total_db is not None:
            rows.append(self._row("Összesen", "", format_db(r.total_db), bold=True))
        self._section("gains", self._table(rows))
        self._section("output", self._table([self._row(a, b) for a, b in r.output]))
        self._section("holders", self._table([self._row(a, b) for a, b in r.holders]))

    @staticmethod
    def _row(label: str, value: str, extra: str = "", color: str = "", bold: bool = False) -> str:
        css = (f"color:{color};" if color else "") + ("font-weight:600;" if bold else "")
        cells = f"<td width='45%' style='padding:3px 12px 3px 0; {css or f'color:{style.TEXT1}'}'>{escape(label)}</td>"
        cells += f"<td style='padding:3px 12px 3px 0; {css}'>{escape(value)}</td>"
        if extra:
            cells += f"<td align='right' style='padding:3px 0; white-space:nowrap; {css}'>{escape(extra)}</td>"
        return f"<tr>{cells}</tr>"

    @staticmethod
    def _table(rows: list[str]) -> str:
        return f"<table width='100%' cellspacing='0'>{''.join(rows)}</table>" if rows else ""

    def _section(self, key: str, html: str) -> None:
        head, body = self.sections[key]
        head.setVisible(bool(html))
        body.setVisible(bool(html))
        self._set(body, html)

    @staticmethod
    def _set(label: QLabel, html: str) -> None:
        if label.text() != html:  # változatlanul hagyva a szövegkijelölés is megmarad
            label.setText(html)
