"""A NAS fül bal oldali panelje: alfülek (Zene · DTS 6 ch · Mesejátékok), alattuk a mappafa.

Csatolás közben „Betöltés…”, hibánál az ok és egy „Újra” gomb látszik. A mappafa menet közben
töltődik (egy mappa almappái a kinyitásakor), és a gyökérnél feljebb nem lehet lépni.
"""

import os

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QStyle,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from library.nas import list_dir

PATH_ROLE = Qt.UserRole
LOADED_ROLE = Qt.UserRole + 1  # igaz, ha az almappái már be vannak töltve


def separator() -> QFrame:
    line = QFrame()  # a stíluslap „QFrame#sep”-ként színezi
    line.setObjectName("sep")
    line.setFixedHeight(1)
    return line


class NasSide(QWidget):
    folder_selected = Signal(str)  # a kiválasztott mappa helyi útvonala
    tab_changed = Signal(int)
    retry_requested = Signal()

    def __init__(self, tabs, parent=None) -> None:
        """tabs: [(felirat, almappa vagy None), …] – lásd library.nas.DEFAULT_TABS."""
        super().__init__(parent)
        self.tabs = list(tabs)
        self.root = ""
        self.current_tab = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        switch = QHBoxLayout()
        switch.setContentsMargins(10, 10, 10, 8)
        switch.setSpacing(4)
        self.tab_buttons: list[QPushButton] = []
        for i, (label, _sub) in enumerate(self.tabs):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setObjectName("viewSwitch")
            b.clicked.connect(lambda _c=False, n=i: self.set_tab(n))
            switch.addWidget(b)
            self.tab_buttons.append(b)
        lay.addLayout(switch)
        lay.addWidget(separator())

        self.stack = QStackedWidget()
        status = QWidget()
        slay = QVBoxLayout(status)
        slay.setContentsMargins(16, 16, 16, 16)
        slay.addStretch(1)
        self.status_label = QLabel()
        self.status_label.setObjectName("dim")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        slay.addWidget(self.status_label)
        self.retry_button = QPushButton("Újra")
        self.retry_button.clicked.connect(self.retry_requested)
        slay.addWidget(self.retry_button, 0, Qt.AlignHCenter)
        slay.addStretch(1)
        self.stack.addWidget(status)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.itemExpanded.connect(self._load_children)
        self.tree.currentItemChanged.connect(self._current_changed)
        self.stack.addWidget(self.tree)
        lay.addWidget(self.stack, 1)
        self.tab_buttons[0].setChecked(True)
        self.show_status("A NAS még nincs csatolva.", retry=False)

    # ---------- állapot ----------
    def show_status(self, text: str, retry: bool) -> None:
        self.status_label.setText(text)
        self.retry_button.setVisible(retry)
        self.stack.setCurrentIndex(0)

    def set_root(self, root: str) -> None:
        """A csatolt gyökérmappa (pl. …/Multimédia1/Audió); utána a fa a kiválasztott fülé."""
        self.root = root
        self.set_tab(self.current_tab, force=True)

    def reset(self) -> None:
        """Új hely a beállításokban: újra kell csatolni."""
        self.root = ""
        self.tree.clear()
        self.show_status("A NAS még nincs csatolva.", retry=True)

    @property
    def ready(self) -> bool:
        return bool(self.root)

    # ---------- alfülek ----------
    def set_tab(self, index: int, force: bool = False) -> None:
        if not 0 <= index < len(self.tabs):
            index = 0
        changed = index != self.current_tab
        self.current_tab = index
        self.tab_buttons[index].setChecked(True)
        if self.root and (changed or force):
            self._fill_tree()
        if changed:
            self.tab_changed.emit(index)

    def tab_root(self, index: int | None = None) -> str:
        sub = self.tabs[self.current_tab if index is None else index][1]
        return os.path.join(self.root, sub) if sub else self.root

    def _excluded(self) -> set[str]:
        """A gyökér fülén nem látszanak azok a mappák, amelyek saját fület kaptak."""
        if self.tabs[self.current_tab][1]:
            return set()
        return {os.path.normpath(os.path.join(self.root, sub)) for _l, sub in self.tabs if sub}

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        root_path = self.tab_root()
        top = self._make_item(self.tree, root_path, self.tabs[self.current_tab][0])
        self.tree.blockSignals(False)
        if not os.path.isdir(root_path):
            self.show_status(f"A NAS-on nincs ilyen mappa:\n{root_path}", retry=True)
            return
        self.stack.setCurrentIndex(1)
        top.setExpanded(True)  # betölti az első szintet
        self.tree.setCurrentItem(top)

    def _make_item(self, parent, path: str, label: str | None = None) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent)
        item.setText(0, label or os.path.basename(path))
        item.setIcon(0, self.tree.style().standardIcon(QStyle.SP_DirIcon))
        item.setToolTip(0, os.path.relpath(path, os.path.dirname(self.root)))
        item.setData(0, PATH_ROLE, path)
        item.setData(0, LOADED_ROLE, False)
        # amíg nincs betöltve, kinyitható legyen (a tényleges almappák kinyitáskor jönnek)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
        return item

    def _load_children(self, item: QTreeWidgetItem) -> None:
        if item.data(0, LOADED_ROLE):
            return
        item.setData(0, LOADED_ROLE, True)
        excluded = self._excluded() if item.parent() is None else set()
        dirs, _files = list_dir(item.data(0, PATH_ROLE))
        for d in dirs:
            if os.path.normpath(d) not in excluded:
                self._make_item(item, d)
        item.setChildIndicatorPolicy(QTreeWidgetItem.DontShowIndicatorWhenChildless)

    def _current_changed(self, item, _previous) -> None:
        if item is not None:
            self.folder_selected.emit(item.data(0, PATH_ROLE))

    def current_folder(self) -> str | None:
        item = self.tree.currentItem()
        return item.data(0, PATH_ROLE) if item else None
