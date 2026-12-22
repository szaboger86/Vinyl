"""Lejátszólista-fájlok (M3U / M3U8 / PLS) írása és olvasása.

Íráskor UTF-8. Olvasáskor a régi Winamp-listák kódolása (cp1250) és a windowsos elválasztó is jó.
"""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from library.scanner import read_tags

M3U_SUFFIXES = (".m3u", ".m3u8")
PLS_SUFFIX = ".pls"
SUFFIXES = (*M3U_SUFFIXES, PLS_SUFFIX)

_URL = re.compile(r"^[a-z][a-z0-9+.-]+://", re.I)
_PLS_KEY = re.compile(rb"^\s*(file|title|length)(\d+)\s*=(.*)$", re.I)


@dataclass
class Entry:
    """A lista egy sora: a fájlban álló hely és a mellé írt cím, hossz (ha van)."""
    location: bytes
    title: str = ""
    duration: float | None = None


@dataclass
class Loaded:
    tracks: list[dict] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # nem található fájlok
    streams: int = 0                                  # kihagyott internetes címek


# ---------- írás ----------
def _location(path: str, base: str) -> str:
    """A lista mappáján belüli szám relatív (a mappával együtt áthelyezhető), a többi abszolút."""
    path = os.path.abspath(path)
    if os.path.commonpath((path, base)) != base:
        return path
    rel = os.path.relpath(path, base)
    # „#1 Hits.mp3”: a # megjegyzést jelentene; a szóközt némelyik program levágná
    return f"./{rel}" if rel[0] in "# " or _URL.match(rel) else rel


def save(target: str, tracks: list[dict]) -> None:
    """A számok kiírása; a formátumot a kiterjesztés adja. Hibánál OSError."""
    base = os.path.dirname(os.path.abspath(target))
    rows = []
    for t in tracks:
        name = " - ".join(p for p in (t.get("artist"), t.get("title")) if p)
        rows.append((_location(t["path"], base), " ".join(name.split()),
                     round(t.get("duration") or 0) or -1))
    if Path(target).suffix.lower() == PLS_SUFFIX:
        lines = ["[playlist]"]
        for n, (location, name, length) in enumerate(rows, 1):
            lines += [f"File{n}={location}", f"Title{n}={name}", f"Length{n}={length}"]
        lines += [f"NumberOfEntries={len(rows)}", "Version=2"]
    else:
        lines = ["#EXTM3U"]
        for location, name, length in rows:
            lines += [f"#EXTINF:{length},{name}", location]
    Path(target).write_bytes(os.fsencode("\n".join(lines) + "\n"))


# ---------- olvasás ----------
def _text(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1250", "replace")


def _length(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if 0 < value < float("inf") else None


def _parse_m3u(lines: list[bytes]) -> list[Entry]:
    entries, title, duration = [], "", None
    for line in lines:
        text = line.strip()
        if text.upper().startswith(b"#EXTINF:"):
            head, _, name = _text(text[8:]).partition(",")
            title = name.strip()
            duration = _length(head.split()[0]) if head.split() else None
        elif text and not text.startswith(b"#"):
            entries.append(Entry(line, title, duration))
            title, duration = "", None
    return entries


def _parse_pls(lines: list[bytes]) -> list[Entry]:
    found: dict[int, dict[str, bytes]] = {}
    for line in lines:
        if m := _PLS_KEY.match(line):
            found.setdefault(int(m[2]), {})[m[1].decode().lower()] = m[3]
    return [Entry(e["file"], _text(e.get("title", b"")).strip(), _length(_text(e.get("length", b""))))
            for _n, e in sorted(found.items()) if e.get("file", b"").strip()]


def parse(source: str) -> list[Entry]:
    """A listafájl sorai. Hibánál OSError."""
    data = Path(source).read_bytes().removeprefix(b"\xef\xbb\xbf")
    lines = [line.rstrip(b"\r") for line in data.split(b"\n")]
    is_pls = Path(source).suffix.lower() == PLS_SUFFIX or data.lstrip()[:10].lower() == b"[playlist]"
    return _parse_pls(lines) if is_pls else _parse_m3u(lines)


def _find(location: bytes, base: str) -> str | None:
    """A sorhoz tartozó létező fájl teljes útvonala, vagy None."""
    for name in (os.fsdecode(location), _text(location), _text(location).strip()):
        if name.lower().startswith("file://"):
            name = unquote(urlsplit(name.replace("#", "%23").replace("?", "%3F")).path)
        for variant in (name, name.replace("\\", "/")):
            path = os.path.normpath(os.path.join(base, variant))
            if "\0" not in path and os.path.isfile(path):
                return path
    return None


def _track(path: str, entry: Entry, lookup: Callable[[str], dict | None]) -> dict:
    row = lookup(path)
    if row is None:  # nincs a zenetárban: a fájl címkéi, ennek híján a listába írt cím
        row = read_tags(Path(path))
        if not row["readable"] and entry.title:
            artist, dash, title = entry.title.partition(" - ")
            row["title"] = title if dash else entry.title
            row["artist"] = artist if dash else ""
    return {"path": path, "title": row["title"], "artist": row["artist"] or row["group_artist"],
            "album": row["album"], "duration": row["duration"] or entry.duration or 0}


def load(source: str, lookup: Callable[[str], dict | None]) -> Loaded:
    """A lista megtalált számai. lookup: útvonal -> a zenetár adatai (Library.track_by_path)."""
    base = os.path.dirname(os.path.abspath(source))
    out = Loaded()
    for entry in parse(source):
        shown = _text(entry.location).strip()
        if _URL.match(shown) and not shown.lower().startswith("file://"):
            out.streams += 1
        elif path := _find(entry.location, base):
            out.tracks.append(_track(path, entry, lookup))
        else:
            out.missing.append(shown)
    return out
