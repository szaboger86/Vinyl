"""Mappák bejárása és a zenei címkék beolvasása (mutagen) az adatbázisba."""

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import mutagen

from library.db import Library

AUDIO_EXTENSIONS = {
    ".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac",
    ".wav", ".wv", ".ape", ".wma", ".aiff", ".aif", ".mka", ".mpc",
}
UNKNOWN_ARTIST = "Ismeretlen előadó"
UNKNOWN_ALBUM = "Ismeretlen album"
BATCH = 200  # ennyi szám után mentünk az adatbázisba


@dataclass
class ScanStats:
    new_or_changed: int = 0
    unchanged: int = 0
    removed: int = 0
    unreadable: int = 0


def _first(tags, key: str) -> str:
    try:
        values = tags.get(key) if tags else None
    except Exception:
        return ""
    return str(values[0]).strip() if values else ""


def _leading_int(text: str) -> int | None:
    m = re.match(r"\d+", text or "")
    return int(m.group()) if m else None


def probe_duration(path: Path) -> float | None:
    """A fájl hossza másodpercben az ffprobe-bal: azokhoz a formátumokhoz (pl. MKA), amelyekhez a
    mutagen nem ad hosszt. Ha nincs ffprobe vagy nem olvasható, None."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    try:
        out = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1",
             str(path)], capture_output=True, text=True, timeout=15, check=False).stdout.strip()
        value = float(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return value if value > 0 else None


def read_tags(path: Path) -> dict:
    """Egy fájl címkéi. Ha nem olvasható a címke, a fájl- és mappanevekből pótol."""
    tags, length, ok = None, None, True
    try:
        f = mutagen.File(path, easy=True)
        if f is not None:
            tags = f.tags
            length = getattr(f.info, "length", None)
        else:
            ok = False  # pl. .mka: a mutagen nem ismeri, de a számot felvesszük
    except Exception:
        ok = False

    if not length:  # pl. MKA: a mutagen nem ismeri, a hosszt az ffprobe adja
        length = probe_duration(path)

    artist = _first(tags, "artist")
    album_artist = _first(tags, "albumartist")
    return {
        "artist": artist,
        "album_artist": album_artist,
        "group_artist": album_artist or artist or UNKNOWN_ARTIST,
        "album": _first(tags, "album") or path.parent.name or UNKNOWN_ALBUM,
        "title": _first(tags, "title") or path.stem,
        "track_no": _leading_int(_first(tags, "tracknumber")),
        "disc_no": _leading_int(_first(tags, "discnumber")),
        "year": _leading_int(_first(tags, "date")),
        "duration": length,
        "format": path.suffix.lstrip(".").upper(),
        "readable": ok,
    }


def find_audio_files(root: str) -> list[str]:
    found = []
    for dirpath, _dirs, files in os.walk(root):
        for name in files:
            # „._” = macOS AppleDouble metaadat-fájl (nem zene), csak a nevét kölcsönzi
            if name.startswith("._"):
                continue
            if Path(name).suffix.lower() in AUDIO_EXTENSIONS:
                found.append(os.path.join(dirpath, name))
    return sorted(found)


def scan_folder(
    lib: Library,
    folder_id: int,
    root: str,
    progress: Callable[[int, int, str], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ScanStats:
    """Egy mappa beolvasása. Csak az új/megváltozott fájlokat olvassa újra."""
    stats = ScanStats()
    conn = lib.conn
    files = find_audio_files(root)
    known, no_length = {}, set()
    for path, mtime, size, duration in conn.execute(
        "SELECT path, mtime, size, duration FROM tracks WHERE folder_id = ?", (folder_id,)
    ):
        known[path] = (mtime, size)
        if not duration:  # korábban hossz nélkül került be (pl. MKA): újra megpróbáljuk
            no_length.add(path)
    total = len(files)
    seen = set()
    stopped = False

    for i, path in enumerate(files, 1):
        if should_stop and should_stop():
            stopped = True
            break
        seen.add(path)
        try:
            st = os.stat(path)
        except OSError:
            stats.unreadable += 1
            continue
        if known.get(path) == (st.st_mtime, st.st_size) and (
                path not in no_length or Path(path).suffix.lower() not in (".mka", ".mkv")):
            stats.unchanged += 1
        else:
            t = read_tags(Path(path))
            if not t["readable"]:
                stats.unreadable += 1
            conn.execute(
                """INSERT INTO tracks(path, folder_id, artist, album_artist, group_artist,
                                      album, title, track_no, disc_no, year, duration,
                                      format, mtime, size)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET
                     folder_id=excluded.folder_id, artist=excluded.artist,
                     album_artist=excluded.album_artist, group_artist=excluded.group_artist,
                     album=excluded.album, title=excluded.title, track_no=excluded.track_no,
                     disc_no=excluded.disc_no, year=excluded.year, duration=excluded.duration,
                     format=excluded.format, mtime=excluded.mtime, size=excluded.size""",
                (path, folder_id, t["artist"], t["album_artist"], t["group_artist"],
                 t["album"], t["title"], t["track_no"], t["disc_no"], t["year"],
                 t["duration"], t["format"], st.st_mtime, st.st_size),
            )
            stats.new_or_changed += 1
        if i % BATCH == 0:
            conn.commit()
        if progress and (i % 20 == 0 or i == total):
            progress(i, total, path)

    # ami eltűnt a lemezről, azt töröljük a tárból (megszakításnál nem)
    if not stopped:
        for path in set(known) - seen:
            conn.execute("DELETE FROM tracks WHERE path = ?", (path,))
            stats.removed += 1
    conn.commit()
    return stats
