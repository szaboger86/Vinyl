"""A Súgó → Névjegy ablak."""

import platform

from PySide6 import __version__ as PYSIDE_VERSION
from PySide6.QtCore import Qt, qVersion
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from app_version import APP_CHANNEL, APP_NAME, APP_VERSION
from ui.icons import app_icon


class AboutDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Névjegy – {APP_NAME}")
        self.setWindowIcon(app_icon())
        lay = QVBoxLayout(self)
        lay.setContentsMargins(32, 26, 32, 18)
        lay.setSpacing(6)

        icon = QLabel()
        icon.setPixmap(app_icon().pixmap(96, 96))
        icon.setAlignment(Qt.AlignHCenter)
        lay.addWidget(icon)

        name = QLabel(APP_NAME)
        name.setAlignment(Qt.AlignHCenter)
        name.setStyleSheet("font-size: 24px; font-weight: 700;")
        lay.addWidget(name)

        version = QLabel(f"{APP_VERSION} · {APP_CHANNEL}")
        version.setAlignment(Qt.AlignHCenter)
        lay.addWidget(version)

        desc = QLabel("Saját fejlesztésű zenelejátszó és zenetár-kezelő Linuxra.")
        desc.setAlignment(Qt.AlignHCenter)
        desc.setWordWrap(True)
        lay.addWidget(desc)

        tech = QLabel(
            f"Python {platform.python_version()} · Qt {qVersion()} · PySide6 {PYSIDE_VERSION}"
        )
        tech.setObjectName("dim")
        tech.setAlignment(Qt.AlignHCenter)
        lay.addWidget(tech)

        lay.addSpacing(10)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.button(QDialogButtonBox.Close).setText("Bezárás")
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)