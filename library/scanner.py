"""Mappák bejárása és a zenei címkék beolvasása (mutagen) az adatbázisba."""

import os
import re
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import mutagen

from library import midi
from library.db import Library

AUDIO_EXTENSIONS = {
    ".flac", ".mp3", ".ogg", ".oga", ".opus", ".m4a", ".mp4", ".aac",
    ".wav", ".wv", ".ape", ".wma", ".aiff", ".aif", ".mka", ".mpc",
} | midi.MIDI_EXTENSIONS  # a MIDI/RMI-t a FluidSynth alakítja hanggá (library/midi.py)
UNKNOWN_ARTIST = "Ismeretlen előadó"
UNKNOWN_ALBUM = "Ismeretlen album"
BATCH = 200  # ennyi szám után mentünk az adatbázisba


@dataclass
class ScanStats:
    new_or_changed: int = 0
    unchanged: int = 0
    removed: int = 0
    unreadable: int = 0
    unavailable: int = 0  # kihagyott, nem elérhető tármappák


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


# „ABBA - 2008 - Gold Complete Edition”: így nevezett albummappából kiolvasható az előadó, az év
# és az album – a címke nélküli fájlokhoz (pl. MKA)
_FOLDER_RES = (
    re.compile(r"^(?P<artist>.+?)\s+-\s+(?P<year>(?:19|20)\d\d)\s+-\s+(?P<album>.+)$"),
    # „Vangelis - Chariots of Fire - 1981 (DTS 5.1 24-48, FLAC 2.0 16-44)”
    re.compile(r"^(?P<artist>.+?)\s+-\s+(?P<album>.+?)\s+-\s+(?P<year>(?:19|20)\d\d)(?:\s*\(.*\))?$"),
)
# a mappanév végén álló hangsáv-leírás („(DTS 5.1 24-48, FLAC 2.0 16-44)”) nem része az albumcímnek
_CODEC_TAIL = re.compile(r"\s*\([^()]*\b(?:DTS|FLAC|AC-?3|TRUEHD|PCM)\b[^()]*\)\s*$", re.I)
_VARIOUS = {"va", "v.a.", "various", "various artists", "válogatás"}


def folder_meta(path: Path, root: str | None = None) -> dict | None:
    """Előadó, év és album a fájl mappájának nevéből („Előadó - Év - Album”), ha olyan a neve.

    „VA - …” (válogatás) esetén a szülőmappa az előadó (pl. ABBA/VA - 2008 - Mamma Mia!),
    hacsak az nem maga a beolvasott tármappa."""
    name = path.parent.name
    m = next((m for rx in _FOLDER_RES if (m := rx.match(name))), None)
    if not m:
        return None
    artist = m["artist"].strip()
    if artist.casefold() in _VARIOUS:
        grand = path.parent.parent
        if grand.name and (root is None or os.path.normpath(str(grand)) != os.path.normpath(root)):
            artist = grand.name
    album = _CODEC_TAIL.sub("", m["album"]).strip()
    return {"artist": artist, "year": int(m["year"]), "album": album}


def _midi_tags(path: Path) -> dict:
    """MIDI/RMI: cím és szerző az RMI INFO-mezőiből (ha van), a hossz a tempótérképből."""
    try:
        info, ok = midi.parse(str(path)), True
    except midi.MidiError:
        info, ok = midi.MidiInfo(), False
    year = _leading_int(info.rmi_info.get("ICRD", ""))
    return {
        "artist": info.artist,
        "album_artist": "",
        "group_artist": info.artist or UNKNOWN_ARTIST,
        "album": path.parent.name or UNKNOWN_ALBUM,
        "title": info.title or path.stem,
        "track_no": None,
        "disc_no": None,
        "year": year if year and 1900 < year < 2100 else None,
        "duration": info.duration or None,
        "format": path.suffix.lstrip(".").upper(),
        "readable": ok,
    }


def read_tags(path: Path, root: str | None = None) -> dict:
    """Egy fájl címkéi. Ha nem olvasható a címke, a fájl- és mappanevekből pótol."""
    if midi.is_midi(str(path)):
        return _midi_tags(path)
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
    album = _first(tags, "album")
    year = _leading_int(_first(tags, "date"))
    folder = folder_meta(path, root) if not (album_artist or artist) or not album else None
    if folder:  # címke nélkül: a mappanévből („Előadó - Év - Album”)
        if not (album_artist or artist):
            album_artist = folder["artist"]
        album = album or folder["album"]
        year = year or folder["year"]
    return {
        "artist": artist,
        "album_artist": album_artist,
        "group_artist": album_artist or artist or UNKNOWN_ARTIST,
        "album": album or path.parent.name or UNKNOWN_ALBUM,
        "title": _first(tags, "title") or path.stem,
        "track_no": _leading_int(_first(tags, "tracknumber")),
        "disc_no": _leading_int(_first(tags, "discnumber")),
        "year": year,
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


def _store_track(conn, path: str, folder_id: int, t: dict, st: os.stat_result) -> None:
    """Egy szám beírása (vagy frissítése) az adatbázisba a beolvasott címkéiből."""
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
             format=excluded.format, mtime=excluded.mtime, size=excluded.size, missing=0""",
        (path, folder_id, t["artist"], t["album_artist"], t["group_artist"],
         t["album"], t["title"], t["track_no"], t["disc_no"], t["year"],
         t["duration"], t["format"], st.st_mtime, st.st_size),
    )


def rescan_files(lib: Library, paths: list[str]) -> int:
    """Néhány (pl. a tagszerkesztővel módosított) fájl újraolvasása a tárba. Visszaad: hányat."""
    roots = dict(lib.folders())
    done = 0
    for path in paths:
        row = lib.conn.execute("SELECT folder_id FROM tracks WHERE path = ?", (path,)).fetchone()
        if row is None:
            continue  # nincs a tárban: nincs mit frissíteni
        try:
            st = os.stat(path)
        except OSError:
            continue
        _store_track(lib.conn, path, row[0], read_tags(Path(path), roots.get(row[0])), st)
        done += 1
    lib.conn.commit()
    return done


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
    known, no_length, unknown, was_missing = {}, set(), set(), set()
    for path, mtime, size, duration, group, missing in conn.execute(
        "SELECT path, mtime, size, duration, group_artist, missing FROM tracks WHERE folder_id = ?",
        (folder_id,)
    ):
        known[path] = (mtime, size)
        if missing:
            was_missing.add(path)
        if not duration:  # korábban hossz nélkül került be (pl. MKA): újra megpróbáljuk
            no_length.add(path)
        # korábban előadó nélkül került be, de a mappanévből már kiolvasható: újraolvassuk
        if group == UNKNOWN_ARTIST and folder_meta(Path(path), root):
            unknown.add(path)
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
        if known.get(path) == (st.st_mtime, st.st_size) and path not in unknown and (
                path not in no_length or Path(path).suffix.lower() not in (".mka", ".mkv")):
            stats.unchanged += 1
            if path in was_missing:  # visszakerült a lemezre (pl. újra felcsatolt mappa)
                conn.execute("UPDATE tracks SET missing = 0 WHERE path = ?", (path,))
        else:
            t = read_tags(Path(path), root)
            if not t["readable"]:
                stats.unreadable += 1
            _store_track(conn, path, folder_id, t, st)
            stats.new_or_changed += 1
        if i % BATCH == 0:
            conn.commit()
        if progress and (i % 20 == 0 or i == total):
            progress(i, total, path)

    # ami eltűnt a lemezről, azt a tárban megjelöljük (megszakításnál nem); a felületen
    # halványan, „Eltűnt” címkével látszik, és a gyorsmenüből vehető ki a tárból
    if not stopped:
        for path in set(known) - seen - was_missing:
            conn.execute("UPDATE tracks SET missing = 1 WHERE path = ?", (path,))
            stats.removed += 1
    conn.commit()
    return stats
