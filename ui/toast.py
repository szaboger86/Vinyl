"""Toast (értesítő sáv): színes hátterű üzenet az ablak tetején, középen.

Fentről csúszik be és elhalványulva tűnik el. Fajtái: info (kék), success (zöld), warning
(borostyán), error (piros) – telített háttér fehér szöveggel –, valamint neutral (fehér háttér
sötét szöveggel, pl. „Nincs találat”); így sötét és világos témán is jól látszik. Az info és
a success magától eltűnik, a többi a × gombig marad (hacsak a hívó nem ad meg időt). Egy ablakban egyszerre egy toast látszik: az új felülírja.

    toast = Toast(window)
    toast.show_message("Mentve.", "success")
"""

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

KINDS = {  # háttér, szöveg, ikon
    "info": ("#2f6fd1", "#ffffff", "ℹ"),
    "success": ("#2e9d5b", "#ffffff", "✓"),
    "warning": ("#c97d12", "#ffffff", "!"),
    "error": ("#d14343", "#ffffff", "✕"),
    "neutral": ("#ffffff", "#2b2a26", "i"),
}
AUTO_HIDE_MS = {"info": 4000, "success": 4000, "warning": 0, "error": 0, "neutral": 0}  # 0: a × gombig marad
TOP_MARGIN = 14  # ennyire van az ablak tetejétől
MAX_WIDTH = 560
ANIM_MS = 220
SLIDE = 16  # ennyit csúszik be fentről (px)
SHADOW_STEPS, SHADOW_ALPHA, SHADOW_OFFSET = 8, 90, 3  # az árnyék: rétegek, összes átlátszatlanság, lejjebb tolás


class Toast(QWidget):
    def __init__(self, parent: QWidget, anchor: QWidget | None = None) -> None:
        """anchor: ha meg van adva, a toast ennek a tetején jelenik meg (pl. egy lista fölött,
        hogy ne takarja a fenti beviteli mezőket); különben az ablak tetején."""
        super().__init__(parent)
        self._anchor = anchor
        self.setAttribute(Qt.WA_StyledBackground, False)
        self.hide()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 4, 10, 14)  # hely az árnyéknak

        # az árnyékot kézzel rajzoljuk (paintEvent): két egymásba ágyazott grafikus effekt
        # (elhalványítás + QGraphicsDropShadowEffect) a Qt-ben festési hibát okoz
        self._card = QFrame()
        self._card.setObjectName("toastCard")
        outer.addWidget(self._card)

        row = QHBoxLayout(self._card)
        row.setContentsMargins(14, 10, 8, 10)
        row.setSpacing(10)
        self._icon = QLabel()
        self._icon.setAlignment(Qt.AlignCenter)
        self._icon.setFixedSize(22, 22)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._close = QPushButton("×")
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.setFixedSize(24, 24)
        self._close.setToolTip("Bezárás")
        self._close.clicked.connect(self.dismiss)
        row.addWidget(self._icon, 0, Qt.AlignVCenter)
        row.addWidget(self._text, 1, Qt.AlignVCenter)
        row.addWidget(self._close, 0, Qt.AlignVCenter)

        self._opacity = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._slide = QPropertyAnimation(self, b"pos", self)
        for anim in (self._fade, self._slide):
            anim.setDuration(ANIM_MS)
            anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim = QParallelAnimationGroup(self)
        self._anim.addAnimation(self._fade)
        self._anim.addAnimation(self._slide)
        self._anim.finished.connect(self._anim_finished)
        self._hiding = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        parent.installEventFilter(self)

    # ---------- nyilvános ----------
    def show_message(self, text: str, kind: str = "info", timeout_ms: int | None = None) -> None:
        """Üzenet megjelenítése. timeout_ms: None = a fajta alapértéke, 0 = a × gombig marad."""
        bg, fg, icon = KINDS.get(kind, KINDS["info"])
        light = fg != "#ffffff"  # világos háttér (neutral): a kiemelések sötét árnyalattal
        tint = "0,0,0" if light else "255,255,255"
        border = " border: 1px solid rgba(0,0,0,0.12);" if light else ""
        self._card.setStyleSheet(
            f"QFrame#toastCard {{ background: {bg}; border-radius: 10px;{border} }}"
            f"QFrame#toastCard QLabel {{ color: {fg}; background: transparent; font-size: 13px; }}"
            f"QFrame#toastCard QPushButton {{ color: {fg}; background: transparent; border: none;"
            " font-size: 18px; padding: 0; border-radius: 12px; }"
            f"QFrame#toastCard QPushButton:hover {{ background: rgba({tint},0.14); }}")
        self._icon.setText(icon)
        self._icon.setStyleSheet("font-weight: 700; font-size: 13px; border-radius: 11px;"
                                 f" background: rgba({tint},{0.10 if light else 0.22});")
        self._text.setText(text)
        was_visible = self.isVisible() and not self._hiding
        self._hiding = False
        self._place()
        self.raise_()
        if was_visible:  # már látszik: csak a szöveg és a szín cserélődik
            self._anim.stop()
            self._opacity.setOpacity(1.0)
            self.move(self._target())
        else:
            self._animate(show=True)
        delay = AUTO_HIDE_MS.get(kind, 0) if timeout_ms is None else timeout_ms
        if delay:
            self._timer.start(delay)
        else:
            self._timer.stop()

    def dismiss(self) -> None:
        if self.isVisible() and not self._hiding:
            self._timer.stop()
            self._hiding = True
            self._animate(show=False)

    # ---------- belső ----------
    def _target(self) -> QPoint:
        parent = self.parentWidget()
        top = self._anchor.mapTo(parent, QPoint(0, 0)).y() if self._anchor is not None else 0
        return QPoint((parent.width() - self.width()) // 2, top + TOP_MARGIN - 4)

    def _place(self) -> None:
        parent = self.parentWidget()
        width = min(MAX_WIDTH, parent.width() - 24)
        width = max(width, 200)
        # a tördelt szöveg magasságát az adjustSize túlbecsülné: a szélességből számoljuk
        self.setFixedSize(width, self.layout().heightForWidth(width))
        self.move(self._target())

    def _animate(self, show: bool) -> None:
        target = self._target()
        above = target - QPoint(0, SLIDE)
        self._anim.stop()
        self._fade.setStartValue(0.0 if show else 1.0)
        self._fade.setEndValue(1.0 if show else 0.0)
        self._slide.setStartValue(above if show else target)
        self._slide.setEndValue(target if show else above)
        if show:
            self._opacity.setOpacity(0.0)
            self.show()
        self._anim.start()

    def _anim_finished(self) -> None:
        if self._hiding:
            self._hiding = False
            self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802
        """Lágy árnyék a kártya alatt: egyre nagyobb, egyre halványabb lekerekített téglalapok."""
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        card = QRectF(self._card.geometry()).translated(0, SHADOW_OFFSET)
        for i in range(SHADOW_STEPS, 0, -1):
            p.setBrush(QColor(0, 0, 0, SHADOW_ALPHA // SHADOW_STEPS))
            p.drawRoundedRect(card.adjusted(-i, -i, i, i), 10 + i, 10 + i)
        p.end()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.parentWidget() and event.type() == QEvent.Resize and self.isVisible():
            self._place()
        return super().eventFilter(obj, event)
