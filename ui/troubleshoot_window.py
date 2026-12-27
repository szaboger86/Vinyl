"""Eszközök → Hibakereső (Claude): gombnyomásra végignézi a hangot, kiírja az okot, „Javítsam?”.

Nem csevegő felület. Menete: Hibakeresés indítása → (vizsgálat) → az ok → ha van javítás:
„Javítsam?” → Igen → a megmutatott lépések lefutnak (rootosak a rendszer jelszókérőjével) →
a Claude ellenőrzi → kész, vagy újabb „Javítsam?” (legfeljebb troubleshooter.MAX_ROUNDS kör).
A logika: library/troubleshooter.py.
"""

import logging
import threading
from html import escape

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from library import claude_account, troubleshooter
from player.diagnose import analyze, system_snapshot
from ui import style

LOG = logging.getLogger("vinyl.troubleshoot")

MARKS = {"ok": ("✓", "#4caf50"), "problem": ("!", "#e0a030"), "unknown": ("?", "#9ea3ad"),
         "error": ("✕", "#e05a5a")}


class TroubleshootWindow(QDialog):
    settings_changed = Signal()   # a javítás a Vinyl beállításait is átírta: alkalmazni kell
    _done = Signal(str, object)   # a háttérszálból: (fázis, eredmény vagy kivétel)
    _progress = Signal(str)       # a háttérszálból: állapotszöveg

    def __init__(self, settings, facts, parent=None) -> None:
        """facts() → (lejátszó, soundbar, eszközlista), mint a „Miért nem szól?” panelnél."""
        super().__init__(parent)
        self.settings = settings
        self._facts = facts
        self.plan: troubleshooter.Plan | None = None
        self.sent_text = ""
        self.rounds = 0
        self.log_entry: dict = {}
        self._job: troubleshooter.Job | None = None
        self._busy = False
        self.setWindowTitle("Hibakereső (Claude)")
        self.resize(620, 640)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        page = QWidget()
        page.setObjectName("page")
        scroll.setWidget(page)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 18, 20, 10)
        lay.setSpacing(8)

        intro = QLabel("Gombnyomásra végignézi a hangrendszert és a Vinyl beállításait, megnevezi a "
                       "hiba okát, és ha kell, a jóváhagyásoddal kijavítja.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.problem_edit = QLineEdit()
        self.problem_edit.setPlaceholderText("Mi a gond? (nem kötelező, pl. „nem szól a soundbar”)")
        self.problem_edit.returnPressed.connect(self.start)
        lay.addWidget(self.problem_edit)
        row = QHBoxLayout()
        self.start_btn = QPushButton("Hibakeresés indítása")
        self.start_btn.setDefault(True)
        self.start_btn.clicked.connect(self.start)
        row.addWidget(self.start_btn)
        self.cancel_btn = QPushButton("Megszakítás")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.hide()
        row.addWidget(self.cancel_btn)
        row.addStretch(1)
        lay.addLayout(row)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.progress.hide()
        lay.addWidget(self.progress)
        self.status_lbl = QLabel()
        self.status_lbl.setObjectName("dim")
        self.status_lbl.setWordWrap(True)
        lay.addWidget(self.status_lbl)

        self.verdict = self._rich()
        lay.addWidget(self.verdict)
        self.details_btn = QPushButton("Részletek ▸")
        self.details_btn.setFlat(True)
        self.details_btn.clicked.connect(self._toggle_details)
        self.details_btn.hide()
        lay.addWidget(self.details_btn, 0, Qt.AlignLeft)
        self.details = self._rich()
        self.details.hide()
        lay.addWidget(self.details)

        self.fix_box = QFrame()
        self.fix_box.setObjectName("fixBox")
        self.fix_box.setStyleSheet(f"QFrame#fixBox {{ border: 1px solid {style.LINE}; border-radius: 6px; }}")
        fix_lay = QVBoxLayout(self.fix_box)
        fix_lay.setContentsMargins(14, 12, 14, 12)
        self.fix_text = self._rich()
        fix_lay.addWidget(self.fix_text)
        ask = QHBoxLayout()
        self.ask_lbl = QLabel("<b>Javítsam?</b>")
        ask.addWidget(self.ask_lbl)
        ask.addStretch(1)
        self.yes_btn = QPushButton("Igen, javítsd")
        self.yes_btn.clicked.connect(self.fix)
        ask.addWidget(self.yes_btn)
        self.no_btn = QPushButton("Nem")
        self.no_btn.clicked.connect(self._decline)
        ask.addWidget(self.no_btn)
        fix_lay.addLayout(ask)
        self.fix_box.hide()
        lay.addWidget(self.fix_box)

        self.result = self._rich()
        lay.addWidget(self.result)

        self.sent_btn = QPushButton("Elküldött adatok ▸")
        self.sent_btn.setFlat(True)
        self.sent_btn.setToolTip("Pontosan ez ment el a Claude-nak")
        self.sent_btn.clicked.connect(self._toggle_sent)
        self.sent_btn.hide()
        lay.addWidget(self.sent_btn, 0, Qt.AlignLeft)
        self.sent_view = QPlainTextEdit()
        self.sent_view.setReadOnly(True)
        self.sent_view.setMinimumHeight(220)
        self.sent_view.hide()
        lay.addWidget(self.sent_view)
        lay.addStretch(1)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(14, 0, 14, 0)
        bottom.addStretch(1)
        close = QPushButton("Bezárás")
        close.clicked.connect(self.close)
        bottom.addWidget(close)
        outer.addLayout(bottom)

        self._done.connect(self._on_done)
        self._progress.connect(self.status_lbl.setText)

    @staticmethod
    def _rich() -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.RichText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        return label

    # ---------- állapotok ----------
    def _set_busy(self, busy: bool, text: str = "") -> None:
        self._busy = busy
        self.progress.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        self.start_btn.setEnabled(not busy)
        self.problem_edit.setEnabled(not busy)
        self.yes_btn.setEnabled(not busy)
        self.no_btn.setEnabled(not busy)
        self.status_lbl.setText(text)

    def _run(self, phase: str, work) -> None:
        job = self._job = troubleshooter.Job()

        def target() -> None:
            try:
                value = work(job)
            except Exception as exc:  # noqa: BLE001 – minden hibát az ablakban mutatunk
                value = exc
            try:
                self._done.emit(phase, value)
            except RuntimeError:
                pass  # közben bezárták az ablakot

        threading.Thread(target=target, daemon=True).start()

    def start(self) -> None:
        if self._busy:
            return
        command = claude_account.claude_command()
        if command is None:
            self._show_error("A Claude Code nincs telepítve. Beállítások → Hibaelhárítás.")
            return
        self.rounds = 0
        self.plan = None
        for w in (self.fix_box, self.details, self.details_btn):
            w.hide()
        self.verdict.clear()
        self.result.clear()
        self._set_busy(True, "Adatgyűjtés…")
        player, bar, devices = self._facts()
        problem = self.problem_edit.text()
        self.log_entry = {"problem": problem, "rounds": []}

        def work(job):
            try:
                report = troubleshooter.report_text(analyze(player, bar, system_snapshot(devices), devices))
            except Exception as exc:  # noqa: BLE001
                LOG.warning("A „Miért nem szól?” elemzése nem sikerült: %s", exc)
                report = ""
            facts = troubleshooter.collect(self.settings, report, problem)
            self.sent_text = facts
            self._progress.emit("A Claude vizsgálja a hangrendszert… (általában fél–két perc)")
            return troubleshooter.diagnose(command, facts, job)

        self._run("diagnose", work)

    def cancel(self) -> None:
        if self._job is not None:
            self._job.cancel()
        self._set_busy(False, "Megszakítva.")

    def fix(self) -> None:
        plan = self.plan
        if plan is None or not plan.has_fix or self._busy:
            return
        command = claude_account.claude_command()
        self.rounds += 1
        self._set_busy(True, "Javítás…" + (" A rendszer jelszót kér a rendszergazdai lépésekhez."
                                          if plan.needs_root else ""))
        LOG.info("Hibakereső: javítás jóváhagyva (%d lépés, %d beállítás)",
                 len(plan.steps), len(plan.vinyl_settings))
        self.cancel_btn.hide()  # a már elindult javítási lépéseket nem szakítjuk félbe
        settings_results = troubleshooter.apply_settings(self.settings, plan.vinyl_settings)
        if settings_results:
            self.settings_changed.emit()

        def work(job):
            def on_step(i, group):
                names = ", ".join(s["title"] for s in group)
                self._progress.emit(f"Javítás ({i + 1}/{len(plan.steps)}): {names}"
                                    + (" – a rendszer jelszót kér" if group[0].get("root") else ""))
            results = settings_results + troubleshooter.run_steps(plan.steps, on_step)
            self._progress.emit("A Claude ellenőrzi, sikerült-e…")
            return results, troubleshooter.verify(command, plan.session_id, results, job)

        self._run("fix", work)

    def _decline(self) -> None:
        self.fix_box.hide()
        self.result.setText(f"<span style='color:{style.TEXT1}'>Nem javítottam semmit.</span>")
        self._save_log("elutasítva")

    # ---------- eredmények ----------
    def _on_done(self, phase: str, value) -> None:
        if not self._busy:  # megszakították
            return
        self._set_busy(False)
        if isinstance(value, troubleshooter.Cancelled):
            return
        if isinstance(value, Exception):
            LOG.warning("Hibakereső (%s): %s", phase, value)
            self._show_error(str(value) if isinstance(value, troubleshooter.TroubleshootError)
                             else f"Váratlan hiba: {value}")
            return
        self.sent_btn.show()
        if phase == "diagnose":
            self._show_plan(value)
        else:
            results, plan = value
            self._show_results(results)
            self._show_plan(plan, after_fix=True)

    def _show_plan(self, plan: troubleshooter.Plan, after_fix: bool = False) -> None:
        self.plan = plan
        self.log_entry.setdefault("rounds", []).append(
            {"plan": {k: v for k, v in plan.__dict__.items()}})
        LOG.info("Hibakereső: %s – %s", plan.status, plan.cause)
        mark, color = MARKS[plan.status]
        title = {"ok": "Megoldva" if after_fix else "Nem találtam hibát",
                 "problem": "Még nem jó" if after_fix else "Megvan a hiba oka",
                 "unknown": "Nem derült ki biztosan"}[plan.status]
        self.verdict.setText(
            f"<table><tr><td style='color:{color}; font-size:22px; font-weight:700; padding-right:12px'>"
            f"{mark}</td><td><span style='font-size:15px; font-weight:600'>{title}</span><br>"
            f"{escape(plan.cause)}</td></tr></table>")
        self.details.setText(escape(plan.details).replace("\n", "<br>"))
        self.details_btn.setVisible(bool(plan.details))
        self.details_btn.setText("Részletek ▾" if self.details.isVisible() else "Részletek ▸")
        can_fix = plan.status != "ok" and plan.has_fix
        if can_fix and self.rounds >= troubleshooter.MAX_ROUNDS:
            can_fix = False
            self.result.setText(self.result.text() + "<br><span style='color:#e0a030'>Már "
                                f"{self.rounds} javítási kör lefutott; tovább nem próbálkozom. A "
                                "részletek alapján érdemes kézzel utánanézni.</span>")
        self.fix_box.setVisible(can_fix)
        if can_fix:
            self._show_fix(plan)
        else:
            self._save_log("kész")

    def _show_fix(self, plan: troubleshooter.Plan) -> None:
        risk_color = {"alacsony": "#4caf50", "közepes": "#e0a030", "magas": "#e05a5a"}[plan.risk]
        rows = []
        for item in plan.vinyl_settings:
            rows.append(f"<li>{escape(item['title'] or 'A Vinyl beállítása')}<br>"
                        f"<code>{escape(item['key'])} = {escape(item['value'])}</code></li>")
        for step in plan.steps:
            lock = " 🔒 <i>rendszergazdai jog kell</i>" if step["root"] else ""
            undo = (f"<br><span style='color:{style.TEXT1}'>Visszavonás: {escape(step['undo'])}</span>"
                    if step["undo"] else "")
            rows.append(f"<li>{escape(step['title'])}{lock}<br><code>{escape(step['command'])}</code>{undo}</li>")
        self.fix_text.setText(
            f"<b>A javítás:</b> {escape(plan.fix_summary)}<br>"
            f"<span style='color:{risk_color}'>Kockázat: {plan.risk}</span>"
            f"<ol style='margin-left:-20px'>{''.join(rows)}</ol>")
        self.yes_btn.setEnabled(True)
        self.no_btn.setEnabled(True)

    def _show_results(self, results: list[dict]) -> None:
        lines = []
        for r in results:
            ok = r["code"] == 0
            mark = "<span style='color:#4caf50'>✓</span>" if ok else "<span style='color:#e05a5a'>✕</span>"
            out = (f"<br><span style='color:{style.TEXT1}'>{escape(r['output'][-400:])}</span>"
                   if r["output"] and not ok else "")
            lines.append(f"{mark} {escape(r['title'])}{out}")
        self.result.setText("<b>Lefutott:</b><br>" + "<br>".join(lines) if lines else "")
        self.log_entry.setdefault("rounds", []).append({"results": results})

    def _show_error(self, text: str) -> None:
        mark, color = MARKS["error"]
        self.verdict.setText(f"<span style='color:{color}; font-weight:600'>{mark} {escape(text)}</span>")
        self.fix_box.hide()

    def _toggle_details(self) -> None:
        self.details.setVisible(not self.details.isVisible())
        self.details_btn.setText("Részletek ▾" if self.details.isVisible() else "Részletek ▸")

    def _toggle_sent(self) -> None:
        on = not self.sent_view.isVisible()
        if on:
            self.sent_view.setPlainText(self.sent_text)
        self.sent_view.setVisible(on)
        self.sent_btn.setText("Elküldött adatok ▾" if on else "Elküldött adatok ▸")

    def _save_log(self, outcome: str) -> None:
        if self.log_entry:
            self.log_entry["outcome"] = outcome
            troubleshooter.save_log(self.log_entry)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._job is not None and self._busy:
            self._job.cancel()
        super().closeEvent(event)
