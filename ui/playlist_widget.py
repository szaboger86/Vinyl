"""A jobb oldali lejátszási lista: bedobható (számok, albumok a középső nézetből), átrendezhető."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QAbstractItemView, QListWidget


class PlaylistList(QListWidget):
    """A lista maga nem módosítja a tartalmát: a húzásokról jelet küld, a főablak intézi a sort."""

    dropped_from = Signal(object, int)    # a forrás widget, a beszúrás helye (sor)
    rows_moved = Signal(list, int)        # a lista saját sorai, a cél sor (az eredeti számozásban)
    remove_requested = Signal(list)       # törlendő sorok (Delete billentyű)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDropIndicatorShown(True)
        self.setAcceptDrops(True)

    def _drop_row(self, event) -> int:
        index = self.indexAt(event.position().toPoint())
        if not index.isValid():
            return self.count()
        below = self.dropIndicatorPosition() == QAbstractItemView.BelowItem
        return index.row() + (1 if below else 0)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if isinstance(event.source(), QListWidget):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if isinstance(event.source(), QListWidget):
            super().dragMoveEvent(event)
            event.setDropAction(Qt.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:  # noqa: N802
        source = event.source()
        if not isinstance(source, QListWidget):
            event.ignore()
            return
        row = self._drop_row(event)
        if source is self:
            rows = sorted(self.row(i) for i in self.selectedItems())
            if rows:
                self.rows_moved.emit(rows, row)
        else:
            self.dropped_from.emit(source, row)
        # a tartalmat a főablak építi újra: a Qt ne másoljon/töröljön magától
        event.setDropAction(Qt.CopyAction)
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Delete and self.selectedItems():
            self.remove_requested.emit(sorted(self.row(i) for i in self.selectedItems()))
        else:
            super().keyPressEvent(event)
