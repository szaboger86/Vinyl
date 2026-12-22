"""A rádió saját adatai: kedvencek, előzmények, saját streamek.

Külön SQLite-fájlban vannak (<DATA_DIR>/radio.db), mert a zenetár adatbázisa újraépíthető
gyorsítótár, ezek viszont nem állíthatók elő újra.
"""

import sqlite3
import time
from pathlib import Path

from app_log import LOG
from app_paths import DATA_DIR
from library.radio import Station, builtin_stations

DB_PATH = DATA_DIR / "radio.db"
HISTORY_LIMIT = 20

SCHEMA = """
CREATE TABLE IF NOT EXISTS own_stations (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,   -- törölt állomás száma ne kerüljön újra kiosztásra
    name    TEXT NOT NULL,
    genre   TEXT NOT NULL,
    grp     TEXT NOT NULL,
    country TEXT NOT NULL,
    codec   TEXT NOT NULL,
    bitrate INTEGER NOT NULL,
    url     TEXT NOT NULL,
    talk    INTEGER NOT NULL
);
-- station: a Station.key értéke
CREATE TABLE IF NOT EXISTS favorites (station TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS history (station TEXT PRIMARY KEY, time REAL NOT NULL);
"""
_COLUMNS = ("name", "genre", "grp", "country", "codec", "bitrate", "url", "talk")


class RadioStore:
    def __init__(self, path: Path | str | None = None) -> None:
        path = path or DB_PATH
        try:
            if str(path) != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.conn = self._open(path)
        except (OSError, sqlite3.Error) as exc:  # a hibás fájlhoz nem nyúlunk: a rádió enélkül is szól
            LOG.error("A rádió adatai nem olvashatók, a változások most nem mentődnek (%s): %s", path, exc)
            self.conn = self._open(":memory:")

    @staticmethod
    def _open(path: Path | str) -> sqlite3.Connection:
        conn = sqlite3.connect(path)
        try:
            conn.executescript(SCHEMA)
        except sqlite3.Error:
            conn.close()
            raise
        return conn

    def close(self) -> None:
        self.conn.close()

    def _write(self, sql: str, args: tuple = ()) -> int | None:
        """Módosítás; hiba (pl. betelt lemez) esetén naplóz. Az új sor száma, vagy None hibánál."""
        try:
            with self.conn:
                return self.conn.execute(sql, args).lastrowid or 0
        except sqlite3.Error as exc:
            LOG.error("A rádió adatai nem menthetők: %s", exc)
            return None

    # ---------- állomások ----------
    def stations(self) -> list[Station]:
        """A beépített, utána a saját állomások, a kedvenc-jelöléssel együtt."""
        result = builtin_stations()
        for row in self.conn.execute(f"SELECT id, {', '.join(_COLUMNS)} FROM own_stations ORDER BY id"):
            station_id, name, genre, group, country, codec, bitrate, url, talk = row
            result.append(Station(name, genre, group, country, codec, bitrate, url,
                                  talk=bool(talk), own=True, id=station_id))
        favorites = {key for (key,) in self.conn.execute("SELECT station FROM favorites")}
        for st in result:
            st.favorite = st.key in favorites
        return result

    def save_own(self, st: Station) -> bool:
        """Új saját állomás felvétele, vagy a meglévő módosítása. Hamis, ha nem sikerült."""
        values = (st.name, st.genre, st.group, st.country, st.codec, st.bitrate, st.url, int(st.talk))
        if st.id:
            sets = ", ".join(f"{c} = ?" for c in _COLUMNS)
            return self._write(f"UPDATE own_stations SET {sets} WHERE id = ?", (*values, st.id)) is not None
        marks = ", ".join("?" * len(_COLUMNS))
        new_id = self._write(f"INSERT INTO own_stations ({', '.join(_COLUMNS)}) VALUES ({marks})", values)
        if new_id is None:
            return False
        st.id = new_id
        return True

    def delete_own(self, st: Station) -> bool:
        if self._write("DELETE FROM own_stations WHERE id = ?", (st.id,)) is None:
            return False
        self._write("DELETE FROM favorites WHERE station = ?", (st.key,))
        self._write("DELETE FROM history WHERE station = ?", (st.key,))
        return True

    def save_favorite(self, st: Station) -> None:
        self._write("INSERT OR IGNORE INTO favorites VALUES (?)" if st.favorite
                    else "DELETE FROM favorites WHERE station = ?", (st.key,))

    # ---------- előzmények ----------
    def add_history(self, st: Station) -> None:
        self._write("INSERT OR REPLACE INTO history VALUES (?, ?)", (st.key, time.time()))
        self._write("DELETE FROM history WHERE station NOT IN "
                    "(SELECT station FROM history ORDER BY time DESC LIMIT ?)", (HISTORY_LIMIT,))

    def history(self, stations: list[Station]) -> list[Station]:
        """A legutóbb hallgatottak, a legfrissebb elöl."""
        by_key = {st.key: st for st in stations}
        rows = self.conn.execute("SELECT station FROM history ORDER BY time DESC")
        return [by_key[key] for (key,) in rows if key in by_key]

    def clear_history(self) -> None:
        self._write("DELETE FROM history")
