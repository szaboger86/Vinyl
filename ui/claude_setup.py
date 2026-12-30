"""Claude Code telepítése (ha kell) és bejelentkezés egy ablakban, terminál nélkül.

A PyStudio Mini ablakának átvétele:
1. Telepítés: a hivatalos telepítő a háttérben, a kimenete az ablakban látszik.
2. Bejelentkezés: `claude auth login --claudeai` megnyitja a böngészőt. A linket és egy
   kódbeillesztő mezőt is mutatjuk arra az esetre, ha a böngésző nem nyílna meg, vagy a
   claude.ai kódot ad („Paste code here if prompted >”).
3. A végén `claude auth status` → siker / hiba.
"""

import re
import shutil

from PySide6.QtCore import QProcess, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from library import claude_account

URL_RE = re.compile(r"https://\S+")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


class ClaudeSetupDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Claude – telepítés és bejelentkezés")
        self.resize(580, 440)
        self._process: QProcess | None = None
        self._output = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: 600; font-size: 14px;")
        layout.addWidget(self.title)
        self.text = QLabel()
        self.text.setWordWrap(True)
        self.text.setTextFormat(Qt.RichText)
        self.text.setOpenExternalLinks(True)
        self.text.setTextInteractionFlags(Qt.TextBrowserInteraction)
        layout.addWidget(self.text)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        layout.addWidget(self.progress)

        self.code_row = QWidget()
        code_lay = QHBoxLayout(self.code_row)
        code_lay.setContentsMargins(0, 0, 0, 0)
        self.code_edit = QLineEdit()
        self.code_edit.setPlaceholderText("Ha a böngésző kódot mutat, illeszd be ide")
        self.code_edit.returnPressed.connect(self._send_code)
        code_lay.addWidget(self.code_edit, 1)
        send = QPushButton("Mehet")
        send.clicked.connect(self._send_code)
        code_lay.addWidget(send)
        layout.addWidget(self.code_row)
        self.code_row.hide()

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(500)
        layout.addWidget(self.log, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.close_button = QPushButton("Mégse")
        self.close_button.clicked.connect(self.reject)
        buttons.addWidget(self.close_button)
        layout.addLayout(buttons)

        self._installed_here = claude_account.claude_command() is None
        if self._installed_here:
            self._start_install()
        else:
            self._start_login()

    # ---------- lépések ----------
    def _start_install(self) -> None:
        self.title.setText("1. A Claude Code telepítése")
        if shutil.which("curl") is None or shutil.which("bash") is None:
            self._fail("A telepítéshez a <tt>curl</tt> parancs kell. Telepítsd így, majd próbáld újra:"
                       "<br><tt>sudo apt install curl</tt>")
            return
        self.text.setText("A hivatalos telepítő fut a háttérben (rendszergazdai jog nem kell; a helye: "
                          "<tt>~/.local/bin/claude</tt>). Forrás: "
                          f"<a href='{claude_account.INSTALL_URL}'>{claude_account.INSTALL_URL}</a>")
        self._run_process("bash", ["-c", claude_account.INSTALL_COMMAND], self._install_finished)

    def _install_finished(self, code: int) -> None:
        if code != 0 or claude_account.claude_command() is None:
            self._fail("A telepítés nem sikerült – a részletek lent láthatók.")
            return
        self._log("\n✓ A Claude Code telepítve.\n\n")
        self._start_login()

    def _start_login(self) -> None:
        self.title.setText(("2. " if self._installed_here else "") + "Bejelentkezés a Claude-fiókba")
        self.text.setText("Megnyitom a böngészőt – jelentkezz be a Claude-fiókodba, és hagyd jóvá a "
                          "hozzáférést. Utána ez az ablak magától továbblép.")
        self._run_process(claude_account.claude_command(), ["auth", "login", "--claudeai"],
                          self._login_finished)

    def _login_finished(self, code: int) -> None:
        self.code_row.hide()
        status = claude_account.check()
        if status.logged_in:
            self.progress.hide()
            self.title.setText("✓ Kész")
            self.text.setText(f"<b>{status.summary()}</b><br><br>A Vinyl Claude-os hibaelhárítása "
                              "mostantól használható.")
            self.close_button.setText("Bezárás")
            self.close_button.clicked.disconnect()
            self.close_button.clicked.connect(self.accept)
            return
        self._fail("A bejelentkezés nem fejeződött be." + (f" (kilépési kód: {code})" if code else ""))

    # ---------- folyamat ----------
    def _run_process(self, program: str, args: list[str], on_done) -> None:
        self.progress.show()
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.MergedChannels)
        process.readyReadStandardOutput.connect(lambda p=process: self._read(p))
        process.finished.connect(lambda code, _s, p=process: self._done(p, code, on_done))
        process.errorOccurred.connect(lambda _e, p=process: self._error(p))
        self._process = process
        self._log(f"$ {program.split('/')[-1]} {' '.join(args)}\n")
        process.start(program, args)

    def _read(self, process: QProcess) -> None:
        if process is not self._process:
            return
        chunk = ANSI_RE.sub("", bytes(process.readAllStandardOutput()).decode("utf-8", "replace"))
        self._output += chunk
        self._log(chunk)
        if "auth" in process.arguments():
            url = next(iter(URL_RE.findall(self._output)), "")
            if url and not self.code_row.isVisible():
                self.text.setText(self.text.text() + "<br><br>Ha nem nyílt meg a böngésző, kattints ide: "
                                  f"<a href='{url}'>bejelentkező oldal</a>")
                self.code_row.show()
                self.code_edit.setFocus()

    def _log(self, text: str) -> None:
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(text)
        self.log.ensureCursorVisible()

    def _send_code(self) -> None:
        code = self.code_edit.text().strip()
        if code and self._process is not None:
            self._process.write((code + "\n").encode("utf-8"))
            self.code_edit.clear()
            self._log("\n(kód elküldve)\n")

    def _done(self, process: QProcess, code: int, on_done) -> None:
        if process is not self._process:
            return
        self._read(process)
        self._process = None
        on_done(code)

    def _error(self, process: QProcess) -> None:
        if process is self._process and process.state() == QProcess.NotRunning:
            self._process = None
            self._fail(f"Nem sikerült elindítani: {process.errorString()}")

    def _fail(self, message: str) -> None:
        self.progress.hide()
        self.code_row.hide()
        self.text.setText(f"<span style='color:#e05a5a'>{message}</span>")
        self.close_button.setText("Bezárás")

    def done(self, result: int) -> None:  # Mégse / Bezárás / Esc
        process, self._process = self._process, None
        if process is not None and process.state() != QProcess.NotRunning:
            process.kill()
            process.waitForFinished(1000)
        super().done(result)
