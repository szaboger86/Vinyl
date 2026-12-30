"""Médiainfó ablak: minden, ami a kiválasztott számból kiderül (library/mediainfo.py).

Az adatokat háttérszálon gyűjti (az ffprobe a hálózati fájloknál lassabb), közben „Beolvasás…”
látszik. A „Másolás” gomb a teljes leírást szövegként a vágólapra teszi.
"""

import os
import threading
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from library import mediainfo
from ui import style


class MediaInfoDialog(QDialog):
    _ready = Signal(object)  # a háttérszálból: a szakaszok listája

    def __init__(self, path: str, soundfont: str = "", parent=None) -> None:
        super().__init__(parent)
        self.path = path
        self.sections: list = []
        self.setWindowTitle(f"Médiainfó – {os.path.basename(path)}")
        self.resize(640, 680)
        self.setAttribute(Qt.WA_DeleteOnClose)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("page")
        scroll.setWidget(page)
        self.body = QVBoxLayout(page)
        self.body.setContentsMargins(20, 16, 20, 16)
        self.body.setSpacing(4)
        title = QLabel(os.path.basename(path))
        title.setWordWrap(True)
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(title)
        self.content = QLabel("Beolvasás…")
        self.content.setObjectName("dim")
        self.content.setTextFormat(Qt.RichText)
        self.content.setWordWrap(True)
        self.content.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.body.addWidget(self.content)
        self.body.addStretch(1)

        buttons = QDialogButtonBox()
        self.copy_btn = buttons.addButton("Másolás", QDialogButtonBox.ActionRole)
        self.copy_btn.setToolTip("A teljes leírás szövegként a vágólapra")
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self._copy)
        close = buttons.addButton("Bezárás", QDialogButtonBox.RejectRole)
        close.clicked.connect(self.close)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 10)
        lay.addWidget(scroll, 1)
        btn_row = QVBoxLayout()
        btn_row.setContentsMargins(14, 0, 14, 0)
        btn_row.addWidget(buttons)
        lay.addLayout(btn_row)

        self._ready.connect(self._show)
        threading.Thread(target=self._collect, args=(soundfont,), daemon=True).start()

    def _collect(self, soundfont: str) -> None:
        try:
            sections = mediainfo.describe(self.path, soundfont)
        except Exception as exc:  # egy váratlan fájl se döntse le a programot
            sections = [mediainfo.Section("Hiba", [("Nem olvasható", str(exc))])]
        try:
            self._ready.emit(sections)
        except RuntimeError:
            pass  # közben bezárták az ablakot

    def _show(self, sections: list) -> None:
        self.sections = sections
        parts = []
        for sec in sections:
            rows = "".join(
                f"<tr><td width='38%' style='padding:3px 14px 3px 0; color:{style.TEXT1}; vertical-align:top'>"
                f"{escape(k)}</td><td style='padding:3px 0'>{escape(v)}</td></tr>" for k, v in sec.rows)
            parts.append(f"<p style='font-weight:600; margin-top:14px; margin-bottom:4px; color:{style.ACCENT}'>"
                         f"{escape(sec.title)}</p><table width='100%' cellspacing='0'>{rows}</table>")
        self.content.setObjectName("")  # a „Beolvasás…” halvány stílusa ne maradjon rajta
        self.content.style().unpolish(self.content)
        self.content.style().polish(self.content)
        self.content.setText("".join(parts))
        self.copy_btn.setEnabled(True)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(mediainfo.as_text(self.path, self.sections))
        self.copy_btn.setText("Másolva ✓")
