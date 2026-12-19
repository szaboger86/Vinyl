"""Vinyl"""

import sys

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app_version import APP_NAME
from ui import style


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    # a mentett téma az ablak felépítése előtt érvényesüljön, hogy ne villanjon át
    style.apply_theme(QSettings("Vinyl", "Vinyl").value("appearance/theme", "dark"))
    app.setPalette(style.make_palette())
    app.setStyleSheet(style.STYLESHEET)

    from ui.main_window import MainWindow  # a stílus beállítása után: a színeket induláskor olvassa

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
