"""Vinyl"""

import sys

from PySide6.QtWidgets import QApplication

import app_log
from app_paths import app_settings
from app_version import APP_ID, APP_NAME
from ui import style
from ui.icons import app_icon


def main() -> int:
    app_log.setup(app_settings())  # elsőként: az indulás hibái is a naplóba kerüljenek
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    # Wayland: az app_id alapján a .desktop fájlból jön az ikon (különben a Wayland-logó látszik)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    # a mentett téma az ablak felépítése előtt érvényesüljön, hogy ne villanjon át
    style.apply_theme(app_settings().value("appearance/theme", "dark"))
    app.setPalette(style.make_palette())
    app.setStyleSheet(style.STYLESHEET)

    from ui.main_window import MainWindow  # a stílus beállítása után: a színeket induláskor olvassa

    window = MainWindow()
    window.show()
    code = app.exec()
    app_log.LOG.info("Kilépés (kód: %s)", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
