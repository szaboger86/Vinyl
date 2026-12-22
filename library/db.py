"""A zenetár SQLite-adatbázisa (cache): mappák és számok."""

import sqlite3
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

from app_paths import DATA_DIR
from library.covers import album_dir

DB_PATH = DATA_DIR / "library.db"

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
    size         INTEGER,
    missing      INTEGER NOT NULL DEFAULT 0   -- 1: a legutóbbi beolvasáskor nem volt a lemezen
);
CREATE INDEX IF NOT EXISTS idx_tracks_group ON tracks(group_artist, album);
-- albummappák, amelyekhez az interneten nem volt borító: az automatikus keresés kihagyja őket
CREATE TABLE IF NOT EXISTS cover_misses (
    dir  TEXT PRIMARY KEY,
    time REAL NOT NULL
);
"""


def fold(text: str) -> str:
    """Kisbetű és ékezet nélküli alak a kereséshez („Árvíztűrő” -> „arvizturo”)."""
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _haystack(group_artist, artist, album, title, path) -> str:
    """Amiben a keresés keres: előadó, album, szám címe és fájlnév."""
    name = (path or "").rsplit("/", 1)[-1]
    return fold(f"{group_artist or ''} {artist or ''} {album or ''} {title or ''} {name}")


class Library:
    def __init__(self, path: Path | str = DB_PATH) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(tracks)")}
        if "missing" not in cols:  # régebbi adatbázis: az oszlop pótlása
            self.conn.execute("ALTER TABLE tracks ADD COLUMN missing INTEGER NOT NULL DEFAULT 0")
            self.conn.commit()
        self.conn.create_function("haystack", 5, _haystack, deterministic=True)

    @staticmethod
    def _filter(query: str) -> tuple[str, list[str]]:
        """SQL-feltétel a keresőszövegből: minden beírt szónak szerepelnie kell."""
        words = fold(query).split()
        cond = " AND ".join(
            "instr(haystack(group_artist, artist, album, title, path), ?) > 0" for _ in words
        )
        return (f" AND {cond}" if cond else ""), words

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

    def remove_folder(self, folder_id: int) -> int:
        """Mappa kivétele a tárból (a fájlok a lemezen maradnak). Visszaad: hány szám került ki."""
        removed = self.conn.execute(
            "SELECT COUNT(*) FROM tracks WHERE folder_id = ?", (folder_id,)).fetchone()[0]
        self.conn.execute("DELETE FROM tracks WHERE folder_id = ?", (folder_id,))
        self.conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        self.conn.commit()
        return removed

    # ---------- eltűnt / törölt számok ----------
    def missing_paths(self) -> set[str]:
        """Az eltűntként megjelölt számok útvonalai (a legutóbbi beolvasáskor nem voltak meg)."""
        return {p for (p,) in self.conn.execute("SELECT path FROM tracks WHERE missing = 1")}

    def remove_tracks(self, paths: list[str]) -> int:
        """Számok kivétele a tárból (a fájlokhoz nem nyúl). Visszaad: hány sor került ki."""
        n = 0
        for path in paths:
            n += self.conn.execute("DELETE FROM tracks WHERE path = ?", (path,)).rowcount
        self.conn.commit()
        return n

    # ---------- borítókezelő ----------
    def album_dirs(self) -> list[tuple[str, str, str, int | None, int, str]]:
        """Albummappánként: (mappa, előadó, album, év, számok száma, példa-fájl).

        Az album itt mappát jelent (CD1/CD2 almappák a közös szülőmappába számítanak); ha egy
        mappában több album címkéjű szám van, a leggyakoribb előadó és album látszik."""
        groups = defaultdict(list)
        for path, artist, album, year in self.conn.execute(
                "SELECT path, group_artist, album, year FROM tracks WHERE missing = 0"):
            groups[album_dir(path)].append((path, artist, album, year))
        result = []
        for directory, rows in groups.items():
            artist, album = Counter((r[1], r[2]) for r in rows).most_common(1)[0][0]
            years = [r[3] for r in rows if r[3]]
            result.append((directory, artist, album, min(years) if years else None, len(rows),
                           min(r[0] for r in rows)))
        return sorted(result, key=lambda r: (fold(r[1]), r[3] or 9999, fold(r[2])))

    def cover_misses(self) -> set[str]:
        """Albummappák, amelyekhez korábban nem volt borító az interneten."""
        return {d for (d,) in self.conn.execute("SELECT dir FROM cover_misses")}

    def mark_cover_miss(self, directory: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO cover_misses(dir, time) VALUES (?, ?)",
                          (directory, time.time()))
        self.conn.commit()

    def clear_cover_miss(self, directories: list[str]) -> None:
        self.conn.executemany("DELETE FROM cover_misses WHERE dir = ?", [(d,) for d in directories])
        self.conn.commit()

    def folder_stats(self) -> list[tuple[int, str, int, int, float]]:
        """(id, útvonal, számok száma, méret bájtban, hossz mp) minden felvett mappára."""
        return self.conn.execute(
            """SELECT f.id, f.path, COUNT(t.id), COALESCE(SUM(t.size), 0),
                      COALESCE(SUM(t.duration), 0)
               FROM folders f LEFT JOIN tracks t ON t.folder_id = f.id
               GROUP BY f.id ORDER BY f.path"""
        ).fetchall()

    def format_stats(self) -> list[tuple[str, int, int]]:
        """(formátum, számok száma, méret bájtban) – a legtöbb helyet foglaló elöl."""
        return self.conn.execute(
            """SELECT COALESCE(NULLIF(format, ''), '?'), COUNT(*), COALESCE(SUM(size), 0)
               FROM tracks GROUP BY 1 ORDER BY 3 DESC"""
        ).fetchall()

    # ---------- lekérdezések a felülethez ----------
    def totals(self, query: str = "") -> tuple[int, int, int]:
        """(előadók, albumok, számok) – a keresésre szűrve, ha van."""
        cond, args = self._filter(query)
        return self.conn.execute(
            f"""SELECT COUNT(DISTINCT group_artist),
                       COUNT(DISTINCT group_artist || char(0) || album),
                       COUNT(*) FROM tracks WHERE 1=1{cond}""",
            args,
        ).fetchone()

    def artists(self, query: str = "") -> list[tuple[str, int]]:
        """(előadó, albumok száma), ábécé szerint."""
        cond, args = self._filter(query)
        rows = self.conn.execute(
            f"""SELECT group_artist, COUNT(DISTINCT album) FROM tracks
                WHERE 1=1{cond} GROUP BY group_artist""",
            args,
        ).fetchall()
        return sorted(rows, key=lambda r: r[0].casefold())

    def albums(self, artist: str, query: str = "") -> list[tuple[str, int | None, int, float, str]]:
        """(album, év, számok száma, hossz mp, egy példa-fájl útja) – évszám, majd név szerint."""
        cond, args = self._filter(query)
        rows = self.conn.execute(
            f"""SELECT album, MIN(year), COUNT(*), COALESCE(SUM(duration), 0), MIN(path)
                FROM tracks WHERE group_artist = ?{cond} GROUP BY album""",
            [artist, *args],
        ).fetchall()
        return sorted(rows, key=lambda r: (r[1] or 9999, r[0].casefold()))

    def tracks(
        self, artist: str, album: str, query: str = ""
    ) -> list[tuple[int, str, str, float, str]]:
        """(sorszám, cím, előadó, hossz mp, útvonal)"""
        cond, args = self._filter(query)
        rows = self.conn.execute(
            f"""SELECT COALESCE(track_no, 0), title, COALESCE(NULLIF(artist, ''), group_artist),
                       COALESCE(duration, 0), path
                FROM tracks WHERE group_artist = ? AND album = ?{cond}
                ORDER BY COALESCE(disc_no, 1), COALESCE(track_no, 9999), path""",
            [artist, album, *args],
        ).fetchall()
        return rows

    # ---------- album- és mappanézethez ----------
    def all_albums(self, query: str = "") -> list[tuple[str, str, int | None, int, float, str]]:
        """(album, előadó, év, számok száma, hossz mp, példa-fájl) – album neve szerint."""
        cond, args = self._filter(query)
        rows = self.conn.execute(
            f"""SELECT album, group_artist, MIN(year), COUNT(*), COALESCE(SUM(duration), 0), MIN(path)
                FROM tracks WHERE 1=1{cond} GROUP BY group_artist, album""",
            args,
        ).fetchall()
        return sorted(rows, key=lambda r: (r[0].casefold(), r[1].casefold()))

    def album_formats(self) -> list[tuple[str, str, str, str]]:
        """(előadó, album, formátum, példa-fájl) albumonként és formátumonként – a tárolási
        lista Formátum oszlopához (az MKA hangsávjai a példa-fájl nevéből olvashatók ki)."""
        return self.conn.execute(
            """SELECT group_artist, album, COALESCE(format, ''), MIN(path)
               FROM tracks GROUP BY group_artist, album, format"""
        ).fetchall()

    def tracks_of_format(self, fmt: str) -> list[tuple]:
        """Egy formátum (pl. MP3) számai: (előadó, album, év, lemez, sorszám, cím, útvonal),
        előadó, album, lemez és sorszám szerint rendezve – a tagszerkesztő fájához."""
        rows = self.conn.execute(
            """SELECT group_artist, album, year, disc_no, track_no, title, path
               FROM tracks WHERE format = ?""", (fmt.upper(),)).fetchall()
        return sorted(rows, key=lambda r: (fold(r[0]), r[2] or 9999, fold(r[1]), r[3] or 1,
                                           r[4] or 9999, r[6].casefold()))

    def track_by_path(self, path: str) -> dict | None:
        """Egy szám összes tárolt adata (oszlopnév -> érték), vagy None, ha nincs a tárban."""
        cur = self.conn.execute("SELECT * FROM tracks WHERE path = ?", (path,))
        row = cur.fetchone()
        return dict(zip((d[0] for d in cur.description), row)) if row else None

    def folder_rows(self, query: str = "") -> list[tuple[str, str]]:
        """(útvonal, formátum) minden találathoz – ebből épül a mappafa."""
        cond, args = self._filter(query)
        return self.conn.execute(
            f"SELECT path, COALESCE(format, '') FROM tracks WHERE 1=1{cond}", args
        ).fetchall()

    def dir_tracks(self, directory: str, query: str = "", limit: int = 5000):
        """Egy mappa fájljai. Előbb csak a közvetlenül benne lévők; ha nincs ilyen
        (pl. előadómappa), akkor az almappákkal együtt.

        Visszaad: (sorok, almappákkal-e). Sor: (sorszám, cím, előadó, hossz mp, útvonal, formátum).
        """
        prefix = directory.rstrip("/") + "/"
        cond, words = self._filter(query)
        base = f"""SELECT COALESCE(track_no, 0), title, COALESCE(NULLIF(artist, ''), group_artist),
                          COALESCE(duration, 0), path, COALESCE(format, '')
                   FROM tracks WHERE substr(path, 1, ?) = ?{cond}"""
        head = [len(prefix), prefix, *words]
        direct = self.conn.execute(
            base + " AND instr(substr(path, ?), '/') = 0 LIMIT ?", [*head, len(prefix) + 1, limit]
        ).fetchall()
        recursive = False
        rows = direct
        if not direct:
            rows = self.conn.execute(base + " LIMIT ?", [*head, limit]).fetchall()
            recursive = True
        rows.sort(key=lambda r: r[4].casefold())
        return rows, recursive

    def artist_dirs(self, artist: str) -> list[str]:
        """Azok a mappák, amelyekben az előadó számai vannak (a fájlnév levágva)."""
        rows = self.conn.execute(
            # a rtrim a fájlnevet vágja le: a „nem perjel” karaktereket szedi le a végéről
            """SELECT DISTINCT rtrim(path, replace(path, '/', ''))
               FROM tracks WHERE group_artist = ?""",
            (artist,),
        ).fetchall()
        return sorted(d.rstrip("/") for (d,) in rows)
