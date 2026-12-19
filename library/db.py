"""A zenetár SQLite-adatbázisa (cache): mappák és számok."""

import os
import sqlite3
from pathlib import Path

DB_PATH = (
    Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    / "vinyl"
    / "library.db"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id   INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL
);
CREATE TABLE IF NOT EXISTS tracks (
    id           INTEGER PRIMARY KEY,
    path         TEXT UNIQUE NOT NULL,
    folder_id    INTEGER NOT NULL REFERENCES folders(id) ON DELETE CASCADE,
    artist       TEXT,
    album_artist TEXT,
    group_artist TEXT NOT NULL,   -- amelyik előadó alatt a bal listában megjelenik
    album        TEXT NOT NULL,
    title        TEXT NOT NULL,
    track_no     INTEGER,
    disc_no      INTEGER,
    year         INTEGER,
    duration     REAL,
    format       TEXT,
    mtime        REAL,
    size         INTEGER
);
CREATE INDEX IF NOT EXISTS idx_tracks_group ON tracks(group_artist, album);
"""


class Library:
    def __init__(self, path: Path | str = DB_PATH) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # ---------- mappák ----------
    def folders(self) -> list[tuple[int, str]]:
        return self.conn.execute("SELECT id, path FROM folders ORDER BY path").fetchall()

    def add_folder(self, path: str) -> tuple[int | None, str]:
        """Mappa felvétele. Visszaad: (id, állapot) – az állapot 'added' vagy 'exists'."""
        new = Path(path).resolve()
        for _, existing in self.folders():
            ex = Path(existing)
            if new == ex or ex in new.parents:
                return None, "exists"
        # ha a most felvett mappa már felvett mappákat tartalmaz, azok beolvadnak
        for fid, existing in self.folders():
            if new in Path(existing).parents:
                self.conn.execute("DELETE FROM folders WHERE id = ?", (fid,))
        cur = self.conn.execute("INSERT INTO folders(path) VALUES (?)", (str(new),))
        self.conn.commit()
        return cur.lastrowid, "added"

    # ---------- lekérdezések a felülethez ----------
    def totals(self) -> tuple[int, int, int]:
        """(előadók, albumok, számok)"""
        return self.conn.execute(
            """SELECT COUNT(DISTINCT group_artist),
                      COUNT(DISTINCT group_artist || char(0) || album),
                      COUNT(*) FROM tracks"""
        ).fetchone()

    def artists(self) -> list[tuple[str, int]]:
        """(előadó, albumok száma), ábécé szerint."""
        rows = self.conn.execute(
            "SELECT group_artist, COUNT(DISTINCT album) FROM tracks GROUP BY group_artist"
        ).fetchall()
        return sorted(rows, key=lambda r: r[0].casefold())

    def albums(self, artist: str) -> list[tuple[str, int | None, int, float]]:
        """(album, év, számok száma, hossz mp) – évszám, majd név szerint."""
        rows = self.conn.execute(
            """SELECT album, MIN(year), COUNT(*), COALESCE(SUM(duration), 0)
               FROM tracks WHERE group_artist = ? GROUP BY album""",
            (artist,),
        ).fetchall()
        return sorted(rows, key=lambda r: (r[1] or 9999, r[0].casefold()))

    def tracks(self, artist: str, album: str) -> list[tuple[int, str, str, float, str]]:
        """(sorszám, cím, előadó, hossz mp, útvonal)"""
        rows = self.conn.execute(
            """SELECT COALESCE(track_no, 0), title, COALESCE(NULLIF(artist, ''), group_artist),
                      COALESCE(duration, 0), path
               FROM tracks WHERE group_artist = ? AND album = ?
               ORDER BY COALESCE(disc_no, 1), COALESCE(track_no, 9999), path""",
            (artist, album),
        ).fetchall()
        return rows
