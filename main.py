"""Vinyl"""

import sys

from PySide6.QtWidgets import QApplication

from app_version import APP_NAME
from ui.main_window import MainWindow
from ui.style import STYLESHEET


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLESHEET)
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
