"""A „Mappa” nézet bal oldali fája."""

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QStyle, QTreeWidget, QTreeWidgetItem


def fill_tree(
    tree: QTreeWidget,
    roots: list[str],
    rows: list[tuple[str, str]],
    expand_all: bool,
    keep_dir: str | None,
) -> QTreeWidgetItem | None:
    """Feltölti a fát a zenét tartalmazó mappákkal; azt az elemet adja vissza, amit ki kell jelölni."""
    icon = tree.style().standardIcon(QStyle.SP_DirIcon)
    formats: dict[str, set[str]] = {}
    for path, fmt in rows:
        formats.setdefault(os.path.dirname(path), set()).add(fmt or "?")

    root_set = set(roots)
    nodes: dict[str, QTreeWidgetItem] = {}

    def has_root(d: str) -> bool:
        return any(d == r or d.startswith(r.rstrip("/") + "/") for r in roots)

    def ensure(d: str) -> QTreeWidgetItem:
        if d in nodes:
            return nodes[d]
        item = QTreeWidgetItem(tree if d in root_set else ensure(os.path.dirname(d)))
        item.setText(0, os.path.basename(d) or d)
        item.setIcon(0, icon)
        item.setToolTip(0, d)
        item.setData(0, Qt.UserRole, d)
        if d in formats:
            item.setText(1, "/".join(sorted(formats[d])))
        nodes[d] = item
        return item

    # a fa sorrendje: mappanév szerint, kis-nagybetű nélkül, szintenként
    order = sorted((d for d in formats if has_root(d)),
                   key=lambda d: [part.casefold() for part in d.split("/")])
    for d in order:
        ensure(d)

    first_with_files = nodes[order[0]] if order else None
    chosen = nodes.get(keep_dir) if keep_dir else None
    chosen = chosen or first_with_files

    if expand_all:
        tree.expandAll()
    else:
        for r in roots:
            if r in nodes:
                nodes[r].setExpanded(True)
        parent = chosen.parent() if chosen else None
        while parent is not None:  # a kijelölt mappáig nyissuk ki az utat
            parent.setExpanded(True)
            parent = parent.parent()
    return chosen
